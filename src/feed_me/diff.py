"""What changed between two bodies: for history views and for reviewing an update before accepting it.

Parts (foods, steps, menu members) are matched by their key, so renaming a step is a change to that step, not a removal and an
addition (identity 4.1: a part keeps its key across versions).  Values are compared whole: a changed list of allocations is one
changed field of its step.
"""

PART_LISTS = {"foods": "pkey", "steps": "pkey", "members": "mkey"}
IGNORED = {"prev", "schema", "lid", "author"}


def _changes(old: dict, new: dict, skip=()) -> dict:
    out = {}
    for k in sorted(set(old) | set(new)):
        if k in skip:
            continue
        a, b = old.get(k), new.get(k)
        if a != b:
            out[k] = {"old": a, "new": b}
    return out


def diff(old: dict, new: dict) -> dict:
    """``{"fields": {...}, "foods": {"added": [...], "removed": [...], "changed": {key: {...}}}, "steps": ..., "members": ...}``.

    Only lists that have something to report appear.  ``added`` and ``removed`` hold the parts themselves.
    """
    out: dict = {}
    fields = _changes(old, new, skip=IGNORED | set(PART_LISTS))
    if fields:
        out["fields"] = fields
    for name, key in PART_LISTS.items():
        a = {p[key]: p for p in old.get(name, [])}
        b = {p[key]: p for p in new.get(name, [])}
        part = {
            "added": [b[k] for k in sorted(set(b) - set(a))],
            "removed": [a[k] for k in sorted(set(a) - set(b))],
            "changed": {k: c for k in sorted(set(a) & set(b)) if (c := _changes(a[k], b[k]))},
        }
        part = {k: v for k, v in part.items() if v}
        if part:
            out[name] = part
    return out


def summary(d: dict) -> list[str]:
    """A few plain lines about a diff, for a list of changes."""
    lines = []
    for k, c in d.get("fields", {}).items():
        lines.append(f"{k}: {c['old']!r} -> {c['new']!r}")
    for name in PART_LISTS:
        p = d.get(name, {})
        for x in p.get("added", []):
            lines.append(f"added {name[:-1]} {x.get('name') or x.get('pkey') or x.get('mkey')}")
        for x in p.get("removed", []):
            lines.append(f"removed {name[:-1]} {x.get('name') or x.get('pkey') or x.get('mkey')}")
        for key, c in p.get("changed", {}).items():
            for f, v in c.items():
                lines.append(f"{name[:-1]} {key} {f}: {v['old']!r} -> {v['new']!r}")
    return lines
