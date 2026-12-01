import sqlite3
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
            record('foodcom-5', 'Peanut Soup', ['peanuts', 'onion'], minutes=40, category='Soups'),
            record('foodcom-6', 'Egg Drop Soup', ['eggs', 'scallion'], minutes=15, category='Soups')]


def soup_lover(query, candidates):
    """Stand-in encoder: soups are close to any query that mentions soup."""
    return [.8 if 'soup' in query and 'Soup' in r['title'] else .2 for r in candidates]


def test_keyword_hit_matches_word_starts_in_title_category_and_tags():
    salad = {'title': 'Sweet and Spicy Egg Salad', 'source_category': 'Lunch/Snacks', 'source_keywords': ['Easy']}
    assert recipe_index.keyword_hit(salad, ['spicy']) == 1.0 and recipe_index.keyword_hit(salad, ['snack']) == 1.0
    assert recipe_index.keyword_hit(salad, ['soup']) == 0.0 and recipe_index.keyword_hit(salad, []) == 0.0


@pytest.mark.parametrize('text,expected', [
    ('a light soup', '"light" OR "soup"'),
    ('I want something spicy!', '"spicy"'),
    ('soup" OR * NEAR(', '"soup" OR "near"'),    # FTS syntax is never passed through
    ('something to eat', None),
    ('', None),
])
def test_fts_query_quotes_content_words(text, expected):
    assert recipe_index.fts_query(text) == expected


def search(client, **body):
    return client.post('/api/recommend', json={'dataset': 'real', 'meal_type': 'any', 'max_cooking_time': 60, 'top_k': 5, **body})


def test_description_filters_the_ingredient_shortlist(recipe_db, monkeypatch):
    monkeypatch.setattr(main, 'semantic_scores', soup_lover)
    with TestClient(main.app) as client:
        recipe_db(recipes())
        plain = search(client, ingredients=['egg']).json()
        soup = search(client, ingredients=['egg'], craving='a light soup').json()
    assert {r['recipe_id'] for r in plain['recommendations']} == {'foodcom-1', 'foodcom-2', 'foodcom-6'}
    # Step 1 = egg recipes only; step 2 keeps those naming "light" or "soup": the egg-free Light Tomato Soup never enters.
    assert [r['recipe_id'] for r in soup['recommendations']] == ['foodcom-6']                  # fewer than top_k is fine
    assert soup['recall'] == 'ingredients' and soup['keyword_filter'] == ['light', 'soup'] and soup['keyword_filtered_out'] == 2
    assert soup['ranking_method'] == 'hybrid_semantic_craving_v1' and 'semantic_relative' in soup['recommendations'][0]['match_factors']


def test_no_recipe_naming_the_description_returns_nothing(recipe_db, monkeypatch):
    monkeypatch.setattr(main, 'semantic_scores', soup_lover)
    with TestClient(main.app) as client:
        recipe_db(recipes())
        result = search(client, ingredients=['egg'], craving='Sichuan').json()
    assert result['recommendations'] == [] and result['semantic_status'] == 'no_candidates' and result['keyword_filtered_out'] == 3


def test_description_alone_recalls_by_keywords_under_the_hard_filters(recipe_db):
    with TestClient(main.app) as client:
        recipe_db(recipes())
        result = search(client, craving='  soup  ', excluded_ingredients=['peanut']).json()
        empty = search(client, craving='   ')
        too_long = search(client, craving='soup ' * 50)
    # Beef Soup takes 240 min > 60, Peanut Soup is excluded; no encoder in tests, so rules rank.
    assert result['recall'] == 'keywords' and {r['recipe_id'] for r in result['recommendations']} == {'foodcom-3', 'foodcom-6'}
    assert result['craving'] == 'soup' and result['semantic_status'] == 'unavailable_or_disabled' and result['ranking_method'] == 'ingredient_rules_v2'
    assert empty.status_code == 422 and too_long.status_code == 422


def test_a_description_without_content_words_does_not_filter(recipe_db, monkeypatch):
    monkeypatch.setattr(main, 'semantic_scores', soup_lover)
    with TestClient(main.app) as client:
        recipe_db(recipes())
        result = search(client, ingredients=['egg'], craving='something to eat').json()
    assert result['keyword_filter'] == [] and len(result['recommendations']) == 3


def test_recipe_vectors_are_encoded_once(monkeypatch):
    monkeypatch.setenv('EMBEDDING_MODEL', 'test-encoder')
    calls = []

    class Encoder:
        def encode(self, texts, normalize_embeddings=True, batch_size=32):
            texts = [texts] if isinstance(texts, str) else texts
            calls.append(list(texts))
            vectors = [[1.0, 0.0] if 'Soup' in t or 'soup' in t else [0.0, 1.0] for t in texts]   # plain lists: CI has no numpy
            return vectors

    monkeypatch.setattr(services, 'encoder', lambda: Encoder())
    monkeypatch.setattr(services, '_EMBEDDING_CACHE', type(services._EMBEDDING_CACHE)())
    items = [{'recipe_id': 'foodcom-3', 'title': 'Light Tomato Soup', 'ingredient_items': [{'name': 'tomato'}]},
             {'recipe_id': 'foodcom-1', 'title': 'Egg Fried Rice', 'ingredient_items': [{'name': 'egg'}]}]
    first = services.recipe_embeddings([services.recipe_text(r) for r in items], [r['recipe_id'] for r in items])
    second = services.recipe_embeddings([services.recipe_text(r) for r in items], [r['recipe_id'] for r in items])
    assert len(calls) == 1 and len(calls[0]) == 2
    assert first == second == [[1.0, 0.0], [0.0, 1.0]]


def test_recipe_text_is_title_category_keywords_ingredients():
    text = services.recipe_text({'title': 'Light Tomato Soup', 'source_category': 'Soups', 'source_keywords': ['Low Fat', '< 30 Mins'],
                                 'ingredient_items': [{'name': 'tomato'}, {'name': 'green_onion'}]})
    assert text == 'Light Tomato Soup | Soups | Low Fat, < 30 Mins | tomato, green onion'


def test_keyword_index_is_built_for_old_databases_and_cleared_on_replace(tmp_path):
    with sqlite3.connect(tmp_path / 'db.sqlite3') as connection:
        recipe_index.ensure_schema(connection)
        recipe_index.upsert_many(connection, recipes())
        connection.execute('DELETE FROM recipe_fts')                      # as if imported before the index existed
        assert recipe_index.index_fts_missing(connection) == 6
        assert recipe_index.index_fts_missing(connection) == 0            # already built: nothing to do
        hits = connection.execute("SELECT COUNT(*) FROM recipe_fts WHERE recipe_fts MATCH 'soups'").fetchone()[0]
        assert hits == 4                                                  # porter stemming: soups = Soup / Soups
        recipe_index.replace_all(connection, recipes()[:1])
        assert connection.execute('SELECT COUNT(*) FROM recipe_fts').fetchone()[0] == 1
