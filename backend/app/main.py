from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from threading import Thread
from .ai.services import AIUnavailable, configured_services, semantic_scores, explain_recipe, generate_recipe_image, classify_image, ingredient_semantic_matches, warm_encoder
from . import ingredient_vocab as vocab
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator, model_validator
from typing import Literal
from .dishes import DISH_CATEGORIES, dish_label, is_meal_candidate, title_like_terms, title_match
from .focus import FOCUS_OPTIONS, focus_fit
from .image_jobs import ImageJobConflict, ImageJobManager, ImageJobNotFound
from . import recipe_index

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")
DB_PATH = Path(os.getenv("RECIPE_DB_PATH", str(ROOT / "recipes.sqlite3")))
ALIASES = {
    "eggs": "egg", "tomatoes": "tomato", "potatoes": "potato",
    "cooked rice": "cooked_rice", "raw rice": "raw_rice", "uncooked rice": "raw_rice", "rice": "raw_rice",
    "soy sauce": "soy_sauce", "olive oil": "olive_oil",
    "peanuts": "peanut", "peanut butter": "peanut_butter",
    "almonds": "almond", "walnuts": "walnut", "cashews": "cashew",
    "chinese": "chinese_home_style",
}

def normalize(value: str) -> str:
    value = re.sub(r"\s+", " ", value.strip().lower())
    return ALIASES.get(value, value.replace(" ", "_"))


def read_recipes():
    """Every payload. Offline scripts only: request handlers use the SQL index instead."""
    with sqlite3.connect(DB_PATH) as connection:
        return [json.loads(row[0]) for row in connection.execute("SELECT payload FROM recipes ORDER BY recipe_id")]


def connect():
    return sqlite3.connect(DB_PATH)


@asynccontextmanager
async def lifespan(app):
    global _image_jobs
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect() as connection:
        recipe_index.ensure_schema(connection)
        recipe_index.upsert_many(connection, json.loads((ROOT / "data_metadata/demo_recipes.json").read_text(encoding="utf-8")))
        # Databases imported before the index existed get indexed once here.
        recipe_index.index_missing(connection)
        recipe_index.index_fts_missing(connection)
    if os.getenv("EMBEDDING_MODEL") and not os.getenv("OLLAMA_EMBED_MODEL"):
        # Load the sentence encoder in the background so the first description search is not the one that waits.
        Thread(target=warm_encoder, daemon=True).start()
    try:
        yield
    finally:
        if _image_jobs is not None:
            _image_jobs.shutdown()
            _image_jobs = None


app = FastAPI(title="Pantry Studio Recipe API", version="0.4.0", lifespan=lifespan)
IMAGE_DIR = ROOT / "generated"
IMAGE_JOB_DB_PATH = Path(os.getenv("IMAGE_JOB_DB_PATH") or str(ROOT / "image_jobs.sqlite3"))
_image_jobs = None


def get_image_job_manager():
    global _image_jobs
    if _image_jobs is None:
        _image_jobs = ImageJobManager(IMAGE_JOB_DB_PATH, generate_recipe_image)
    return _image_jobs


app.mount("/generated", StaticFiles(directory=str(IMAGE_DIR), check_dir=False), name="generated")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_methods=["GET", "POST", "DELETE"], allow_headers=["Content-Type"])


class RecipeRequest(BaseModel):
    ingredients: list[str] = Field(default_factory=list, max_length=50)
    max_cooking_time: int = Field(default=30, ge=1, le=1440)
    cuisine: str = Field(default="any", max_length=80)
    servings: int = Field(default=1, ge=1, le=20)
    excluded_ingredients: list[str] = Field(default_factory=list, max_length=50)
    top_k: int = Field(default=3, ge=1, le=10)

    # Any of the 101 Food-101 categories (same names as the CNN labels); all use the same title rule.
    dish_category: str | None = Field(default=None, max_length=60)
    dataset: Literal['all', 'real', 'demo'] = 'all'
    meal_only: bool = False
    # Dish type stored at import (Food.com category/keywords/title). 'any' = every imported type.
    meal_type: Literal['main', 'breakfast', 'dessert', 'beverage', 'bread', 'any'] = 'main'
    # Optional soft rerank by rough food groups (backend/app/focus.py); never a filter.
    focus: Literal[FOCUS_OPTIONS] = 'any'
    # Optional free-text description ("a light soup"): adds a keyword recall route and ranks by semantic
    # similarity to it. Data only; it is never sent to an LLM and cannot loosen the hard filters.
    craving: str | None = Field(default=None, max_length=200)

    @field_validator("craving")
    @classmethod
    def clean_craving(cls, value):
        value = re.sub(r"\s+", " ", value or "").strip()
        return value or None

    @model_validator(mode='after')
    def require_query(self):
        if not self.ingredients and not self.dish_category and not self.craving:
            raise ValueError('Provide ingredients, a confirmed dish category or a description')
        return self

    @field_validator("dish_category")
    @classmethod
    def known_dish(cls, value):
        if value is not None and value not in DISH_CATEGORIES:
            raise ValueError("Unknown dish category; use one of the 101 names from /api/dish-categories")
        return value

    @field_validator("ingredients", "excluded_ingredients")
    @classmethod
    def clean_ingredients(cls, values, info):
        if any(not v.strip() or len(v) > 80 for v in values):
            raise ValueError("Ingredients must contain 1–80 non-whitespace characters")
        # Only vocabulary ingredients are accepted, so both sides of a match use the same IDs.
        purpose = "exclude" if info.field_name == "excluded_ingredients" else "have"
        ids, rejected = vocab.resolve_user_ingredients(values, purpose)
        if rejected:
            raise ValueError("Choose ingredients from the ingredient list (cooked and uncooked rice are separate). Not recognized: " + ", ".join(rejected[:5]))
        return ids


class SelectedRecipe(BaseModel):
    recipe_id: str = Field(min_length=1, max_length=100)


def find_recipe(recipe_id):
    with connect() as connection:
        found = recipe_index.load_payloads(connection, [recipe_id])
    if not found:
        raise HTTPException(status_code=404, detail="Recipe not found")
    return found[0]


@app.get("/api/health")
def health():
    with connect() as connection:
        total, real = connection.execute("SELECT COUNT(*), COALESCE(SUM(is_real), 0) FROM recipe_meta").fetchone()
        by_type = dict(connection.execute("SELECT meal_type, COUNT(*) FROM recipe_meta GROUP BY meal_type").fetchall())
    catalog = vocab.vocabulary()[0]
    return {"status": "ok", "recipe_count": total, "real_recipe_count": real, "demo_recipe_count": total-real, "recipes_by_meal_type": by_type, "dataset": "foodcom_and_labeled_fixtures" if real else "illustrative_demo", "services": configured_services(), "supported_dish_categories": len(DISH_CATEGORIES), "ingredient_vocabulary": {"version": catalog["version"], "size": len(catalog["ingredients"])}}


@app.get("/api/ingredients")
def ingredient_catalog():
    """Full controlled vocabulary; the picker filters it and calls /suggest for typo/semantic help."""
    return vocab.public_catalog()


@app.get("/api/ingredients/suggest")
def ingredient_suggest(q: str = Query(min_length=1, max_length=80), limit: int = Query(8, ge=1, le=20),
                       purpose: Literal["have", "exclude"] = "have"):
    suggestions = vocab.suggest(q, limit, purpose)
    semantic_status = "not_needed"
    if not suggestions:
        # Layer 3: encoder similarity against vocabulary labels, only when names and typos found nothing.
        entries = [e for e in vocab.public_catalog()["ingredients"] if purpose == "exclude" or e["selectable"]]
        matches = ingredient_semantic_matches(q, [e["label"] for e in entries], limit)
        if matches is None:
            semantic_status = "unavailable_or_disabled"
        else:
            semantic_status = "used"
            suggestions = [{"id": entries[i]["id"], "label": entries[i]["label"], "match": "semantic", "similarity": round(s, 4)} for i, s in matches]
    return {"query": q, "suggestions": suggestions, "semantic_status": semantic_status}


@app.get("/api/dish-categories")
def dish_categories():
    """Dish categories a photo can be confirmed as (the CNN's Food-101 classes), for pickers."""
    return [{"id": c, "label": dish_label(c)} for c in DISH_CATEGORIES]


def title_key(title):
    """Near-duplicate key: 'Chicken Fried Rice II' and 'Chicken Fried Rice' collide."""
    text = re.sub(r"[^a-z0-9 ]", " ", title.lower())
    text = re.sub(r"\s+(?:i{1,3}|iv|v|vi{0,3}|\d+)\s*$", "", re.sub(r"\s+", " ", text).strip())
    return text.strip()


# With a description: wider rule shortlist plus a keyword route, all reranked by semantic similarity.
CRAVING_RULE_SHORTLIST, CRAVING_KEYWORD_SHORTLIST = 600, 400


@app.post("/api/recommend")
def recommend(request: RecipeRequest):
    pantry = vocab.pantry_ids()
    craving = request.craving
    available = set(request.ingredients)
    available_core = available - pantry
    wanted_cuisine = normalize(request.cuisine)
    meal_types = ('main', 'breakfast') if request.meal_only else None if request.meal_type == 'any' else (request.meal_type,)
    if request.dish_category and meal_types is None:
        meal_types = ('main', 'breakfast', 'dessert', 'bread')  # a dish photo is food: "Hot Apple Pie (Adult Beverage)" is not
    with connect() as connection:
        # Hard constraints (time, dish type, dataset, exclusions) are SQL filters; scores can never outweigh them.
        terms = recipe_index.excluded_terms(connection, vocab.exclusion_terms(request.excluded_ingredients))
        hard = dict(available_core=available_core, max_minutes=request.max_cooking_time, meal_types=meal_types,
                    is_real={'real': True, 'demo': False}.get(request.dataset), cuisine=wanted_cuisine,
                    exclude_terms=terms, min_ingredients=2 if request.meal_only else 0)
        shortlist = CRAVING_RULE_SHORTLIST if craving else 512 if request.meal_only else 128
        rows = recipe_index.search(connection, **hard,
                                   title_patterns=title_like_terms(request.dish_category) if request.dish_category else None,
                                   limit=None if request.dish_category else shortlist)
        if request.dish_category:
            # Confirmed dish: the title must contain the category phrase; titles about the dish rank first.
            for row in rows:
                row['dish_match'] = title_match(row['title'], request.dish_category)
            rows = [row for row in rows if row['dish_match']]
            rows.sort(key=lambda row: -row['dish_match'])  # stable: keeps the rule-score order within each level
        eligible_count = len(rows) if request.dish_category else (rows[0]['total'] if rows else 0)
        rows = rows[:shortlist]  # full payloads only for the shortlist
        for row in rows:
            row['route'] = 'rules'
        # Route 2 for a description: best keyword-index matches under the SAME hard filters, with or
        # without an ingredient match. Skipped for a confirmed dish, whose title filter already decides.
        keyword_query = recipe_index.fts_query(craving) if craving and not request.dish_category else None
        if keyword_query:
            by_id = {row['recipe_id']: row for row in rows}
            for row in recipe_index.search(connection, **hard, keyword_query=keyword_query, limit=CRAVING_KEYWORD_SHORTLIST):
                if row['recipe_id'] in by_id:
                    by_id[row['recipe_id']]['route'] = 'rules+keywords'
                else:
                    row['route'] = 'keywords'
                    rows.append(row)
            eligible_count = max(eligible_count, len(rows))
        payloads = {p['recipe_id']: p for p in recipe_index.load_payloads(connection, [r['recipe_id'] for r in rows])}
    candidates = []
    for row in rows:
        recipe = payloads.get(row['recipe_id'])
        if recipe is None or (request.meal_only and not is_meal_candidate(recipe)):
            continue
        candidates.append((recipe, row))
    candidates = candidates[:CRAVING_RULE_SHORTLIST + CRAVING_KEYWORD_SHORTLIST if craving else 128]
    # The encoder ranks only by a description, and the description alone is its query: ingredients are
    # already matched exactly by the rules. Without one, rules rank: on the ingredient-reconstruction
    # benchmark (evaluation/results/retrieval_metrics.json) an ingredient-list query to the encoder cut
    # hit@3 from 0.45 to 0.10, while a description lifts category precision@3 from 0.05 to 0.525
    # (craving_metrics.json).
    similarities = semantic_scores(craving, [recipe for recipe, _ in candidates]) if craving else None
    relative = None
    if similarities:
        # Raw cosine scores bunch in a narrow band (about 0.2-0.6); min-max over the candidates spreads them
        # to 0-1 so the description can outweigh small ingredient differences. The raw value is still returned.
        lo, hi = min(similarities), max(similarities)
        relative = [(x - lo) / (hi - lo) if hi > lo else 1.0 for x in similarities]
    results = []
    for index, (recipe, row) in enumerate(candidates):
        needed = {vocab.canonical_id(i["name"]) for i in recipe["ingredient_items"] if i.get("name")} - {""}
        core = needed - pantry
        matched = core & available_core
        factors = {"dish_title_match": row["dish_match"] / 2} if request.dish_category else {}
        factors |= {"ingredient_match": round(row["ingredient_match"], 4), "ingredient_coverage": round(row["coverage"], 4),
                   "ingredient_usage": round(row["usage"], 4), "time_fit": round(row["time_fit"], 4), "cuisine_fit": row["cuisine_fit"]}
        score = .6 * row["ingredient_match"] + .2 * row["time_fit"] + .2 * row["cuisine_fit"]
        if relative is not None:
            factors["semantic_similarity"] = round(similarities[index], 4)
            factors["semantic_relative"] = round(relative[index], 4)
            score = .35 * row["ingredient_match"] + .15 * row["time_fit"] + .10 * row["cuisine_fit"] + .40 * relative[index]
        fit = focus_fit(request.focus, needed)
        if fit is not None:
            factors["focus_fit"] = round(fit, 4)
            score = .8 * score + .2 * fit
        results.append({**recipe, "available_ingredients": sorted(matched), "missing_ingredients": sorted(core - available),
                        "pantry_assumed": sorted((needed & pantry) - available), "unused_ingredients": sorted(available_core - matched),
                        "match_factors": factors, "final_score": round(score, 4), "retrieval_route": row["route"], "requested_servings": request.servings,
                        "quantity_note": "Quantities and steps retain the original recipe yield; adjust portions manually.", "llm_explanation": None,
                        "generated_image": {"status": "not_requested" if os.getenv("DIFFUSION_MODEL") else "not_configured", "url": None, "is_ai_generated": False}})
    results.sort(key=lambda item: (-item["match_factors"].get("dish_title_match", 0), -item["final_score"], len(item["missing_ingredients"]), item["recipe_id"]))
    unique, seen = [], set()
    for item in results:
        key = title_key(item["title"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return {"recommendations": unique[:request.top_k], "total_candidates": eligible_count, "reranked_candidates": len(results), "near_duplicates_removed": len(results) - len(unique),
            "confirmed_dish_category": request.dish_category, "focus": request.focus, "category_mapping": "generic_title_phrase" if request.dish_category else None,
            "meal_type": 'meal_only' if request.meal_only else request.meal_type,
            "craving": craving, "keyword_route": bool(keyword_query),
            "ranking_method": "hybrid_semantic_craving_v1" if relative is not None else "ingredient_rules_v2",
            "semantic_status": ("used" if similarities is not None else "unavailable_or_disabled") if craving else "not_requested",
            "pantry_assumption": sorted(pantry),
            "dataset_notice": "Food.com records and/or explicitly labeled fixtures, according to dataset selection. Ingredient names are mapped to a reviewed vocabulary; salt, pepper, water, oil and sugar are assumed on hand. Dish types are heuristic labels. Quantities retain source text; exclusions are not allergy safety guarantees."}


@app.post("/api/explain")
def explain(request: SelectedRecipe):
    recipe = find_recipe(request.recipe_id)
    try:
        text, provider = explain_recipe(recipe)
        return {"recipe_id": recipe["recipe_id"], "provider": provider, "status": "completed", "is_llm_generated": True, "text": text, "source": recipe["source"], "source_recipe_id": recipe["recipe_id"]}
    except AIUnavailable:
        return {"recipe_id": recipe["recipe_id"], "provider": "template", "status": "fallback", "is_llm_generated": False, "text": f"{recipe['title']} takes {recipe['total_minutes']} minutes and serves {recipe['servings']}. Review the original ingredients and steps. LLM unavailable.", "source": recipe["source"]}


@app.post("/api/generate-image")
def generate_image(request: SelectedRecipe):
    recipe = find_recipe(request.recipe_id)
    try:
        return generate_recipe_image(recipe, IMAGE_DIR)
    except AIUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/image-jobs", status_code=202)
def create_image_job(request: SelectedRecipe):
    recipe = find_recipe(request.recipe_id)
    if not os.getenv("DIFFUSION_MODEL"):
        raise HTTPException(status_code=503, detail="Diffusion service is not configured. No image job was created.")
    return get_image_job_manager().submit(recipe, IMAGE_DIR)


@app.get("/api/image-jobs/{job_id}")
def get_image_job(job_id: str):
    try:
        return get_image_job_manager().get(job_id)
    except ImageJobNotFound as exc:
        raise HTTPException(status_code=404, detail="Image job not found") from exc


@app.delete("/api/image-jobs/{job_id}")
def cancel_image_job(job_id: str):
    try:
        return get_image_job_manager().cancel(job_id)
    except ImageJobNotFound as exc:
        raise HTTPException(status_code=404, detail="Image job not found") from exc
    except ImageJobConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/classify-food")
async def classify_food(request: Request):
    # Raw image body avoids multipart buffering. Enforce limit even without Content-Length.
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Image must be under 5 MB")
    from starlette.concurrency import run_in_threadpool
    try:
        return await run_in_threadpool(classify_image, bytes(content))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except AIUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post('/api/identify-ingredients')
async def ingredient_photos(request: Request):
    from .ai.ingredients import PhotoBatch, identify_ingredients
    from pydantic import ValidationError
    from starlette.concurrency import run_in_threadpool
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > 21*1024*1024:
            raise HTTPException(status_code=413, detail='Upload up to 3 photos, each under 5 MB')
    try:
        batch = PhotoBatch.model_validate_json(bytes(content))
        return await run_in_threadpool(identify_ingredients, batch.images)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail='Use 1 to 3 valid JPG, PNG or WebP images, each under 5 MB and 16 megapixels') from exc
    except AIUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

