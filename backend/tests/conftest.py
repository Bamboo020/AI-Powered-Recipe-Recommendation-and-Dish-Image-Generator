import os
from pathlib import Path
import tempfile
test_directory = Path(tempfile.mkdtemp(prefix='recipe-tests-'))
os.environ['RECIPE_DB_PATH'] = str(test_directory / 'test.sqlite3')
os.environ['IMAGE_JOB_DB_PATH'] = str(test_directory / 'image-jobs.sqlite3')
os.environ['IMAGE_PROMPT_CACHE_PATH'] = str(test_directory / 'image-prompts.sqlite3')
for key in ('OPENAI_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_MODEL', 'EMBEDDING_MODEL', 'OLLAMA_EMBED_MODEL', 'OLLAMA_MODEL', 'DIFFUSION_MODEL', 'CNN_CHECKPOINT', 'CNN_LABELS_PATH', 'OLLAMA_VISION_MODEL'):
    os.environ.pop(key, None)
os.environ['PYTHON_DOTENV_DISABLED'] = '1'


import sqlite3
import pytest


@pytest.fixture
def recipe_db(monkeypatch, tmp_path):
    """Point the app at an empty temporary database; call the result with records to index them.

    Call it inside `with TestClient(...)`, after startup seeded the demo fixtures, to replace them.
    """
    from app import main
    from app.recipe_index import replace_all
    monkeypatch.setattr(main, 'DB_PATH', tmp_path / 'recipes.sqlite3')

    def load(records):
        with sqlite3.connect(main.DB_PATH) as connection:
            replace_all(connection, [dict(r) for r in records])
    return load
