"""A contrived generation 2 (and 3) of the schema, for exercising evolution.  Never shipped.

Generation 2 (breaking) changes, relative to generation 1:
  - an ingredient's ``density`` is renamed ``density_g_ml`` (an upcaster maps it),
  - an ingredient may have ``seasons`` (a new, sorted set: the sort rules of generation 2 know it),
  - a user's ``units`` value ``us`` is renamed ``us_customary`` (a record upcaster maps it),
  - the table layout gains a table (layout migration 2).
Generation 3 (additive) changes nothing a reader needs: it exists to test chains of upcasts.
"""

import json
import shutil
from pathlib import Path

from feed_me.generations import DEFAULT, Migration, generation_from_directory

SEASONS = ["spring", "summer", "autumn", "winter"]
G1 = Path(DEFAULT.generation(1).root)

MIGRATION_SQL = """\
CREATE TABLE ingredient_season (
  vid    TEXT NOT NULL REFERENCES version (vid) ON DELETE CASCADE,
  season TEXT NOT NULL,
  PRIMARY KEY (vid, season)
) WITHOUT ROWID;
"""


def up_body(body: dict) -> dict:
    if body["type"] == "ingredient" and "density" in body:
        body["density_g_ml"] = body.pop("density")
    return body


def up_record(rec: dict) -> dict:
    if rec["type"] == "user" and rec.get("units") == "us":
        rec["units"] = "us_customary"
    return rec


def _write(path: Path, doc: dict) -> None:
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")


def _copy_generation(src: Path, dst: Path, n: int) -> None:
    shutil.copytree(src, dst)
    for f in (dst / "json").glob("*.json"):
        text = f.read_text().replace(f"/schema/{n - 1}/", f"/schema/{n}/")
        doc = json.loads(text)
        if f.name == "body.json":
            doc["$defs"]["header"]["properties"]["schema"]["const"] = n
        _write(f, doc)


def make_generation_2(root: Path):
    g2 = root / "g2"
    _copy_generation(G1, g2, 2)
    body = json.loads((g2 / "json" / "body.json").read_text())
    props = body["$defs"]["ingredient"]["allOf"][2]["properties"]
    props["density_g_ml"] = props.pop("density")
    props["seasons"] = {"type": "array", "items": {"enum": SEASONS}, "minItems": 1, "uniqueItems": True}
    _write(g2 / "json" / "body.json", body)
    rec = json.loads((g2 / "json" / "record.json").read_text())
    rec["$defs"]["user"]["allOf"][1]["properties"]["units"]["enum"] = ["metric", "us_customary"]
    _write(g2 / "json" / "record.json", rec)
    canon = json.loads((g2 / "canon.json").read_text())
    canon["sorted_string_sets"].append("seasons")
    _write(g2 / "canon.json", canon)
    return generation_from_directory(2, "breaking", "contrived: density renamed, seasons added, units renamed", g2)


def make_generation_3(root: Path, g2_root: Path):
    g3 = root / "g3"
    _copy_generation(g2_root, g3, 3)
    return generation_from_directory(3, "additive", "contrived: nothing a reader needs", g3)


def registry_2(root: Path):
    g2 = make_generation_2(root)
    return DEFAULT.extended([g2], {2: up_body}, {2: up_record}, [Migration(2, "ingredient-season", MIGRATION_SQL)])


def registry_3(root: Path):
    r2 = registry_2(root)
    g3 = make_generation_3(root, root / "g2")
    return r2.extended([g3])
