# Architecture v0.4 — current source state

Status date: 2026-11-22.

Pantry Studio is a modular local web application:

```text
React/Vite UI -> FastAPI -> SQLite recipes
                         -> deterministic filtering/ranking
                         -> optional local AI providers
```

The recommendation path does not require an AI model. LLM explanations, generated images, image classification and ingredient-photo recognition are optional actions with explicit fallbacks or 503 responses.

## Current checkout state

- The source code, metadata, tests and historical evaluation reports are present.
- `D:\CondaEnvs\myenv` contains the verified Windows training environment.
- The ignored `data/` directories exist but contain no datasets in this checkout.
- No root `.env`, `recipes.sqlite3` or `image_jobs.sqlite3` currently exists.
- `model_assets/food101_5class/labels.json` is present, but the ResNet18 checkpoint is not.
- On first backend startup, SQLite is created and six labeled `demo-` recipes are inserted. Real `foodcom-` recipes appear only after the import pipeline is run.

## Components

| Component | Responsibility | Current source implementation |
| --- | --- | --- |
| React/Vite | Recipe search, photo upload, ingredient-photo confirmation, and meal planning | Implemented |
| FastAPI | Validation, orchestration, provider fallbacks and static generated-image serving | Implemented |
| SQLite | Recipe payloads and image-job state | Created locally at runtime |
| Rule recommender | Time, exclusions, optional meal/category filters and stable ranking | Implemented |
| Semantic reranker | Optional Sentence Transformer or Ollama embeddings over at most 128 shortlisted candidates | Implemented, not configured in the current checkout |
| Ollama LLM | Source-grounded recipe explanation | Implemented, not configured |
| Diffusers | Local text-to-image generation | Implemented, not configured |
| ResNet18 | 101-category Food-101 dish classification (fine-tuned) | Trained with `CNN/`; checkpoint is local and Git-ignored |
| Ollama vision | Up to three ingredient photos followed by user confirmation | Implemented, not configured |

## API contracts

- `GET /api/health`: recipe counts, dataset mode and provider configuration state.
- `POST /api/recommend`: ingredient/category recommendation with dataset and meal filters and an optional `focus` (`any`, `balanced`, `protein`, `plants`).
- `POST /api/explain`: Ollama explanation or deterministic template fallback.
- `POST /api/generate-image`: legacy synchronous image generation.
- `POST /api/image-jobs`, `GET/DELETE /api/image-jobs/{job_id}`: single-worker local image jobs.
- `POST /api/classify-food`: raw JPEG/PNG/WebP classification, maximum 5 MB.

## Recommendation behavior

The deterministic baseline normalizes limited aliases, applies dataset/category/meal filters, rejects excluded ingredients and excessive or unknown cooking times (a source total shorter than the longest duration written in the steps is raised to that duration; `backend/app/recipe_time.py`, original kept as `source_total_minutes`), and requires an ingredient match unless a confirmed category is supplied.

Baseline score:

```text
0.60 ingredient coverage + 0.20 time fit + 0.20 cuisine fit
```

The encoder is used only when the user writes a description (below). An earlier always-on hybrid (0.40 / 0.25 / 0.20 / 0.15 with the ingredient list as the semantic query) lowered known-positive hit@3 from 0.45 to 0.10 on the ingredient benchmark, so it was removed.

With a free-text description (`craving`, the "Anything you're in the mood for?" box), the search runs in three steps under the same SQL hard filters: (1) the top 1000 by ingredient rule score (no ingredients: the top 1000 keyword matches from an SQLite FTS5 index over title, category and Food.com keywords); (2) keep only recipes whose title, category or tags contain a description word; (3) rank them. Fewer than three results, or none, is returned as is, and the page says when nothing matches. The DistilRoBERTa sentence encoder (`sentence-transformers/all-distilroberta-v1`) embeds the description and each candidate (`title | category | keywords | ingredients`, vectors cached per recipe); cosine similarity is min-max scaled over the candidates and the score becomes `0.35 ingredient match + 0.15 time + 0.10 cuisine + 0.40 semantic`. Without the encoder the filter still applies and rules rank. On a silver benchmark (8 categories × 5 seeds, `scripts/evaluate_craving.py`) category precision@3 is 0.042 without a description, 0.308 with the keyword filter alone and 0.517 with filter + encoder; every query returns results (2.95 on average).

With an eating focus other than `any`, the score becomes `0.8 × score + 0.2 × focus fit`. Focus fit sorts recipe ingredient IDs into rough protein / vegetable-and-bean / grain groups by word lists in `backend/app/focus.py` (seasonings, broths, sauces and flours do not count). It only reorders the shortlist; it never filters.

These weights are engineering hypotheses, not learned or clinically validated. Exclusion matching is not an allergy guarantee. Eating-focus scores are also transparent keyword heuristics, not medical or nutrition prescriptions.

See `ai-architecture.md` for model boundaries and `windows-training.zh.md` for the prepared training environment.
