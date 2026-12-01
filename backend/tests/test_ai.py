import httpx
from fastapi.testclient import TestClient
from app import main
from app.ai import services


def test_hybrid_keeps_hard_filters(monkeypatch):
    seen = []
    def scores(query, recipes):
        seen.extend(recipes)
        return [.8] * len(recipes)
    monkeypatch.setattr(main, 'semantic_scores', scores)
    with TestClient(main.app) as client:
        plain = client.post('/api/recommend', json={'ingredients':['tomato','egg'], 'max_cooking_time':20}).json()
        assert not seen and plain['ranking_method'] == 'ingredient_rules_v2' and plain['semantic_status'] == 'not_requested'   # no description: rules rank
        data = client.post('/api/recommend', json={'ingredients':['tomato','egg'], 'excluded_ingredients':['egg'], 'max_cooking_time':20, 'craving':'braised tofu'}).json()
    assert data['ranking_method'] == 'hybrid_semantic_craving_v1'
    assert seen
    assert all(r['total_minutes'] <= 20 and 'egg' not in [i['name'] for i in r['ingredient_items']] for r in seen)
    assert all('semantic_similarity' in r['match_factors'] for r in data['recommendations'])


def test_llm_success_and_timeout(monkeypatch):
    monkeypatch.setenv('OLLAMA_MODEL','test-model')
    def success(url, **kwargs):
        assert kwargs['json']['stream'] is False
        assert 'demo-001' in kwargs['json']['messages'][1]['content']
        return httpx.Response(200,json={'message':{'content':'{"recipe_id":"demo-001","explanation":"An explanation based on the original recipe"}'}},request=httpx.Request('POST',url))
    monkeypatch.setattr(services.httpx,'post',success)
    with TestClient(main.app) as client:
        data = client.post('/api/explain',json={'recipe_id':'demo-001'}).json()
        assert data['is_llm_generated'] is True and data['source_recipe_id']=='demo-001'
        def timeout(*args,**kwargs):
            raise httpx.ReadTimeout('timeout')
        monkeypatch.setattr(services.httpx,'post',timeout)
        data = client.post('/api/explain',json={'recipe_id':'demo-001'}).json()
        assert data['is_llm_generated'] is False and data['status']=='fallback'


def test_semantic_load_failure_falls_back(monkeypatch):
    monkeypatch.setenv('EMBEDDING_MODEL','missing')
    def broken():
        raise RuntimeError('missing dependency or weights')
    monkeypatch.setattr(services,'encoder',broken)
    assert services.semantic_scores('egg',[{'title':'test','ingredient_items':[], 'cuisine_tags':[]}]) is None


def test_openai_explanation_and_grounding_fallback(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")
    assert services.configured_services()["llm"] == "configured_unverified"
    monkeypatch.setenv("OLLAMA_MODEL", "local-model")
    model_recipe_id = "demo-001"

    def complete(url, *, headers, json, timeout):
        assert url == "https://api.openai.com/v1/chat/completions"
        assert headers["Authorization"] == "Bearer fake-test-key"
        assert json["model"] == "gpt-4o-mini"
        assert json["store"] is False
        assert "demo-001" in json["messages"][1]["content"]
        json_schema = json["response_format"]["json_schema"]
        assert json_schema["strict"] is True
        assert json_schema["schema"]["properties"]["recipe_id"]["enum"] == ["demo-001"]
        content = f'{{"recipe_id":"{model_recipe_id}","explanation":"A short recipe explanation."}}'
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": content}}]},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(services.httpx, "post", complete)
    with TestClient(main.app) as client:
        result = client.post("/api/explain", json={"recipe_id": "demo-001"}).json()
        assert result["provider"] == "openai"
        assert result["is_llm_generated"] is True
        assert result["source_recipe_id"] == "demo-001"

        model_recipe_id = "different-recipe"
        fallback = client.post("/api/explain", json={"recipe_id": "demo-001"}).json()
        assert fallback["provider"] == "template"
        assert fallback["is_llm_generated"] is False


def test_compatible_endpoint_tries_models_in_order(monkeypatch):
    base = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")
    monkeypatch.setenv("OPENAI_BASE_URL", base + "/")
    monkeypatch.setenv("OPENAI_MODEL", "quota-used-up, bad-format ,good-model")
    calls = []

    def complete(url, *, headers, json, timeout):
        assert url == base + "/chat/completions"
        assert headers["Authorization"] == "Bearer fake-test-key"
        # Compatible mode: JSON mode and max_tokens, no OpenAI-only fields.
        assert json["response_format"] == {"type": "json_object"}
        assert json["max_tokens"] == 600
        assert json["enable_thinking"] is False
        assert "store" not in json and "max_completion_tokens" not in json
        calls.append(json["model"])
        request = httpx.Request("POST", url)
        if json["model"] == "quota-used-up":
            return httpx.Response(403, json={"error": {"code": "AllocationQuota.FreeTierOnly"}}, request=request)
        if json["model"] == "bad-format":
            return httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]}, request=request)
        content = '{"recipe_id":"demo-001","explanation":"A short recipe explanation."}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]}, request=request)

    monkeypatch.setattr(services.httpx, "post", complete)
    with TestClient(main.app) as client:
        result = client.post("/api/explain", json={"recipe_id": "demo-001"}).json()
    assert calls == ["quota-used-up", "bad-format", "good-model"]
    assert result["is_llm_generated"] is True
    assert result["text"] == "A short recipe explanation."

    calls.clear()
    monkeypatch.setenv("OPENAI_MODEL", "quota-used-up")
    with TestClient(main.app) as client:
        fallback = client.post("/api/explain", json={"recipe_id": "demo-001"}).json()
    assert calls == ["quota-used-up"]
    assert fallback["provider"] == "template"


def test_image_generation_saves_asset(monkeypatch,tmp_path):
    monkeypatch.setenv('DIFFUSION_MODEL','test')
    class Image:
        def save(self,path):
            path.write_bytes(b'test-image')
    class Output:
        images=[Image()]
    monkeypatch.setattr(services,'diffusion',lambda:lambda **kwargs:Output())
    recipe={'title':'test','ingredient_items':[{'name':'egg'}]}
    result=services.generate_recipe_image(recipe,tmp_path)
    assert result['is_ai_generated'] is True
    assert (tmp_path/result['url'].split('/')[-1]).read_bytes()==b'test-image'


def test_image_prompt_puts_subject_first():
    recipe = {'title': 'Tomato and Egg Fried Rice', 'ingredient_items': [{'name': 'egg'}, {'name': 'salt'}], 'steps': ['Stir fry everything.']}
    assert services.image_prompt(recipe, 'a bowl of fried rice').startswith('Realistic food photography of a bowl of fried rice.')
    assert services.image_prompt(recipe).startswith('Realistic food photography of Tomato and Egg Fried Rice, served on a plate.')
    assert services.image_prompt({'title': 'x', 'ingredient_items': [], 'image_description_en': 'A bowl of ramen'}).startswith('Realistic food photography of A bowl of ramen.')


def test_image_upload_limit():
    with TestClient(main.app) as client:
        response=client.post('/api/classify-food',content=b'x'*(5*1024*1024+1))
        assert response.status_code==413


def test_ollama_embeddings_are_used_and_cached(monkeypatch):
    monkeypatch.setenv('OLLAMA_EMBED_MODEL','test-embed')
    services.ollama_document_embeddings.cache_clear()
    calls=[]
    def embed(url, **kwargs):
        calls.append(kwargs['json']['input'])
        return httpx.Response(200,json={'embeddings':[[3.,4.] for _ in kwargs['json']['input']]},request=httpx.Request('POST',url))
    monkeypatch.setattr(services.httpx,'post',embed)
    recipes=[{'title':'test','ingredient_items':[], 'cuisine_tags':[]}]
    assert services.semantic_scores('egg',recipes)==[1.]
    assert services.semantic_scores('tomato',recipes)==[1.]
    assert len(calls)==3
    assert calls[0][0].startswith('search_document: ')
    assert calls[1][0].startswith('search_query: ')
    services.ollama_document_embeddings.cache_clear()


def test_non_latin_llm_output_falls_back(monkeypatch):
    monkeypatch.setenv('OLLAMA_MODEL', 'test-model')
    def unexpected_language(url, **kwargs):
        assert 'English paragraph' in kwargs['json']['messages'][0]['content']
        return httpx.Response(200, json={'message': {'content': '{"recipe_id":"demo-001","explanation":"\u03b1\u03b2\u03b3"}'}}, request=httpx.Request('POST', url))
    monkeypatch.setattr(services.httpx, 'post', unexpected_language)
    with TestClient(main.app) as client:
        data = client.post('/api/explain', json={'recipe_id': 'demo-001'}).json()
    assert data['status'] == 'fallback'
    assert data['is_llm_generated'] is False
    assert 'LLM unavailable' in data['text']


def test_image_job_api_contract(monkeypatch):
    monkeypatch.setenv('DIFFUSION_MODEL','configured-for-contract-test')
    class Manager:
        def submit(self, recipe, output_dir):
            return {'job_id':'job-1','recipe_id':recipe['recipe_id'],'status':'queued','created_at':'now','updated_at':'now','result':None,'error':None}
        def get(self, job_id):
            return {'job_id':job_id,'recipe_id':'demo-001','status':'completed','created_at':'now','updated_at':'now','result':{'url':'/generated/test.png'},'error':None}
        def cancel(self, job_id):
            return {'job_id':job_id,'recipe_id':'demo-001','status':'cancelled','created_at':'now','updated_at':'now','result':None,'error':'cancelled'}
    monkeypatch.setattr(main,'get_image_job_manager',lambda:Manager())
    with TestClient(main.app) as client:
        created=client.post('/api/image-jobs',json={'recipe_id':'demo-001'})
        assert created.status_code==202 and created.json()['status']=='queued'
        assert client.get('/api/image-jobs/job-1').json()['status']=='completed'
        assert client.delete('/api/image-jobs/job-1').json()['status']=='cancelled'


def test_cnn_paths_relative_to_repository_root(tmp_path):
    root=services.PROJECT_ROOT
    assert (root/'backend'/'app'/'ai'/'services.py').is_file()
    assert services.project_path('models/cnn/best.pt')==root/'models'/'cnn'/'best.pt'
    assert services.project_path(str(tmp_path/'x.pt'))==tmp_path/'x.pt'


def test_model_loads_never_overlap_and_happen_once():
    import threading, time
    active, calls, peak = [0], [0], [0]

    @services.load_once
    def build():
        active[0] += 1; calls[0] += 1; peak[0] = max(peak[0], active[0])
        time.sleep(.05)
        active[0] -= 1
        return object()

    @services.load_once
    def other():
        active[0] += 1; peak[0] = max(peak[0], active[0])
        time.sleep(.05)
        active[0] -= 1
        return object()

    got = []
    threads = [threading.Thread(target=lambda: got.append(build())) for _ in range(4)] + [threading.Thread(target=other)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert calls[0] == 1 and len({id(x) for x in got}) == 1      # one load, everyone gets the same model
    assert peak[0] == 1                                          # two different models never load at the same time
    build.cache_clear(); build()
    assert calls[0] == 2                                         # cache_clear still unloads
