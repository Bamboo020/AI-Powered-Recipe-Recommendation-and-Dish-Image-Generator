import sqlite3
import pytest
from fastapi.testclient import TestClient
from app import main
from app.recipe_time import TIME_FLAG, apply_step_time, step_minutes
from test_recipe_index import record


@pytest.mark.parametrize('step,expected', [
    ('Cover and put in oven for 1 hour till rice is done.', 60),
    ('Place in 350 oven for 1 hour and 15 minutes', 75),
    ('Bake 1 hr 15 min', 75),
    ('Bake approximately 1 1/2 hours until tender', 90),
    ('cook 1/2 hour', 30),
    ('simmer for half an hour', 30),
    ('Bake for about an hour', 60),
    ('Bake for 40-45 minutes', 40),            # ranges count at the low end
    ('at 350 F for 20 to 25 minutes', 20),
    ('Cook on low 8-10 hours', 480),
    ('Refrigerate for at least 30 minutes and up to 8 hours', 30),
    ('stir every 15 minutes', None),           # interval, not a duration
    ('Can be made up to 2 days ahead', None),  # days are storage notes
    ('Add 1 cup Minute Rice', None),           # brand name, no number before the unit
    ('Microwave for 90 seconds', None),
])
def test_step_minutes(step, expected):
    assert step_minutes([step]) == expected


def test_longest_single_duration_not_the_sum():
    assert step_minutes(['Brown the beef, about 10 minutes.', 'Bake 30 minutes.']) == 30


def test_apply_step_time_raises_keeps_source_and_is_idempotent():
    recipe = {'total_minutes': 1, 'steps': ['Bake for 1 hour.'], 'data_quality_flags': ['x']}
    apply_step_time(recipe)
    assert recipe['total_minutes'] == 60 and recipe['source_total_minutes'] == 1 and recipe['data_quality_flags'] == ['x', TIME_FLAG]
    assert apply_step_time(dict(recipe)) == recipe
    longer = {'total_minutes': 90, 'steps': ['Bake 30 minutes.']}
    assert apply_step_time(dict(longer)) == longer                      # never lowers the source total
    recipe['steps'] = ['Serve.']                                        # rule no longer applies -> source restored
    apply_step_time(recipe)
    assert recipe['total_minutes'] == 1 and 'source_total_minutes' not in recipe and recipe['data_quality_flags'] == ['x']


def test_index_uses_corrected_time(recipe_db):
    recipes = [record('foodcom-1', 'Hamburger Casserole', ['ground_beef', 'raw_rice'], minutes=1),
               record('foodcom-2', 'Quick Hamburger Skillet', ['ground_beef', 'onion'], minutes=20)]
    recipes[0]['steps'] = ['Brown the beef.', 'Cover and bake for 1 hour.']
    with TestClient(main.app) as client:
        recipe_db(recipes)
        body = {'ingredients': [], 'dish_category': 'hamburger', 'dataset': 'real', 'meal_type': 'any', 'max_cooking_time': 30}
        short = client.post('/api/recommend', json=body).json()
        long = client.post('/api/recommend', json=body | {'max_cooking_time': 120}).json()
    assert [r['recipe_id'] for r in short['recommendations']] == ['foodcom-2']
    casserole = next(r for r in long['recommendations'] if r['recipe_id'] == 'foodcom-1')
    assert casserole['total_minutes'] == 60 and casserole['source_total_minutes'] == 1
    with sqlite3.connect(main.DB_PATH) as connection:
        assert connection.execute("SELECT total_minutes FROM recipe_meta WHERE recipe_id='foodcom-1'").fetchone() == (60,)
