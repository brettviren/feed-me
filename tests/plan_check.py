"""An independent validator of a timeline result (docs/design/derived-plans.md 3.9), written without the solver's code, and a generator of random problems.

``violations`` returns what is wrong with ``result`` for ``problem``: precedence, cooks, capacity and state of every unit, and that every allocation is held over its chain."""

import random
from fractions import Fraction


def violations(p: dict, r: dict) -> list[str]:
    errs: list[str] = []
    st = r["starts"]
    tasks = {t["id"]: t for t in p["tasks"]}
    dur = {i: t["duration"] for i, t in tasks.items()}
    K = p["cooks"]
    for i, t in tasks.items():
        for q in t.get("after", []):
            if st[q] + dur[q] > st[i]:
                errs.append(f"precedence {q} -> {i}")
    for x in sorted(set(st.values())):
        n = sum(min(t.get("cooks", 1), K) for i, t in tasks.items() if min(t.get("active", 0), t["duration"]) and st[i] <= x < st[i] + min(t.get("active", 0), t["duration"]))
        if n > K:
            errs.append(f"cooks {n} at {x}")
    kinds = p.get("kinds", {})
    chains = {a["id"]: a for a in p.get("allocs", [])}
    inf = float("inf")
    for a in chains.values():
        units = kinds.get(a["kind"], {}).get("units", [])
        if not any(u.get("capacity") is not None for u in units):
            continue
        a["_first"] = st[a["chain"][0]]
        a["_last"] = max(st[c] + dur[c] for c in a["chain"])
    def share_at(a, x, i):
        cur = None
        for c in a["chain"]:
            if st[c] <= x:
                v = a.get("loads", {}).get(c, a.get("load", 1))
                cur = (v if isinstance(v, int) else (v[i] if i < len(v) else 0))
        return cur or 0
    times = sorted({st[i] for i in st} | {a[k] for a in chains.values() if "_first" in a for k in ("_first", "_last")})
    for aid, units in r["units"].items():
        a = chains[aid]
        if "_first" not in a:
            continue
        kind_units = kinds[a["kind"]]["units"]
        if len(set(units)) != len(units):
            errs.append(f"{aid} holds a unit twice")
    for kind, kv in kinds.items():
        units = kv["units"]
        tol = {k: Fraction(v) for k, v in kv.get("tolerance", {}).items()}
        for u, unit in enumerate(units):
            cap = unit.get("capacity")
            if cap is None:
                continue
            for x in times:
                live = [(a, r["units"][a["id"]].index(u)) for a in chains.values() if a["kind"] == kind and "_first" in a and a["id"] in r["units"] and u in r["units"][a["id"]] and a["_first"] <= x < a["_last"]]
                tot = sum(share_at(a, x, i) for a, i in live)
                if tot > cap:
                    errs.append(f"capacity {kind}[{u}] {tot}>{cap} at {x}")
                for j, (a, _) in enumerate(live):
                    for b, _ in live[j + 1:]:
                        sa = {k: Fraction(v) for k, v in a.get("state", {}).items()}
                        sb = {k: Fraction(v) for k, v in b.get("state", {}).items()}
                        if any(abs(v - sb[k]) > tol.get(k, 0) for k, v in sa.items() if k in sb):
                            errs.append(f"state {a['id']} {b['id']} on {kind}[{u}] at {x}")
    return errs


def random_problem(seed: int) -> dict:
    rng = random.Random(seed)
    n = rng.randint(3, 14)
    tasks = []
    for i in range(n):
        d = rng.choice([0, 60, 300, 600, 1200, 1800]) if i else 300
        a = rng.choice([0, 0, d // 2, d]) if d else 0
        after = [f"t{j}" for j in range(i) if rng.random() < 0.25]
        tasks.append({"id": f"t{i}", "duration": d, "active": a, "after": after, **({"cooks": rng.choice([1, 1, 2])} if a else {})})
    kinds = {"oven": {"units": [{"capacity": c} for c in rng.choice([[1], [2], [3, 1], [3], [2, 2]])], "tolerance": {"temp": "10"}}, "burner": {"units": [{"capacity": 1}, {"capacity": 1}]}}
    allocs = []
    for i, t in enumerate(tasks):
        if rng.random() < 0.3 and t["duration"]:
            k = rng.choice(["oven", "burner"])
            chain = [t["id"]]
            succ = [u["id"] for u in tasks if t["id"] in u.get("after", []) and u["duration"]]
            if succ and rng.random() < 0.5:
                chain.append(rng.choice(succ))
            a = {"id": f"a{i}", "kind": k, "count": rng.choice([1, 1, 2]), "load": rng.choice([0, 1, 1]), "chain": chain, "loads": {chain[-1]: rng.choice([1, 2, [2, 1]])}}
            if k == "oven":
                a["state"] = {"temp": rng.choice(["180", "200", "205"])}
            allocs.append(a)
    return {"cooks": rng.randint(1, 3), "kinds": kinds, "tasks": tasks, "allocs": allocs}
