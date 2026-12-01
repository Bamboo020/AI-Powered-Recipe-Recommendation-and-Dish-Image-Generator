"""Optional eating focus for /api/recommend: a transparent ingredient-word rerank, not nutrition advice.

Recipe ingredient IDs ("ground_beef", "black_bean", "sweet_potato") are split into words and sorted
into three rough food groups. Seasonings and processed forms ("chicken_broth", "tomato_sauce",
"rice_vinegar", "flour") do not count, and aromatics such as onion and garlic are not counted as
vegetables because they appear in most savory recipes. No quantities or nutrient values are used.
"""
import re

FOCUS_OPTIONS = ('any', 'balanced', 'protein', 'plants')

PROTEIN = {'egg', 'chicken', 'beef', 'pork', 'lamb', 'turkey', 'ham', 'bacon', 'sausage', 'kielbasa', 'chorizo',
           'prosciutto', 'pancetta', 'hamburger', 'brisket', 'meat', 'shrimp', 'fish', 'salmon', 'tuna', 'clam',
           'mussel', 'scallop', 'crabmeat', 'crab', 'anchovy', 'cod', 'tilapia', 'tofu', 'tempeh', 'yogurt',
           'cottage', 'lentil', 'chickpea', 'garbanzo', 'bean', 'edamame'}
VEGETABLES = {'tomato', 'carrot', 'celery', 'mushroom', 'zucchini', 'spinach', 'cucumber', 'avocado', 'corn',
              'broccoli', 'cabbage', 'leek', 'lettuce', 'romaine', 'pumpkin', 'eggplant', 'asparagus', 'cauliflower',
              'artichoke', 'chestnut', 'sprout', 'kale', 'arugula', 'radish', 'beet', 'turnip', 'parsnip', 'okra',
              'watercress', 'squash', 'bamboo', 'capsicum', 'sauerkraut', 'choy', 'pea', 'bean', 'lentil',
              'chickpea', 'garbanzo', 'edamame'}
GRAINS = {'rice', 'pasta', 'noodle', 'spaghetti', 'macaroni', 'bread', 'baguette', 'tortilla', 'couscous', 'quinoa',
          'barley', 'oat', 'oatmeal', 'potato', 'muffin', 'bun', 'pita'}
# Two-word names that the word sets above would misfile.
PAIRS = {('bell', 'pepper'): {'vegetables'}, ('sweet', 'potato'): {'vegetables'}, ('green', 'bean'): {'vegetables'},
         ('bean', 'sprout'): {'vegetables'}, ('corn', 'tortilla'): {'grains'}, ('flour', 'tortilla'): {'grains'}, ('hash', 'brown'): {'grains'}, ('fennel', 'bulb'): {'vegetables'}}
# A word here means the ingredient is a seasoning, liquid or processed product, not the food itself.
NOT_THE_FOOD = {'broth', 'bouillon', 'stock', 'sauce', 'gravy', 'seasoning', 'powder', 'vinegar', 'wine', 'juice',
                'paste', 'ketchup', 'catsup', 'starch', 'flour', 'chip', 'extract', 'oil', 'syrup', 'spice', 'seed',
                'vanilla', 'coffee', 'cream', 'pie', 'pudding', 'crumb', 'cracker', 'flake', 'bit', 'creme'}


def food_groups(ingredient_id):
    words = re.split(r'[_\s-]+', ingredient_id.lower())
    for i in range(len(words) - 1):
        if (words[i], words[i + 1]) in PAIRS:
            return PAIRS[words[i], words[i + 1]]
    if NOT_THE_FOOD & set(words):
        return set()
    groups = set()
    if PROTEIN & set(words):
        groups.add('protein')
    if VEGETABLES & set(words):
        groups.add('vegetables')
    if GRAINS & set(words):
        groups.add('grains')
    return groups


def focus_fit(focus, ingredient_ids):
    """0-1 fit of a recipe's ingredient IDs to the chosen focus; None for 'any'."""
    if focus == 'any':
        return None
    counts = {'protein': 0, 'vegetables': 0, 'grains': 0}
    for ingredient in ingredient_ids:
        for group in food_groups(ingredient):
            counts[group] += 1
    if focus == 'balanced':
        return sum(1 for n in counts.values() if n) / 3
    if focus == 'protein':
        return min(counts['protein'], 2) / 2
    return min(counts['vegetables'], 3) / 3
