"""Reader for Meal-Master recipe files (the format AnyMeal imports and exports).

Meal-Master is plain text in fixed columns.  A recipe sits between a header line (``MMMMM-----`` or ``-----`` containing
"Meal-Master") and a terminator (``MMMMM`` or ``-----``)::

          Title: Crockpot Turkey Meatballs
     Categories: Poultry, Crockpot
          Yield: 30 Servings

         10 oz Apple jelly           1 tb Vinegar            <- amount (7 columns), unit (2), text; a second column starts at 41
                -  and stirred                                <- a continuation of the ingredient above
    MMMMM-----------FILLING-----------                         <- an ingredient (or instruction) section
      Instructions, indented two spaces and wrapped at 70.

The rules follow AnyMeal's own lexer (``anymeal/mealmaster.ll``), including that the first line that is not an ingredient starts the
instructions.  The file is bytes of a Windows code page, often with stray control characters.
"""

import re
from collections.abc import Iterable, Iterator
from fractions import Fraction
from pathlib import Path

from .amounts import Qty, exact, singular, split_amount
from .lexicon import clean
from .source import SourceIngredient, SourceRecipe

UNITS = {"x": "each", "ea": "each", "sm": "each", "md": "each", "lg": "each", "cn": "can", "pk": "package", "pn": "pinch",
         "dr": "drop", "ds": "dash", "ct": "carton", "bn": "bunch", "sl": "slice", "t": "tsp", "ts": "tsp", "T": "tbsp",
         "tb": "tbsp", "fl": "fl_oz", "c": "cup", "pt": "pint", "qt": "quart", "ga": "gallon", "oz": "oz", "lb": "lb",
         "ml": "ml", "cb": "cb", "cl": "cl", "dl": "dl", "l": "l", "mg": "mg", "cg": "cg", "dg": "dg", "g": "g", "kg": "kg"}
CONVERT = {"gallon": ("quart", Fraction(4)), "cl": ("ml", Fraction(10)), "dl": ("ml", Fraction(100)),
           "mg": ("g", Fraction(1, 1000)), "cg": ("g", Fraction(1, 100)), "dg": ("g", Fraction(1, 10)), "cb": ("ml", Fraction(1))}
SIZE_WORDS = {"sm": "small", "md": "medium", "lg": "large"}

_START = re.compile(r"^(?:MMMMM|-----)[^\r\n]*meal-master", re.I)
_END = re.compile(r"^(?:MMMMM|-----) *$")
_SECTION = re.compile(r"^(?:MMMMM|-----)-+ *(.*?) *-* *$")
_AMOUNT = re.compile(r"^ *(?:(\d+) +(\d+)/(\d+)|(\d+)/(\d+)|(\d+)|(\d*\.\d*)|)$")
_BOUNDARY = 41  # the second ingredient column starts here


def decode(raw: bytes) -> str:
    """Bytes to text: the Windows code page, falling back to Latin-1; control characters other than tab are dropped."""
    try:
        text = raw.decode("cp1252")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)


def read_lines(path: str | Path) -> Iterator[str]:
    with open(path, "rb") as f:
        for raw in f:
            yield decode(raw.rstrip(b"\r\n"))


def split_records(lines: Iterable[str]) -> Iterator[list[str]]:
    """The lines of each recipe, from its header line to its terminator.  Text between recipes is ignored."""
    cur: list[str] | None = None
    for line in lines:
        if cur is None:
            if _START.match(line):
                cur = [line]
        elif _START.match(line):  # a header where a terminator should be: the previous recipe was cut short
            yield cur
            cur = [line]
        elif _END.match(line):
            yield cur
            cur = None
        else:
            cur.append(line)
    if cur:
        yield cur


def _amount(field: str) -> Fraction | None:
    m = _AMOUNT.match(field)
    if not m or not field.strip():
        return None
    if m.group(1):
        return int(m.group(1)) + Fraction(int(m.group(2)), int(m.group(3))) if int(m.group(3)) else None
    if m.group(4):
        return Fraction(int(m.group(4)), int(m.group(5))) if int(m.group(5)) else None
    if m.group(6):
        return Fraction(int(m.group(6)))
    return Fraction(m.group(7)) if m.group(7) not in (".", "") else None


def _unit(field: str) -> str | None:
    """The unit code of a two-column field, or ``None`` when it is not one."""
    f = field.strip()
    if f == "":
        return ""
    if f in UNITS:
        return f
    return f.lower() if f.lower() in UNITS and f != "T" else None


def parse_ingredient(line: str) -> tuple[Fraction | None, str, str] | None:
    """``(amount, unit code, text)`` of one fixed-column ingredient line, or ``None`` if the line is not one."""
    if len(line) < 12 or line[7] != " " or line[10] != " ":
        return None
    amount_field, unit_field = line[:7], line[8:10]
    if not _AMOUNT.match(amount_field):
        return None
    unit = _unit(unit_field)
    if unit is None:
        return None
    text = line[11:].strip()
    if not text:
        return None
    return _amount(amount_field), unit, text


def _qty(amount: Fraction | None, unit: str) -> Qty | None:
    if amount is None and unit == "":
        return None
    unit_name = UNITS.get(unit) or UNITS.get(unit.lower()) or ("each" if unit == "" else unit)
    v = amount if amount is not None else Fraction(1)
    if unit_name in CONVERT:
        unit_name, factor = CONVERT[unit_name]
        v = v * factor
    return Qty(v, unit_name, approx=amount is None or not exact(v))


_DANGLING = re.compile(r"(?:\b(?:and|or|with|very|the|of|in|to|into|at|a|an|then|if|but)|[,;&])\s*$", re.I)
_BANNER = re.compile(r"^[=*~#:_-]{2,}\s*([^=*~#:_-].*?)\s*[=*~#:_-]{2,}$")
_LOOSE = re.compile(r"^ {0,10}(\d+ +\d+/\d+|\d+/\d+|\d*\.\d+|\d+) +([A-Za-z]{1,2}) +(\S.*)$")


def parse_loose(line: str) -> tuple[Fraction | None, str, str] | None:
    """An ingredient line whose amount column is a little wider than the format says (some exporters do this)."""
    m = _LOOSE.match(line)
    if not m or _unit(m.group(2)) in (None, ""):
        return None
    amount = _amount(" ".join(m.group(1).split()).rjust(7))
    return (amount, m.group(2), m.group(3).strip()) if amount is not None else None


class _Ingredients:
    """Collects the ingredient part of a recipe: two columns, continuation lines and sections."""

    def __init__(self):
        self.items: list[SourceIngredient] = []
        self.group: str | None = None
        self.last: list[SourceIngredient | None] = [None, None]  # the last ingredient of each column

    def add(self, line: str) -> bool:
        """Take ``line`` if it is part of the ingredients."""
        if not line.strip():
            return True
        if (m := _SECTION.match(line)) and line.startswith(("MMMMM-", "-----")):
            self.group = clean(m.group(1)).title() or None
            return True
        if (m := re.match(r"^ {11}(\S.*?)-{3,} *$", line)) and not line.startswith(" " * 11 + "-"):  # "MARINADE-----"
            self.group = clean(m.group(1)).title() or None
            return True
        if line.startswith(" " * 11 + "-") and self.last[0] is not None:
            self._continue(0, line[12:_BOUNDARY if len(line) > _BOUNDARY else None])
            if len(line) > _BOUNDARY + 12 and line[_BOUNDARY: _BOUNDARY + 12] == " " * 11 + "-" and self.last[1] is not None:
                self._continue(1, line[_BOUNDARY + 12:])
            return True
        if re.match(r"^\s*~-{3,}", line):  # a ruler between the header and the ingredients
            return True
        left = parse_ingredient(line[:_BOUNDARY].ljust(12)) or parse_loose(line)
        if left is not None and left[0] is None and left[1] == "" and (m := _BANNER.match(left[2])):
            self.group = clean(m.group(1)).title()  # "=== CRUST ===": a section header written as a line of text
            return True
        if left is None:
            if line.startswith(" " * 11) and not self.items:
                left = (None, "", line.strip())  # an unmeasured ingredient, text only
            else:
                return False
        if left[0] is None and left[1] == "" and self._is_continuation(left[2]):
            self._continue(0, left[2].lstrip(";, "))
            return True
        self._new(0, left)
        if len(line) > _BOUNDARY and line[_BOUNDARY:].strip():
            right = parse_ingredient(line[_BOUNDARY:].ljust(12))
            if right is not None:
                self._new(1, right)
        return True

    def _is_continuation(self, text: str) -> bool:
        """A line with no amount that goes on from the ingredient above: it starts with ``;`` or ``,``, or the line above ends in
        a word that cannot end an ingredient ("thawed and")."""
        prev = self.last[0]
        if prev is None or prev is not self.items[-1]:
            return False
        return bool(re.match(r"^[;,]", text) or _DANGLING.search(prev.text))

    def _new(self, column: int, parsed) -> None:
        amount, unit, text = parsed
        qty = _qty(amount, unit)
        raw = clean(f"{self._amount_text(amount, unit)} {text}")
        ing = SourceIngredient(raw=raw, text=clean(text), qty=qty, group=self.group)
        if unit in SIZE_WORDS:
            ing.text = f"{SIZE_WORDS[unit]} {ing.text}"
        self.items.append(ing)
        self.last[column] = ing

    @staticmethod
    def _amount_text(amount: Fraction | None, unit: str) -> str:
        if amount is None:
            return ""
        n, d = amount.numerator, amount.denominator
        whole, part = divmod(n, d)
        a = (f"{whole} " if whole else "") + (f"{part}/{d}" if part else "")
        return f"{a.strip()} {unit}".strip()

    def _continue(self, column: int, text: str) -> None:
        ing = self.last[column]
        ing.text = clean(f"{ing.text} {text.strip()}")
        ing.raw = clean(f"{ing.raw} {text.strip()}")


def _paragraphs(lines: list[str]) -> str:
    """Wrapped instruction lines to paragraphs (AnyMeal's rules): blank lines separate paragraphs, a leading ``:`` or extra
    indentation starts a new line, and ``~---`` rulers are dropped."""
    out: list[str] = []
    cur: str | None = None
    for line in lines:
        line = line.rstrip()
        if line.startswith("  "):
            line = line[2:]
        elif line.startswith(" "):
            line = line[1:]
        if re.match(r"^~-*\s*$", line.strip()):
            continue
        line = re.sub(r"^~-+\s*", "", line.strip()) if line.strip().startswith("~-") else line
        if not line.strip():
            if cur is not None:
                out.append(cur)
                cur = None
            if out and out[-1] != "":
                out.append("")
            continue
        newline = line.startswith(":") or line.startswith(" ") or re.match(r"^\s*(?:\d+[.)]|[-*•])\s", line)
        if line.startswith(":"):
            line = line[1:]
        line = clean(line)
        if cur is None:
            cur = line
        elif newline:
            out.append(cur)
            cur = line
        else:
            cur = f"{cur} {line}"
    if cur is not None:
        out.append(cur)
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out)


_HEADER = re.compile(r"^ *(Title|Categories|Yield|Servings): *(.*?) *$")
_PEOPLE = re.compile(r"^\s*(?:Recipe by|Submitted by|Posted by)\s*:\s*(.+?)\s*$", re.I)
_SOURCE = re.compile(r"^\s*(?:Source|From|Adapted from|Recipe from|Cookbook)\s*:\s*(.+?)\s*$", re.I)
_SERVING_WORDS = {"serving", "servings", "portion", "portions", "person", "persons", "people", "serve", "serves", "svg", "svgs"}


def _yield(text: str) -> Qty | None:
    """``"30 Servings"`` is 30 portions; ``"2 loaves"`` is 2 loaf; a bare number is portions."""
    text = clean(text)
    if not text:
        return None
    qty, rest = split_amount(text)
    if qty is None or qty.v == 0:
        return None
    word = re.sub(r"[^a-z]+", "", rest.split()[0].lower()) if rest.split() else ""
    if qty.u == "each":
        if not word or word in _SERVING_WORDS:
            return Qty(qty.v, "portion", qty.approx)
        return Qty(qty.v, singular(word) if re.fullmatch(r"[a-z]+", singular(word)) else "each", qty.approx)
    return qty


def parse_recipe(lines: list[str], position: int = 0) -> SourceRecipe | None:
    """One recipe from its lines (header to terminator), or ``None`` if it has no title."""
    head = lines[0]
    fields: dict[str, str] = {}
    i = 1
    while i < len(lines):
        m = _HEADER.match(lines[i])
        if m:
            fields[m.group(1)] = m.group(2)
        elif lines[i].strip() and fields:
            break
        elif lines[i].strip() and not fields:
            pass
        i += 1
        if "Yield" in fields or "Servings" in fields:
            break
    title = clean(fields.get("Title", ""))
    if not title:
        return None
    ing = _Ingredients()
    body: list[str] = []
    while i < len(lines):
        if not ing.add(lines[i]):
            break
        i += 1
    body = lines[i:]
    directions = _paragraphs(body)
    cats = fields.get("Categories", "")
    pro = "pro-exchange" in head.lower()
    categories = [clean(c) for c in (cats.split() if pro and "," not in cats else re.split(r"\s*,\s*", cats)) if clean(c)]
    people, sources = [], []
    for line in body:
        for rx, into in ((_PEOPLE, people), (_SOURCE, sources)):
            if (m := rx.match(line)) and not re.search(r"[@!]", m.group(1)):
                who = clean(m.group(1)).rstrip(".")
                if 2 < len(who) < 120:
                    into.append(who)
    r = SourceRecipe("anymeal", "", title, ing.items, directions, _yield(fields.get("Yield") or fields.get("Servings") or ""),
                     collection="AnyMeal", categories=categories, people=people[:1],
                     source_name=sources[0] if sources else None)
    r.key = recipe_key(r)
    return r


def recipe_key(r: SourceRecipe) -> str:
    """Identity of a Meal-Master recipe, which has no ID of its own.  Case, punctuation and spacing do not make a different
    recipe, nor does the order of ingredients: the same recipe posted to many newsletters is one recipe."""
    import hashlib

    def squash(s: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", s.lower())

    parts = [squash(r.title), "|".join(sorted(squash(i.text) for i in r.ingredients)), squash(r.directions)]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:32]


def parse(lines: Iterable[str]) -> Iterator[SourceRecipe]:
    """Every recipe in a Meal-Master file, as :class:`SourceRecipe`."""
    for n, rec in enumerate(split_records(lines)):
        r = parse_recipe(rec, n)
        if r is not None:
            yield r


def parse_file(path: str | Path) -> Iterator[SourceRecipe]:
    return parse(read_lines(path))
