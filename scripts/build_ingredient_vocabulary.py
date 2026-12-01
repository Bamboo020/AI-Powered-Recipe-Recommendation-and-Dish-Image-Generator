"""Build the controlled ingredient vocabulary from Food.com ingredient names.

Every raw RecipeIngredientParts string is mapped with backend/app/ingredient_vocab.rule_key.
The most frequent canonical keys (counted once per recipe) become selectable vocabulary
entries; required keys (demo fixtures, photo-vision names) are always included.
The output is a reviewable starting point, not a verified ontology: check the aliases of
each entry before relying on it.

    python scripts/build_ingredient_vocabulary.py            # finds data/raw/foodcom/ or data/raw/archive/recipes.csv
"""
import argparse
import csv
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))
from app.ingredient_vocab import rule_key  # noqa: E402
from app.ingredient_vocab import COMMON_INGREDIENTS  # noqa: E402
from prepare_foodcom import default_recipes_csv, parse_r_list  # noqa: E402

# Assumed to be in every kitchen: never reported as missing, never required for a match.
PANTRY = {"salt", "pepper", "water", "oil", "olive_oil", "sugar"}
LABELS = {
    "pepper": "black pepper", "oil": "vegetable oil", "scallion": "green onion (scallion)",
    "raw_rice": "rice (uncooked)", "cooked_rice": "cooked rice", "rice_unspecified": "rice (any kind)",
    "bell_pepper": "bell pepper", "flour": "all-purpose flour", "pasta": "pasta (dried)",
}
# Not offered as something you "have"; still valid as an exclusion.
NOT_SELECTABLE = {"rice_unspecified"}
# Exclusion of these IDs also excludes ingredients containing the broader token.
EXCLUDE_TERMS = {"rice_unspecified": ["rice"]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--recipes", type=Path, default=default_recipes_csv())
    parser.add_argument("--top", type=int, default=600, help="number of most frequent canonical keys to keep")
    parser.add_argument("--aliases", type=int, default=12, help="raw spellings stored per entry")
    parser.add_argument("--output", type=Path, default=ROOT / "data_metadata/ingredient_vocabulary.json")
    args = parser.parse_args()
    if not args.recipes.is_file():
        raise SystemExit(f"recipes.csv not found: {args.recipes}")

    csv.field_size_limit(10**8)
    recipe_count = Counter()          # key -> recipes containing it
    raw_count = Counter()             # raw string -> occurrences
    occurrences = Counter()           # key -> occurrences
    raw_to_key = {}
    recipes = 0
    with args.recipes.open(newline="", encoding="utf-8-sig") as source:
        for row in csv.DictReader(source):
            try:
                parts = [p for p in parse_r_list(row["RecipeIngredientParts"]) if p]
            except (ValueError, json.JSONDecodeError):
                continue
            recipes += 1
            keys = set()
            for raw in parts:
                raw = raw.strip().lower()
                key = raw_to_key.get(raw)
                if key is None:
                    key = raw_to_key[raw] = rule_key(raw)
                if key:
                    raw_count[raw] += 1
                    occurrences[key] += 1
                    keys.add(key)
            recipe_count.update(keys)

    demo = json.loads((ROOT / "data_metadata/demo_recipes.json").read_text(encoding="utf-8"))
    required = {rule_key(i["name"]) for r in demo for i in r["ingredient_items"]}
    required |= {rule_key(name) for name in COMMON_INGREDIENTS} | PANTRY | NOT_SELECTABLE
    chosen = {key for key, _ in recipe_count.most_common(args.top)} | required

    aliases = defaultdict(list)
    for raw, count in raw_count.most_common():
        key = raw_to_key[raw]
        if key in chosen and len(aliases[key]) < args.aliases:
            aliases[key].append(raw)

    def natural_label(key):
        """Most frequent raw spelling that adds no modifier (e.g. 'eggs', 'tomatoes'), else the key."""
        if key in LABELS:
            return LABELS[key]
        for alias in aliases[key]:
            if len(alias.split()) == len(key.split("_")) and rule_key(alias) == key:
                return alias
        return key.replace("_", " ")

    entries = []
    for key in sorted(chosen, key=lambda k: (-recipe_count[k], k)):
        label = natural_label(key)
        entry = {"id": key, "label": label, "aliases": [a for a in aliases[key] if a != label],
                 "recipe_count": recipe_count[key], "pantry": key in PANTRY, "selectable": key not in NOT_SELECTABLE}
        if key in EXCLUDE_TERMS:
            entry["exclude_terms"] = EXCLUDE_TERMS[key]
        entries.append(entry)

    total = sum(occurrences.values())
    covered = sum(v for k, v in occurrences.items() if k in chosen)
    stats = {"recipes_scanned": recipes, "distinct_raw_names": len(raw_count), "distinct_canonical_keys": len(occurrences),
             "vocabulary_size": len(entries), "occurrence_coverage": round(covered / total, 4)}
    output = {
        "version": date.today().isoformat(),
        "source": "Food.com via Kaggle irkaal/foodcom-recipes-and-reviews, RecipeIngredientParts",
        "method": f"rule_key() canonicalization; top {args.top} keys by recipe frequency plus required demo/vision/pantry keys. Generated, then human-reviewed.",
        "pantry_assumption": sorted(PANTRY),
        "stats": stats,
        "ingredients": entries,
    }
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2))
    print("largest merges (key: distinct raw spellings):")
    merges = Counter(raw_to_key[r] for r in raw_count)
    for key, n in merges.most_common(15):
        print(f"  {key}: {n}  e.g. {aliases[key][:5]}")


if __name__ == "__main__":
    main()
