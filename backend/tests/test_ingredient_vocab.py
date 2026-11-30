import pytest
from fastapi.testclient import TestClient
from app import main
from app.ai.ingredients import VISION_INGREDIENTS
from app.ingredient_vocab import canonical_id, entry, pantry_ids, rule_key, suggest


@pytest.mark.parametrize('raw,expected', [
    ('Large Eggs', 'egg'), ('hard-boiled eggs', 'egg'), ('eggplant', 'eggplant'), ('egg substitute', 'egg_substitute'),
    ('cherry tomatoes', 'tomato'), ('diced tomatoes', 'tomato'), ('tomato sauce', 'tomato_sauce'), ('tomato paste', 'tomato_paste'),
    ('cooked white rice', 'cooked_rice'), ('basmati rice', 'raw_rice'), ('rice', 'rice_unspecified'), ('rice vinegar', 'rice_vinegar'),
    ('green onions', 'scallion'), ('boneless skinless chicken breasts', 'chicken'), ('chicken broth', 'chicken_broth'),
    ('extra virgin olive oil', 'olive_oil'), ('canola oil', 'oil'), ('peanut oil', 'peanut_oil'), ('garlic cloves', 'garlic'),
    ('garlic powder', 'garlic_powder'), ('fresh ground black pepper', 'pepper'), ('green bell pepper', 'bell_pepper'),
    ('peanut butter', 'peanut_butter'), ('unsalted butter', 'butter'), ('lemon, rind of', 'lemon_rind'), ('large_eggs', 'egg'),
])
def test_rules_merge_spellings_but_keep_different_ingredients_apart(raw, expected):
    assert rule_key(raw) == expected


def test_vocabulary_covers_fixtures_vision_names_and_pantry():
    for name in ['egg', 'tomato', 'cooked_rice', 'oil', 'salt', 'scallion', 'soy_sauce', 'tofu', 'garlic', 'noodles', 'olive_oil', *VISION_INGREDIENTS]:
        assert entry(canonical_id(name)), name
    assert {'salt', 'pepper', 'water', 'oil', 'olive_oil', 'sugar'} <= pantry_ids()
    assert entry('rice_unspecified')['selectable'] is False


def test_suggestions_prefix_alias_and_typo():
    assert suggest('tom')[0]['id'] == 'tomato'
    assert suggest('scallions')[0]['id'] == 'scallion'
    assert suggest('tomatoe')[0]['id'] == 'tomato'
    assert 'rice_unspecified' not in [s['id'] for s in suggest('rice')]
    assert 'rice_unspecified' in [s['id'] for s in suggest('rice', purpose='exclude')]


def test_suggest_endpoint_uses_semantic_layer_only_when_needed(monkeypatch):
    calls = []
    def semantic(query, labels, limit):
        calls.append(query)
        return [(labels.index('green onion (scallion)'), .81)]
    monkeypatch.setattr(main, 'ingredient_semantic_matches', semantic)
    with TestClient(main.app) as client:
        assert client.get('/api/ingredients/suggest', params={'q': 'egg'}).json()['semantic_status'] == 'not_needed'
        data = client.get('/api/ingredients/suggest', params={'q': 'ciboule'}).json()
        assert data['semantic_status'] == 'used' and data['suggestions'][0]['id'] == 'scallion'
        assert calls == ['ciboule']
        monkeypatch.setattr(main, 'ingredient_semantic_matches', lambda *a: None)
        assert client.get('/api/ingredients/suggest', params={'q': 'ciboule'}).json()['semantic_status'] == 'unavailable_or_disabled'
        catalog = client.get('/api/ingredients').json()
        assert len(catalog['ingredients']) > 500 and catalog['ingredients'][0]['id']


def test_unknown_or_unspecified_ingredients_are_rejected():
    with TestClient(main.app) as client:
        assert client.post('/api/recommend', json={'ingredients': ['egg', 'unobtainium']}).status_code == 422
        assert client.post('/api/recommend', json={'ingredients': ['rice']}).status_code == 422
        assert client.post('/api/recommend', json={'ingredients': ['egg'], 'excluded_ingredients': ['rice']}).status_code == 200


def record(key, title, ingredients, minutes=15, keywords=()):
    return {'recipe_id': key, 'title': title, 'source': 'test', 'total_minutes': minutes, 'servings': 1, 'steps': ['Cook.'],
            'ingredient_items': [{'name': i} for i in ingredients], 'cuisine_tags': [], 'source_keywords': list(keywords)}


def test_ranking_uses_both_coverage_directions_pantry_and_dedupes(monkeypatch, recipe_db):
    recipes = [
        record('foodcom-1', 'Boiled Egg', ['large_eggs', 'salt']),
        record('foodcom-2', 'Tomato Egg Fried Rice', ['eggs', 'cherry_tomatoes', 'cooked_white_rice', 'green_onions', 'vegetable_oil', 'salt']),
        record('foodcom-3', 'Tomato Egg Fried Rice II', ['eggs', 'tomatoes', 'cooked_rice', 'scallions', 'garlic']),
        record('foodcom-4', 'Eggplant Stew', ['eggplant', 'tomato_sauce']),
    ]
    monkeypatch.setattr(main, 'semantic_scores', lambda q, r: None)
    with TestClient(main.app) as client:
        recipe_db(recipes)
        data = client.post('/api/recommend', json={'ingredients': ['egg', 'tomato', 'cooked_rice'], 'top_k': 5}).json()
    ids = [r['recipe_id'] for r in data['recommendations']]
    assert ids[0] == 'foodcom-2'                      # uses all three; only scallion missing
    assert 'foodcom-3' not in ids and data['near_duplicates_removed'] == 1
    assert 'foodcom-4' not in ids                      # eggplant / tomato sauce are not egg / tomato
    best = data['recommendations'][0]
    assert best['missing_ingredients'] == ['scallion']
    assert best['pantry_assumed'] == ['oil', 'salt']
    boiled = next(r for r in data['recommendations'] if r['recipe_id'] == 'foodcom-1')
    assert boiled['match_factors']['ingredient_coverage'] == 1.0 and boiled['match_factors']['ingredient_usage'] < .34
    assert boiled['unused_ingredients'] == ['cooked_rice', 'tomato']


def test_canonical_exclusions_and_keyword_cuisine(monkeypatch, recipe_db):
    recipes = [record('foodcom-1', 'Egg Drop Soup', ['large_eggs', 'scallion'], keywords=['Chinese']),
               record('foodcom-2', 'Scallion Pancake', ['flour', 'scallion'], keywords=['Asian']),
               record('foodcom-3', 'Fried Rice', ['rice', 'scallion'])]
    monkeypatch.setattr(main, 'semantic_scores', lambda q, r: None)
    with TestClient(main.app) as client:
        recipe_db(recipes)
        data = client.post('/api/recommend', json={'ingredients': ['scallion'], 'excluded_ingredients': ['eggs'], 'cuisine': 'chinese_home_style'}).json()
        assert [r['recipe_id'] for r in data['recommendations']][0] == 'foodcom-2'
        assert 'foodcom-1' not in [r['recipe_id'] for r in data['recommendations']]
        assert data['recommendations'][0]['match_factors']['cuisine_fit'] == .5
        no_rice = client.post('/api/recommend', json={'ingredients': ['scallion'], 'excluded_ingredients': ['rice']}).json()
        assert 'foodcom-3' not in [r['recipe_id'] for r in no_rice['recommendations']]
