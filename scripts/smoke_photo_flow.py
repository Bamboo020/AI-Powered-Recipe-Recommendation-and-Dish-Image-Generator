"""Exercise real HTTP upload -> predictions -> explicit category confirmation -> recipes, for all 101 classes.

Needs the backend running on 127.0.0.1:8000 with CNN_CHECKPOINT / CNN_LABELS_PATH configured.
One official test image per class (first by sorted ID); the known class plays the user confirming or
correcting the prediction. This is an integration check, not the accuracy benchmark (see CNN/evaluate.py).
"""
import json
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
rows = [json.loads(line) for line in (ROOT / 'data/processed/food101_cnn/test.jsonl').read_text(encoding='utf-8').splitlines()]
first = {}
for row in sorted(rows, key=lambda r: r['image_id']):
    first.setdefault(row['class_name'], row)

cases = []
with httpx.Client(base_url='http://127.0.0.1:8000', timeout=120.) as client:
    health = client.get('/api/health').json()
    categories = [c['id'] for c in client.get('/api/dish-categories').json()]
    assert sorted(categories) == sorted(first), 'API dish categories must equal the CNN classes'
    for category in categories:
        row = first[category]
        started = time.monotonic()
        response = client.post('/api/classify-food', content=(ROOT / row['path']).read_bytes(), headers={'Content-Type': 'image/jpeg'})
        response.raise_for_status()
        prediction = response.json()
        assert prediction['requires_confirmation'] is True
        result = client.post('/api/recommend', json={'ingredients': [], 'dish_category': category, 'dataset': 'real', 'meal_type': 'any',
                                                     'cuisine': 'any', 'max_cooking_time': 120, 'top_k': 3})
        result.raise_for_status()
        data = result.json()
        labels = [p['label'] for p in prediction['predictions']]
        cases.append({'image_id': row['image_id'], 'known_class': category, 'predictions': prediction['predictions'],
                      'top1_correct': labels[0] == category, 'top3_correct': category in labels,
                      'eligible_recipes': data['total_candidates'], 'returned_titles': [r['title'] for r in data['recommendations']],
                      'seconds': round(time.monotonic() - started, 2)})
        print(f"{category:24s} top1={labels[0]:24s} recipes={data['total_candidates']:5d}  {cases[-1]['returned_titles'][:1]}", flush=True)

report = {'health': health, 'test_policy': __doc__.strip(), 'completed': len(cases),
          'top1_correct': sum(c['top1_correct'] for c in cases), 'top3_correct': sum(c['top3_correct'] for c in cases),
          'classes_without_recipes': [c['known_class'] for c in cases if not c['returned_titles']], 'cases': cases}
(ROOT / 'evaluation/results/photo_flow_smoke.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
print(f"top-1 {report['top1_correct']}/{len(cases)}  top-3 {report['top3_correct']}/{len(cases)}  without recipes: {report['classes_without_recipes']}")
