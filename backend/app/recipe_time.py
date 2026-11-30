"""Correct source cooking times that contradict the recipe's own steps.

Some Food.com authors filled in only a prep time, so a casserole whose steps say "bake for 1 hour" is
listed as 1 minute. The longest single duration written in the steps is a lower bound on the total
time; when it is longer than the source total, it replaces it. The source value is kept in
'source_total_minutes' and the record is flagged, so the change stays visible and reversible.

Conservative on purpose: ranges count at their low end ("30-45 minutes" -> 30), step durations are
not added together, intervals and limits ("every 10 minutes", "up to 8 hours", "within 1 hour") and
days or weeks (usually storage notes) are ignored.
"""
import re

WORD_NUMBERS = {'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7,
                'eight': 8, 'nine': 9, 'ten': 10, 'twelve': 12, 'fifteen': 15, 'twenty': 20, 'thirty': 30,
                'forty': 40, 'forty-five': 45, 'sixty': 60}
_NUMBER = r"(?:\d+(?:\.\d+)?(?:\s+\d/\d)?|\d/\d|" + "|".join(sorted(WORD_NUMBERS, key=len, reverse=True)) + r")"
# "1 hour and 15 minutes" / "1 hr 15 min" is one duration.
_MORE = r"(?:\s+(?:more|additional|extra|full))?"          # "one more minute", "1 full hour"
_HOURS_AND_MINUTES = re.compile(r"\b(" + _NUMBER + r")" + _MORE + r"[\s-]*(?:hours?|hrs?)\.?(?:\s*(?:and|&)?\s*(" + _NUMBER + r")[\s-]*(?:minutes?|mins?)\b)?", re.I)
_MINUTES = re.compile(r"\b(" + _NUMBER + r")(?:\s*(?:-|to)\s*" + _NUMBER + r")?" + _MORE + r"[\s-]*(?:minutes?|mins?)\b", re.I)
_HALF_HOUR = re.compile(r"\bhalf(?:\s+an?)?\s+hour\b", re.I)
_NOT_A_DURATION = re.compile(r"\b(?:every|up\s+to|within|no\s+more\s+than|at\s+most|ahead|after)\s+(?:about\s+|another\s+)?$", re.I)
TIME_FLAG = "total_time_from_steps"


def _value(text):
    text = text.lower().strip()
    if text in WORD_NUMBERS:
        return WORD_NUMBERS[text]
    whole, _, fraction = text.partition(' ')
    if '/' in whole:
        whole, fraction = '0', whole
    value = float(whole)
    if fraction:
        top, bottom = fraction.split('/')
        value += int(top) / int(bottom) if int(bottom) else 0
    return value


def _counts(text, start):
    """False for intervals and limits: 'every 10 minutes', 'up to 8 hours'."""
    return not _NOT_A_DURATION.search(text[max(0, start - 25):start])


def step_minutes(steps):
    """Longest single duration written in the steps, in minutes, or None if none is written."""
    longest = 0
    for step in steps or ():
        text = str(step)
        hour_spans = []
        for match in _HOURS_AND_MINUTES.finditer(text):
            # Ranges such as "8-10 hours": the regex sees "10 hours"; take the low end before the dash.
            low = re.search(r"(" + _NUMBER + r")\s*(?:-|to)\s*$", text[max(0, match.start() - 12):match.start()], re.I)
            hours = _value(low.group(1)) if low else _value(match.group(1))
            start = match.start() - (len(low.group(0)) if low else 0)
            hour_spans.append((start, match.end()))
            if re.search(r"\bhalf\s+$", text[max(0, start - 6):start], re.I):
                continue                                  # "half an hour" is counted below
            if _counts(text, start):
                longest = max(longest, hours * 60 + (_value(match.group(2)) if match.group(2) else 0))
        for match in _MINUTES.finditer(text):
            if any(a <= match.start() < b for a, b in hour_spans) or not _counts(text, match.start()):
                continue
            longest = max(longest, _value(match.group(1)))
        for match in _HALF_HOUR.finditer(text):
            if _counts(text, match.start()):
                longest = max(longest, 30)
    return round(longest) or None


def apply_step_time(recipe):
    """Raise total_minutes to the step lower bound when the source total is shorter. Idempotent."""
    source = recipe.get('source_total_minutes', recipe.get('total_minutes'))
    estimate = step_minutes(recipe.get('steps'))
    flags = [f for f in recipe.get('data_quality_flags', []) if f != TIME_FLAG]
    if source and estimate and estimate > source:
        recipe['source_total_minutes'] = source
        recipe['total_minutes'] = estimate
        recipe['data_quality_flags'] = flags + [TIME_FLAG]
    elif 'source_total_minutes' in recipe:
        recipe['total_minutes'] = recipe.pop('source_total_minutes')
        recipe['data_quality_flags'] = flags
    return recipe
