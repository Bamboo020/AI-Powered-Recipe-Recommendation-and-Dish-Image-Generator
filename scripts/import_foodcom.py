"""Import a provenance-preserving prepared JSONL into the application SQLite DB."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from app.main import DB_PATH, normalize
from app.recipe_index import ensure_schema, upsert_many


def import_records(path,db):
    inserted=0
    records=[]
    with sqlite3.connect(db) as connection:
        ensure_schema(connection)
        for line in path.open(encoding='utf-8'):
            record=json.loads(line)
            if not record['recipe_id'].startswith('foodcom-') or not record['steps'] or not record['ingredient_items'] or not isinstance(record['total_minutes'],int) or record['total_minutes']<=0:
                raise ValueError('Invalid real recipe record')
            for item in record['ingredient_items']:
                item['source_name']=item['name']
                if item['name'].strip().lower() == 'rice':
                    item['name']='rice_unspecified'
                    if 'rice_state_unspecified' not in record['data_quality_flags']: record['data_quality_flags'].append('rice_state_unspecified')
                else:
                    item['name']=normalize(item['name'])
            record['data_quality_flags']=[f for f in record['data_quality_flags'] if f!='ingredients_not_normalized']+['limited_alias_normalization']
            records.append(record)
            inserted+=1
        # Payload and search-index rows are written together so they never drift apart.
        upsert_many(connection,records)
    print(json.dumps({'imported':inserted,'database':str(db),'source':str(path)}))
    return inserted

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--input',type=Path,default=ROOT/'data/processed/foodcom_starter.jsonl');parser.add_argument('--db',type=Path,default=DB_PATH);args=parser.parse_args();import_records(args.input,args.db)
