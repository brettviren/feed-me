"""The shopping-list derivation (docs/design/derived-plans.md 4): what to buy for a set of demands, given what the kitchen has and the order of a store's aisles.

Everything here is a pure function of plain JSON, with exact rational arithmetic, so that Python and the PWA's JavaScript give the same items byte for byte
(``tests/vectors/list.json``).  :mod:`feed_me.shoplist` is the half that reads the library and the stored records.
"""

import unicodedata
from fractions import Fraction
from math import ceil

from .generations import DEFAULT

#: The aisle vocabulary in its own order (schema.md 4.1): the order of aisles a store does not list.
VOCABULARY = ("produce", "bakery", "meat", "seafood", "dairy", "refrigerated", "frozen", "grains", "canned", "baking", "condiments", "international", "spices",
              "snacks", "beverages", "other", "equipment", "staples")


def _factors() -> tuple[dict[str, Fraction], dict[str, Fraction]]:
    u = DEFAULT.current_generation.units
    return {k: Fraction(v) for k, v in u.mass.items()}, {k: Fraction(v) for k, v in u.volume.items()}


MASS, VOLUME = _factors()


def dimension(unit: str) -> str:
    return "mass" if unit in MASS else "volume" if unit in VOLUME else "count"


def to_grams(v: Fraction, unit: str, ing: dict) -> Fraction | None:
    """Grams in ``v`` of ``unit`` of this ingredient, or ``None`` when its data does not say."""
    if unit in MASS:
        return v * MASS[unit]
    grams_per = ing.get("grams_per", {})
    if unit in grams_per:
        return v * Fraction(grams_per[unit])
    if unit in VOLUME and ing.get("density"):
        return v * VOLUME[unit] * Fraction(ing["density"])
    return None


def from_grams(g: Fraction, unit: str, ing: dict) -> Fraction | None:
    if unit in MASS:
        return g / MASS[unit]
    grams_per = ing.get("grams_per", {})
    if unit in grams_per:
        return g / Fraction(grams_per[unit])
    if unit in VOLUME and ing.get("density"):
        return g / (VOLUME[unit] * Fraction(ing["density"]))
    return None


def convert(v: Fraction, unit: str, to: str, ing: dict) -> Fraction | None:
    """``v`` of ``unit`` expressed in ``to`` for this ingredient, exactly; ``None`` when the two cannot be compared."""
    if unit == to:
        return v
    if dimension(unit) == dimension(to) and dimension(unit) != "count":
        table = MASS if dimension(unit) == "mass" else VOLUME
        return v * table[unit] / table[to]
    g = to_grams(v, unit, ing)
    return None if g is None else from_grams(g, to, ing)


def decimal(x: Fraction, places: int, *, up: bool) -> str:
    """The normalized decimal string of a non-negative rational, rounded up (needs) or half up (the supply) at ``places`` decimals."""
    scaled = x * 10**places
    n = ceil(scaled) if up else (scaled.numerator * 2 + scaled.denominator) // (2 * scaled.denominator)
    whole, frac = divmod(n, 10**places)
    text = f"{whole}.{frac:0{places}d}".rstrip("0").rstrip(".")
    return text or "0"


def _fold(name: str) -> str:
    return unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()


def identity(item: dict) -> str:
    """What makes two derived items the same line across refreshes: the canonical ingredient's lineage and the unit."""
    return f"{item['lid']}|{item['qty']['u']}"


def derive(demands: list[dict], supply: list[dict], aisles: list[str] | None = None) -> dict:
    """The items to buy.

    ``demands`` are ``{ingredient, lid, name, aisle, staple?, density?, grams_per?, qty: {v, u}, source}`` in source order, with ``ingredient`` the canonical
    version; ``supply`` is ``[{ingredient, qty}]``; ``aisles`` is the store's order, front to back.  Returns ``{items, covered, notes}``: items sorted by aisle,
    name and unit; ``covered`` the ingredients the supply already has enough of; ``notes`` where supply was in a unit that could not be compared.
    """
    groups: dict[str, list[dict]] = {}
    for d in demands:
        groups.setdefault(d["ingredient"], []).append(d)
    items: list[dict] = []
    covered: list[dict] = []
    notes: list[dict] = []
    for key, ds in groups.items():
        ing = ds[0]
        target = ds[0]["qty"]["u"]
        total = Fraction(0)
        leftover: dict[str, Fraction] = {}
        sources: dict[str, set[str]] = {}
        for d in ds:
            v, u = Fraction(d["qty"]["v"]), d["qty"]["u"]
            c = convert(v, u, target, ing)
            if c is None:
                leftover[u] = leftover.get(u, Fraction(0)) + v
                sources.setdefault(u, set()).add(d["source"])
            else:
                total += c
                sources.setdefault(target, set()).add(d["source"])
        have = [s for s in supply if s["ingredient"] == key]
        for s in have:
            v, u = Fraction(s["qty"]["v"]), s["qty"]["u"]
            c = convert(v, u, target, ing)
            if c is not None:
                total -= c
            elif u in leftover:
                leftover[u] -= v
            else:
                notes.append({"code": "supply-unit", "ingredient": key, "name": ing["name"], "have": s["qty"], "need_unit": target})
        if ing.get("staple") and have:
            covered.append({"ingredient": key, "name": ing["name"]})
            continue
        lines = ([(target, total)] if target in sources else []) + sorted(leftover.items())
        made = False
        for unit, amount in lines:
            if amount > 0:
                items.append({"key": f"{ing['lid']}|{unit}", "ingredient": key, "lid": ing["lid"], "name": ing["name"], "aisle": ing["aisle"],
                              "qty": {"v": decimal(amount, 3, up=True), "u": unit}, "from": sorted(sources[unit]), "staple": bool(ing.get("staple"))})
                made = True
        if not made:
            covered.append({"ingredient": key, "name": ing["name"]})
    order = {a: i for i, a in enumerate(aisles or [])}
    vocab = {a: i for i, a in enumerate(VOCABULARY)}
    items.sort(key=lambda i: (order.get(i["aisle"], len(order) + vocab.get(i["aisle"], len(vocab))), _fold(i["name"]), i["qty"]["u"]))
    return {"items": items, "covered": covered, "notes": notes}


def refresh(stored: list[dict], derived: list[dict]) -> dict:
    """Compare a stored list's derived items with a fresh derivation, by identity: ``{add, change, gone, same}``.

    ``stored`` are the list's items (each with a ``lid`` of its canonical ingredient, ``qty`` and ``from``; ``manual`` and ``deleted`` as in the record); manual items
    are not looked at (a manual item that still has its ``from`` is a derived one the person edited: it keeps its line, so the derived one is not added beside it) and a
    deleted (removed) derived item is never added back.  ``change`` pairs the stored item with the new one.
    """
    mine = {identity(i): i for i in stored if not i.get("manual")}
    edited = {identity(i) for i in stored if i.get("manual") and i.get("from")}      # a derived item the person changed still stands for its line
    add, change, same, seen = [], [], [], set()
    for d in derived:
        k = identity(d)
        seen.add(k)
        old = mine.get(k)
        if k in edited:
            continue
        if old is None:
            add.append(d)
        elif old.get("deleted"):
            continue
        elif old["qty"] != d["qty"] or sorted(old.get("from", [])) != sorted(d.get("from", [])):
            change.append({"old": old, "new": d})
        else:
            same.append(old)
    gone = [i for k, i in mine.items() if k not in seen and not i.get("deleted")]
    return {"add": add, "change": change, "gone": gone, "same": same}


def apply_to_supply(supply: list[dict], checked: list[dict]) -> list[dict]:
    """What shopping adds to the supply: for each checked item, the supply item (by ``eid``) to raise and its new quantity, or ``eid: None`` for a new one.

    ``supply`` is ``[{eid, ingredient, qty, density?, grams_per?}]``; ``checked`` is ``[{ingredient, lid, name, qty, density?, grams_per?}]`` with the amount to add.  An
    amount is added to a supply item of the same ingredient it converts to (exactly; written to 6 decimals, half up); otherwise it is a new supply item.
    Several checked items of one ingredient accumulate.
    """
    have = {s["eid"]: {"eid": s["eid"], "ingredient": s["ingredient"], "unit": s["qty"]["u"], "v": Fraction(s["qty"]["v"])} for s in supply}
    changed: dict[str | None, dict] = {}
    new: list[dict] = []
    for c in checked:
        v, u = Fraction(c["qty"]["v"]), c["qty"]["u"]
        for s in have.values():
            if s["ingredient"] == c["ingredient"]:
                x = convert(v, u, s["unit"], c)
                if x is not None:
                    s["v"] += x
                    changed[s["eid"]] = s
                    break
        else:
            for n in new:
                if n["ingredient"] == c["ingredient"] and n["unit"] == u:
                    n["v"] += v
                    break
            else:
                new.append({"eid": None, "ingredient": c["ingredient"], "name": c.get("name"), "unit": u, "v": v})
    return [{"eid": s["eid"], "ingredient": s["ingredient"], "qty": {"v": decimal(s["v"], 6, up=False), "u": s["unit"]}} for s in changed.values()] + \
           [{"eid": None, "ingredient": n["ingredient"], "qty": {"v": decimal(n["v"], 6, up=False), "u": n["unit"]}} for n in new]
