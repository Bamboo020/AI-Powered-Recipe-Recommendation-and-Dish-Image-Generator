import json
import httpx
import pytest
from app.ai import image_prompts, services
from app.ai.image_prompts import clean_title, parse_llm_description, rule_description

RECIPE = {'recipe_id': 'foodcom-1', 'title': "Really Quick Authentic Chinese Egg and Tomato Stir Fry That Actually Tastes Good",
          'meal_type': 'main', 'steps': ['Scramble the eggs.', 'Stir fry the tomatoes, add eggs and scallions.'],
          'ingredient_items': [{'name': 'egg', 'source_name': 'eggs'}, {'name': 'tomato', 'source_name': 'tomatoes'},
                               {'name': 'scallion', 'source_name': 'green onions'}, {'name': 'salt'}, {'name': 'sugar'}]}


@pytest.mark.parametrize('title,expected', [
    (RECIPE['title'], 'Chinese Egg and Tomato Stir Fry'),
    ("Mom's Fried Rice II", 'Fried Rice'),
    ('Hidden Valley Guacamole #RSC', 'Hidden Valley Guacamole'),
    ('Hamburger Casserole (Easy!)', 'Hamburger Casserole'),
    ('Chinese-Style Pork Chops', 'Chinese Pork Chops'),
])
def test_clean_title(title, expected):
    assert clean_title(title) == expected


def test_rule_description_drops_seasonings_and_picks_vessel():
    text = rule_description(RECIPE)
    assert text == 'Chinese Egg and Tomato Stir Fry with scallion, served on a plate'
    assert 'salt' not in text and 'sugar' not in text
    soup = {'title': 'Easy Miso Soup', 'steps': ['Simmer 5 minutes.'], 'ingredient_items': [{'name': 'tofu'}]}
    assert rule_description(soup) == 'simmered Miso Soup with tofu, served in a bowl'


def test_parse_llm_description_contract():
    good = json.dumps({'recipe_id': 'foodcom-1', 'description': 'Soft scrambled eggs folded into glossy stir-fried tomato wedges, topped with scallions, in a white bowl.'})
    assert parse_llm_description(good, RECIPE).endswith('in a white bowl')
    for bad in [{'recipe_id': 'other', 'description': 'x ' * 10}, {'recipe_id': 'foodcom-1', 'description': 'too short'},
                {'recipe_id': 'foodcom-1', 'description': '番茄炒蛋 ' * 6}, {'recipe_id': 'foodcom-1', 'description': 'ok ' * 8, 'extra': 1}]:
        with pytest.raises(ValueError):
            parse_llm_description(json.dumps(bad), RECIPE)


def test_description_uses_llm_once_then_cache(monkeypatch, tmp_path):
    monkeypatch.setenv('IMAGE_PROMPT_CACHE_PATH', str(tmp_path / 'cache.sqlite3'))
    monkeypatch.setenv('OPENAI_API_KEY', 'fake-test-key')
    monkeypatch.setenv('OPENAI_BASE_URL', 'https://dashscope.example/compatible-mode/v1')
    monkeypatch.setenv('OPENAI_MODEL', 'model-a')
    calls = []

    def complete(url, *, headers, json, timeout):
        calls.append(json)
        content = '{"recipe_id":"foodcom-1","description":"Soft scrambled eggs with stir-fried tomato wedges in a glossy red sauce, scallions on top, in a white bowl"}'
        return httpx.Response(200, json={'choices': [{'message': {'content': content}}]}, request=httpx.Request('POST', url))

    monkeypatch.setattr(services.httpx, 'post', complete)
    first = services.describe_dish_for_image(RECIPE)
    second = services.describe_dish_for_image(RECIPE)
    assert first[1] == 'llm' and second == (first[0], 'llm_cached') and len(calls) == 1
    assert calls[0]['enable_thinking'] is False and 'steps' in calls[0]['messages'][1]['content']


def test_description_falls_back_to_rules(monkeypatch, tmp_path):
    monkeypatch.setenv('IMAGE_PROMPT_CACHE_PATH', str(tmp_path / 'cache.sqlite3'))
    assert services.describe_dish_for_image(RECIPE) == (rule_description(RECIPE), 'rules')     # no LLM configured
    monkeypatch.setenv('OLLAMA_MODEL', 'local')

    def down(*args, **kwargs):
        raise httpx.ConnectError('down')
    monkeypatch.setattr(services.httpx, 'post', down)
    assert services.describe_dish_for_image(RECIPE)[1] == 'rules'
    assert services.describe_dish_for_image({**RECIPE, 'image_description_en': 'A bowl of ramen'}) == ('A bowl of ramen', 'record')


def test_generated_image_reports_prompt_source(monkeypatch, tmp_path):
    monkeypatch.setenv('DIFFUSION_MODEL', 'test')
    seen = {}

    class Image:
        def save(self, path):
            path.write_bytes(b'x')

    class Output:
        images = [Image()]

    def pipe(**kwargs):
        seen.update(kwargs)
        return Output()
    monkeypatch.setattr(services, 'diffusion', lambda: pipe)
    result = services.generate_recipe_image(RECIPE, tmp_path)
    assert result['prompt_source'] == 'rules' and seen['prompt'] == result['prompt']
    assert result['prompt'].startswith('Realistic food photography of Chinese Egg and Tomato Stir Fry')
