# Real data and provenance

Actual downloaded and counted records:

| Dataset | Local files | Count / usage |
| --- | --- | --- |
| Food.com, Kaggle irkaal version 2 | `data/raw/foodcom/recipes.csv` or hand-unzipped `data/raw/archive/recipes.csv` (scripts check both) | 522,517 recipes |
| Same source | `data/raw/foodcom/reviews.csv` | 1,401,982 reviews; not used by current ranking |
| Prepared starter | `data/processed/foodcom_starter.jsonl` | First 5,000 valid short recipes; not random |
| Photo category extension (legacy) | `data/processed/foodcom_photo_extension.jsonl` | 106 recipes added when only five dish categories existed; superseded by the full Food.com import; its generator script has been removed |
| Official Food-101 archive | `data/raw/food-101.tar.gz` | Complete 101-class / 101,000-image archive |
| Extracted Food-101 | `data/raw/food-101/food-101/images/` | All 101 classes × 1,000 images; split by `CNN/prepare_data.py` into 60,600 / 15,150 / 25,250 (train / validation / official test) |
| Dish category list | `data_metadata/food101_classes.json` | The 101 Food-101 class names (= CNN labels, = `/api/dish-categories`); every category uses the same recipe-title rule in `backend/app/dishes.py` |
| Full Food.com import (recommended) | app DB `recipes.sqlite3` via `scripts/import_foodcom_full.py` | Mains, breakfast, desserts, drinks and breads with a heuristic `meal_type`; components (sauces, dressings, crusts, doughs) and non-food entries skipped; counts in `evaluation/results/foodcom_import_summary.json`. See `docs/recipe-matching.zh.md` |
| Ingredient vocabulary | `data_metadata/ingredient_vocabulary.json` | 603 canonical ingredients built from Food.com ingredient names by `scripts/build_ingredient_vocabulary.py`; 93.9% occurrence coverage; generated, needs human review. See `docs/recipe-matching.zh.md` |
| Image split manifests | `data/processed/food101/{train,validation,test}.jsonl` | 3,000 / 750 / 1,250 images, disjoint |

The app contains **5,106 real recipes + 6 labeled illustrative fixtures**. Real records preserve source dataset ID, original title/steps, textual quantities and ingredient names (`source_name`). Source URLs are constructed from IDs, not individually live-verified. Ingredient aliases are limited; source `rice` stays `rice_unspecified` rather than being assumed raw or cooked. Units and cuisine are not invented. Starter records have positive known time <=120 minutes and <=15 ingredients; photo extension allows <=25 ingredients. These selection rules introduce coverage bias.

## Sources and terms

- Food.com publisher: https://www.kaggle.com/datasets/irkaal/foodcom-recipes-and-reviews . Kaggle API metadata declares CC0: Public Domain, current version 2. This publisher declaration is not an independent verification of upstream recipe/image rights. Raw records and review authors are kept local, not uploaded to GitHub.
- Food-101 official source: https://data.vision.ee.ethz.ch/cvl/datasets_extra/food-101/ . Images originate from Foodspotting contributors; the source notice limits use beyond scientific fair use unless negotiated with image owners. Public download does not imply unrestricted redistribution. Hugging Face card: https://huggingface.co/datasets/ethz/food101 . Only metadata/scripts/results are committed.
- `datasets.json` stores actual counts, archive SHA256, extraction policy and provenance.

**Version distinction:** `irkaal/foodcom-recipes-and-reviews` uses `RecipeId`, ISO-8601 `TotalTime`, and R-style list columns in `recipes.csv`. `RAW_recipes.csv` / `RAW_interactions.csv` belong to another Food.com dataset version. The preparation script targets the downloaded irkaal schema, not the other one.

## Reproduction

Run `scripts/download_data.sh`, `prepare_foodcom.py`, `import_foodcom.py`, or the full import. For the CNN run `CNN/prepare_data.py`, `CNN/train.py` and `CNN/evaluate.py` (see `CNN/README.md`). See repository README for exact commands. Real data lives in ignored `data/`; it is not automatically imported by server startup. Existing six fixtures are separate records with `demo-` IDs and explicit provenance.

`demo_recipes.json` remains project-authored AI-assisted illustrative material, not verified Chinese recipe data. No images from Food-101 are assumed to correspond to individual Food.com records. Photo-to-recipe mapping is a documented heuristic requiring category confirmation, and still needs human relevance evaluation.

