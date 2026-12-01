"""Does a free-text description steer recommendations? Silver benchmark over the real database.

For 8 Food.com source categories, each described by a plain phrase ("a hearty stew"), 5 seeded recipes of
that category give the query ingredients (two of their vocabulary ingredients). Three variants answer
the same query:
  no_description   ingredients only (the product before the description box)
  filter_only      + description: top 1000 by ingredient rules, keep those whose title/category/tags name
                   a description word, rank by rules (no encoder)
  filter_semantic  the same filter, ranked with DistilRoBERTa similarity (the shipped ranking)
Metrics: category precision@3 = share of the returned top 3 whose source category is the described one
(an empty answer counts 0); answered = share of queries with at least one result; results per query (max 3);
mean ingredient match of the returned top 3; seed hit@10. Categories and tags are part of the text that the
filter and the encoder read, so this measures steering, not human-judged relevance.

    python scripts/evaluate_craving.py      # needs EMBEDDING_MODEL in .env and the imported database
"""
import json
from pathlib import Path
import random
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from fastapi.testclient import TestClient  # noqa: E402
from app import main  # noqa: E402
from app.recipe_index import load_payloads  # noqa: E402

PHRASES = {'Breakfast': 'something for breakfast', 'Stew': 'a hearty stew', 'Curries': 'a spicy curry',
           'Chowders': 'a creamy chowder', 'Savory Pies': 'a savory pie', 'Asian': 'an Asian dish',
           'Mexican': 'Mexican food', 'Steak': 'a steak dinner'}
PER_CATEGORY = 5


def build_queries():
    """The seeded benchmark queries: category, phrase, seed recipe id, two of its vocabulary ingredients."""
    rng = random.Random(2026)
    pickable = {e['id'] for e in main.vocab.public_catalog()['ingredients'] if e['selectable'] and not e['pantry']}
    canon = lambda r: {main.vocab.canonical_id(i['name']) for i in r['ingredient_items']} & pickable
    queries = []
    with sqlite3.connect(main.DB_PATH) as connection:
        for category, phrase in PHRASES.items():
            pool = [rid for (rid,) in connection.execute(
                "SELECT m.recipe_id FROM recipe_meta m JOIN recipes r USING(recipe_id) WHERE m.is_real = 1 AND m.total_minutes BETWEEN 1 AND 120 "
                "AND m.meal_type IN ('main', 'breakfast') AND json_extract(r.payload, '$.source_category') = ? ORDER BY m.recipe_id", (category,))]
            seeds = [r for r in load_payloads(connection, rng.sample(pool, min(60, len(pool)))) if len(canon(r)) >= 2][:PER_CATEGORY]
            for seed in seeds:
                queries.append({'category': category, 'phrase': phrase, 'seed': seed['recipe_id'],
                                'ingredients': rng.sample(sorted(canon(seed)), 2)})
    return queries


def evaluate():
    queries = build_queries()
    categories = {}
    variants = {'no_description': (False, True), 'filter_only': (True, False), 'filter_semantic': (True, True)}
    results = {name: [] for name in variants}
    real_encoder = main.semantic_scores
    with TestClient(main.app) as client, sqlite3.connect(main.DB_PATH) as connection:
        for n, query in enumerate(queries):
            for name, (describe, encode) in variants.items():
                main.semantic_scores = real_encoder if encode else (lambda q, r: None)
                body = {'ingredients': query['ingredients'], 'dataset': 'real', 'meal_type': 'any', 'cuisine': 'any',
                        'max_cooking_time': 120, 'top_k': 10, **({'craving': query['phrase']} if describe else {})}
                started = time.monotonic()
                response = client.post('/api/recommend', json=body)
                response.raise_for_status()
                data = response.json()
                ids = [r['recipe_id'] for r in data['recommendations']]
                for r in data['recommendations']:
                    categories[r['recipe_id']] = r.get('source_category')
                top3 = ids[:3]
                results[name].append({'precision_at_3': sum(categories[i] == query['category'] for i in top3) / max(1, len(top3)),
                                      'results': len(top3), 'ingredient_match': [r['match_factors']['ingredient_match'] for r in data['recommendations'][:3]],
                                      'seed_hit_at_10': query['seed'] in ids, 'seconds': time.monotonic() - started,
                                      'method': data['ranking_method'], 'top3_titles': [r['title'] for r in data['recommendations'][:3]]})
            print(f"{n + 1}/{len(queries)} {query['phrase']:24s} " + "  ".join(f"{k}={results[k][-1]['precision_at_3']:.2f}" for k in variants), flush=True)
    main.semantic_scores = real_encoder
    summary = {name: {'queries': len(rows),
                      'category_precision_at_3': round(sum(r['precision_at_3'] for r in rows) / len(rows), 3),
                      'answered': round(sum(r['results'] > 0 for r in rows) / len(rows), 3),
                      'results_per_query': round(sum(r['results'] for r in rows) / len(rows), 2),
                      'mean_ingredient_match_top3': round(sum(sum(r['ingredient_match']) for r in rows) / max(1, sum(len(r['ingredient_match']) for r in rows)), 3),
                      'seed_hit_at_10': round(sum(r['seed_hit_at_10'] for r in rows) / len(rows), 3),
                      'mean_seconds': round(sum(r['seconds'] for r in rows) / len(rows), 3)} for name, rows in results.items()}
    by_category = {c: {name: round(sum(r['precision_at_3'] for q, r in zip(queries, rows) if q['category'] == c) /
                                   max(1, sum(q['category'] == c for q in queries)), 3) for name, rows in results.items()} for c in PHRASES}
    report = {'seed': 2026, 'encoder': main.os.getenv('EMBEDDING_MODEL'), 'design': __doc__.strip(), 'summary': summary,
              'precision_at_3_by_category': by_category, 'queries': queries, 'per_query': results}
    (ROOT / 'evaluation/results/craving_metrics.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({'summary': summary, 'by_category': by_category}, indent=2))


if __name__ == '__main__':
    evaluate()
