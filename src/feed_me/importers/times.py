"""Times and oven temperatures stated in directions ("simmer for twenty minutes", "bake at 350 degrees")."""

import re
from fractions import Fraction

from .amounts import _number

SECONDS = {"second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400}
_RANGE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:to|or|-|–)\s*(\d+(?:\.\d+)?)\s*(?=(?:second|sec|minute|min|hour|hr|day)s?\b)", re.I)
_SKIP_BEFORE = {"every", "each", "per", "within", "than"}


def durations(text: str) -> list[int]:
    """Each time the text states, in seconds, in order.  A range gives its upper end; "every 10 minutes" is a rate, not a time."""
    text = _RANGE.sub(lambda m: m.group(1) + " ", text.lower())
    text = re.sub(r"(\d)(?=[a-z])", r"\1 ", text)
    toks = [t.strip(".,;:()") for t in text.split()]
    out: list[int] = []
    for i, t in enumerate(toks):
        unit = re.sub(r"s$", "", t)
        if unit not in SECONDS:
            continue
        for k in range(min(i, 5), 0, -1):  # the longest number phrase before the unit: "one and a half"
            got = _number(toks[i - k: i + 1])
            if got and got[1] == k:
                if i - k > 0 and toks[i - k - 1] in _SKIP_BEFORE:
                    break
                out.append(int(got[0] * SECONDS[unit]))
                break
    return out


_TEMP = re.compile(r"\b(\d{3})\s*(?:°|º|˚)?\s*(?:degrees?|deg\.?)?\s*(?:°|º|˚)?\s*(f(?:ahrenheit)?|c(?:elsius|entigrade)?)?\b(?!\w)", re.I)
_DEGREE = re.compile(r"(°|º|˚|degrees?|deg\b)", re.I)


def oven_temp_c(text: str) -> int | None:
    """The first oven temperature the text states, in whole degrees Celsius.

    A number is a temperature only when a degree sign or word, or an F or C, goes with it.  With no scale given, 250 and above is
    Fahrenheit and below is Celsius.  Fahrenheit is converted (the original words stay in the step text).
    """
    for m in _TEMP.finditer(text):
        n, scale = int(m.group(1)), (m.group(2) or "").lower()
        if not scale and not _DEGREE.search(m.group(0)):
            continue
        if n < 100 or n > 600:
            continue
        fahrenheit = scale.startswith("f") or (not scale and n >= 250)
        return round((Fraction(n) - 32) * 5 / 9) if fahrenheit else n
    return None
