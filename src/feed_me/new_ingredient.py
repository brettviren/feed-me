"""Adding an ingredient to the built-in catalog from a plain-text block, for ``feed-me doctor``.

When a recipe line names an ingredient the catalog lacks, the admin (in ``$EDITOR``) or the LLM can supply it.  The
ingredient is described by a block in the doctor's form, and the lines it satisfies answer ``+slug``::

    7: 1 tbsp poppy seeds  => +poppy-seeds

    +poppy-seeds
      name: Poppy seeds
      aisle: spices
      animal: none
      nutrition: kcal=525 protein=18 ...
      desc: Tiny blue-grey seeds.

:func:`parse_blocks` reads the blocks, :func:`build_doc` checks one and turns it into the compact form of
``ingredients.json``, :func:`block_text` writes one back out, and :func:`add_to_catalog` appends it to the file.
"""

import json
import os
import re
from datetime import date
from pathlib import Path

from . import catalog
from .suggest import valid_slug

# shopping aisles an ingredient can be in (the PWA's list less the two that are not places: equipment and staples)
AISLES = ["produce", "bakery", "meat", "seafood", "dairy", "refrigerated", "frozen", "grains", "canned", "baking",
          "condiments", "international", "spices", "snacks", "beverages", "other"]
KEYS = ("name", "aisle", "animal", "nutrition", "desc", "uses", "aka", "allergens", "each", "density", "units", "wiki", "staple")
HEADER_RE = re.compile(r"^\s*\+([A-Za-z0-9][A-Za-z0-9-]*)\s*$")
KEY_RE = re.compile(r"^\s*([a-z_]+)\s*:\s*(.*)$")

SPEC = f"""\
To use an ingredient the catalog lacks, write +slug after the => (a new slug of lowercase words joined by hyphens, never one
from the list of existing slugs) and describe the ingredient in a block after the numbered lines.  Lines that need the
same new ingredient share one block:

+poppy-seeds
  name: Poppy seeds
  aisle: spices
  animal: none
  nutrition: kcal=525 protein=18 carb=28 fat=42 satfat=4.5 fiber=19.5 sugar=3 sodium=26 chol=0 calcium=1438 iron=9.8 potassium=719 vitc=1 vita=0
  desc: Tiny blue-grey seeds with a nutty taste.
  uses: Baked on bread and bagels, in dressings and cakes.
  aka: poppyseed
  allergens: none
  units: tbsp=9 tsp=3
  wiki: Poppy_seed

Only name and aisle are required.  aisle is one of: {", ".join(AISLES)}.  animal is the most animal-derived thing it is made
from: none, dairy, egg, honey, fish, shellfish, poultry, pork, beef, lamb or red (default none).  nutrition is per 100 g and
needs all 14 values shown or none.  units are grams per cup, tbsp, tsp, can...; each is the grams of one whole item and
density the grams per ml.  allergens are words like gluten, milk, egg, soy, nuts, sesame, fish.  staple: yes for something
everyone has at home."""


class NewIngredientError(Exception):
    pass


# -- reading the blocks ------------------------------------------------------------------------------------------
def parse_blocks(text: str) -> tuple[dict[str, dict[str, str]], list[str]]:
    """The ``+slug`` blocks of a form: ``({slug: {key: text}}, problems)``.

    A block is a ``+slug`` line followed by ``key: value`` lines; it ends at the first other line that is not blank or
    a comment (in the form that is the next numbered line or the next block).
    """
    blocks: dict[str, dict[str, str]] = {}
    problems: list[str] = []
    cur = None
    for raw in text.splitlines():
        m = HEADER_RE.match(raw)
        if m and not raw.lstrip().startswith("#"):
            cur = m.group(1).lower()
            if cur in blocks:
                problems.append(f"+{cur} is described twice")
            blocks[cur] = {}
            continue
        if cur is None or not raw.strip() or raw.lstrip().startswith("#"):
            continue
        k = KEY_RE.match(raw)
        if not k or "=>" in raw:
            cur = None
            continue
        key, value = k.group(1), k.group(2).split("  #")[0].strip()
        if key not in KEYS:
            problems.append(f"+{cur}: unknown key {key!r} (the keys are {', '.join(KEYS)})")
        else:
            blocks[cur][key] = value
    return blocks, problems


def _numbers(text: str, what: str) -> dict[str, float]:
    out = {}
    for tok in text.replace(",", " ").split():
        k, eq, v = tok.partition("=")
        try:
            if not eq or not k:
                raise ValueError
            out[k.lower()] = float(v)
        except ValueError:
            raise NewIngredientError(f"{what}: {tok!r} should look like name=number")
    return out


def _num(x: float):
    return int(x) if float(x).is_integer() else round(x, 3)


def _words(text: str) -> list[str]:
    return [w.strip().lower() for w in text.split(",") if w.strip() and w.strip().lower() != "none"]


def build_doc(slug: str, fields: dict[str, str], cat: dict) -> dict:
    """Check one block and return the ingredient as ``ingredients.json`` stores it, or raise :class:`NewIngredientError`."""
    if not valid_slug(slug):
        raise NewIngredientError(f"+{slug}: a slug is lowercase letters, digits and single hyphens")
    if f"cat:ingredient:{slug}" in cat["entities"]:
        raise NewIngredientError(f"+{slug}: {slug} is already in the catalog (write {slug} to link to it)")
    name = fields.get("name", "").strip()
    if not name:
        raise NewIngredientError(f"+{slug}: the block needs a name")
    for i, e in cat["entities"].items():
        if e["type"] == "ingredient" and name.lower() in [e["name"].lower(), *[a.lower() for a in e.get("aka", [])]]:
            raise NewIngredientError(f"+{slug}: {name!r} is already in the catalog as {i.removeprefix('cat:ingredient:')} (write that to link to it)")
    aisle = fields.get("aisle", "").strip().lower()
    if aisle not in AISLES:
        raise NewIngredientError(f"+{slug}: aisle {aisle!r} is not one of {', '.join(AISLES)}")
    animal = (fields.get("animal") or "none").strip().lower()
    if animal not in catalog.ANIMAL_LEVEL:
        raise NewIngredientError(f"+{slug}: animal {animal!r} is not one of {', '.join(catalog.ANIMAL_LEVEL)}")

    doc: dict = {"name": name, "aisle": aisle, "animal": animal}
    if fields.get("nutrition", "").strip():
        n = _numbers(fields["nutrition"], f"+{slug} nutrition")
        if sorted(n) != sorted(catalog.NUTRIENTS):
            missing = [k for k in catalog.NUTRIENTS if k not in n]
            extra = [k for k in n if k not in catalog.NUTRIENTS]
            raise NewIngredientError(f"+{slug}: nutrition needs all of {', '.join(catalog.NUTRIENTS)} or nothing"
                                     + (f" (missing {', '.join(missing)})" if missing else "") + (f" (not a nutrient: {', '.join(extra)})" if extra else ""))
        if any(v < 0 for v in n.values()):
            raise NewIngredientError(f"+{slug}: nutrition cannot be negative")
        doc["n"] = [_num(n[k]) for k in catalog.NUTRIENTS]
    for key in ("desc", "uses"):
        if fields.get(key, "").strip():
            doc[key] = fields[key].strip()
    if _words(fields.get("aka", "")):
        doc["aka"] = _words(fields["aka"])
    for key in ("each", "density"):
        if fields.get(key, "").strip():
            try:
                v = float(fields[key])
            except ValueError:
                v = 0
            if v <= 0:
                raise NewIngredientError(f"+{slug}: {key} must be a number above zero")
            doc[key] = _num(v)
    if _words(fields.get("allergens", "")):
        doc["allergens"] = _words(fields["allergens"])
    if fields.get("units", "").strip():
        units = _numbers(fields["units"], f"+{slug} units")
        if any(v <= 0 for v in units.values()):
            raise NewIngredientError(f"+{slug}: units must be grams above zero")
        doc["units"] = {k: _num(v) for k, v in units.items()}
    if fields.get("wiki", "").strip():
        doc["wiki"] = fields["wiki"].strip().replace(" ", "_")
    if fields.get("staple", "").strip().lower() in ("yes", "true", "y", "1"):
        doc["staple"] = True
    return doc


# -- writing a block ---------------------------------------------------------------------------------------------
def _fmt(x) -> str:
    return str(_num(x))


def block_text(slug: str, doc: dict) -> list[str]:
    """The lines of the block that :func:`build_doc` turns back into ``doc``."""
    out = [f"+{slug}", f"  name: {doc['name']}", f"  aisle: {doc['aisle']}", f"  animal: {doc.get('animal', 'none')}"]
    if "n" in doc:
        out.append("  nutrition: " + " ".join(f"{k}={_fmt(v)}" for k, v in zip(catalog.NUTRIENTS, doc["n"])))
    for key, label in (("desc", "desc"), ("uses", "uses")):
        if doc.get(key):
            out.append(f"  {label}: {doc[key]}")
    if doc.get("aka"):
        out.append("  aka: " + ", ".join(doc["aka"]))
    if doc.get("allergens"):
        out.append("  allergens: " + ", ".join(doc["allergens"]))
    for key in ("each", "density"):
        if key in doc:
            out.append(f"  {key}: {_fmt(doc[key])}")
    if doc.get("units"):
        out.append("  units: " + " ".join(f"{k}={_fmt(v)}" for k, v in doc["units"].items()))
    if doc.get("wiki"):
        out.append(f"  wiki: {doc['wiki']}")
    if doc.get("staple"):
        out.append("  staple: yes")
    return out


# -- the catalog file --------------------------------------------------------------------------------------------
def add_to_catalog(slug: str, doc: dict, root: Path | None = None, via: str = "doctor") -> Path:
    """Append the ingredient to ``ingredients.json``, keeping the file's one-ingredient-per-line layout.

    The text is checked before it replaces the file, so the catalog cannot be left unloadable.
    """
    path = Path(root or catalog.HERE) / "ingredients.json"
    old = path.read_text(encoding="utf-8")
    entry = {**doc, "contributor": {"via": via, "added": date.today().isoformat()}}
    body = old.rstrip()
    if not body.endswith("}"):
        raise NewIngredientError(f"{path} does not look like the ingredient file")
    body = body[:-1].rstrip()
    new = body + ("" if body.endswith("{") else ",") + f"\n{json.dumps(slug)}: {json.dumps(entry, ensure_ascii=False)}\n}}\n"
    try:
        loaded = json.loads(new)
        if slug in json.loads(old) or loaded[slug] != entry:
            raise NewIngredientError(f"{slug} is already in {path.name}")
        catalog.expand_ingredient(slug, entry)
    except (ValueError, KeyError, TypeError) as exc:
        raise NewIngredientError(f"{slug}: cannot be written to the catalog: {exc}") from exc
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(new, encoding="utf-8")
    os.replace(tmp, path)
    catalog.refresh()
    return path
