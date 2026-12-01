"""Same seed, same dishes: how sd-turbo's step count and the prompt's style words change the picture.

Loads the image model the app uses (DIFFUSION_MODEL, e.g. models/diffusion/pantry-studio-diffusion) and the
cached LLM descriptions. Writes evaluation/diffusion_settings/grid.png (rows = dish x style, columns = steps)
and timings.json. Stop the backend first if the GPU is small.

    python scripts/compare_diffusion_settings.py
"""
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import app.main  # noqa: E402,F401  (loads .env)
from app.ai import services  # noqa: E402
import torch  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

DISHES = ['foodcom-386529', 'foodcom-110851', 'foodcom-102741']        # Chinese eggs and tomatoes, Pad Thai, tiramisu
STYLES = {'current': services.DEFAULT_IMAGE_STYLE,
          'studio': 'Professional food photography, soft window light, shallow depth of field, high detail, clean table.'}
STEPS = [1, 2, 3, 4]
SEED = 7


def main():
    out = ROOT / 'evaluation/diffusion_settings'
    out.mkdir(parents=True, exist_ok=True)
    pipe = services.diffusion()
    db = sqlite3.connect(ROOT / 'recipes.sqlite3')
    rows, timings = [], {}
    for rid in DISHES:
        recipe = json.loads(db.execute('SELECT payload FROM recipes WHERE recipe_id = ?', (rid,)).fetchone()[0])
        description, _ = services.describe_dish_for_image(recipe)
        for style_name, style in STYLES.items():
            os.environ['DIFFUSION_STYLE'] = style
            prompt = services.image_prompt(recipe, description)
            images = []
            for steps in STEPS:
                generator = torch.Generator(device=os.getenv('AI_DEVICE', 'cpu')).manual_seed(SEED)
                torch.cuda.synchronize() if torch.cuda.is_available() else None
                started = time.monotonic()
                image = pipe(prompt=prompt, num_inference_steps=steps, guidance_scale=0.0, height=512, width=512, generator=generator).images[0]
                torch.cuda.synchronize() if torch.cuda.is_available() else None
                timings.setdefault(f'{steps} steps', []).append(round(time.monotonic() - started, 3))
                images.append(image)
            rows.append((f"{recipe['title'][:40]} | style: {style_name}", images))
            print(rid, style_name, 'done', flush=True)
    os.environ.pop('DIFFUSION_STYLE', None)
    cell, strip = 256, 26
    grid = Image.new('RGB', (cell * len(STEPS), (cell + strip) * len(rows) + strip), 'white')
    draw = ImageDraw.Draw(grid)
    font = ImageFont.load_default()
    for c, steps in enumerate(STEPS):
        draw.text((c * cell + 6, 6), f'{steps} step{"s" if steps > 1 else ""}', fill='black', font=font)
    for r, (label, images) in enumerate(rows):
        y = strip + r * (cell + strip)
        draw.text((6, y + 7), label, fill='black', font=font)
        for c, image in enumerate(images):
            grid.paste(image.resize((cell, cell)), (c * cell, y + strip))
    grid.save(out / 'grid.png')
    summary = {k: round(sum(v[1:]) / max(1, len(v) - 1), 3) for k, v in timings.items()}   # first call includes warm-up
    (out / 'timings.json').write_text(json.dumps({'seed': SEED, 'styles': STYLES, 'mean_seconds_per_image': summary,
                                                  'model': services.diffusion_model_info()}, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
