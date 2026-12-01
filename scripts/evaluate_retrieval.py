"""Reproducible silver query reconstruction benchmark, not human relevance labels.

Runs against the indexed recipe database (scripts/import_foodcom_full.py). 20 seeded Food.com main
dishes become queries (three of their vocabulary ingredients + their own duration); the source recipe
is the one known positive. Compares a keyword-Jaccard baseline with the API's rule and hybrid ranking.
Since 2026-11-30 the API uses the encoder only with a free-text description (scripts/evaluate_craving.py),
because this benchmark showed the ingredient-list hybrid hurting (hit@3 0.45 -> 0.10); rerunning now
reports the hybrid row as rules (semantic_fallbacks = queries).
"""
import json
from pathlib import Path
import random
import sqlite3
import sys
import time
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from fastapi.testclient import TestClient
from app import main
from app.recipe_index import load_payloads


def keyword_baseline(connection, available, max_minutes, k=10):
    """Jaccard(query IDs, recipe IDs) over every eligible main dish, computed from the inverted index."""
    marks = ','.join('?' * len(available))
    sql = f"""WITH hits AS (SELECT recipe_id, COUNT(DISTINCT ingredient_id) AS matched FROM recipe_ingredient WHERE ingredient_id IN ({marks}) GROUP BY recipe_id)
              SELECT m.recipe_id FROM hits h JOIN recipe_meta m ON m.recipe_id = h.recipe_id
              WHERE m.is_real = 1 AND m.meal_type = 'main' AND m.total_minutes > 0 AND m.total_minutes <= ?
              ORDER BY h.matched * 1.0 / (? + m.n_all - h.matched) DESC, m.recipe_id LIMIT ?"""
    return [r for (r,) in connection.execute(sql, [*sorted(available), max_minutes, len(available), k])]


def evaluate():
    rng = random.Random(2026)
    # Queries use vocabulary IDs (what the picker can send); pantry staples are never query ingredients.
    pickable = {e['id'] for e in main.vocab.public_catalog()['ingredients'] if e['selectable'] and not e['pantry']}
    canon = lambda r: {main.vocab.canonical_id(i['name']) for i in r['ingredient_items']}
    with sqlite3.connect(main.DB_PATH) as connection:
        dataset_count = connection.execute("SELECT COUNT(*) FROM recipe_meta WHERE is_real = 1").fetchone()[0]
        pool = [r for (r,) in connection.execute("SELECT recipe_id FROM recipe_meta WHERE is_real = 1 AND meal_type = 'main' AND n_all BETWEEN 3 AND 8 "
                                                  "AND total_minutes > 0 AND total_minutes <= 45 ORDER BY recipe_id")]
        targets = []
        for recipe in load_payloads(connection, rng.sample(pool, 200)):
            if len(canon(recipe) & pickable) >= 3 and len(targets) < 20:
                targets.append(recipe)
        queries = []
        for target in targets:
            chosen = rng.sample(sorted(canon(target) & pickable), 3)
            queries.append({'ingredients': chosen, 'max_cooking_time': target['total_minutes'], 'cuisine': 'any', 'dataset': 'real', 'meal_type': 'main',
                            'top_k': 10, 'known_positive_recipe_id': target['recipe_id']})
        results = {key: [] for key in ['keyword_jaccard', 'ingredient_rules_v2', 'hybrid_semantic_v2']}
        real_encoder = main.semantic_scores
        with TestClient(main.app) as client:
            for n, query in enumerate(queries):
                payload = {k: v for k, v in query.items() if k != 'known_positive_recipe_id'}
                positive = query['known_positive_recipe_id']
                started = time.monotonic()
                ids = keyword_baseline(connection, set(query['ingredients']), query['max_cooking_time'])
                results['keyword_jaccard'].append({'rank': ids.index(positive) + 1 if positive in ids else None, 'seconds': time.monotonic() - started})
                for name, encoder in [('ingredient_rules_v2', lambda q, r: None), ('hybrid_semantic_v2', real_encoder)]:
                    main.semantic_scores = encoder
                    started = time.monotonic()
                    response = client.post('/api/recommend', json=payload)
                    response.raise_for_status()
                    data = response.json()
                    ids = [r['recipe_id'] for r in data['recommendations']]
                    violations = sum(r['total_minutes'] > query['max_cooking_time'] for r in data['recommendations'])
                    results[name].append({'rank': ids.index(positive) + 1 if positive in ids else None, 'seconds': time.monotonic() - started,
                                          'time_violations': violations, 'actual_method': data['ranking_method']})
                print(f'evaluated {n + 1}/{len(queries)}', flush=True)
        main.semantic_scores = real_encoder
    summary = {}
    for method, rows in results.items():
        summary[method] = {'queries': len(rows), 'known_positive_hit_at_3': sum(r['rank'] is not None and r['rank'] <= 3 for r in rows) / len(rows),
                           'known_positive_hit_at_10': sum(r['rank'] is not None for r in rows) / len(rows),
                           'known_positive_mrr_at_10': sum(1 / r['rank'] if r['rank'] else 0 for r in rows) / len(rows),
                           'mean_seconds': sum(r['seconds'] for r in rows) / len(rows)}
        if 'time_violations' in rows[0]:
            summary[method]['time_violations'] = sum(r['time_violations'] for r in rows)
        if method == 'hybrid_semantic_v2':
            summary[method]['semantic_fallbacks'] = sum(r['actual_method'] != 'hybrid_semantic_v2' for r in rows)
    report = {'seed': 2026, 'dataset_count': dataset_count,
              'query_construction': '20 seeded Food.com main dishes (3-8 ingredients, <=45 min); three vocabulary ingredients as query, source duration as budget; source recipe is one known positive. Other relevant recipes are unjudged. Synthetic reconstruction benchmark, not human relevance evaluation.',
              'shortlist': 'API: SQL rule preselection up to 128 then optional encoder rerank; keyword baseline: Jaccard over all eligible main dishes',
              'summary': summary, 'queries': queries, 'per_query': results}
    (ROOT / 'evaluation/results/retrieval_metrics.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == '__main__':
    evaluate()
