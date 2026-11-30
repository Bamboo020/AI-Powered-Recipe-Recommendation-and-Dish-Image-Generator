import json
import sqlite3
import sys
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from app import main
from app.recipe_index import classify, ensure_schema, search

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))


def record(key, title, ingredients, minutes=15, category='', keywords=()):
    return {'recipe_id': key, 'title': title, 'source': 'test', 'total_minutes': minutes, 'servings': 1, 'steps': ['Cook.'],
            'ingredient_items': [{'name': i} for i in ingredients], 'cuisine_tags': [], 'source_category': category,
            'source_keywords': list(keywords)}


@pytest.mark.parametrize('title,category,keywords,expected', [
    ('Citrus and Milk Bath', 'Bath/Beauty', [], 'non_food'),
    ('Easy Pie Crust', 'Pie', [], 'component'),
    ('Bolognese Sauce', 'Meat', [], 'component'),
    ('Chicken With Mushroom Sauce', 'Chicken', [], 'main'),
    ('Red Pepper Dressing', 'Salad Dressings', [], 'component'),
    ('Strawberry Smoothie', 'Smoothies', [], 'beverage'),
    ('Lemon Cookies', 'Lunch/Snacks', [], 'dessert'),
    ('Pumpkin Bread', 'Quick Breads', [], 'bread'),
    ('Broccoli Quiche', 'Breakfast', [], 'breakfast'),
    ('Shepherd Pie', 'Meat', [], 'main'),
    ('Egg Fried Rice', '', ['Asian'], 'main'),
])
def test_dish_type_classification(title, category, keywords, expected):
    assert classify(record('x', title, ['egg'], category=category, keywords=keywords)) == expected


def test_meal_type_filter_lookup_and_health(recipe_db):
    recipes = [record('foodcom-1', 'Egg Fried Rice', ['eggs', 'cooked_rice']),
               record('foodcom-2', 'Egg Custard', ['eggs', 'milk', 'sugar'], category='Dessert'),
               record('foodcom-3', 'Eggnog', ['eggs', 'milk'], category='Beverages')]
    with TestClient(main.app) as client:
        recipe_db(recipes)
        ids = lambda body: [r['recipe_id'] for r in client.post('/api/recommend', json=body).json()['recommendations']]
        assert ids({'ingredients': ['egg']}) == ['foodcom-1']                       # default: main dishes
        assert ids({'ingredients': ['egg'], 'meal_type': 'dessert'}) == ['foodcom-2']
        assert ids({'ingredients': ['egg'], 'meal_type': 'beverage'}) == ['foodcom-3']
        assert sorted(ids({'ingredients': ['egg'], 'meal_type': 'any', 'top_k': 5})) == ['foodcom-1', 'foodcom-2', 'foodcom-3']
        assert client.post('/api/recommend', json={'ingredients': ['egg'], 'meal_type': 'sauce'}).status_code == 422
        assert client.post('/api/explain', json={'recipe_id': 'foodcom-2'}).json()['recipe_id'] == 'foodcom-2'
        health = client.get('/api/health').json()
        assert health['recipe_count'] == 3 and health['recipes_by_meal_type'] == {'beverage': 1, 'dessert': 1, 'main': 1}


def test_exclusion_uses_raw_names_even_when_canonical_differs(recipe_db):
    # 'egg noodles' maps to the canonical 'noodle', but excluding egg must still remove it.
    recipes = [record('foodcom-1', 'Noodle Bowl', ['egg noodles', 'scallion']), record('foodcom-2', 'Scallion Soup', ['scallion', 'chicken_broth'])]
    with TestClient(main.app) as client:
        recipe_db(recipes)
        data = client.post('/api/recommend', json={'ingredients': ['scallion'], 'excluded_ingredients': ['egg'], 'top_k': 5}).json()
    assert [r['recipe_id'] for r in data['recommendations']] == ['foodcom-2']


def test_old_database_without_index_is_indexed_at_startup(monkeypatch, tmp_path):
    db = tmp_path / 'old.sqlite3'
    with sqlite3.connect(db) as connection:
        connection.execute('CREATE TABLE recipes (recipe_id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
        connection.execute('INSERT INTO recipes VALUES (?, ?)', ('foodcom-9', json.dumps(record('foodcom-9', 'Tofu Stir Fry', ['tofu', 'garlic']))))
    monkeypatch.setattr(main, 'DB_PATH', db)
    with TestClient(main.app) as client:
        data = client.post('/api/recommend', json={'ingredients': ['tofu'], 'dataset': 'real'}).json()
    assert [r['recipe_id'] for r in data['recommendations']] == ['foodcom-9']


def test_search_counts_before_limit_and_orders_by_rule_score(recipe_db):
    recipes = [record(f'foodcom-{i}', f'Egg Dish {i}', ['eggs', 'tomato'] if i % 2 else ['eggs', 'flour', 'milk', 'bacon'], minutes=10 + i) for i in range(10)]
    with TestClient(main.app):
        recipe_db(recipes)
    with sqlite3.connect(main.DB_PATH) as connection:
        rows = search(connection, available_core={'egg', 'tomato'}, max_minutes=30, limit=3)
    assert len(rows) == 3 and rows[0]['total'] == 10
    assert all(r['ingredient_match'] == 1.0 for r in rows)                       # egg+tomato recipes first


def test_full_import_builds_records_and_skips_components():
    from import_foodcom_full import build_record
    base = {'RecipeId': '7', 'Name': 'Mom&#39;s Fried Rice', 'TotalTime': 'PT20M', 'RecipeIngredientParts': 'c("rice", "eggs")',
            'RecipeIngredientQuantities': 'c("2", "1")', 'RecipeInstructions': 'c("Cook.")', 'Keywords': 'c("Asian")',
            'RecipeCategory': 'One Dish Meal', 'RecipeServings': '2'}
    record_, reason = build_record(base)
    assert reason is None and record_['title'] == "Mom's Fried Rice" and record_['meal_type'] == 'main'
    assert record_['ingredient_items'][0]['name'] == 'rice_unspecified' and record_['ingredient_items'][0]['source_name'] == 'rice'
    assert build_record({**base, 'Name': 'Pie Crust', 'RecipeCategory': 'Pie'}) == (None, 'component')
    assert build_record({**base, 'RecipeCategory': 'Household Cleaner'}) == (None, 'non_food')
    assert build_record({**base, 'TotalTime': 'NA'}) == (None, 'no_time')
