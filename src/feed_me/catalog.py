"""The built-in catalog of ingredients, equipment, recipes and meal sets.

Source files live in ``feed_me/catalog`` and use a compact authoring format
that this module expands into ordinary entities:

``ingredients.json``  slug -> ingredient (``n`` is a list of nutrition per 100 g)
``equipment.json``    slug -> {name, desc, count, capacity, env} (count etc only for equipment that limits scheduling)
``recipes/*.json``    one recipe per file; ingredients/steps are tuples.  A step is
                      ``[text, active, wait, {after, eq, env, load, uses, makes, start_within, ahead}]`` (see :mod:`feed_me.steps`)
``meals/*.json``      named sets of recipe slugs

Catalog ids look like ``cat:recipe:miso-soup``.  They never collide with user
ids (which are UUIDs) and are stable, so a PWA can keep a copy and later notice
that the catalog changed by comparing ``crev``.
"""

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from . import steps as steps_mod

HERE = Path(__file__).parent / "catalog"

# The Plant-to-Animal Dietary Spectrum, most plant-based first.
SPECTRUM = ["vegan", "vegetarian", "pescatarian", "chicken", "pork", "beef"]
ANIMAL_LEVEL = {
    "none": 0, "honey": 1, "dairy": 1, "egg": 1, "fish": 2, "shellfish": 2,
    "poultry": 3, "pork": 4, "beef": 5, "lamb": 5, "red": 5,
}
NUTRIENTS = ["kcal", "protein", "carb", "fat", "satfat", "fiber", "sugar", "sodium",
             "chol", "calcium", "iron", "potassium", "vitc", "vita"]


def cid(kind: str, slug: str) -> str:
    return f"cat:{kind}:{slug}"


def _crev(obj: dict) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:10]


def _read(path: Path):
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def _finish(ent: dict) -> dict:
    ent["owner"] = "@catalog"
    ent["rev"] = 1
    ent["updated"] = "2026-01-01T00:00:00.000Z"
    ent["deleted"] = False
    ent["catalog"] = True
    ent["crev"] = _crev(ent)
    return ent


def expand_ingredient(slug: str, raw: dict) -> dict:
    ent = {k: v for k, v in raw.items() if k != "n"}
    ent.update(id=cid("ingredient", slug), type="ingredient")
    ent.setdefault("animal", "none")
    ent.setdefault("tags", [])
    if "n" in raw:
        ent["nutrition"] = dict(zip(NUTRIENTS, raw["n"]))
    return _finish(ent)


def expand_recipe(slug: str, raw: dict, known: set[str], equip: set[str], env_equip: set[str] = frozenset()) -> dict:
    ent = {k: v for k, v in raw.items() if k not in ("ingredients", "steps", "equipment", "source_url")}
    ent.update(id=cid("recipe", slug), type="recipe")
    ings = []
    for row in raw.get("ingredients", []):
        slug_i, qty, unit, *rest = row
        if slug_i is not None and slug_i not in known:
            raise ValueError(f"recipe {slug}: unknown ingredient {slug_i!r}")
        item = {"qty": qty, "unit": unit}
        if slug_i is not None:
            item["ref"] = cid("ingredient", slug_i)
        for r in rest:
            if isinstance(r, str):
                item["note"] = r
            elif isinstance(r, dict):
                item.update(r)
        if "ref" not in item and not item.get("name"):
            raise ValueError(f"recipe {slug}: an ingredient with no catalog slug needs a name")
        ings.append(item)
    ent["ingredients"] = ings
    steps = []
    for n, row in enumerate(raw.get("steps", []), 1):
        text, active, wait, *rest = row
        st = {"id": f"s{n}", "text": text, "active": active, "wait": wait}
        opts = rest[0] if rest else {}
        after = opts.get("after", [n - 1] if n > 1 else [])
        st["after"] = [f"s{a}" for a in after]
        if opts.get("ahead"):
            st["ahead"] = opts["ahead"]
        if opts.get("eq"):
            st["equipment"] = [cid("equipment", e) for e in opts["eq"]]
        for k in ("env", "load", "uses", "makes"):
            if opts.get(k):
                st[k] = opts[k]
        if isinstance(opts.get("start_within"), dict):  # {"3": 0}: at once after step 3
            st["start_within"] = {f"s{int(str(k).lstrip('s'))}": int(v) for k, v in opts["start_within"].items()}  # "3" or "s3"
        steps_mod.fill_env(st, env_equip)
        steps.append(st)
    ent["steps"] = steps
    for e in list(raw.get("equipment", [])) + [x for row in raw.get("steps", []) if len(row) > 3 for x in row[3].get("eq", [])]:
        if e not in equip:
            raise ValueError(f"recipe {slug}: unknown equipment {e!r}")
    ent["equipment"] = [{"ref": cid("equipment", e)} for e in raw.get("equipment", [])]
    level = max([ANIMAL_LEVEL.get(_animal(i.get("ref", "")), 0) for i in ings] or [0])
    ent["diet"] = SPECTRUM[level]
    ent.setdefault("tags", [])
    ent.setdefault("style", [])
    ent["origin"] = {"source": "feed-me catalog", **({"url": raw["source_url"]} if raw.get("source_url") else {})}
    return _finish(ent)


_ANIMAL: dict[str, str] = {}


def _animal(ref: str) -> str:
    return _ANIMAL.get(ref, "none")


def _signature(base: Path) -> tuple:
    """Changes whenever a catalog file is added, removed or edited, so a running server notices new items."""
    sig = []
    for p in [base / "ingredients.json", base / "equipment.json", *sorted((base / "recipes").glob("*.json")),
              *sorted((base / "meals").glob("*.json"))]:
        try:
            sig.append((p.name, p.stat().st_mtime_ns))
        except OSError:
            pass
    return tuple(sig)


def refresh() -> None:
    """Forget the loaded catalogs, after a catalog file was written by this process."""
    _load.cache_clear()


def load(root: str | Path | None = None) -> dict:
    """Load and expand the whole catalog.  Returns ``{'entities': {id: entity}, 'revision': str}``."""
    base = Path(root) if root else HERE
    return _load(str(base), _signature(base))


@lru_cache(maxsize=4)
def _load(root: str, _sig: tuple) -> dict:
    base = Path(root)
    ents: dict[str, dict] = {}
    raw_ing = _read(base / "ingredients.json")
    for slug, raw in raw_ing.items():
        e = expand_ingredient(slug, raw)
        ents[e["id"]] = e
        _ANIMAL[e["id"]] = e["animal"]
    raw_eq = _read(base / "equipment.json")
    for slug, raw in raw_eq.items():
        e = _finish({**raw, "id": cid("equipment", slug), "type": "equipment", "tags": []})
        ents[e["id"]] = e
    known = set(raw_ing)
    for f in sorted((base / "recipes").glob("*.json")):
        e = expand_recipe(f.stem, _read(f), known, set(raw_eq), {k for k, v in raw_eq.items() if v.get("env")})
        ents[e["id"]] = e
    meals_dir = base / "meals"
    if meals_dir.exists():
        for f in sorted(meals_dir.glob("*.json")):
            raw = _read(f)
            members = []
            for r in raw.pop("recipes"):
                rid = cid("recipe", r)
                if rid not in ents:
                    raise ValueError(f"meal {f.stem}: unknown recipe {r!r}")
                members.append(rid)
            kind = raw.pop("kind", "meal")
            e = _finish({**raw, "id": cid(kind, f.stem), "type": kind, "members": members, "tags": []})
            ents[e["id"]] = e
    rev = hashlib.sha1((BUNDLE_FORMAT + "".join(sorted(e["id"] + e["crev"] for e in ents.values()))).encode()).hexdigest()[:10]
    return {"entities": ents, "revision": rev}


def index(cat: dict) -> dict:
    """Lightweight listing used by the PWA to offer ethnicity/diet choices."""
    rows = []
    for e in cat["entities"].values():
        if e["type"] in ("recipe", "meal", "batch"):
            rows.append({k: e.get(k) for k in ("id", "type", "name", "ethnicity", "diet", "course", "crev")})
    return {"revision": cat["revision"], "spectrum": SPECTRUM, "items": rows,
            "counts": {t: sum(1 for e in cat["entities"].values() if e["type"] == t)
                       for t in ("ingredient", "equipment", "recipe", "meal", "batch")}}


BUNDLE_FORMAT = "2"  # part of the revision: bump it when what :func:`bundle` sends changes, so clients fetch it again


def bundle(cat: dict, ethnicity=None, diet=None, courses=None) -> list[dict]:
    """Entities for the selected dimensions, plus every recipe they need and all the ingredients and equipment.

    The ingredients and equipment are all sent (they are small) because the user's own recipes link to them too,
    including ones no catalog recipe uses (eg added by ``feed-me doctor``).

    ``diet`` is the *most animal-based* spectrum level wanted: a recipe is included when
    its own level is at or below it.
    """
    ents = cat["entities"]
    eth = {x.lower() for x in ethnicity or []}
    level = SPECTRUM.index(diet) if diet in SPECTRUM else len(SPECTRUM) - 1
    out: dict[str, dict] = {}
    for e in ents.values():
        if e["type"] != "recipe":
            continue
        if eth and not eth & {x.lower() for x in e.get("ethnicity", [])}:
            continue
        if SPECTRUM.index(e["diet"]) > level:
            continue
        if courses and e.get("course") not in courses:
            continue
        out[e["id"]] = e
    for e in ents.values():
        if e["type"] in ("meal", "batch"):
            members = [m for m in e["members"] if m in out]
            if members and len(members) == len(e["members"]):
                out[e["id"]] = e
    needed = {i for i, e in ents.items() if e["type"] in ("ingredient", "equipment")}
    for e in list(out.values()):
        if e["type"] == "recipe":
            needed |= {i["ref"] for i in e["ingredients"] if i.get("ref")}  # free-text ones have none
            needed |= {q["ref"] for q in e["equipment"]}
            for st in e["steps"]:
                needed |= set(st.get("equipment", []))
    for ref in needed:
        if ref in ents:
            out[ref] = ents[ref]
    return sorted(out.values(), key=lambda x: x["id"])
