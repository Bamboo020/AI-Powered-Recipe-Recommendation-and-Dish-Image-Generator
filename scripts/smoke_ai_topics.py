"""One request per course AI topic against the RUNNING backend; run it before a demo.

    python scripts/smoke_ai_topics.py                 # backend on 127.0.0.1:8000
    python scripts/smoke_ai_topics.py --photo dish.jpg

Checks, each with the real model the app uses:
  CNN                 ResNet18 classifies a dish photo (Food-101 test image by default)
  encoder Transformer DistilRoBERTa reranks a free-text description search
  LLM (decoder)       the configured LLM writes a recipe explanation
  Diffusion           an image job completes (LLM visual description + sd-turbo)
Exit code 1 if any check fails. Calls the LLM twice (explanation + image description, unless cached).
"""
import argparse
import json
from pathlib import Path
import sys
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]


def default_photo():
    manifest = ROOT / 'data/processed/food101_cnn/test.jsonl'
    if manifest.is_file():
        for line in manifest.read_text(encoding='utf-8').splitlines():
            row = json.loads(line)
            if row['class_name'] == 'hamburger':
                return ROOT / row['path'], 'hamburger'
    return None, None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', default='http://127.0.0.1:8000')
    parser.add_argument('--photo', type=Path, help='a dish photo (JPG/PNG/WebP); default: a Food-101 hamburger test image')
    args = parser.parse_args()
    photo, expected = (args.photo, None) if args.photo else default_photo()
    checks = []

    def check(topic, model, fn):
        started = time.monotonic()
        try:
            ok, detail = fn()
        except Exception as exc:                     # a down service is a failed check, not a crash
            ok, detail = False, f'{type(exc).__name__}: {exc}'
        checks.append({'topic': topic, 'model': model, 'ok': ok, 'detail': detail, 'seconds': round(time.monotonic() - started, 2)})
        print(f"{'PASS' if ok else 'FAIL'}  {topic:22s} {model:30s} {checks[-1]['seconds']:6.2f}s  {detail}", flush=True)

    with httpx.Client(base_url=args.base, timeout=300.) as client:
        services = client.get('/api/health').json()['services']
        print('configured services:', services)

        def cnn():
            if not photo or not Path(photo).is_file():
                return False, 'no photo: pass --photo or prepare data/processed/food101_cnn'
            kind = {'.png': 'image/png', '.webp': 'image/webp'}.get(Path(photo).suffix.lower(), 'image/jpeg')
            r = client.post('/api/classify-food', content=Path(photo).read_bytes(), headers={'Content-Type': kind})
            r.raise_for_status()
            top = r.json()['predictions']
            labels = [p['label'] for p in top]
            ok = len(top) == 3 and (expected is None or expected in labels)
            return ok, ', '.join(f"{p['label']} {p['confidence']:.0%}" for p in top)
        check('CNN', 'ResNet18 (Food-101, 101 classes)', cnn)

        found = {}

        def encoder():
            r = client.post('/api/recommend', json={'ingredients': ['egg', 'tomato'], 'craving': 'a light soup', 'dataset': 'real',
                                                    'meal_type': 'main', 'cuisine': 'any', 'max_cooking_time': 60, 'top_k': 3})
            r.raise_for_status()
            data = r.json()
            titles = [x['title'] for x in data['recommendations']]
            found['recipe'] = data['recommendations'][0]['recipe_id'] if titles else None
            soups = sum('soup' in t.lower() for t in titles)
            ok = data['semantic_status'] == 'used' and data['ranking_method'] == 'hybrid_semantic_craving_v1' and soups >= 2
            return ok, f"{data['ranking_method']}, {soups}/3 soups: {titles}"
        check('encoder Transformer', 'DistilRoBERTa', encoder)

        def llm():
            if not found.get('recipe'):
                return False, 'no recipe from the search check'
            r = client.post('/api/explain', json={'recipe_id': found['recipe']})
            r.raise_for_status()
            data = r.json()
            return data['is_llm_generated'] is True, f"provider={data['provider']}: {data['text'][:90]}..."
        check('LLM (decoder)', 'configured LLM', llm)

        def diffusion():
            if not found.get('recipe'):
                return False, 'no recipe from the search check'
            r = client.post('/api/image-jobs', json={'recipe_id': found['recipe']})
            r.raise_for_status()
            job = r.json()
            for _ in range(240):
                if job['status'] in ('completed', 'failed', 'cancelled'):
                    break
                time.sleep(1)
                job = client.get(f"/api/image-jobs/{job['job_id']}").json()
            if job['status'] != 'completed':
                return False, f"job {job['status']}: {job.get('error')}"
            result = job['result']
            saved = (ROOT / 'generated' / result['url'].rsplit('/', 1)[-1]).is_file()
            return saved, f"{result['model']}, prompt from {result.get('prompt_source')}: {result['prompt'][:80]}..."
        check('Diffusion', 'sd-turbo + LLM description', diffusion)

    report = {'base': args.base, 'services': services, 'checks': checks, 'all_passed': all(c['ok'] for c in checks)}
    (ROOT / 'evaluation/results/ai_topics_smoke.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print('ALL PASSED' if report['all_passed'] else 'SOME CHECKS FAILED')
    sys.exit(0 if report['all_passed'] else 1)


if __name__ == '__main__':
    main()
