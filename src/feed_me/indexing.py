"""Derived index rows of a version body (what the SQL ``version_*`` tables hold).

Pure functions.  The store writes the rows; keeping them here means a second implementation (or a test) can compute the
same rows without a database.
"""

from . import refs


def index_rows(body: dict) -> dict[str, list[tuple]]:
    """Rows for each derived table, keyed by table name, for one body (the ``vid`` column is left to the caller)."""
    rows: dict[str, list[tuple]] = {
        "version_prev": [(p,) for p in body.get("prev", [])],
        "version_from": [(c,) for c in body.get("from", [])],
        "version_dep": sorted(set(refs.dependencies(body))),
        "version_blob": [(b,) for b in sorted(set(refs.blobs(body)))],
        "version_tag": [(t,) for t in body.get("tags", [])],
        "version_edge": [],
        "ingredient_use": [],
        "equipment_use": [],
    }
    for s in body.get("steps", []):
        for ref in s.get("in", []):
            rows["version_edge"].append((s["pkey"], ref, "in"))
        for ref in s.get("out", []):
            rows["version_edge"].append((s["pkey"], ref, "out"))
        for a in s.get("equipment", []):
            if isinstance(a["equipment"], str):
                rows["equipment_use"].append((s["pkey"], a["akey"], a["equipment"]))
    for f in body.get("foods", []):
        if isinstance(f.get("ingredient"), str):
            q = f.get("qty", {})
            rows["ingredient_use"].append((f["pkey"], f["ingredient"], q.get("v"), q.get("u")))
    rows["version_dep"] = [tuple(r) for r in rows["version_dep"]]
    return rows


def search_text(body: dict) -> tuple[str, str, str, str]:
    """``(name, title, description, text)`` for the full-text index: text gathers step text and notes."""
    parts = [s["text"] for s in body.get("steps", []) if "text" in s]
    parts += [s["description"] for s in body.get("steps", []) + body.get("foods", []) if "description" in s]
    if "notes" in body:
        parts.append(body["notes"])
    return body.get("name", ""), body.get("title", ""), body.get("description", ""), "\n".join(parts)
