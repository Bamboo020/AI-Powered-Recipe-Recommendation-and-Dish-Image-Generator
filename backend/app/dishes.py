"""Dish category -> recipe title matching, one generic rule for every Food-101 category.

There are no paired Food-101/Food.com IDs, so a confirmed category is matched against recipe titles:
the category name ("french_onion_soup") must appear as a phrase in the title ("Famous French Onion Soup").
Every category goes through the same rule; there are no per-dish patterns or exceptions.
"""
import json
import re
import unicodedata
from pathlib import Path

# The 101 Food-101 class names, in the dataset's (alphabetical) order; the CNN labels use the same names.
DISH_CATEGORIES = tuple(json.loads((Path(__file__).resolve().parents[2] / "data_metadata" / "food101_classes.json").read_text(encoding="utf-8")))

# A title is "about" the dish when the phrase is its head: at the end, or followed by a linking word
# ("Pizza with Mushrooms"). It only mentions the dish when the phrase is in parentheses, comes after
# "for" ("Dry Rub for Flank Steak") or is followed by other words ("Hotdog Style", "Pizza Dip"); those rank lower.
LINK_WORDS = r"(?:with|in|on|over|and|or|topped|served|stuffed|filled|a|au|aux|de|di|al|alla|w|recipe|bites?|platter|casserole)"


def is_meal_candidate(recipe):
    """Meal-only discovery heuristic; not an assessment of nutrition or source completeness."""
    text = (recipe.get('title', '')+' '+recipe.get('source_category', '')).lower()
    if re.search(r'\b(cookies?|cakes?|desserts?|candy|candies|frosting|cocktails?|smoothies?|beverages?|chocolate|brownies?|icing|lemonade|milkshakes?)\b', text):
        return False
    category = recipe.get('source_category', '').lower()
    return not re.search(r'\b(sauces?|dressings?|condiments?|marinades?|seasonings?|beverages?)\b', category)


def dish_label(category):
    """'french_onion_soup' -> 'French onion soup'."""
    text = category.replace('_', ' ')
    return text[:1].upper() + text[1:]


def ascii_title(title):
    """Lower case without accents, so 'Crème Brûlée' matches 'creme_brulee'."""
    return unicodedata.normalize('NFKD', str(title)).encode('ascii', 'ignore').decode().lower()


def _stem(word):
    """Singular stem plus the plural ending to allow: 'tacos' -> ('taco', 's'), 'fries' -> ('fr', 'ies')."""
    if word.endswith('ies'):
        return word[:-3], 'ies'
    if word.endswith('s') and not word.endswith(('ss', 'us', 'is')):
        return word[:-1], 's'
    return word, 's'


def _word_pattern(word):
    if word == 'and':
        return r"(?:and|&|n|'n')"
    stem, ending = _stem(word)
    return re.escape(stem) + (r'(?:y|ies)' if ending == 'ies' else r'(?:s|es)?')


def _phrase(category):
    # Words may be joined by spaces, hyphens or nothing ('cup_cakes' -> 'cupcakes').
    return r'\b' + r'[\s-]*'.join(_word_pattern(w) for w in category.split('_')) + r'\b'


def title_like_terms(category):
    """SQL LIKE prefilters, all of which must match: one per content word, vowels as '_' so accented
    titles ('crème') still pass; title_match() then applies the exact phrase rule."""
    terms = []
    for word in category.split('_'):
        if word != 'and':
            stem = _stem(word)[0]
            terms.append('%' + re.sub(r'[aeiou]', '_', stem) + '%')
    return terms


def title_match(title, category):
    """2 = the title is about the dish, 1 = the title only mentions it, 0 = no match."""
    title = ascii_title(title)
    found = None
    for found in re.finditer(_phrase(category), title):
        before = title[:found.start()]
        if re.search(r'\b(for|mock|faux|fake|imitation)\b', before) or before.count('(') > before.count(')') or before.count('"') % 2:
            continue                                     # "Rub for Steak", "Mock Apple Pie", "Rice (Fried Rice)", 'Krispies "Apple Pie"'
        after = re.sub(r'\([^)]*\)', ' ', title[found.end():])           # drop "(pressure cooker)"
        after = re.sub(r"[^a-z' ]", ' ', after).strip()
        after = re.sub(r'^(?:i{1,3}|iv|v|vi{0,3})\b', '', after).strip()  # "Pizza II"
        if not after or re.match(LINK_WORDS + r'\b', after):
            return 2
    return 1 if found else 0
