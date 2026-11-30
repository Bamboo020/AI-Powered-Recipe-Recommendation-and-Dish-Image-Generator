import pytest
from fastapi.testclient import TestClient
from app import main
from app.focus import focus_fit, food_groups
from test_recipe_index import record


@pytest.mark.parametrize('ingredient,groups', [
    ('ground_beef', {'protein'}), ('black_bean', {'protein', 'vegetables'}), ('green_bean', {'vegetables'}),
    ('sweet_potato', {'vegetables'}), ('potato', {'grains'}), ('flour_tortilla', {'grains'}), ('bell_pepper', {'vegetables'}),
    ('chicken_broth', set()), ('tomato_sauce', set()), ('rice_vinegar', set()), ('flour', set()), ('vanilla_bean', set()),
    ('onion', set()), ('garlic', set()),
])
def test_food_groups_skip_seasonings_and_processed_forms(ingredient, groups):
    assert food_groups(ingredient) == groups


def test_focus_fit():
    stir_fry = {'chicken', 'broccoli', 'carrot', 'cooked_rice', 'soy_sauce', 'garlic'}
    assert focus_fit('any', stir_fry) is None
    assert focus_fit('balanced', stir_fry) == 1
    assert focus_fit('protein', stir_fry) == .5
    assert focus_fit('plants', stir_fry) == 2 / 3
    assert focus_fit('balanced', {'flour', 'sugar', 'butter'}) == 0


def test_focus_reranks_without_filtering(recipe_db):
    recipes = [record('foodcom-1', 'Egg Fried Rice', ['eggs', 'cooked_rice'], minutes=10),
               record('foodcom-2', 'Egg Vegetable Scramble', ['eggs', 'spinach', 'mushrooms', 'tomatoes'], minutes=20)]
    with TestClient(main.app) as client:
        recipe_db(recipes)
        body = {'ingredients': ['egg'], 'dataset': 'real', 'meal_type': 'any', 'top_k': 3}
        plain = client.post('/api/recommend', json=body).json()
        plants = client.post('/api/recommend', json=body | {'focus': 'plants'}).json()
        bad = client.post('/api/recommend', json=body | {'focus': 'keto'})
    assert [r['recipe_id'] for r in plain['recommendations']] == ['foodcom-1', 'foodcom-2']
    assert 'focus_fit' not in plain['recommendations'][0]['match_factors']
    assert [r['recipe_id'] for r in plants['recommendations']] == ['foodcom-2', 'foodcom-1']
    assert plants['focus'] == 'plants' and plants['recommendations'][0]['match_factors']['focus_fit'] == 1
    assert bad.status_code == 422
