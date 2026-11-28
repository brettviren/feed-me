"""Shared helpers for the tests: relabeling part keys, and small mutation utilities."""

import copy


def relabel(body: dict) -> dict:
    """Rename every part key (pkey, akey, mkey) of a graph body in an order that does not depend on the keys.

    Two bodies that differ only in the random keys of their parts relabel to the same thing.  Steps are ranked by
    ``seq``, then content; foods by their producing step and role; allocations by step and content.
    """
    b = copy.deepcopy(body)
    steps = b.get("steps", [])
    foods = b.get("foods", [])
    members = b.get("members", [])

    def content(d, drop=("pkey", "akey", "mkey", "in", "out", "holds", "loads", "equipment")):
        return repr(sorted((k, repr(v)) for k, v in d.items() if k not in drop))

    steps.sort(key=lambda s: (s.get("seq", 10**9), content(s)))
    step_rank = {s["pkey"]: i for i, s in enumerate(steps)}
    producer, consumer = {}, {}
    for s in steps:
        for f in s.get("out", []):
            producer[f] = step_rank[s["pkey"]]
        for f in s.get("in", []):
            consumer[f] = step_rank[s["pkey"]]
    foods.sort(key=lambda f: (f["pkey"] in producer, f.get("seq", 10**9), producer.get(f["pkey"], -1),
                              consumer.get(f["pkey"], -1), content(f, drop=("pkey", "holds"))))
    members.sort(key=lambda m: content(m, drop=("mkey",)))

    mapping: dict[str, str] = {}

    def new(old, prefix):
        mapping[old] = f"{prefix}{len(mapping):07d}".replace("0", "a").replace("1", "b").replace("2", "c")[:8].ljust(8, "a")
        return mapping[old]

    for m in members:
        new(m["mkey"], "m")
    for f in foods:
        new(f["pkey"], "f")
    for s in steps:
        new(s["pkey"], "s")
        for a in sorted(s.get("equipment", []), key=lambda a: content(a, drop=("akey",))):
            new(a["akey"], "a")

    def fix(ref):
        if "." in ref:
            mk, pk = ref.split(".")
            return f"{mapping[mk]}.{pk}"
        return mapping[ref]

    for m in members:
        m["mkey"] = mapping[m["mkey"]]
    for f in foods:
        f["pkey"] = mapping[f["pkey"]]
        if "holds" in f:
            f["holds"] = sorted(mapping[k] for k in f["holds"])
    for s in steps:
        s["pkey"] = mapping[s["pkey"]]
        for k in ("in", "out"):
            if k in s:
                s[k] = sorted(fix(x) for x in s[k])
        for a in s.get("equipment", []):
            a["akey"] = mapping[a["akey"]]
        if "loads" in s:
            s["loads"] = {mapping[k]: v for k, v in s["loads"].items()}
    steps.sort(key=lambda s: s["pkey"])
    foods.sort(key=lambda f: f["pkey"])
    members.sort(key=lambda m: m["mkey"])
    for s in steps:
        if "equipment" in s:
            s["equipment"].sort(key=lambda a: a["akey"])
    return b


def find(items: list[dict], **match) -> dict:
    """The one dict in ``items`` with all the given field values."""
    found = [i for i in items if all(i.get(k) == v for k, v in match.items())]
    assert len(found) == 1, f"{match}: {len(found)} matches"
    return found[0]
