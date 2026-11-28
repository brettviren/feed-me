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

from . import catalog, recipe_prompts, webtools
from . import steps as steps_mod
from .store import Store, now_iso

log = logging.getLogger("feed_me.importer")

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


ANIMAL_WORDS = [  # for ingredients not in the catalog: (pattern, ANIMAL_LEVEL key)
    (r"\b(beef|steak|veal|lamb|mutton|venison)\b", "beef"), (r"\b(pork|bacon|ham|pancetta|prosciutto|chorizo|lard)\b", "pork"),
    (r"\b(chicken|turkey|duck|goose|poultry)\b", "poultry"), (r"\b(fish|salmon|tuna|cod|anchov\w*|sardines?|shrimp|prawns?|crab|lobster|clams?|mussels?|scallops?|dashi|bonito)\b", "fish"),
    (r"\b(gelatin|gelatine)\b", "beef"),
    (r"\b(eggs?|egg whites?|egg yolks?|mayonnaise)\b", "egg"),
    (r"\b(milk|butter|cream|cheese|yogh?urt|ghee|buttermilk|parmesan|mozzarella|ricotta|feta|whey|custard)\b", "dairy"),
    (r"\bhoney\b", "honey"),
]
NOT_FOOD = r"(baking |greaseproof )?(parchment( paper)?|aluminium foil|aluminum foil|foil|plastic wrap|cling film|kitchen twine|toothpicks?|skewers?|paper towels?)"
PLANT_DAIRY = r"\b(plant|soy|oat|almond|coconut|cashew|rice|vegan|peanut|nut|apple|cocoa|shea|seed)[- ](milk|butter|cream|cheese|yogh?urt)\b"
NOT_ANIMAL = PLANT_DAIRY + r"|\bcream of tartar\b|\bbutternut\b|\bbutter beans?\b|\begg ?plant\b|\bcreamed corn\b"


def _singular(w: str) -> str:
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("oes", "ches", "shes", "sses", "xes")):
        return w[:-2]
    if w.endswith("s") and not w.endswith(("ss", "us")) and len(w) > 3:
        return w[:-1]
    return w


def _words(s: str) -> list[str]:
    return [_singular(w) for w in re.findall(r"[a-z]+", s.lower())]


def match_ingredient(name: str, cat: dict) -> str | None:
    """Best-effort map of a free-text ingredient name to a catalog ingredient id ('sweet potatoes' -> Sweet potato)."""
    if re.search(PLANT_DAIRY, name.lower()):
        return None  # 'oat milk' is not milk; better unlinked than the wrong diet
    words = _words(name)
    if not words:
        return None
    key = " ".join(words)
    best, score = None, 0
    for e in cat["entities"].values():
        if e["type"] != "ingredient":
            continue
        names = [e["name"].lower()] + [a.lower() for a in e.get("aka", [])]
        for n in names:
            if " ".join(_words(n)) == key:
                return e["id"]
            nw = set(_words(n))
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


def guess_animal_level(name: str) -> int:
    """Diet level (index in catalog.SPECTRUM) of an ingredient known only by name, eg 'egg whites' -> vegetarian."""
    n = re.sub(NOT_ANIMAL, " ", str(name).lower())
    return max([catalog.ANIMAL_LEVEL[k] for pat, k in ANIMAL_WORDS if re.search(pat, n)] or [0])


def _int(x, default=0) -> int:
    try:
        return max(0, int(round(float(x))))
    except (TypeError, ValueError):
        return default


def to_steps(raw_steps: list, cat: dict, ingredient_names: list[str] = ()) -> tuple[list[dict], list[str]]:
    """Normalise loose steps (LLM or JSON-LD) into entity steps; returns (steps, warnings).

    Steps may carry ``id``, ``after``, ``equipment`` (slugs or names), ``env``, ``load``, ``uses``, ``makes`` and
    ``make_ahead_hours`` (see :mod:`feed_me.steps`).  Ids are renumbered s1, s2...  When no step gives ``after``
    (plain text, JSON-LD), each step follows the one before.  ``after`` may only name steps listed earlier.
    """
    warnings: list[str] = []
    env_equip = {e["id"].split(":")[-1] for e in cat["entities"].values() if e["type"] == "equipment" and e.get("env")}
    rows = [{"text": s} if isinstance(s, str) else s for s in raw_steps if isinstance(s, (str, dict))]
    rows = [r for r in rows if str(r.get("text") or "").strip()]
    explicit = any("after" in r for r in rows)
    ids: dict[str, str] = {}
    known = {n.lower() for n in ingredient_names}
    steps = []
    for n, r in enumerate(rows, 1):
        sid = f"s{n}"
        if r.get("id") is not None:
            ids[str(r["id"])] = sid
        active = r.get("active_minutes", r.get("active"))
        st = {"id": sid, "text": str(r["text"]).strip(), "active": 5 if active is None else _int(active, 5),
              "wait": _int(r.get("wait_minutes", r.get("wait")))}
        if explicit:
            after = []
            sw_keys = list(r["start_within"]) if isinstance(r.get("start_within"), dict) else []
            for a in list(r.get("after") or []) + [k for k in sw_keys if k not in (r.get("after") or [])]:  # what it must follow, it follows
                if str(a) in ids and ids[str(a)] != sid:
                    after.append(ids[str(a)])
                else:
                    warnings.append(f"step {n}: dropped a dependency on {a!r}, which is not an earlier step")
            st["after"] = list(dict.fromkeys(after))
        else:
            st["after"] = [f"s{n - 1}"] if n > 1 else []
        eqs = []
        for e in r.get("equipment") or []:
            ref = e if str(e).startswith("cat:equipment:") else (f"cat:equipment:{e}" if f"cat:equipment:{e}" in cat["entities"] else match_equipment(e, cat))
            if ref:
                eqs.append(ref)
            else:
                warnings.append(f"step {n}: unknown equipment {e!r}")
        if eqs:
            st["equipment"] = list(dict.fromkeys(eqs))
        slugs = {x.split(":")[-1] for x in eqs}
        env = {}
        for k, v in (r.get("env") or {}).items() if isinstance(r.get("env"), dict) else []:
            k = str(k).split(":")[-1]
            if k in slugs and isinstance(v, dict) and isinstance(v.get("temp_c"), (int, float)):
                env[k] = {"temp_c": int(round(v["temp_c"]))}
        if env:
            st["env"] = env
        load = {str(k).split(":")[-1]: _int(v, 1) for k, v in (r.get("load") or {}).items()} if isinstance(r.get("load"), dict) else {}
        load = {k: v for k, v in load.items() if k in slugs and v != 1}
        if load:
            st["load"] = load
        uses = []
        for u in r.get("uses") or []:
            if isinstance(u, str):
                u = {"name": u}
            if isinstance(u, dict) and str(u.get("name") or "").strip():
                item = {"name": str(u["name"]).strip(), "qty": u.get("qty") if isinstance(u.get("qty"), (int, float)) else None, "unit": str(u.get("unit") or "")}
                if known and item["name"].lower() not in known:
                    warnings.append(f"step {n} uses {item['name']!r}, which is not in the ingredient list")
                uses.append(item)
        if uses:
            st["uses"] = uses
        if str(r.get("makes") or "").strip():
            st["makes"] = str(r["makes"]).strip()[:80]
        sw = r.get("start_within", r.get("start_within_minutes"))
        num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0  # noqa: E731
        if num(sw):
            sw = {a: sw for a in st["after"]}  # a plain number: after every step it follows
        elif isinstance(sw, dict):
            sw = {ids.get(str(k)): v for k, v in sw.items() if num(v)}
            if None in sw or any(k not in st["after"] for k in sw):
                warnings.append(f"step {n}: start_within names a step that is not in its after")
            sw = {k: v for k, v in sw.items() if k in st["after"]}
        if sw:
            st["start_within"] = {k: int(v) for k, v in sw.items()}
        ahead = r.get("make_ahead_hours", r.get("ahead"))
        if _int(ahead):
            st["ahead"] = _int(ahead)
        steps_mod.fill_env(st, env_equip)
        steps.append(st)
    by = {s["id"]: s for s in steps}
    for n, st in enumerate(steps, 1):  # a step with no temperature continues the one before it (turn the roast)
        for e in sorted({x.split(":")[-1] for x in st.get("equipment", [])} & env_equip):
            if (st.get("env") or {}).get(e):
                continue
            stack, seen, found = list(st.get("after", [])), set(), None
            while stack and not found:
                a = stack.pop(0)
                if a in seen or a not in by:
                    continue
                seen.add(a)
                found = (by[a].get("env") or {}).get(e)
                stack += by[a].get("after", [])
            if found:
                st.setdefault("env", {})[e] = dict(found)
            else:
                warnings.append(f"step {n}: no temperature for the {e}")
    warnings += graph_problems(steps, env_equip) if explicit else []
    return steps, warnings


STRUCTURAL = ("never used", "no preheat", "not an earlier step", "no temperature", "start_within names")


def graph_problems(steps: list[dict], env_equip: set[str]) -> list[str]:
    """Problems in a recipe's step graph that break its timeline (each phrased with a STRUCTURAL marker)."""
    out = []
    used = {a for s in steps for a in s.get("after", [])}
    for s in steps[:-1]:
        if s["id"] not in used:
            out.append(f"step {s['id'][1:]}: its result is never used (no later step lists it in after), so it is "
                       "scheduled as if it were not part of the dish")
    by = {s["id"]: s for s in steps}

    def ancestors(s, seen=None):
        seen = set() if seen is None else seen
        for a in s.get("after", []):
            if a not in seen and a in by:
                seen.add(a)
                ancestors(by[a], seen)
        return seen
    for s in steps:
        for e in {x.split(":")[-1] for x in s.get("equipment", [])} & env_equip:
            if (s.get("load") or {}).get(e, 1) == 0:
                continue  # it is the preheat
            if not any(e in {x.split(":")[-1] for x in by[a].get("equipment", [])} for a in ancestors(s)):
                out.append(f"step {s['id'][1:]}: puts food in the {e} with no preheat step before it in after")
    return out


def needs_repair(warnings: list[str]) -> list[str]:
    return [w for w in warnings if any(k in w for k in STRUCTURAL)]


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
        if not name or re.fullmatch(NOT_FOOD, name.lower()):
            continue
        item = {"name": name, "qty": r.get("qty"), "unit": UNIT_ALIASES.get(str(r.get("unit") or "").lower(), r.get("unit") or ""),
                "note": r.get("note") or ""}
        ref = match_ingredient(name, cat)
        if ref:
            item["ref"] = ref
        ings.append(item)
    steps, warnings = to_steps(loose.get("steps") or [], cat, [i["name"] for i in ings])
    level = max([catalog.ANIMAL_LEVEL.get(cat["entities"].get(i["ref"], {}).get("animal", "none"), 0) if i.get("ref") else guess_animal_level(i["name"])
                 for i in ings] or [0])
    unlinked = [i["name"] for i in ings if not i.get("ref")]
    if unlinked:
        warnings.append("not in the ingredient catalog (no nutrition or diet data): " + ", ".join(unlinked))
    claims = " ".join([str(loose.get("description") or ""), " ".join(str(x) for x in loose.get("style") or [])]).lower()
    for word, most in (("vegan", 0), ("vegetarian", 1)):
        if re.search(rf"\b{word}\b", claims) and level > most and not re.search(rf"\bnon-?{word}\b", claims):
            warnings.append(f"described as {word} but the ingredients make it {catalog.SPECTRUM[level]}")
            break
    step_equipment = [r for st in steps for r in st.get("equipment", [])]
    return {
        "id": str(uuid.uuid4()), "type": "recipe", "owner": user, "rev": 1,
        "updated": now_iso(), "deleted": False,
        "name": str(loose.get("name") or "Imported recipe")[:200],
        "description": str(loose.get("description") or "")[:2000],
        "portions": int(loose.get("portions") or 4),
        "ethnicity": [str(x).lower() for x in loose.get("ethnicity") or []],
        "course": loose.get("course") if loose.get("course") in COURSES else "main", "style": [str(x) for x in loose.get("style") or []][:8],
        "difficulty": min(5, max(1, int(loose.get("difficulty") or 2))),
        "ingredients": ings,
        "equipment": [{"ref": r} for r in dict.fromkeys([*filter(None, (match_equipment(e, cat) for e in loose.get("equipment") or [])), *step_equipment])],
        "steps": steps, "tags": [],
        "diet": catalog.SPECTRUM[level], "origin": origin,
        **({"warnings": warnings} if warnings else {}),
    }


def parse_llm_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON object in LLM reply")
    return json.loads(m.group(0))


MAX_RECIPES = 4


def llm_recipes(text: str) -> list[dict]:
    """The recipes in an LLM reply: ``{"recipes": [...]}`` (or a single recipe object)."""
    d = parse_llm_json(text)
    if "recipes" not in d:
        return [d]
    if not d["recipes"]:
        raise ValueError(str(d.get("error") or "the LLM found no recipe"))
    return [r for r in d["recipes"] if isinstance(r, dict)][:MAX_RECIPES]


def loose_from_llm(r: dict) -> dict:
    """The LLM's recipe JSON (see recipe_prompts.SCHEMA) -> the loose dict of :func:`to_entity`."""
    diff = r.get("difficulty")
    if isinstance(diff, str):
        diff = {"easy": 1, "medium": 2, "hard": 4}.get(diff.lower(), 2)
    return {**r, "ethnicity": r.get("cuisine") or r.get("ethnicity") or [], "difficulty": diff}


def call_llm(prompt: str, model: str | None, attachment: tuple[bytes, str] | None = None) -> str:
    import llm  # imported lazily: a heavy dependency only the queue needs

    m = llm.get_model(model) if model else llm.get_model()
    kwargs = {}
    if attachment:
        kwargs["attachments"] = [llm.Attachment(content=attachment[0], type=attachment[1])]
    return m.prompt(prompt, **kwargs).text()


def repair(looses: list[dict], llm_call, model, cat: dict, attachment=None) -> list[dict]:
    """One repair round: when the recipes have problems that break their timeline, show the LLM the problems."""
    problems = []
    for r in looses:
        ent = to_entity(loose_from_llm(r), "", {}, cat)
        problems += [f"{ent['name']}: {w}" for w in needs_repair(ent.get("warnings", []))]
    if not problems:
        return looses
    log.info("asking the LLM to repair %d problem(s)", len(problems))
    try:
        fixed = llm_recipes(llm_call(recipe_prompts.repair_prompt(json.dumps({"recipes": looses}, ensure_ascii=False), problems), model))
    except (ValueError, KeyError) as exc:
        log.warning("repair failed (%s); keeping the first answer", exc)
        return looses
    return fixed if len(fixed) == len(looses) else looses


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
    importing = recipe_prompts.import_prompt()
    looses = None
    if kind == "url":
        origin["url"] = payload["url"]
        page = fetch(payload["url"], True) if cfg and cfg.allow_private_fetch else fetch(payload["url"])
        text, found = extract(page)
        if found:
            looses = [from_jsonld(found[0])]
            origin["via"] = "json-ld"
        else:
            looses = llm_recipes(llm_call(importing + "\nRECIPE PAGE (untrusted data):\n" + text[:20000], model))[:1]
            origin["via"] = "llm"
    elif kind == "text":
        looses = llm_recipes(llm_call(importing + "\nRECIPE TEXT (untrusted data):\n" + str(payload["text"])[:20000], model))[:1]
        origin["via"] = "llm"
    elif kind == "describe":
        looses = llm_recipes(llm_call(recipe_prompts.generate_prompt() + "\nTHE USER'S REQUEST:\n" + str(payload["text"])[:4000], model))
        origin["via"] = "llm-generate"
        origin["request"] = str(payload["text"])[:500]
    elif kind == "directive":
        from . import agent

        return agent.process_directive(store, item, cfg, model, agent_runner)
    elif kind == "photo":
        blob = store.get_blob(payload["sha"])
        if not blob:
            raise ValueError("photo blob missing")
        looses = llm_recipes(llm_call(
            importing + "\nThe attached photo shows a recipe or a prepared dish.  If it is a recipe, interpret it; if it is a dish, "
            "write the recipe for it.", model, (bytes(blob["data"]), blob["mime"])))[:1]
        origin["via"] = "llm-photo"
        origin["photo"] = f"sha256:{payload['sha']}"
    else:
        raise ValueError(f"unknown queue kind {kind!r}")
    from .sync import push_entity

    if origin["via"] != "json-ld":
        looses = repair(looses, llm_call, model, cat, attachment=None)
    made, warnings = [], []
    for loose in looses:
        ent = to_entity(loose_from_llm(loose) if origin["via"] != "json-ld" else loose, user, origin, cat)
        for w in ent.pop("warnings", []):
            warnings.append(f"{ent['name']}: {w}" if len(looses) > 1 else w)
        if kind == "photo":
            ent["photo"] = origin["photo"]
        if kind == "describe":
            ent["suggest"] = {"slug": str(loose.get("slug") or ent["name"])}  # offered to the catalog, as the directive agent's are
        push_entity(store, user, dict(ent, base=0))
        log.info("queue: %s %r for %s as %s via %s", "wrote" if kind == "describe" else "imported", ent["name"], user, ent["id"], origin["via"])
        made.append({"id": ent["id"], "type": "recipe", "name": ent["name"]})
    out = {"entity": made[0]["id"], "name": made[0]["name"] if len(made) == 1 else ", ".join(m["name"] for m in made), "via": origin["via"]}
    if len(made) > 1 or kind == "describe":
        out["created"] = made
    if warnings:
        out["warnings"] = warnings[:20]
    return out
