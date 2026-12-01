"""Controlled ingredient vocabulary shared by recipe matching and the ingredient picker.

Both sides of a match go through the same deterministic ``canonical_id`` rules:
user selections (vocabulary IDs) and recipe ingredient names ("large eggs",
"cherry_tomatoes", ...). The vocabulary JSON is generated offline by
``scripts/build_ingredient_vocabulary.py`` and should be reviewed by a person.
Rules are explicit lists, not substring matching, so "eggplant", "rice vinegar"
and "tomato sauce" stay separate from "egg", "rice" and "tomato".
"""
from difflib import get_close_matches
from functools import lru_cache
import html
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
VOCABULARY_PATH = ROOT / "data_metadata/ingredient_vocabulary.json"
# Everyday ingredients the vocabulary always keeps, however rare in Food.com (used by
# scripts/build_ingredient_vocabulary.py; formerly the ingredient-photo vision word list).
COMMON_INGREDIENTS = ['egg','tomato','potato','onion','garlic','carrot','broccoli','cabbage','spinach','lettuce','cucumber','bell pepper','chili pepper','mushroom','zucchini','eggplant','corn','peas','green beans','scallion','ginger','chicken','beef','pork','fish','shrimp','tofu','cheese','milk','yogurt','butter','bread','noodles','pasta','raw rice','cooked rice','rice (state unknown)','oats','lentils','beans','apple','banana','lemon','orange','avocado']

# Hyphenate multi-word modifiers first so they are stripped as single tokens.
_JOINED = [
    (r"\bfat free\b", "fat-free"), (r"\blow fat\b", "low-fat"), (r"\breduced fat\b", "reduced-fat"),
    (r"\blow sodium\b", "low-sodium"), (r"\breduced sodium\b", "reduced-sodium"),
    (r"\bextra virgin\b", "extra-virgin"), (r"\bextra lean\b", "extra-lean"),
    (r"\bextra large\b", "extra-large"), (r"\bextra firm\b", "extra-firm"), (r"\bpart skim\b", "part-skim"),
    (r"\bhard boiled\b", "hard-boiled"), (r"\bhard cooked\b", "hard-cooked"),
    (r"\ball purpose\b", "all-purpose"), (r"\blong grain\b", "long-grain"), (r"\bshort grain\b", "short-grain"),
]
# Only leading modifiers that never change what the ingredient is.
# "cooked", "ground", "dry", "whole", "hot" and "light" are deliberately absent.
LEADING_MODIFIERS = {
    "fresh", "freshly", "large", "extra-large", "small", "medium", "jumbo", "chopped", "diced", "minced",
    "sliced", "shredded", "grated", "frozen", "ripe", "boneless", "skinless", "lean", "extra-lean", "organic",
    "unsalted", "salted", "low-fat", "lowfat", "fat-free", "nonfat", "non-fat", "reduced-fat", "low-sodium",
    "reduced-sodium", "sharp", "mild", "finely", "coarsely", "thinly", "softened", "melted", "peeled", "cubed",
    "crumbled", "part-skim", "extra-virgin", "packed", "firm", "extra-firm", "skim", "2%", "1%", "plain",
    "canned", "baby", "lite",
}
_NO_SINGULAR = {"molasses", "grits", "hummus", "couscous", "asparagus", "swiss", "brussels", "fries",
                "species", "series", "chives", "greens", "oats"}
_IRREGULAR = {"leaves": "leaf", "halves": "half", "loaves": "loaf", "cookies": "cookie", "brownies": "brownie",
              "veggies": "veggie", "chilies": "chili", "chiles": "chile", "calories": "calorie", "oats": "oat"}

# Applied after cleaning, modifier stripping and singularization. First match wins.
_RICE_KINDS = r"(?:white |brown |long-grain |short-grain |medium-grain |basmati |jasmine |instant |converted |parboiled |enriched |minute |sushi |glutinous |sticky )"
PHRASE_RULES = [
    (r"rice|rice unspecified|rice \(state unknown\)", "rice unspecified"),
    (r"(?:cooked|leftover|cold cooked|day-old) " + _RICE_KINDS + r"*rice", "cooked rice"),
    (r"(?:raw|uncooked|dry) " + _RICE_KINDS + r"*rice|" + _RICE_KINDS + r"+rice", "raw rice"),
    (r"(?:hard-boiled |hard-cooked |beaten |whole |free-range )*egg(?: yolk| white)?", "egg"),
    (r"(?:roma |plum |cherry |grape |vine-ripened |beefsteak |heirloom |stewed |whole |crushed |red )*tomato", "tomato"),
    (r"(?:green onion|spring onion|scallion|green onion top|green onions with top|green onion with top|whole green onion)", "scallion"),
    (r"(?:yellow |white |sweet |red |purple |spanish |vidalia |cooking |boiling |yellow sweet |sweet white )*onion", "onion"),
    (r"garlic|garlic clove|clove garlic|cloves garlic|garlic cloves", "garlic"),
    (r"(?:fresh ground |freshly ground |ground |cracked |coarse |coarse ground |coarsely ground |fresh coarse ground |fresh cracked )*(?:black )?pepper", "pepper"),
    (r"(?:red |green |yellow |orange |sweet )?bell pepper|green pepper|sweet pepper", "bell pepper"),
    (r"(?:whole |roasting |bone-in |cooked )*(?:chicken|chicken breast|chicken breast halve|chicken breast half|chicken breast fillet|chicken thigh|chicken drumstick|chicken leg|chicken piece|chicken tender|chicken tenderloin|chicken wing|chicken cutlet)", "chicken"),
    (r"(?:virgin |light |pure |spanish |italian )?olive oil", "olive oil"),
    (r"oil|vegetable oil|canola oil|cooking oil|corn oil|sunflower oil|safflower oil|grapeseed oil", "oil"),
    (r"butter|sweet butter", "butter"),
    (r"milk|whole milk|2% low-fat milk|1% low-fat milk", "milk"),
    (r"flour|all-purpose flour|unbleached all-purpose flour|unbleached flour|plain flour|white flour", "flour"),
    (r"sugar|granulated sugar|white sugar|caster sugar|superfine sugar|white granulated sugar", "sugar"),
    (r"(?:light |dark |light-brown |dark-brown )?brown sugar", "brown sugar"),
    (r"powdered sugar|confectioners sugar|confectioners' sugar|icing sugar|confectioner's sugar", "powdered sugar"),
    (r"salt|kosher salt|sea salt|table salt|coarse salt|coarse sea salt|coarse kosher salt", "salt"),
    (r"(?:cold |warm |hot |boiling |ice |lukewarm |tap |filtered )?water", "water"),
    (r"(?:light |dark )?soy sauce|soya sauce|tamari", "soy sauce"),
    (r"(?:egg |ramen |rice |udon |soba |chinese |wide egg |dried egg |lo mein |chow mein |dried )?noodle", "noodle"),
    (r"(?:white |firm white |firm |mild white |white fish |mild )?fish(?: fillet)?|whitefish(?: fillet)?", "fish"),
    (r"(?:cod|tilapia|haddock|halibut|sole|flounder|pollock|whiting|catfish|orange roughy)(?: fish)?(?: fillet)?", "fish"),
    (r"(?:white |french |italian |whole wheat |sandwich |crusty |day-old |sourdough |whole grain |whole-wheat )?bread(?: slice)?", "bread"),
    (r"celery(?: rib| stalk)?", "celery"),
    (r"basil(?: leaf| leave)?|fresh basil leaf", "basil"),
    (r"(?:ground )?(cinnamon|cumin|nutmeg)", r"\1"),
    (r"vanilla|vanilla extract|pure vanilla extract", "vanilla extract"),
    (r"(?:crushed |dried |hot |dry crushed |hot red )?red pepper flake|crushed red pepper", "red pepper flake"),
    (r"(?:russet |red |baking |yukon gold |new |white |gold |idaho |red-skinned |small red |small new )*potato", "potato"),
    (r"(?:spaghetti|penne|penne pasta|linguine|fettuccine|fettuccine pasta|rotini|rotini pasta|rigatoni|rigatoni pasta|ziti|ziti pasta|farfalle|farfalle pasta|bow tie pasta|angel hair pasta|macaroni|elbow macaroni|macaroni noodle|shell pasta|small shell pasta|pasta shell|orzo|orzo pasta|spaghetti noodle|dry pasta|dry penne pasta|whole wheat pasta|pasta)", "pasta"),
    (r"noodle|dried noodle", "noodle"),
    (r"(?:firm |silken |extra-firm )?tofu", "tofu"),
    (r"carrot", "carrot"),
    (r"ginger|gingerroot|ginger root|fresh ginger|fresh gingerroot", "ginger"),
]
_PHRASE_RULES = [(re.compile(rf"^(?:{pattern})$"), target) for pattern, target in PHRASE_RULES]


def _clean(text: str) -> str:
    text = html.unescape(str(text)).lower().replace("_", " ").replace("&", " and ")
    text = re.sub(r"\([^)]*\)", " ", text) if "state unknown" not in text else text
    text = re.sub(r"[^a-z0-9%'\-\s()]", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -'")
    # Food.com writes "lemon, rind of" / "limes, juice of": turn into "lemon rind" / "lime juice".
    text = re.sub(r"^(\w+) (juice|rind|zest|juice and zest|juice and rind|zest and juice) of$",
                  lambda m: _singular(m.group(1)) + " " + m.group(2), text)
    for pattern, replacement in _JOINED:
        text = re.sub(pattern, replacement, text)
    return text


def _singular(word: str) -> str:
    if word in _IRREGULAR:
        return _IRREGULAR[word]
    if word in _NO_SINGULAR or len(word) <= 3:
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("oes"):
        return word[:-2]
    if word.endswith(("ches", "shes", "sses", "xes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def rule_key(text: str) -> str:
    """Deterministic canonical key, e.g. 'Large Eggs' -> 'egg', 'cooked white rice' -> 'cooked_rice'."""
    cleaned = _clean(text)
    if not cleaned:
        return ""
    for pattern, target in _PHRASE_RULES:
        match = pattern.match(cleaned)
        if match:
            return match.expand(target).replace(" ", "_")
    words = cleaned.split()
    while len(words) > 1 and words[0] in LEADING_MODIFIERS:
        words.pop(0)
    words[-1] = _singular(words[-1])
    key = " ".join(words)
    for pattern, target in _PHRASE_RULES:
        match = pattern.match(key)
        if match:
            key = match.expand(target)
            break
    return key.replace(" ", "_")


@lru_cache(maxsize=1)
def vocabulary():
    data = json.loads(VOCABULARY_PATH.read_text(encoding="utf-8"))
    entries = {entry["id"]: entry for entry in data["ingredients"]}
    return data, entries


def entry(ingredient_id):
    return vocabulary()[1].get(ingredient_id)


def pantry_ids():
    return frozenset(i for i, e in vocabulary()[1].items() if e.get("pantry"))


@lru_cache(maxsize=65536)
def canonical_id(name: str) -> str:
    """Map a vocabulary ID, alias or raw recipe ingredient name to its canonical ID.

    Names outside the vocabulary keep their own rule key, so they still count as
    (unmatchable) recipe ingredients and still appear as missing ingredients.
    """
    return rule_key(name)


def label(ingredient_id):
    found = entry(ingredient_id)
    return found["label"] if found else ingredient_id.replace("_", " ")


def resolve_user_ingredients(values, purpose="have"):
    """Return (ids, rejected). 'have' requires selectable IDs; 'exclude' accepts any vocabulary ID."""
    ids, rejected = [], []
    for value in values:
        key = canonical_id(value)
        found = entry(key)
        if found and (purpose == "exclude" or found.get("selectable", True)):
            ids.append(key)
        else:
            rejected.append(value)
    return sorted(set(ids)), rejected


def exclusion_terms(excluded_ids):
    """Vocabulary IDs plus any broader tokens declared for exclusions (e.g. 'rice')."""
    terms = set(excluded_ids)
    for ingredient_id in excluded_ids:
        terms.update((entry(ingredient_id) or {}).get("exclude_terms", []))
    return terms


def public_catalog():
    data, _ = vocabulary()
    return {"version": data["version"], "source": data["source"], "stats": data["stats"],
            "ingredients": [{k: e[k] for k in ("id", "label", "aliases", "recipe_count", "pantry", "selectable")}
                            for e in data["ingredients"]]}


def _search_form(text: str) -> str:
    """Search text keeps every word (including parenthesised ones such as 'rice (uncooked)')."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9%\s]", " ", html.unescape(str(text)).lower().replace("_", " "))).strip()


@lru_cache(maxsize=1)
def _search_names():
    """(search text, id, is_label) for every label, ID and alias."""
    rows = []
    for ingredient_id, e in vocabulary()[1].items():
        rows.append((_search_form(e["label"]), ingredient_id, True))
        for name in [ingredient_id, *e.get("aliases", [])]:
            rows.append((_search_form(name), ingredient_id, False))
    return tuple(rows)


def suggest(query: str, limit: int = 8, purpose: str = "have"):
    """Layer 1: canonical/name/alias match. Layer 2: typo-tolerant match. Semantic layer lives in services."""
    q = _search_form(query)
    if not q:
        return []
    allowed = {i: e for i, e in vocabulary()[1].items() if purpose == "exclude" or e.get("selectable", True)}
    scored = {}

    def add(ingredient_id, score, match):
        if ingredient_id in allowed and score > scored.get(ingredient_id, (0, ""))[0]:
            scored[ingredient_id] = (score, match)

    exact = rule_key(query)
    if exact in allowed:
        add(exact, 5, "exact")
    for name, ingredient_id, is_label in _search_names():
        kind = "name" if is_label else "alias"
        if name == q:
            add(ingredient_id, 4 if is_label else 3.5, kind)
        elif name.startswith(q):
            add(ingredient_id, 3 if is_label else 2.5, kind)
        elif any(word.startswith(q) for word in name.split()):
            add(ingredient_id, 2 if is_label else 1.5, kind)
    if len(scored) < limit and len(q) >= 3:
        lookup = {}
        for name, ingredient_id, _ in _search_names():
            lookup.setdefault(name, ingredient_id)
        for name in get_close_matches(q, list(lookup), n=limit, cutoff=0.8):
            add(lookup[name], 1, "typo")
    ranked = sorted(scored.items(), key=lambda kv: (-kv[1][0], -allowed[kv[0]]["recipe_count"], kv[0]))
    return [{"id": i, "label": allowed[i]["label"], "match": match} for i, (score, match) in ranked[:limit]]
