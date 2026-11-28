"""Reading quantities out of recipe prose: "one and one half cupfuls of", "1 1/2 cups", "¼ c", "a pinch of".

Old and new cookbooks write amounts in many ways.  :func:`split_amount` reads a leading amount off a line and returns it with the
rest of the line.  Anything it cannot read comes back as ``None`` with the line untouched, so the caller decides what an
unmeasured ingredient means.  Nothing here guesses silently: a result that was rounded, a range reduced to its first end, or a
modifier ("scant") dropped is flagged ``approx`` so the importer keeps the original words.
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

UNICODE_FRACTIONS = {"¼": "1/4", "½": "1/2", "¾": "3/4", "⅓": "1/3", "⅔": "2/3", "⅕": "1/5", "⅖": "2/5", "⅗": "3/5", "⅘": "4/5",
                     "⅙": "1/6", "⅚": "5/6", "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8"}

WORD_NUMBERS = {w: n for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen "
    "nineteen twenty".split())}
WORD_NUMBERS.update({"thirty": 30, "forty": 40, "fifty": 50, "dozen": 12})
FRACTION_WORDS = {"half": Fraction(1, 2), "halves": Fraction(1, 2), "third": Fraction(1, 3), "thirds": Fraction(1, 3),
                  "quarter": Fraction(1, 4), "quarters": Fraction(1, 4), "fourth": Fraction(1, 4), "fourths": Fraction(1, 4),
                  "eighth": Fraction(1, 8), "eighths": Fraction(1, 8)}
FILLER = {"of", "a", "an", "the"}
MODIFIERS = {"scant", "heaping", "heaped", "rounded", "level", "generous", "good", "full", "about", "approximately", "nearly",
             "slightly", "large", "small", "medium"}

# Written unit -> (unit word of the unit table, factor).  A factor converts exactly into a unit the table knows.
_VOLUME = {
    "cup": ("cup", 1), "cupful": ("cup", 1), "c": ("cup", 1),
    "tablespoon": ("tbsp", 1), "tablespoonful": ("tbsp", 1), "tbsp": ("tbsp", 1), "tbs": ("tbsp", 1), "tbl": ("tbsp", 1),
    "tb": ("tbsp", 1), "tablesp": ("tbsp", 1),
    "teaspoon": ("tsp", 1), "teaspoonful": ("tsp", 1), "tsp": ("tsp", 1), "ts": ("tsp", 1), "teasp": ("tsp", 1),
    "pint": ("pint", 1), "pt": ("pint", 1), "quart": ("quart", 1), "qt": ("quart", 1), "gallon": ("quart", 4), "gal": ("quart", 4),
    "ga": ("quart", 4), "gill": ("fl_oz", 4), "fl": ("fl_oz", 1), "ml": ("ml", 1), "milliliter": ("ml", 1),
    "millilitre": ("ml", 1), "cl": ("ml", 10), "dl": ("ml", 100), "l": ("l", 1), "liter": ("l", 1), "litre": ("l", 1),
    "wineglass": ("fl_oz", 2), "wineglassful": ("fl_oz", 2), "teacup": ("cup", 1), "teacupful": ("cup", 1),
}
_MASS = {
    "pound": ("lb", 1), "lb": ("lb", 1), "ounce": ("oz", 1), "oz": ("oz", 1), "g": ("g", 1), "gram": ("g", 1), "gramme": ("g", 1),
    "kg": ("kg", 1), "kilo": ("kg", 1), "kilogram": ("kg", 1),
}
_COUNT = {"clove", "pinch", "dash", "can", "slice", "piece", "bunch", "head", "stick", "package", "packet", "sprig", "bag",
          "stalk", "pat", "drop", "handful", "bottle", "jar", "box", "bulb", "sheet", "ear", "fillet", "knob", "cube", "strip",
          "leaf", "rib", "loaf", "tin", "carton", "slab", "lump", "sliver", "wedge", "square", "inch"}
_ALIASES = {"pkg": "package", "pk": "package", "pn": "pinch", "ds": "dash", "dr": "drop", "bn": "bunch", "sl": "slice",
            "cn": "can", "ct": "carton", "pc": "piece", "pcs": "piece", "leaves": "leaf", "loaves": "loaf", "lbs": "lb",
            "ozs": "oz", "cups": "cup", "tins": "tin"}


def singular(w: str) -> str:
    w = _ALIASES.get(w, w)
    if w in _VOLUME or w in _MASS or w in _COUNT:
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("ches") or w.endswith("shes"):
        return w[:-2]
    if w.endswith("s") and not w.endswith("ss") and len(w) > 2:
        return w[:-1]
    return w


@dataclass
class Qty:
    v: Fraction
    u: str  # a unit word: from the unit table, or a count word ("each", "clove", "to_taste", ...)
    approx: bool = False  # something was rounded, reduced or dropped, so the written words are worth keeping

    def as_dict(self) -> dict:
        return {"v": decimal(self.v), "u": self.u}


def decimal(f: Fraction, places: int = 3) -> str:
    """A normalized decimal string for a non-negative fraction: exact when the denominator allows, else rounded."""
    d = Decimal(f.numerator) / Decimal(f.denominator)
    q = d.quantize(Decimal(1).scaleb(-places))
    s = format(q.normalize(), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def exact(f: Fraction) -> bool:
    """Whether :func:`decimal` writes ``f`` without rounding."""
    return Fraction(decimal(f)) == f


def unit_of(word: str) -> tuple[str, int] | None:
    """``(unit, factor)`` when ``word`` is a written unit: a unit-table word or a count word."""
    if word.rstrip(".") == "T":
        return "tbsp", 1
    if word.rstrip(".") == "t":
        return "tsp", 1
    w = word.lower().rstrip(".").replace("-", "")  # "table-spoonfuls"
    for table in (_VOLUME, _MASS):
        if w in table:
            return table[w]
        s = singular(w)
        if s in table:
            return table[s]
    s = singular(w)
    if s in _COUNT:
        return s, 1
    return None


def _tokens(text: str) -> list[str]:
    for k, v in UNICODE_FRACTIONS.items():
        text = text.replace(k, f" {v} ")
    text = re.sub(r"(\d)-(\d+/\d+)", r"\1 \2", text)  # 1-1/2
    text = re.sub(r"(?<=\d)(?=[a-zA-Z])", " ", text)  # 2cups, 250g
    return text.split()


_INT = re.compile(r"^\d+$")
_DEC = re.compile(r"^(?:\d+\.\d*|\.\d+)$")
_FRAC = re.compile(r"^(\d+)/(\d+)$")
_RANGE = re.compile(r"^(\d+(?:\.\d+)?)(?:-|–|—)(\d+(?:\.\d+)?)$")


def _number(tokens: list[str]) -> tuple[Fraction, int, bool] | None:
    """Read a number off the front of ``tokens``: ``(value, tokens used, approx)``."""
    acc = Fraction(0)
    cur: Fraction | None = None
    i, approx, seen = 0, False, False  # ``seen``: a part has been added to ``acc`` after "and"
    while i < len(tokens):
        t = tokens[i].lower().strip(",")
        if _RANGE.match(t):  # 2-3: take the first end
            if cur is not None:
                break
            cur = Fraction(_RANGE.match(t).group(1))
            approx = True
        elif _INT.match(t) or _DEC.match(t):
            if cur is not None:
                break
            cur = Fraction(t)
        elif m := _FRAC.match(t):
            if int(m.group(2)) == 0:
                break
            f = Fraction(int(m.group(1)), int(m.group(2)))
            if cur is not None and cur.denominator == 1 and acc == 0 and i > 0 and _INT.match(tokens[i - 1]):
                cur += f  # 1 1/2
            elif cur is None:
                cur = f
            else:
                break
        elif t in WORD_NUMBERS and t != "dozen":
            if cur is not None:
                break
            cur = Fraction(WORD_NUMBERS[t])
        elif t in ("a", "an") and (cur is None) and _a_is_number(tokens, i):
            cur = Fraction(1)
        elif t in FRACTION_WORDS:
            f = FRACTION_WORDS[t]
            cur = (cur if cur is not None else Fraction(1)) * f
            i += 1
            while i < len(tokens) and tokens[i].lower() in FILLER:
                i += 1  # "half a cupful", "a quarter of a pound"
            return acc + cur, i, approx
        elif t == "and" and cur is not None and i + 1 < len(tokens):
            nxt = tokens[i + 1].lower()
            if nxt in WORD_NUMBERS or nxt in ("a", "an") or _INT.match(nxt) or _FRAC.match(nxt) or nxt in FRACTION_WORDS:
                acc += cur
                cur = None
                seen = True
            else:
                break
        else:
            break
        i += 1
        if cur is not None and not seen and i < len(tokens) and tokens[i].lower() in ("to", "or") and i + 1 < len(tokens) \
                and (_INT.match(tokens[i + 1]) or tokens[i + 1].lower() in WORD_NUMBERS):
            i += 2  # "2 to 3": first end
            approx = True
    total = acc + (cur if cur is not None else 0)
    if cur is None and acc == 0:
        return None
    return total, i, approx


def _a_is_number(tokens: list[str], i: int) -> bool:
    """"a pound", "a quarter", "an egg" count as one.  "a little", "a few", "a bit" do not."""
    nxt = tokens[i + 1].lower().rstrip(",") if i + 1 < len(tokens) else ""
    return nxt not in ("little", "few", "bit", "dash-of", "touch", "sprinkle", "squeeze", "drop-of", "") or nxt == "dash"


_VAGUE = re.compile(r"^(?:(?:a|an)\s+)?(?:little|few|bit|touch|sprinkle|sprinkling|squeeze|some|several|plenty|enough)"
                    r"(?:\s+of)?\s+|^to\s+taste\b", re.I)


def _more_mass(rest: list[str]) -> tuple[Fraction, list[str]] | None:
    got = _number(rest) if rest else None
    if got is None or got[1] >= len(rest) or (unit_of(rest[got[1]]) or ("", 0))[0] != "oz":
        return None
    return got[0], rest[got[1] + 1:]


def split_amount(line: str) -> tuple[Qty | None, str]:
    """``("2 cups flour")`` gives ``(Qty(2, "cup"), "flour")``.  No readable amount gives ``(None, line)``."""
    line = line.strip()
    toks = _tokens(line)
    got = _number(toks) if toks else None
    if got is None:
        m = _VAGUE.match(line)
        if m:
            return Qty(Fraction(1), "to_taste", True), line[m.end():].strip() or line
        return None, line
    v, used, approx = got
    rest = toks[used:]
    note = ""
    if rest and rest[0].startswith("("):  # 1 (14 oz) can tomatoes
        j = next((k for k, t in enumerate(rest) if t.endswith(")")), None)
        if j is not None:
            note, rest = " ".join(rest[: j + 1]), rest[j + 1:]
            approx = True
    while rest and rest[0].lower() in MODIFIERS and rest[0].lower() not in ("large", "small", "medium"):
        rest = rest[1:]
        approx = True
    if rest and rest[0].lower() == "dozen":
        v, rest = v * 12, rest[1:]
    unit = unit_of(rest[0]) if rest else None
    if unit is not None and len(rest) < 2 and len(rest[0]) == 1:
        unit = None  # a lone letter at the end is not a unit
    if unit is not None:
        u, factor = unit
        rest = rest[1:]
        if rest and rest[0].lower() == "of":
            rest = rest[1:]
        v = v * factor
        if u == "lb" and (more := _more_mass(rest)):  # 1 pound 2 ounces
            v, u, rest = v * 16 + more[0], "oz", more[1]
    else:
        u = "each"
    text = " ".join(rest)
    if note:
        text = f"{text} {note}".strip()
    if not exact(v):
        approx = True
    return Qty(v, u, approx), text
