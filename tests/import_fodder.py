"""Select the import test fodder from the full source data sets (they are far too big to keep in the tree).

    uv run python tests/import_fodder.py [OPEN_RECIPE_ARCHIVE_DIR] [ANYMEAL_RECIPES_MM]
    uv run python tests/import_fodder.py --build        # only regenerate feed-me.jsonl from the committed sources

For each *feature* the importers must handle, the first short recipe that shows it is copied, verbatim, into
``tests/fodder/import/``.  Selection is by rule, not by hand, so the fodder can be regenerated and the README says what each
file is for.  The tests then use only the committed copies.
"""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "fodder" / "import"
sys.path.insert(0, str(HERE.parent / "src"))

from feed_me.importers import archive, mealmaster as mm  # noqa: E402
from feed_me.importers.times import durations, oven_temp_c  # noqa: E402

JAPAN = ("japanese-kitchen", 3)  # the first recipes of the collection the task names are the base of the archive fodder


def assign(cands: dict[str, list]) -> dict:
    """Give each feature a record, preferring one no other feature has taken, so the fodder stays varied.
    ``{record id: (record, [features])}`` in the order chosen."""
    chosen: dict = {}
    for feature, items in cands.items():
        rid, rec = next(((i, r) for i, r in items if i not in chosen), items[0])
        chosen.setdefault(rid, (rec, []))[1].append(feature)
    return chosen


def archive_features(rec: dict, r) -> list[str]:
    found = []
    ings = "\n".join(i.raw for i in r.ingredients)
    if re.search(r"\b(one|two|three)\b.*\b(half|quarter|cupful|cupfuls)\b", ings, re.I):
        found.append("number-words")
    if any(i.qty is None for i in r.ingredients) and "from-directions" not in found:
        from feed_me.importers.interpret import amount_in_directions
        from feed_me.importers.lexicon import split_name

        if any(i.qty is None and amount_in_directions(split_name(i.text)[0], r.directions) for i in r.ingredients):
            found.append("amount-in-directions")
    if re.search(r"[¼½¾⅓⅔⅛]", ings):
        found.append("unicode-fraction")
    if re.search(r"\b\d+ \d+/\d+ (cup|tablespoon|teaspoon)", ings):
        found.append("mixed-number")
    if re.search(r"\(", ings):
        found.append("parenthetical")
    if re.search(r"\d-\d", ings):
        found.append("range")
    if oven_temp_c(r.directions) is not None:
        found.append("oven-temperature")
    if len(durations(r.directions)) >= 3:
        found.append("several-times")
    if rec["culture"] in ("mexico", "sweden"):
        found.append("not-english:" + rec["culture"])
    if not r.directions:
        found.append("no-directions")
    return found


def pick_archive(root: Path) -> list[dict]:
    cands: dict[str, list] = {}
    base = [json.loads(l) for l in (root / "collections" / JAPAN[0] / "recipes.jsonl").read_text().splitlines()[: JAPAN[1]]]
    cands["japanese-kitchen-start"] = [(r["slug"], r) for r in base]
    for r in base[1:]:
        cands.setdefault("japanese-kitchen-start", []).append((r["slug"], r))
    for path in sorted((root / "collections").glob("*/recipes.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            if len(rec["body"]) > 1500:
                continue
            r = archive.parse_record(rec)
            for feature in archive_features(rec, r):
                if len(cands.setdefault(feature, [])) < 8:
                    cands[feature].append((rec["slug"], rec))
    chosen = assign({k: v for k, v in cands.items() if k != "japanese-kitchen-start"})
    out = [dict(r, _feature="japanese-kitchen-start") for _, r in cands["japanese-kitchen-start"][:JAPAN[1]]]
    out += [dict(rec, _feature=", ".join(fs)) for rec, fs in chosen.values() if rec["slug"] not in {o["slug"] for o in out}]
    return out


def raw_records(path: Path):
    """``(raw lines, parsed)`` for each Meal-Master record, copying the bytes as they are."""
    cur = None
    with open(path, "rb") as f:
        for raw in f:
            line = mm.decode(raw.rstrip(b"\r\n"))
            if cur is None:
                if mm._START.match(line):
                    cur = [raw]
            else:
                cur.append(raw)
                if mm._END.match(line):
                    lines = [mm.decode(x.rstrip(b"\r\n")) for x in cur[:-1]]
                    yield cur, mm.parse_recipe(lines)
                    cur = None


def mm_features(raw: list[bytes], r) -> list[str]:
    text = b"".join(raw).decode("latin-1")
    found = []
    if r is None:
        return found
    if not r.ingredients:
        found.append("no-ingredients")
        return found
    if "Pro-Exchange" in text.splitlines()[0]:
        found.append("pro-exchange")
    if re.search(r"^.{41}\s*\d+(?:/\d+)?\s+[a-zA-Z]{1,2}\s", text, re.M) and "two-column" not in found:
        found.append("two-column")
    if any(i.group for i in r.ingredients):
        found.append("sections")
    if re.search(r"^ {11}-", text, re.M):
        found.append("continuation")
    if re.search(r"^ {8,10}\d+ +[a-z]{1,2} ", text, re.M):
        found.append("wide-amount")
    if re.search(r"^ +[=*~-]{2,} ?\w.*[=*~-]{2,}$", text, re.M) and re.search(r"^ {11}[=*~]", text, re.M):
        found.append("banner-section")
    if oven_temp_c(r.directions) is not None and durations(r.directions):
        found.append("oven-temperature")
    if r.people:
        found.append("recipe-by")
    if r.yield_qty is None:
        found.append("no-yield")
    if r.yield_qty is not None and r.yield_qty.u != "portion":
        found.append("yield-in-things")
    if any(i.qty is not None and i.qty.u == "each" and "x" in text[:0] for i in r.ingredients):
        found.append("each")
    if len(r.ingredients) <= 6 and r.directions and len(raw) < 30 and not r.people:
        found.append("plain")
    return found


def pick_anymeal(path: Path, limit: int = 120_000) -> list[tuple[str, list[bytes]]]:
    cands: dict[str, list] = {}
    seen: dict[str, list[list[bytes]]] = {}
    for n, (raw, r) in enumerate(raw_records(path)):
        if n >= limit:
            break
        if r is None or sum(map(len, raw)) > 2600:
            continue
        for feature in mm_features(raw, r):
            if len(cands.setdefault(feature, [])) < 8:
                cands[feature].append((n, raw))
        seen.setdefault(r.key, []).append(raw)
    chosen = assign(cands)
    out = [(", ".join(fs), raw) for raw, fs in chosen.values()]
    twice = next((v for v in seen.values() if len(v) >= 2 and sum(map(len, v[0])) < 1500), None)
    if twice:
        out += [("duplicate (the same recipe posted twice)", twice[0]), ("duplicate (the same recipe posted twice)", twice[1])]
    return out


def build():
    """What importing the committed source fodder gives, with deterministic times and identifiers: ``(lines, report)``."""
    from feed_me.env import Env
    from feed_me.importers import Importer
    from feed_me.store import Store

    store = Store()
    imp = Importer(store, env=Env.deterministic("import-fodder"))
    imp.run(archive.parse_file(OUT / "open-recipe-archive.jsonl"))
    imp.run(mm.parse_file(OUT / "anymeal.mm"))
    return store.export_lines(), imp.report


def write_built() -> None:
    from feed_me.jsonl import write_lines

    lines, report = build()
    with open(OUT / "feed-me.jsonl", "w", encoding="utf-8") as f:
        write_lines(lines, f)
    print(f"{len(lines)} lines in feed-me.jsonl; {report.recipes} recipes, {report.ingredients} ingredients, "
          f"{report.equipment} equipment, {len(report.skipped)} skipped, {report.duplicates} duplicates")


def main(argv: list[str]) -> None:
    if "--build" in argv:  # only redo the output, from the committed sources
        write_built()
        return
    root = Path(argv[1] if len(argv) > 1 else HERE.parent.parent / "open-recipe-archive")
    mmf = Path(argv[2] if len(argv) > 2 else HERE.parent.parent / "anymeal" / "recipes.mm")
    OUT.mkdir(parents=True, exist_ok=True)
    recs = pick_archive(root)
    features = {r["slug"]: r.pop("_feature") for r in recs}
    (OUT / "open-recipe-archive.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs), encoding="utf-8")
    picks = pick_anymeal(mmf)
    seen_raw, blocks, mm_features_by_title = set(), [], []
    for feature, raw in picks:
        key = b"".join(raw)
        if key in seen_raw and feature != "duplicate":
            continue
        seen_raw.add(key)
        blocks.append(b"".join(raw))
        mm_features_by_title.append((feature, mm.decode(raw[2].rstrip(b"\r\n")).strip().removeprefix("Title:").strip()))
    (OUT / "anymeal.mm").write_bytes(b"\r\n".join(b.rstrip(b"\r\n") for b in blocks) + b"\r\n")
    lines = ["# What each import fodder recipe is for", "", "Generated by `tests/import_fodder.py`; do not edit.", "",
             "## open-recipe-archive.jsonl", ""]
    lines += [f"- `{slug}`: {feature}" for slug, feature in features.items()]
    lines += ["", "## anymeal.mm", ""]
    lines += [f"- {title}: {feature}" for feature, title in mm_features_by_title]
    (OUT / "FEATURES.md").write_text("\n".join(lines) + "\n")
    print(f"{len(recs)} archive recipes, {len(blocks)} Meal-Master recipes in {OUT}")
    write_built()


if __name__ == "__main__":
    main(sys.argv)
