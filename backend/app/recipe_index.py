"""SQLite search index so a search never loads every recipe.

Tables (all in the app database):
  recipes            recipe_id -> full JSON payload (unchanged, source of truth)
  recipe_meta        time, dish type, real/demo flag, ingredient counts
  recipe_ingredient  one row per ingredient: canonical vocabulary ID + raw name key (inverted index)
  recipe_cuisine     cuisine weight per supported cuisine (from tags / Food.com keywords)
  ingredient_term    every distinct ID / raw key, used to expand exclusions once per request
  recipe_fts         FTS5 keyword index over title, category and Food.com keywords; its rowid = the
                     recipes row's rowid. Recall route for a free-text description ("a light soup").

Searching = SQL over the index for the top candidates, then payloads for those candidates only.
"""
import json
import re

from . import ingredient_vocab as vocab
from .ingredient_rules import ingredient_matches_exclusion
from .recipe_time import apply_step_time

MEAL_TYPES = ("main", "breakfast", "dessert", "beverage", "bread")
SKIPPED_TYPES = ("non_food", "component")

# --- dish-type classification: Food.com RecipeCategory -> Keywords -> title -------------------
NON_FOOD_CATEGORIES = {"Bath/Beauty", "Household Cleaner", "Homeopathy/Remedies"}
COMPONENT_CATEGORIES = {"Sauces", "Salad Dressings", "Spreads", "Stocks", "Chutneys", "Jellies", "Canning", "Spaghetti Sauce", "Turkey Gravy"}
DRINK_CATEGORIES = {"Beverages", "Punch Beverage", "Smoothies", "Shakes", "Margarita"}
DESSERT_CATEGORIES = {"Dessert", "Pie", "Bar Cookie", "Drop Cookies", "Candy", "Frozen Desserts", "Cheesecake", "Tarts", "Gelatin", "Ice Cream",
                      "Chocolate Chip Cookies", "Lemon Cake", "Peanut Butter Pie", "Bread Pudding", "Apple Pie", "Key Lime Pie",
                      "Coconut Cream Pie", "Desserts Fruit", "Snacks Sweet"}
BREAD_CATEGORIES = {"Breads", "Quick Breads", "Yeast Breads", "Sourdough Breads", "Scones", "Bread Machine", "Wheat Bread", "Buttermilk Biscuits"}
# A title whose head noun is a component ("Pie Crust", "Bolognese Sauce"), unless it links to a dish ("Chicken with ... Sauce").
COMPONENT_TITLE = re.compile(r"\b(crust|pastry|dough|frosting|icing|glaze|ganache|sauce|gravy|dressing|vinaigrette|marinade|rub|seasoning|"
                             r"spice blend|spice mix|stock|syrup|jam|jelly|marmalade|preserves|pesto|salsa|aioli|mayonnaise|chutney|relish|"
                             r"butter|filling|topping|batter|brine|bouillon)s?$")
DISH_LINK = re.compile(r"\b(with|in|over|and|on|topped)\b")
DRINK_TITLE = re.compile(r"\b(cocktails?|smoothies?|lemonade|milkshakes?|punch|beverages?|martinis?|sangria|eggnog|latte|hot chocolate|hot cocoa)\b")
DESSERT_TITLE = re.compile(r"\b(cookies?|cupcakes?|brownies?|fudge|candy|candies|cheesecakes?|frosting|icing|desserts?|ice cream|sorbet|truffles?)\b")

CUISINE_KEYWORDS = {"chinese_home_style": {"chinese": 1.0, "asian": .5}, "italian": {"italian": 1.0, "european": .5}}


def _title(recipe):
    text = re.sub(r"[^a-z' ]", " ", str(recipe.get("title", "")).lower())
    return re.sub(r"\s+", " ", re.sub(r"\s+(i{1,3}|iv|v)\s*$", "", text)).strip()


def classify(recipe):
    """One of MEAL_TYPES, or 'component' / 'non_food' (never imported). Heuristic, not a verified label."""
    category = recipe.get("source_category") or ""
    keywords = set(recipe.get("source_keywords") or [])
    title = _title(recipe)
    if category in NON_FOOD_CATEGORIES:
        return "non_food"
    if category in COMPONENT_CATEGORIES or (COMPONENT_TITLE.search(title) and not DISH_LINK.search(title)):
        return "component"
    if category in DRINK_CATEGORIES or "Beverages" in keywords or DRINK_TITLE.search(title):
        return "beverage"
    if category in DESSERT_CATEGORIES or "Dessert" in keywords or DESSERT_TITLE.search(title):
        return "dessert"
    if category in BREAD_CATEGORIES:
        return "bread"
    if category == "Breakfast" or "Breakfast" in keywords:
        return "breakfast"
    return "main"


def cuisine_weights(recipe):
    """{cuisine: weight>0}; Food.com has no cuisine field, so keywords are used."""
    tags = set(recipe.get("cuisine_tags") or [])
    keywords = {str(k).lower() for k in recipe.get("source_keywords") or []}
    weights = {tag: 1.0 for tag in tags}
    for cuisine, table in CUISINE_KEYWORDS.items():
        best = max([w for k, w in table.items() if k in keywords], default=0.0)
        if best > weights.get(cuisine, 0.0):
            weights[cuisine] = best
    return weights


def raw_key(name):
    return re.sub(r"\s+", "_", str(name).strip().lower())


# --- schema and writes -------------------------------------------------------------------------
SCHEMA = [
    "CREATE TABLE IF NOT EXISTS recipes (recipe_id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS recipe_meta (recipe_id TEXT PRIMARY KEY, title TEXT NOT NULL, total_minutes INTEGER, meal_type TEXT NOT NULL,"
    " is_real INTEGER NOT NULL, n_core INTEGER NOT NULL, n_all INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS recipe_ingredient (recipe_id TEXT NOT NULL, ingredient_id TEXT NOT NULL, raw_key TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS idx_ri_ingredient ON recipe_ingredient(ingredient_id, recipe_id)",
    "CREATE INDEX IF NOT EXISTS idx_ri_recipe ON recipe_ingredient(recipe_id)",
    "CREATE TABLE IF NOT EXISTS recipe_cuisine (recipe_id TEXT NOT NULL, cuisine TEXT NOT NULL, weight REAL NOT NULL, PRIMARY KEY (recipe_id, cuisine)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS ingredient_term (term TEXT PRIMARY KEY) WITHOUT ROWID",
    "CREATE INDEX IF NOT EXISTS idx_meta_type_time ON recipe_meta(meal_type, total_minutes)",
    # Porter stemming: "soups" finds "Soups", "grilled" finds "Grilling".
    "CREATE VIRTUAL TABLE IF NOT EXISTS recipe_fts USING fts5(text, tokenize='porter unicode61')",
]


def ensure_schema(connection):
    for statement in SCHEMA:
        connection.execute(statement)


def fts_text(recipe):
    """What the keyword index searches: title, source category and Food.com keywords."""
    keywords = [str(k) for k in recipe.get("source_keywords") or []]
    return " ".join([str(recipe.get("title", "")), str(recipe.get("source_category") or ""), *keywords])


def _write_fts(connection, recipes):
    ids = [r["recipe_id"] for r in recipes]
    rowids = {}
    for start in range(0, len(ids), 900):
        chunk = ids[start:start + 900]
        rowids.update(connection.execute(f"SELECT recipe_id, rowid FROM recipes WHERE recipe_id IN ({','.join('?' * len(chunk))})", chunk))
    connection.executemany("DELETE FROM recipe_fts WHERE rowid = ?", [(rowids[i],) for i in ids if i in rowids])
    connection.executemany("INSERT INTO recipe_fts(rowid, text) VALUES (?, ?)",
                           [(rowids[r["recipe_id"]], fts_text(r)) for r in recipes if r["recipe_id"] in rowids])


def upsert_many(connection, recipes):
    """Insert or replace payloads and their index rows. Adds 'meal_type' to each payload if missing and
    raises total_minutes to the duration written in the steps when the source total is shorter (recipe_time.py)."""
    pantry = vocab.pantry_ids()
    ids = [(r["recipe_id"],) for r in recipes]
    for table in ("recipe_meta", "recipe_ingredient", "recipe_cuisine"):
        connection.executemany(f"DELETE FROM {table} WHERE recipe_id = ?", ids)
    payloads, metas, ingredients, cuisines, terms = [], [], [], [], set()
    for recipe in recipes:
        recipe.setdefault("meal_type", classify(recipe))
        apply_step_time(recipe)
        rid = recipe["recipe_id"]
        pairs = set()
        for item in recipe.get("ingredient_items", []):
            if item.get("name"):
                canonical = vocab.canonical_id(item["name"])
                if canonical:
                    pairs.add((canonical, raw_key(item["name"])))
        canon = {c for c, _ in pairs}
        payloads.append((rid, json.dumps(recipe, ensure_ascii=False)))
        metas.append((rid, recipe.get("title", ""), recipe.get("total_minutes"), recipe["meal_type"], int(rid.startswith("foodcom-")),
                      len(canon - pantry), len(canon)))
        ingredients.extend((rid, c, r) for c, r in pairs)
        cuisines.extend((rid, c, w) for c, w in cuisine_weights(recipe).items())
        for c, r in pairs:
            terms.update((c, r))
    connection.executemany("INSERT INTO recipes VALUES (?, ?) ON CONFLICT(recipe_id) DO UPDATE SET payload = excluded.payload", payloads)
    connection.executemany("INSERT INTO recipe_meta VALUES (?, ?, ?, ?, ?, ?, ?)", metas)
    connection.executemany("INSERT INTO recipe_ingredient VALUES (?, ?, ?)", ingredients)
    connection.executemany("INSERT INTO recipe_cuisine VALUES (?, ?, ?)", cuisines)
    connection.executemany("INSERT OR IGNORE INTO ingredient_term VALUES (?)", [(t,) for t in terms])
    _write_fts(connection, recipes)


def replace_all(connection, recipes):
    """Testing / fixtures: drop every recipe and index the given ones."""
    ensure_schema(connection)
    for table in ("recipes", "recipe_meta", "recipe_ingredient", "recipe_cuisine", "ingredient_term", "recipe_fts"):
        connection.execute(f"DELETE FROM {table}")
    upsert_many(connection, recipes)


def index_missing(connection, batch=2000):
    """Index payloads that have no meta row yet (e.g. databases built before the index existed)."""
    pending = connection.execute("SELECT payload FROM recipes WHERE recipe_id NOT IN (SELECT recipe_id FROM recipe_meta)").fetchall()
    for start in range(0, len(pending), batch):
        upsert_many(connection, [json.loads(p) for (p,) in pending[start:start + batch]])
    return len(pending)


def index_fts_missing(connection, batch=5000):
    """Build the keyword index for databases imported before it existed (one pass, about a minute for 480k)."""
    if connection.execute("SELECT EXISTS (SELECT 1 FROM recipe_fts)").fetchone()[0] or             not connection.execute("SELECT EXISTS (SELECT 1 FROM recipes)").fetchone()[0]:
        return 0
    count, rows = 0, []
    for rowid, payload in connection.cursor().execute("SELECT rowid, payload FROM recipes"):  # streamed, not loaded at once
        rows.append((rowid, fts_text(json.loads(payload))))
        if len(rows) >= batch:
            connection.executemany("INSERT INTO recipe_fts(rowid, text) VALUES (?, ?)", rows)
            count, rows = count + len(rows), []
    connection.executemany("INSERT INTO recipe_fts(rowid, text) VALUES (?, ?)", rows)
    return count + len(rows)


STOP_WORDS = {"a", "an", "the", "and", "or", "with", "without", "some", "something", "anything", "i", "im", "me", "my", "we",
              "want", "would", "like", "love", "feel", "feeling", "mood", "for", "of", "to", "in", "on", "is", "it", "that",
              "this", "please", "food", "dish", "dishes", "recipe", "recipes", "meal", "make", "cook", "eat", "today", "tonight", "really", "very"}


def content_words(text):
    """Lower-case content words of a description, stop words removed, at most 12."""
    return [w for w in dict.fromkeys(re.findall(r"[a-z]+", str(text).lower())) if len(w) > 1 and w not in STOP_WORDS][:12]


def fts_query(text):
    """Free text -> an FTS5 OR query of its content words, each quoted (no FTS syntax from the user); None if none."""
    return " OR ".join(f'"{w}"' for w in content_words(text)) or None


def keyword_hit(recipe, words):
    """1.0 when a description word starts a word of the title, category or tags ("spicy" -> "Spicy", "spice"), else 0.0.
    Crude stem: words over 4 letters lose up to two trailing letters, never below 4."""
    text = fts_text(recipe).lower()
    for word in words:
        stem = word if len(word) <= 4 else word[:max(4, len(word) - 2)]
        if re.search(r"\b" + re.escape(stem), text):
            return 1.0
    return 0.0


# --- reads ---------------------------------------------------------------------------------------
def load_payloads(connection, recipe_ids):
    found = {}
    ids = list(recipe_ids)
    for start in range(0, len(ids), 900):
        chunk = ids[start:start + 900]
        rows = connection.execute(f"SELECT recipe_id, payload FROM recipes WHERE recipe_id IN ({','.join('?' * len(chunk))})", chunk)
        found.update((rid, json.loads(payload)) for rid, payload in rows)
    return [found[i] for i in ids if i in found]


def excluded_terms(connection, exclusions):
    """Every stored ID / raw key that an exclusion matches at a token boundary (e.g. egg -> egg_noodles)."""
    if not exclusions:
        return []
    return [term for (term,) in connection.execute("SELECT term FROM ingredient_term")
            if any(ingredient_matches_exclusion(term, e) for e in exclusions)]


def search(connection, *, available_core, max_minutes, meal_types=None, is_real=None, cuisine="any", exclude_terms=(),
           min_ingredients=0, require_match=True, title_patterns=None, keyword_query=None, keyword_limit=1500, limit=128):
    """Rule-scored candidates as dicts, best first; 'total' is the count before the limit.

    meal_types=None means every importable type. title_patterns (SQL LIKE, lower case, all must match)
    restrict to titles for a confirmed dish category; then recipes without ingredient matches are allowed.
    keyword_query (from fts_query) restricts to the keyword index's best keyword_limit matches, also without
    requiring an ingredient match: the recall route for a free-text description.
    """
    available = sorted(available_core)
    n_user = len(available)
    params = []
    if available:
        hits = f"SELECT recipe_id, COUNT(DISTINCT ingredient_id) AS matched FROM recipe_ingredient WHERE ingredient_id IN ({','.join('?' * n_user)}) GROUP BY recipe_id"
        params += available
    else:
        hits = "SELECT NULL AS recipe_id, 0 AS matched WHERE 0"
    join = "hits h JOIN recipe_meta m ON m.recipe_id = h.recipe_id" if require_match and not (title_patterns or keyword_query) else \
           "recipe_meta m LEFT JOIN hits h ON h.recipe_id = m.recipe_id"
    # With a title filter, one table scan beats ~400k random lookups through idx_meta_type_time;
    # SQLite's unary '+' keeps the planner off that index.
    col = "+m." if title_patterns else "m."
    where = [f"{col}total_minutes > 0", f"{col}total_minutes <= ?"]
    params.append(max_minutes)
    types = list(meal_types or MEAL_TYPES)
    where.append(f"{col}meal_type IN ({','.join('?' * len(types))})")
    params += types
    if is_real is not None:
        where.append("m.is_real = ?")
        params.append(int(is_real))
    if min_ingredients:
        where.append("m.n_all >= ?")
        params.append(min_ingredients)
    if title_patterns:
        where += ["lower(m.title) LIKE ?"] * len(title_patterns)
        params += list(title_patterns)
    if keyword_query:
        where.append("m.recipe_id IN (SELECT r.recipe_id FROM recipe_fts f JOIN recipes r ON r.rowid = f.rowid"
                     " WHERE recipe_fts MATCH ? ORDER BY f.rank LIMIT ?)")
        params += [keyword_query, keyword_limit]
    if exclude_terms:
        marks = ",".join("?" * len(exclude_terms))
        where.append(f"NOT EXISTS (SELECT 1 FROM recipe_ingredient x WHERE x.recipe_id = m.recipe_id AND (x.ingredient_id IN ({marks}) OR x.raw_key IN ({marks})))")
        params += list(exclude_terms) * 2
    sql = f"""
    WITH hits AS ({hits}),
    cand AS (
      SELECT m.recipe_id, m.title, m.total_minutes, m.n_core, m.meal_type, COALESCE(h.matched, 0) AS matched,
             CASE WHEN ? = 'any' THEN 1.0 ELSE COALESCE((SELECT weight FROM recipe_cuisine c WHERE c.recipe_id = m.recipe_id AND c.cuisine = ?), 0.0) END AS cuisine_fit
      FROM {join} WHERE {' AND '.join(where)}
    ),
    scored AS (
      SELECT *, CASE WHEN n_core = 0 THEN 1.0 ELSE matched * 1.0 / n_core END AS coverage,
                CASE WHEN ? = 0 THEN 0.0 ELSE matched * 1.0 / ? END AS usage,
                1.0 - total_minutes * 1.0 / ? AS time_fit
      FROM cand
    ),
    final AS (
      SELECT *, CASE WHEN coverage + usage = 0 THEN 0.0 ELSE 2 * coverage * usage / (coverage + usage) END AS ingredient_match FROM scored
    )
    SELECT recipe_id, title, total_minutes, matched, coverage, usage, time_fit, cuisine_fit, ingredient_match, meal_type, COUNT(*) OVER () AS total
    FROM final
    ORDER BY 0.6 * ingredient_match + 0.2 * time_fit + 0.2 * cuisine_fit DESC, recipe_id
    {'LIMIT ?' if limit else ''}
    """
    # Parameter order follows placeholder order in the final SQL text.
    ordered = params[:n_user] + [cuisine, cuisine] + params[n_user:] + [n_user, n_user, max_minutes] + ([limit] if limit else [])
    columns = ("recipe_id", "title", "total_minutes", "matched", "coverage", "usage", "time_fit", "cuisine_fit", "ingredient_match", "meal_type", "total")
    return [dict(zip(columns, row)) for row in connection.execute(sql, ordered)]
