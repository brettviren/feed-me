"""Turning external recipe sources into feed-me recipe entities.

Order of attack for a URL: schema.org JSON-LD ``Recipe`` markup (deterministic,
no LLM needed), then the ``llm`` package on the page text.  Photos and pasted
text always need the LLM.  The LLM call is isolated in :func:`call_llm` so
tests can replace it.
"""

import html as htmllib
import json
import logging
import re
import uuid
from fractions import Fraction
from html.parser import HTMLParser

from . import catalog, webtools
from .store import Store, now_iso

log = logging.getLogger("feed_me.importer")

PROMPT = """You convert recipes into JSON for the feed-me app.  Reply with ONLY a JSON object:
{
 "name": str, "description": str, "portions": int,
 "ethnicity": [str], "course": one of ["breakfast","snack","appetizer","soup","salad","side","main","dessert","drink"],
 "style": [str],
 "ingredients": [{"name": str, "qty": number|null, "unit": str, "note": str}],
 "equipment": [str],
 "steps": [{"text": str, "active": minutes of hands-on work, "wait": minutes of unattended time}]
}
Use units like g, kg, ml, l, tsp, tbsp, cup, each, clove, pinch.  Estimate times if absent.
"""

UNIT_ALIASES = {
    "teaspoon": "tsp", "teaspoons": "tsp", "tsp": "tsp", "t": "tsp",
    "tablespoon": "tbsp", "tablespoons": "tbsp", "tbsp": "tbsp", "tbs": "tbsp", "tbl": "tbsp",
    "cup": "cup", "cups": "cup", "c": "cup",
    "gram": "g", "grams": "g", "g": "g", "kilogram": "kg", "kilograms": "kg", "kg": "kg",
    "milliliter": "ml", "milliliters": "ml", "ml": "ml", "liter": "l", "liters": "l", "l": "l",
    "ounce": "oz", "ounces": "oz", "oz": "oz", "pound": "lb", "pounds": "lb", "lb": "lb", "lbs": "lb",
    "clove": "clove", "cloves": "clove", "pinch": "pinch", "pinches": "pinch", "dash": "pinch",
    "piece": "each", "pieces": "each", "can": "can", "cans": "can", "slice": "slice", "slices": "slice",
}
VULGAR = {"½": "1/2", "¼": "1/4", "¾": "3/4", "⅓": "1/3", "⅔": "2/3", "⅛": "1/8"}
LINE_RE = re.compile(r"^\s*(?P<qty>\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)?\s*(?P<unit>[A-Za-z]+\b\.?)?\s*(?P<rest>.*)$")


def parse_qty(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return float(sum(Fraction(p) for p in s.split()))
    except (ValueError, ZeroDivisionError):
        return None


def parse_ingredient_line(line: str) -> dict:
    """``'1 1/2 cups all-purpose flour, sifted'`` -> qty/unit/name/note."""
    for v, r in VULGAR.items():
        line = line.replace(v, " " + r)
    line = re.sub(r"\s+", " ", line).strip()
    m = LINE_RE.match(line)
    qty = parse_qty(m.group("qty")) if m else None
    unit = (m.group("unit") or "").rstrip(".").lower() if m else ""
    rest = m.group("rest") if m else line
    if unit in UNIT_ALIASES and qty is not None:
        unit = UNIT_ALIASES[unit]
    else:
        # the "unit" was really the first word of the name
        if m and m.group("unit"):
            rest = (m.group("unit") + " " + rest).strip()
        unit = "each" if qty is not None else ""
    rest = re.sub(r"^of\s+", "", rest)
    name, _, note = rest.partition(",")
    paren = re.findall(r"\(([^)]*)\)", name)
    name = re.sub(r"\([^)]*\)", "", name).strip()
    note = ", ".join(x for x in [*paren, note.strip()] if x)
    return {"name": name or line, "qty": qty, "unit": unit, "note": note}


def parse_duration(s) -> int:
    """ISO-8601 duration (PT1H30M) -> minutes."""
    if not isinstance(s, str):
        return 0
    m = re.match(r"^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?", s)
    if not m:
        return 0
    d, h, mi = (int(x or 0) for x in m.groups())
    return d * 1440 + h * 60 + mi


def match_ingredient(name: str, cat: dict) -> str | None:
    """Best-effort map of a free-text ingredient name to a catalog ingredient id."""
    words = re.findall(r"[a-z]+", name.lower())
    if not words:
        return None
    key = " ".join(words)
    best, score = None, 0
    for e in cat["entities"].values():
        if e["type"] != "ingredient":
            continue
        names = [e["name"].lower()] + [a.lower() for a in e.get("aka", [])]
        for n in names:
            if n == key:
                return e["id"]
            nw = set(re.findall(r"[a-z]+", n))
            if nw and nw <= set(words):
                s = len(nw) * 10 - len(set(words) - nw)
                if s > score:
                    best, score = e["id"], s
    return best


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer"}

    def __init__(self):
        super().__init__()
        self.out, self.depth = [], 0
        self.ld: list[str] = []
        self._in_ld = False

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("type") == "application/ld+json":
            self._in_ld = True
        elif tag in self.SKIP:
            self.depth += 1

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_ld = False
        if tag in self.SKIP and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if self._in_ld:
            self.ld.append(data)
        elif not self.depth and data.strip():
            self.out.append(data.strip())


def extract(html_text: str) -> tuple[str, list[dict]]:
    """Return (visible text, JSON-LD Recipe objects) from an HTML page."""
    p = _TextExtractor()
    p.feed(html_text)
    recipes = []
    for chunk in p.ld:
        try:
            doc = json.loads(chunk)
        except ValueError:
            continue
        stack = [doc]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack.extend(d)
            elif isinstance(d, dict):
                t = d.get("@type")
                if t == "Recipe" or (isinstance(t, list) and "Recipe" in t):
                    recipes.append(d)
                stack.extend(v for v in d.get("@graph", []) if isinstance(v, (dict, list)))
    return "\n".join(p.out), recipes


def _text(x) -> str:
    return htmllib.unescape(re.sub(r"<[^>]+>", " ", x)).strip() if isinstance(x, str) else ""


def from_jsonld(ld: dict) -> dict:
    """schema.org Recipe -> the loose dict that :func:`to_entity` understands."""
    steps = []

    def walk(items):
        for it in items if isinstance(items, list) else [items]:
            if isinstance(it, str):
                steps.append(_text(it))
            elif isinstance(it, dict):
                if it.get("itemListElement"):
                    walk(it["itemListElement"])
                elif it.get("text"):
                    steps.append(_text(it["text"]))

    walk(ld.get("recipeInstructions") or [])
    total = parse_duration(ld.get("totalTime")) or parse_duration(ld.get("cookTime")) + parse_duration(ld.get("prepTime"))
    per = max(1, round(total / max(1, len(steps)))) if total else 5
    yld = ld.get("recipeYield")
    yld = yld[0] if isinstance(yld, list) and yld else yld
    portions = int(re.search(r"\d+", str(yld)).group()) if yld and re.search(r"\d+", str(yld)) else 4
    cuisine = ld.get("recipeCuisine")
    cuisine = [cuisine] if isinstance(cuisine, str) else list(cuisine or [])
    return {
        "name": _text(ld.get("name")) or "Imported recipe",
        "description": _text(ld.get("description")),
        "portions": portions,
        "ethnicity": [c.lower() for c in cuisine],
        "ingredient_lines": [_text(i) for i in ld.get("recipeIngredient", [])],
        "steps": [{"text": s, "active": per, "wait": 0} for s in steps],
    }


COURSES = ["breakfast", "snack", "appetizer", "soup", "salad", "side", "main", "dessert", "drink"]


def match_equipment(name: str, cat: dict) -> str | None:
    key = re.sub(r"[^a-z]+", " ", str(name).lower()).strip()
    for e in cat["entities"].values():
        if e["type"] == "equipment" and (key == e["name"].lower() or key in e["id"].replace("-", " ")):
            return e["id"]
    return None


def to_entity(loose: dict, user: str, origin: dict, cat: dict | None = None) -> dict:
    """Normalise a loose recipe dict (LLM or JSON-LD) into a recipe entity."""
    cat = cat if cat is not None else catalog.load()
    ings = []
    rows = list(loose.get("ingredients") or [])
    rows += [parse_ingredient_line(l) for l in loose.get("ingredient_lines", [])]
    for r in rows:
        if isinstance(r, str):
            r = parse_ingredient_line(r)
        name = str(r.get("name") or "").strip()
        if not name:
            continue
        item = {"name": name, "qty": r.get("qty"), "unit": UNIT_ALIASES.get(str(r.get("unit") or "").lower(), r.get("unit") or ""),
                "note": r.get("note") or ""}
        ref = match_ingredient(name, cat)
        if ref:
            item["ref"] = ref
        ings.append(item)
    steps = []
    for n, s in enumerate(loose.get("steps") or [], 1):
        if isinstance(s, str):
            s = {"text": s}
        text = str(s.get("text") or "").strip()
        if text:
            steps.append({"id": f"s{len(steps) + 1}", "text": text, "active": int(s.get("active") or 5),
                          "wait": int(s.get("wait") or 0), "after": [f"s{len(steps)}"] if steps else []})
    level = max([catalog.ANIMAL_LEVEL.get(cat["entities"].get(i.get("ref"), {}).get("animal", "none"), 0) for i in ings] or [0])
    return {
        "id": str(uuid.uuid4()), "type": "recipe", "owner": user, "rev": 1,
        "updated": now_iso(), "deleted": False,
        "name": str(loose.get("name") or "Imported recipe")[:200],
        "description": str(loose.get("description") or "")[:2000],
        "portions": int(loose.get("portions") or 4),
        "ethnicity": [str(x).lower() for x in loose.get("ethnicity") or []],
        "course": loose.get("course") if loose.get("course") in COURSES else "main", "style": [str(x) for x in loose.get("style") or []][:8],
        "difficulty": min(5, max(1, int(loose.get("difficulty") or 2))),
        "ingredients": ings, "equipment": [{"ref": r} for r in dict.fromkeys(filter(None, (match_equipment(e, cat) for e in loose.get("equipment") or [])))],
        "steps": steps, "tags": [],
        "diet": catalog.SPECTRUM[level], "origin": origin,
    }


def parse_llm_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON object in LLM reply")
    return json.loads(m.group(0))


def call_llm(prompt: str, model: str | None, attachment: tuple[bytes, str] | None = None) -> str:
    import llm  # imported lazily: a heavy dependency only the queue needs

    m = llm.get_model(model) if model else llm.get_model()
    kwargs = {}
    if attachment:
        kwargs["attachments"] = [llm.Attachment(content=attachment[0], type=attachment[1])]
    return m.prompt(prompt, **kwargs).text()


def fetch(url: str, allow_private: bool = False) -> str:
    return webtools.fetch(url, allow_private=allow_private)


def process(store: Store, item: dict, model: str | None = None, llm_call=None, cfg=None, agent_runner=None) -> dict:
    """Run one queue item and store the resulting entity for the requesting user."""
    if llm_call is None:
        if cfg is not None and cfg.backend == "claude-code":
            from . import claude_code

            llm_call = lambda prompt, mdl, att=None: claude_code.text_call(prompt, mdl or cfg.claude_model, att, cfg)  # noqa: E731
        else:
            llm_call = call_llm
    kind, payload, user = item["kind"], item["payload"], item["user"]
    cat = catalog.load()
    origin = {"via": "import", "kind": kind, "at": now_iso()}
    loose = None
    if kind == "url":
        origin["url"] = payload["url"]
        page = fetch(payload["url"], True) if cfg and cfg.allow_private_fetch else fetch(payload["url"])
        text, found = extract(page)
        if found:
            loose = from_jsonld(found[0])
            origin["via"] = "json-ld"
        else:
            loose = parse_llm_json(llm_call(PROMPT + "\nRECIPE PAGE:\n" + text[:20000], model))
            origin["via"] = "llm"
    elif kind == "text":
        loose = parse_llm_json(llm_call(PROMPT + "\nRECIPE TEXT:\n" + str(payload["text"])[:20000], model))
        origin["via"] = "llm"
    elif kind == "directive":
        from . import agent

        return agent.process_directive(store, item, cfg, model, agent_runner)
    elif kind == "photo":
        blob = store.get_blob(payload["sha"])
        if not blob:
            raise ValueError("photo blob missing")
        loose = parse_llm_json(llm_call(
            PROMPT + "\nThe attached photo shows a prepared dish or a recipe.  Write the recipe for it.",
            model, (bytes(blob["data"]), blob["mime"])))
        origin["via"] = "llm-photo"
        origin["photo"] = f"sha256:{payload['sha']}"
    else:
        raise ValueError(f"unknown queue kind {kind!r}")
    ent = to_entity(loose, user, origin, cat)
    if kind == "photo":
        ent["photo"] = origin["photo"]
    from .sync import push_entity

    push_entity(store, user, dict(ent, base=0))
    log.info("queue: imported %r for %s as %s via %s", ent["name"], user, ent["id"], origin["via"])
    return {"entity": ent["id"], "name": ent["name"], "via": origin["via"]}
