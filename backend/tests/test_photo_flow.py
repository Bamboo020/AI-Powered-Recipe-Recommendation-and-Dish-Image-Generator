from fastapi.testclient import TestClient
from app import main


def test_confirmed_category_search_and_dataset_filter(monkeypatch, recipe_db):
    records=[{'recipe_id':'foodcom-1','title':'Chicken Fried Rice','ingredient_items':[{'name':'egg'}],'total_minutes':15,'cuisine_tags':[],'steps':['Cook.'],'source':'test','servings':2}, {'recipe_id':'demo-1','title':'Vegetable Fried Rice','ingredient_items':[{'name':'egg'}],'total_minutes':15,'cuisine_tags':[],'steps':['Cook.'],'source':'fixture','servings':2}]
    monkeypatch.setattr(main,'semantic_scores',lambda q,r:None)
    with TestClient(main.app) as client:
        recipe_db(records)
        data=client.post('/api/recommend',json={'dish_category':'fried_rice','dataset':'real','ingredients':[]}).json()
        assert [r['recipe_id'] for r in data['recommendations']]==['foodcom-1']
        assert data['category_mapping']=='generic_title_phrase'
        assert client.post('/api/recommend',json={'dish_category':'unknown'}).status_code==422
        assert client.post('/api/recommend',json={'ingredients':[]}).status_code==422
        assert client.post('/api/recommend',json={'dish_category':'fried_rice','excluded_ingredients':['egg']}).json()['recommendations']==[]


def test_photo_api_returns_confirmation_not_auto_recipe(monkeypatch):
    def classify(content):
        assert content==b'image-bytes'
        return {'predictions':[{'label':'pizza','confidence':.8}],'requires_confirmation':True}
    monkeypatch.setattr(main,'classify_image',classify)
    with TestClient(main.app) as client:
        result=client.post('/api/classify-food',content=b'image-bytes').json()
        assert result['requires_confirmation'] is True
        assert 'recommendations' not in result


def test_invalid_image_rejected_when_classifier_configured(monkeypatch):
    import pytest
    pytest.importorskip('PIL')
    monkeypatch.setenv('CNN_CHECKPOINT','configured')
    monkeypatch.setenv('CNN_LABELS_PATH','configured')
    with TestClient(main.app) as client:
        assert client.post('/api/classify-food',content=b'not-an-image').status_code==422


def test_every_food101_category_is_searchable_the_same_way(monkeypatch, recipe_db):
    def rec(rid, title, minutes=15, meal_type=None):
        r={'recipe_id':rid,'title':title,'ingredient_items':[{'name':'onion'}],'total_minutes':minutes,'cuisine_tags':[],'steps':['Cook.'],'source':'test','servings':2}
        if meal_type: r['meal_type']=meal_type
        return r
    records=[rec('foodcom-1','Bread Bowls for French Onion Soup',5), rec('foodcom-2','Famous French Onion Soup (Slow Cooker)',40),
             rec('foodcom-3','Onion Soup',10), rec('foodcom-4','French Onion Soup Martini',5,'beverage')]
    monkeypatch.setattr(main,'semantic_scores',lambda q,r:None)
    with TestClient(main.app) as client:
        recipe_db(records)
        categories=client.get('/api/dish-categories').json()
        assert len(categories)==101 and {'id':'french_onion_soup','label':'French onion soup'} in categories
        data=client.post('/api/recommend',json={'dish_category':'french_onion_soup','dataset':'real','meal_type':'any','max_cooking_time':60}).json()
    # Title about the dish first, a title that only mentions it after, other soups and drinks never.
    assert [r['recipe_id'] for r in data['recommendations']]==['foodcom-2','foodcom-1']
    assert [r['match_factors']['dish_title_match'] for r in data['recommendations']]==[1.0,.5]


def test_title_match_uses_one_rule_for_all_categories():
    from app.dishes import DISH_CATEGORIES, title_match, title_like_terms
    assert len(DISH_CATEGORIES)==101 and DISH_CATEGORIES[0]=='apple_pie'
    assert title_match('Crème Brûlée','creme_brulee')==2                 # accents
    assert title_match('Mini Cupcakes','cup_cakes')==2                   # joined words
    assert title_match('Easy Taco with Beans','tacos')==2                 # singular/plural
    assert title_match('Fish & Chips','fish_and_chips')==2
    assert title_match('Pork Gyoza (Pot Sticker Dumplings)','gyoza')==2
    assert title_match('Peanut Sauce for Spring Rolls','spring_rolls')==1   # accompaniment
    assert title_match('Mock Apple Pie','apple_pie')==1
    assert title_match('Pizza Dip','pizza')==1
    assert title_match('Garlic Bread Soup','pizza')==0
    assert title_like_terms('creme_brulee')==['%cr_m_%','%br_l__%']
