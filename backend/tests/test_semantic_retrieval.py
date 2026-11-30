import sqlite3
import numpy as np
import pytest
from fastapi.testclient import TestClient
from app import main, recipe_index
from app.ai import services
from test_recipe_index import record


def recipes():
    return [record('foodcom-1', 'Egg Fried Rice', ['eggs', 'cooked_rice'], minutes=10),
            record('foodcom-2', 'Egg Salad Sandwich', ['eggs', 'mayonnaise'], minutes=10),
            record('foodcom-3', 'Light Tomato Soup', ['tomatoes', 'onion'], minutes=25, category='Soups'),
            record('foodcom-4', 'Slow Beef Soup', ['beef', 'carrot'], minutes=240, category='Soups'),
            record('foodcom-5', 'Peanut Soup', ['peanuts', 'onion'], minutes=40, category='Soups')]


def soup_lover(query, candidates):
    """Stand-in encoder: soups are close to any query that mentions soup."""
    return [.8 if 'soup' in query and 'Soup' in r['title'] else .2 for r in candidates]


@pytest.mark.parametrize('text,expected', [
    ('a light soup', '"light" OR "soup"'),
    ('I want something spicy!', '"spicy"'),
    ('soup" OR * NEAR(', '"soup" OR "near"'),    # FTS syntax is never passed through
    ('something to eat', None),
    ('', None),
])
def test_fts_query_quotes_content_words(text, expected):
    assert recipe_index.fts_query(text) == expected


def test_keyword_route_finds_recipes_without_an_ingredient_match(recipe_db, monkeypatch):
    monkeypatch.setattr(main, 'semantic_scores', soup_lover)
    with TestClient(main.app) as client:
        recipe_db(recipes())
        body = {'ingredients': ['egg'], 'dataset': 'real', 'meal_type': 'any', 'max_cooking_time': 60, 'top_k': 5}
        plain = client.post('/api/recommend', json=body).json()
        soup = client.post('/api/recommend', json=body | {'craving': 'a light soup'}).json()
    assert [r['recipe_id'] for r in plain['recommendations']] == ['foodcom-1', 'foodcom-2']    # only egg recipes
    ids = [r['recipe_id'] for r in soup['recommendations']]
    assert ids[0] == 'foodcom-3' and 'foodcom-1' in ids                                     # soup first, egg dishes kept
    assert 'foodcom-4' not in ids                                                           # 240 min > 60: hard filter holds
    first = soup['recommendations'][0]
    assert first['retrieval_route'] == 'keywords' and first['match_factors']['semantic_relative'] == 1
    assert soup['ranking_method'] == 'hybrid_semantic_craving_v1' and soup['keyword_route'] is True and soup['craving'] == 'a light soup'


def test_exclusions_hold_for_the_keyword_route(recipe_db, monkeypatch):
    monkeypatch.setattr(main, 'semantic_scores', soup_lover)
    with TestClient(main.app) as client:
        recipe_db(recipes())
        result = client.post('/api/recommend', json={'craving': 'soup', 'excluded_ingredients': ['peanut'], 'dataset': 'real',
                                                     'meal_type': 'any', 'max_cooking_time': 60, 'top_k': 5}).json()
    assert [r['recipe_id'] for r in result['recommendations']] == ['foodcom-3']


def test_description_alone_is_a_valid_query_and_works_without_an_encoder(recipe_db):
    with TestClient(main.app) as client:
        recipe_db(recipes())
        body = {'dataset': 'real', 'meal_type': 'any', 'max_cooking_time': 60, 'top_k': 5}
        alone = client.post('/api/recommend', json=body | {'craving': '  soup  '}).json()
        empty = client.post('/api/recommend', json=body | {'craving': '   '})
        too_long = client.post('/api/recommend', json=body | {'craving': 'soup ' * 50})
    assert alone['semantic_status'] == 'unavailable_or_disabled' and alone['ranking_method'] == 'ingredient_rules_v2'
    assert alone['craving'] == 'soup' and {r['recipe_id'] for r in alone['recommendations']} == {'foodcom-3', 'foodcom-5'}
    assert empty.status_code == 422 and too_long.status_code == 422


def test_recipe_vectors_are_encoded_once(monkeypatch):
    monkeypatch.setenv('EMBEDDING_MODEL', 'test-encoder')
    calls = []

    class Encoder:
        def encode(self, texts, normalize_embeddings=True, batch_size=32):
            texts = [texts] if isinstance(texts, str) else texts
            calls.append(list(texts))
            vectors = np.array([[1.0, 0.0] if 'Soup' in t or 'soup' in t else [0.0, 1.0] for t in texts])
            return vectors

    monkeypatch.setattr(services, 'encoder', lambda: Encoder())
    monkeypatch.setattr(services, '_EMBEDDING_CACHE', type(services._EMBEDDING_CACHE)())
    items = [{'recipe_id': 'foodcom-3', 'title': 'Light Tomato Soup', 'ingredient_items': [{'name': 'tomato'}]},
             {'recipe_id': 'foodcom-1', 'title': 'Egg Fried Rice', 'ingredient_items': [{'name': 'egg'}]}]
    first = services.recipe_embeddings([services.recipe_text(r) for r in items], [r['recipe_id'] for r in items])
    second = services.recipe_embeddings([services.recipe_text(r) for r in items], [r['recipe_id'] for r in items])
    assert len(calls) == 1 and len(calls[0]) == 2
    assert all((a == b).all() for a, b in zip(first, second))


def test_recipe_text_is_title_category_keywords_ingredients():
    text = services.recipe_text({'title': 'Light Tomato Soup', 'source_category': 'Soups', 'source_keywords': ['Low Fat', '< 30 Mins'],
                                 'ingredient_items': [{'name': 'tomato'}, {'name': 'green_onion'}]})
    assert text == 'Light Tomato Soup | Soups | Low Fat, < 30 Mins | tomato, green onion'


def test_keyword_index_is_built_for_old_databases_and_cleared_on_replace(tmp_path):
    with sqlite3.connect(tmp_path / 'db.sqlite3') as connection:
        recipe_index.ensure_schema(connection)
        recipe_index.upsert_many(connection, recipes())
        connection.execute('DELETE FROM recipe_fts')                      # as if imported before the index existed
        assert recipe_index.index_fts_missing(connection) == 5
        assert recipe_index.index_fts_missing(connection) == 0            # already built: nothing to do
        hits = connection.execute("SELECT COUNT(*) FROM recipe_fts WHERE recipe_fts MATCH 'soups'").fetchone()[0]
        assert hits == 3                                                  # porter stemming: soups = Soup / Soups
        recipe_index.replace_all(connection, recipes()[:1])
        assert connection.execute('SELECT COUNT(*) FROM recipe_fts').fetchone()[0] == 1
