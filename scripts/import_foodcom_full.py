"""Import (nearly) all Food.com recipes into the app database together with the search index.

Kept: mains/sides, breakfast, desserts, drinks, breads (dish type stored as 'meal_type').
Skipped: components (sauces, dressings, crusts, doughs, ...), non-food entries (beauty, cleaning,
remedies), and records without a positive time, ingredients or steps.

    python scripts/import_foodcom_full.py            # finds data/raw/foodcom/ or data/raw/archive/recipes.csv
"""
import argparse
from collections import Counter
import csv
import html
import json
from pathlib import Path
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))
from prepare_foodcom import default_recipes_csv, minutes, parse_r_list, source_nutrition  # noqa: E402
from app.main import DB_PATH, normalize  # noqa: E402
from app.recipe_index import SKIPPED_TYPES, classify, ensure_schema, upsert_many  # noqa: E402

SOURCE = "Food.com via Kaggle irkaal/foodcom-recipes-and-reviews"


def text(value):
    return html.unescape(value).strip() if isinstance(value, str) else value


def build_record(row):
    """Return (record, None) or (None, skip_reason)."""
    if not row["RecipeId"].isdigit():
        return None, "bad_id"
    duration = minutes(row["TotalTime"])
    if not duration:
        return None, "no_time"
    try:
        ingredients = [text(x) for x in parse_r_list(row["RecipeIngredientParts"]) if x]
        quantities = parse_r_list(row["RecipeIngredientQuantities"])
        steps = [text(x) for x in parse_r_list(row["RecipeInstructions"]) if x]
        keywords = [x for x in parse_r_list(row["Keywords"]) if x]
    except (ValueError, json.JSONDecodeError):
        return None, "parse_error"
    if not ingredients:
        return None, "no_ingredients"
    if not steps:
        return None, "no_steps"
    servings = int(row["RecipeServings"]) if row["RecipeServings"].isdigit() else None
    flags = ["units_not_separated", "cuisine_from_keywords_only", "source_url_constructed_not_live_verified",
             "not_independently_reviewed", "meal_type_heuristic"] + (["servings_missing"] if servings is None else [])
    items = []
    for i, name in enumerate(ingredients):
        source_name = name
        if name.strip().lower() == "rice":
            normalized = "rice_unspecified"
            if "rice_state_unspecified" not in flags:
                flags.append("rice_state_unspecified")
        else:
            normalized = normalize(name)
        items.append({"name": normalized, "source_name": source_name, "quantity": quantities[i] if i < len(quantities) else None, "unit": None})
    record = {
        "recipe_id": "foodcom-" + row["RecipeId"], "source": SOURCE, "source_dataset_id": row["RecipeId"],
        "source_url": "https://www.food.com/recipe/" + row["RecipeId"], "title": text(row["Name"]),
        "total_minutes": duration, "servings": servings, "ingredient_items": items, "steps": steps,
        "cuisine_tags": [], "source_category": row["RecipeCategory"], "source_keywords": keywords,
        "nutrition": source_nutrition(row), "data_quality_flags": flags,
    }
    record["meal_type"] = classify(record)
    if record["meal_type"] in SKIPPED_TYPES:
        return None, record["meal_type"]
    return record, None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--recipes", type=Path, default=default_recipes_csv())
    parser.add_argument("--db", type=Path, default=DB_PATH)
    parser.add_argument("--limit", type=int, default=0, help="stop after this many imported recipes (0 = all)")
    parser.add_argument("--batch", type=int, default=5000)
    args = parser.parse_args()
    if not args.recipes.is_file():
        raise SystemExit(f"recipes.csv not found: {args.recipes}")

    csv.field_size_limit(10**8)
    started = time.monotonic()
    kept, skipped, rows = Counter(), Counter(), 0
    batch = []
    with sqlite3.connect(args.db) as connection:
        connection.execute("PRAGMA synchronous = OFF")
        ensure_schema(connection)
        with args.recipes.open(newline="", encoding="utf-8-sig") as source:
            for row in csv.DictReader(source):
                rows += 1
                record, reason = build_record(row)
                if record is None:
                    skipped[reason] += 1
                    continue
                kept[record["meal_type"]] += 1
                batch.append(record)
                if len(batch) >= args.batch:
                    upsert_many(connection, batch)
                    connection.commit()
                    batch = []
                    print(f"imported {sum(kept.values()):,} / read {rows:,}", flush=True)
                if args.limit and sum(kept.values()) >= args.limit:
                    break
        if batch:
            upsert_many(connection, batch)
        connection.commit()
        connection.execute("ANALYZE")
    summary = {"source_file": args.recipes.name, "rows_read": rows, "imported": sum(kept.values()), "imported_by_meal_type": dict(kept.most_common()),
               "skipped": dict(skipped.most_common()), "seconds": round(time.monotonic() - started, 1), "database": str(args.db),
               "classification": "Food.com RecipeCategory, then Keywords, then title rules (backend/app/recipe_index.py); heuristic, not verified labels."}
    if not args.limit:
        out = ROOT / "evaluation/results/foodcom_import_summary.json"
        out.write_text(json.dumps({k: v for k, v in summary.items() if k != "database"}, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
