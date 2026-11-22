"""A plain-text form of a catalog entry, for editing in ``$EDITOR`` during review.

::

    slug: miso-glazed-eggplant
    name: Miso-glazed eggplant
    description: Sweet, salty and soft.
    course: main
    portions: 4
    difficulty: 2
    cuisine: japanese
    style: vegan, quick
    equipment: skillet, chef-knife

    ingredients:   (quantity | unit | ingredient | note)
      400 | g | Eggplant | cut in chunks
      2 | tbsp | Miso paste |

    steps:
      1. [active=5 wait=10] Cut the eggplant.
      2. [active=10 after=1] Fry it.

Ingredient names that match a catalog ingredient (by name, alias or slug) link to it, anything else is kept as
free text.  Steps are numbered by position; ``after=`` lists the steps that must finish first (``none`` for no
dependency, and it defaults to the previous step), ``eq=`` the catalog equipment used and ``ahead=`` the hours
it can be made ahead.  Lines starting with ``#`` are comments.  Keys this form does not show (the picture,
the contributor) are kept as they were.
"""

import re

from .importer import parse_qty
from .suggest import SuggestError, valid_slug

RECIPE_KEYS = ("name", "description", "course", "portions", "difficulty", "cuisine", "style", "equipment", "source")
MEAL_KEYS = ("name", "description", "kind", "meal_type", "occasion", "period_days")
KEY_RE = re.compile(r"^([a-z_]+):\s*(.*)$")


def _fmt(x) -> str:
    if x is None:
        return ""
    return str(int(x)) if isinstance(x, (int, float)) and float(x).is_integer() else str(x)


def _names(cat: dict, kind: str) -> dict:
    return {i: e["name"] for i, e in cat["entities"].items() if e["type"] == kind}


def to_text(typ: str, slug: str, doc: dict, cat: dict, header: str = "") -> str:
    out = [f"# {line}" for line in header.splitlines()] + [""] if header else []
    out.append(f"slug: {slug}")
    out.append(f"name: {doc.get('name', '')}")
    out.append(f"description: {doc.get('description', '')}".rstrip())
    if typ == "recipe":
        out += [f"course: {doc.get('course', 'main')}", f"portions: {doc.get('portions', 4)}", f"difficulty: {doc.get('difficulty', 2)}",
                f"cuisine: {', '.join(doc.get('ethnicity') or [])}", f"style: {', '.join(doc.get('style') or [])}",
                f"equipment: {', '.join(doc.get('equipment') or [])}", f"source: {doc.get('source_url', '')}".rstrip()]
        ing_names = _names(cat, "ingredient")
        out += ["", "ingredients:   (quantity | unit | ingredient | note)"]
        for slug_i, qty, unit, *rest in doc.get("ingredients", []):
            note = next((r for r in rest if isinstance(r, str)), "")
            extra = next((r for r in rest if isinstance(r, dict)), {})
            name = extra.get("name") or ing_names.get(f"cat:ingredient:{slug_i}", slug_i)
            out.append(f"  {_fmt(qty)} | {unit} | {name} | {note}" + (" | optional" if extra.get("optional") else ""))
        out += ["", "steps:"]
        for n, row in enumerate(doc.get("steps", []), 1):
            text, active, wait, *rest = row
            opts = rest[0] if rest else {}
            toks = [f"active={active}", f"wait={wait}"]
            if "after" in opts:
                toks.append("after=" + (",".join(map(str, opts["after"])) or "none"))
            if opts.get("ahead"):
                toks.append(f"ahead={opts['ahead']}")
            if opts.get("eq"):
                toks.append("eq=" + ",".join(opts["eq"]))
            out.append(f"  {n}. [{' '.join(toks)}] {text}")
    else:
        out += [f"kind: {doc.get('kind', 'meal')}", f"meal_type: {doc.get('meal_type', '')}", f"occasion: {doc.get('occasion', '')}",
                f"period_days: {_fmt(doc.get('period_days'))}", "", "recipes:   (catalog slugs, one per line)"]
        names = {i.rsplit(":", 1)[-1]: e["name"] for i, e in cat["entities"].items() if e["type"] == "recipe"}
        out += [f"  {r}" + (f"   # {names[r]}" if r in names else "") for r in doc.get("recipes", [])]
    return "\n".join(out) + "\n"


def _sections(text: str) -> dict:
    out: dict[str, list[str]] = {}
    cur = None
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw[0].isspace():
            if cur is None:
                raise SuggestError(f"line {n}: text before any 'key:' line")
            out[cur].append(raw.strip())
            continue
        m = KEY_RE.match(raw)
        if not m:
            raise SuggestError(f"line {n}: expected 'key: value', got {raw[:40]!r}")
        cur = m.group(1)
        value = m.group(2).strip()
        # the list headers carry a "(how to write the lines)" hint that is not part of the data
        out[cur] = [value] if value and not (cur in ("ingredients", "steps", "recipes") and value.startswith("(")) else []
    return out


def _scalar(sec: dict, key: str) -> str:
    return " ".join(sec.get(key, [])).strip()


def _int(sec: dict, key: str, default: int | None = None) -> int | None:
    v = _scalar(sec, key)
    if not v:
        return default
    try:
        return int(float(v))
    except ValueError:
        raise SuggestError(f"{key}: {v!r} is not a number")


def _list(sec: dict, key: str) -> list[str]:
    return [x.strip().lower() for x in _scalar(sec, key).split(",") if x.strip()]


def from_text(typ: str, text: str, original: dict, cat: dict) -> tuple[str, dict]:
    """Parse the edited text.  Returns ``(slug, doc)``; keys the text does not cover come from ``original``."""
    sec = _sections(text)
    slug = _scalar(sec, "slug")
    if not valid_slug(slug):
        raise SuggestError(f"slug {slug!r} must be lowercase letters, digits and single hyphens")
    shown = RECIPE_KEYS if typ == "recipe" else MEAL_KEYS
    doc = {k: v for k, v in original.items() if k not in ("ingredients", "steps", "recipes", "equipment", "ethnicity", "style", "source_url") and k not in shown}
    doc["name"] = _scalar(sec, "name")
    doc["description"] = _scalar(sec, "description")
    if not doc["name"]:
        raise SuggestError("name is empty")
    if typ == "recipe":
        doc |= {"course": _scalar(sec, "course") or "main", "portions": _int(sec, "portions", 4), "difficulty": _int(sec, "difficulty", 2),
                "ethnicity": _list(sec, "cuisine"), "style": _list(sec, "style"), "equipment": _list(sec, "equipment")}
        if _scalar(sec, "source"):
            doc["source_url"] = _scalar(sec, "source")
        doc["ingredients"] = _ingredients(sec.get("ingredients", []), cat)
        doc["steps"] = _steps(sec.get("steps", []))
    else:
        if _scalar(sec, "kind") == "batch":
            doc["kind"] = "batch"
        for k in ("meal_type", "occasion"):
            if _scalar(sec, k):
                doc[k] = _scalar(sec, k)
        if _int(sec, "period_days"):
            doc["period_days"] = _int(sec, "period_days")
        doc["recipes"] = [re.split(r"\s", line, 1)[0] for line in sec.get("recipes", []) if line and not line.startswith("#")]
    return slug, _ordered(doc, original)


def _ordered(doc: dict, original: dict) -> dict:
    """Keep the original key order where the key still exists, so files stay diff-friendly."""
    keys = [k for k in original if k in doc] + [k for k in doc if k not in original]
    return {k: doc[k] for k in keys}


def _ingredients(lines: list[str], cat: dict) -> list:
    by_name: dict[str, str] = {}
    for i, e in cat["entities"].items():
        if e["type"] == "ingredient":
            slug = i.rsplit(":", 1)[-1]
            for nm in [e["name"], slug, *e.get("aka", [])]:
                by_name.setdefault(nm.lower(), slug)
    rows = []
    for line in lines:
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 3:
            raise SuggestError(f"ingredient {line!r}: write 'quantity | unit | ingredient | note'")
        qty_s, unit, name, note, flag = (parts + ["", ""])[:5]
        qty = parse_qty(qty_s) if qty_s else None
        if qty_s and qty is None:
            raise SuggestError(f"ingredient {line!r}: {qty_s!r} is not a quantity")
        if not name:
            raise SuggestError(f"ingredient {line!r}: no ingredient name")
        slug = by_name.get(name.lower())
        row = [slug, int(qty) if qty is not None and float(qty).is_integer() else qty, unit]
        if note:
            row.append(note)
        extra = {} if slug else {"name": name}
        if flag.lower() == "optional":
            extra["optional"] = True
        if extra:
            row.append(extra)
        rows.append(row)
    return rows


STEP_RE = re.compile(r"^(\d+)[.)]\s*(?:\[([^\]]*)\])?\s*(.*)$")


def _steps(lines: list[str]) -> list:
    steps: list[list] = []
    for line in lines:
        m = STEP_RE.match(line)
        if not m:
            if not steps:
                raise SuggestError(f"step {line[:30]!r}: start each step with its number, like '1. [active=5] text'")
            steps[-1][0] += " " + line  # a wrapped line continues the previous step
            continue
        _, opts_s, text = m.groups()
        n = len(steps) + 1
        opts, active, wait = {}, 5, 0
        for tok in (opts_s or "").split():
            k, _, v = tok.partition("=")
            try:
                if k == "active":
                    active = int(v)
                elif k == "wait":
                    wait = int(v)
                elif k == "ahead":
                    opts["ahead"] = int(v)
                elif k == "after":
                    opts["after"] = [] if v == "none" else [int(x) for x in v.split(",") if x]
                    if any(not 0 < a < n for a in opts["after"]):
                        raise SuggestError(f"step {n}: 'after' must name earlier steps")
                elif k == "eq":
                    opts["eq"] = [x for x in v.split(",") if x]
                else:
                    raise SuggestError(f"step {n}: unknown option {k!r}")
            except ValueError:
                raise SuggestError(f"step {n}: {tok!r} needs a whole number")
        if opts.get("after") == ([n - 1] if n > 1 else []):
            del opts["after"]  # the default
        steps.append([text.strip(), active, wait] + ([opts] if opts else []))
    return steps
