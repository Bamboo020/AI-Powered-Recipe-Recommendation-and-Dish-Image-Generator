"""One-off migration: apply the step-time correction (backend/app/recipe_time.py) to an existing database.

New imports already get it through recipe_index.upsert_many. Stop the backend first; the source value
stays in each payload as 'source_total_minutes', so running this again (or after changing the rule) is safe.

    python scripts/fix_step_times.py
"""
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.main import DB_PATH  # noqa: E402
from app.recipe_index import upsert_many  # noqa: E402
from app.recipe_time import apply_step_time  # noqa: E402

changed, seen = [], 0
with sqlite3.connect(DB_PATH) as connection:
    for (payload,) in connection.execute("SELECT payload FROM recipes"):  # streamed; writes happen after the scan
        seen += 1
        recipe = json.loads(payload)
        before = (recipe.get("total_minutes"), recipe.get("source_total_minutes"))
        apply_step_time(recipe)
        if (recipe.get("total_minutes"), recipe.get("source_total_minutes")) != before:
            changed.append(recipe)
    for start in range(0, len(changed), 5000):
        upsert_many(connection, changed[start:start + 5000])
        connection.commit()
print(f"checked {seen:,} recipes, updated {len(changed):,}")
