"""The timeline solver (docs/design/derived-plans.md 3): when each step of a recipe or menu starts, given the cooks and the equipment of a kitchen.

``solve`` is a pure function of a *problem*, plain JSON built by :mod:`feed_me.planning` (the part that reads the store): no store, no clock, no
randomness.  Times are integer seconds, state values are exact decimals, and every choice has a tie rule that ends in the input order, so the answer is the
same in Python and in the PWA's JavaScript (``tests/vectors/plan.json``).  A plan is always produced: what cannot be satisfied is relaxed and reported.

The scheduler is a *parallel schedule generation* (a list scheduler) with the longest remaining chain first, followed by a justification pass on the
time-reversed problem that makes every task as late as the resources allow (``just-in-time``).  It is a good heuristic, not an optimizer.
"""

import math
from fractions import Fraction

INF = math.inf
BIG = 10**12


class PlanError(ValueError):
    """A problem that is not well formed (a cycle, an unknown id)."""


# ---- reading the problem ----------------------------------------------------------------------------------------------------------


class _Alloc:
    """One equipment allocation, normalized: the kind's units it may use, its chain, and the load each chain task puts on each unit held."""

    def __init__(self, a: dict, kinds: dict):
        self.id = a["id"]
        self.kind = a["kind"]
        self.state = {k: Fraction(v) for k, v in a.get("state", {}).items()}
        self.chain = list(a["chain"])
        self.held = bool(a.get("held"))
        units = kinds.get(self.kind, {}).get("units", [])
        self.caps = [INF if u.get("capacity") is None else u["capacity"] for u in units]
        self.tracked = any(u.get("capacity") is not None for u in units)
        self.n = max(1, min(a.get("count", 1), len(self.caps))) if self.caps else 0
        default = a.get("load", 1)
        raw = a.get("loads", {})
        self.shares = {t: self._share(raw.get(t, default)) for t in self.chain}
        now = a.get("load_now", 0)
        self.now = self._share(now)
        base = list(self.shares.values()) + ([self.now] if self.held else [])
        self.peak = [max(s[i] for s in base) for i in range(self.n)] if base else [0] * self.n

    def _share(self, v) -> list[int]:
        out = [v] * self.n if isinstance(v, int) else list(v)[: self.n]
        return out + [0] * (self.n - len(out))

    def reversed(self) -> "_Alloc":
        r = object.__new__(_Alloc)
        r.__dict__ = dict(self.__dict__)
        r.chain = list(reversed(self.chain))
        return r


def _compatible(a: dict, b: dict, tol: dict) -> bool:
    return all(abs(v - b[k]) <= tol.get(k, 0) for k, v in a.items() if k in b)


class _Instance:
    """One scheduling instance: the problem forward, or time-reversed for the justification pass."""

    def __init__(self, tasks, allocs, kinds, cooks, reverse: bool):
        self.ids = [t["id"] for t in tasks]
        self.idx = {t["id"]: i for i, t in enumerate(tasks)}
        self.dur = {t["id"]: t["duration"] for t in tasks}
        self.cook_len = {t["id"]: min(t.get("active", 0), t["duration"]) for t in tasks}
        self.cook_off = {i: (self.dur[i] - self.cook_len[i] if reverse else 0) for i in self.ids}
        self.cooks = {t["id"]: min(t.get("cooks", 1 if self.cook_len[t["id"]] else 0), cooks) for t in tasks}
        fwd = {t["id"]: list(t.get("after", [])) for t in tasks}
        succ: dict[str, list[str]] = {i: [] for i in self.ids}
        for i, ps in fwd.items():
            for q in ps:
                succ[q].append(i)
        self.preds = {i: list(succ[i]) for i in self.ids} if reverse else fwd
        self.succs: dict[str, list[str]] = {i: [] for i in self.ids}
        for i, ps in self.preds.items():
            for q in ps:
                self.succs[q].append(i)
        self.allocs = [a.reversed() if reverse else a for a in allocs]
        self.pin = {t["id"]: t["pin"] for t in tasks if "pin" in t}
        self.kinds = kinds
        self.cook_total = cooks
        self.key = None

    def bottom_levels(self) -> dict[str, int]:
        bl: dict[str, int] = {}

        def level(i):
            if i not in bl:
                bl[i] = self.dur[i] + max((level(s) for s in self.succs[i]), default=0)
            return bl[i]

        for i in self.ids:
            level(i)
        return bl


def _check_acyclic(tasks: list[dict]) -> None:
    ids = {t["id"] for t in tasks}
    if len(ids) != len(tasks):
        raise PlanError("task ids must be unique")
    for t in tasks:
        for q in t.get("after", []):
            if q not in ids:
                raise PlanError(f"{t['id']} comes after unknown task {q}")
    state: dict[str, int] = {}

    def visit(i, by):
        if state.get(i) == 1:
            raise PlanError(f"the tasks form a cycle through {i}")
        if state.get(i) == 2:
            return
        state[i] = 1
        for q in by[i]:
            visit(q, by)
        state[i] = 2

    by = {t["id"]: t.get("after", []) for t in tasks}
    for i in by:
        visit(i, by)


# ---- the schedule generation -------------------------------------------------------------------------------------------------------


def _schedule(inst: _Instance, now: int = 0):
    """Place every task.  Returns ``(start, units, left)``: start times in this instance's own time, the units each allocation holds, and the tasks that could
    never start (a deadlock)."""
    kinds, K = inst.kinds, inst.cook_total
    start: dict[str, int] = {}
    end: dict[str, int] = {}
    windows: list[tuple[int, int, int]] = []          # hands-on windows already placed: (from, to, cooks)
    holds: dict[str, dict] = {}                       # held allocations: {"units": [unit per share], "share": [load per share]}
    on_unit: dict[tuple[str, int], list[str]] = {}    # (kind, unit) -> allocations on it
    assigned: dict[str, list[int]] = {}
    byid = {a.id: a for a in inst.allocs}
    in_chain: dict[str, list[tuple[_Alloc, int]]] = {}
    for a in inst.allocs:
        for pos, tid in enumerate(a.chain):
            in_chain.setdefault(tid, []).append((a, pos))
    tolerance = {k: {s: Fraction(v) for s, v in kv.get("tolerance", {}).items()} for k, kv in kinds.items()}

    def used(kind, unit, exclude=None):
        return sum(holds[h]["share"][holds[h]["units"].index(unit)] for h in on_unit.get((kind, unit), []) if h != exclude)

    def cooks_ok(tid, t):
        n, length = inst.cooks[tid], inst.cook_len[tid]
        if not n or not length:
            return True
        lo = t + inst.cook_off[tid]
        hi = lo + length
        points = {lo} | {w[0] for w in windows if lo < w[0] < hi}
        return all(sum(w[2] for w in windows if w[0] <= p < w[1]) + n <= K for p in points)

    def pick_units(a: _Alloc, share: list[int]):
        """The units for an allocation's first step: for each share, largest peak first, the first unit that can carry the peak, has room for this step's share now,
        and whose holders have a compatible state."""
        chosen: dict[int, int] = {}
        taken: set[int] = set()
        for i in sorted(range(a.n), key=lambda i: (-a.peak[i], i)):
            for u, cap in enumerate(a.caps):
                if u in taken or cap < a.peak[i] or used(a.kind, u) + share[i] > cap:
                    continue
                if any(not _compatible(a.state, byid[h].state, tolerance[a.kind]) for h in on_unit.get((a.kind, u), [])):
                    continue
                chosen[i] = u
                taken.add(u)
                break
            else:
                return None
        return [chosen[i] for i in range(a.n)]

    def take(a: _Alloc, units: list[int], share: list[int]):
        holds[a.id] = {"units": units, "share": list(share)}
        for u in units:
            on_unit.setdefault((a.kind, u), []).append(a.id)
        assigned[a.id] = units

    def try_start(tid, t) -> bool:
        if not cooks_ok(tid, t):
            return False
        undo: list[tuple] = []
        ok = True
        for a, pos in in_chain.get(tid, []):
            if not a.tracked:
                continue
            share = a.shares[tid]
            if pos == 0 and a.id not in holds:
                units = pick_units(a, share)
                if units is None:
                    ok = False
                    break
                take(a, units, share)
                undo.append(("new", a))
            elif a.id in holds:
                h = holds[a.id]
                if any(share[i] > h["share"][i] and used(a.kind, u, exclude=a.id) + share[i] > a.caps[u] for i, u in enumerate(h["units"])):
                    ok = False
                    break
                undo.append(("load", a, list(h["share"])))
                h["share"] = list(share)
        if not ok:
            for kind_, a, *rest in reversed(undo):
                if kind_ == "new":
                    for u in holds[a.id]["units"]:
                        on_unit[(a.kind, u)].remove(a.id)
                    del holds[a.id]
                    del assigned[a.id]
                else:
                    holds[a.id]["share"] = rest[0]
            return False
        _record(tid, t)
        return True

    def _record(tid, t):
        start[tid], end[tid] = t, t + inst.dur[tid]
        if inst.cooks[tid] and inst.cook_len[tid]:
            lo = t + inst.cook_off[tid]
            windows.append((lo, lo + inst.cook_len[tid], inst.cooks[tid]))

    def release(t):
        for aid in list(holds):
            a = byid[aid]
            last = a.chain[-1]
            if last in end and end[last] <= t:
                for u in holds[aid]["units"]:
                    on_unit[(a.kind, u)].remove(aid)
                del holds[aid]

    todo = set(inst.ids)
    t = now
    for a in inst.allocs:                              # allocations already held when the plan is made (a replan) are taken at `now`
        if a.held and a.tracked:
            take(a, list(range(a.n)), a.now)
    for x in sorted((i for i in inst.ids if i in inst.pin), key=inst.idx.get):    # tasks already running start at their pinned time
        _record(x, inst.pin[x])
        for a, _ in in_chain.get(x, []):
            if a.tracked:
                if a.id not in holds:
                    take(a, list(range(a.n)), a.shares[x])
                else:
                    holds[a.id]["share"] = list(a.shares[x])
        todo.discard(x)
    while todo:
        progress = True
        while progress:
            progress = False
            release(t)
            ready = sorted((x for x in todo if all(q in end and end[q] <= t for q in inst.preds[x])), key=inst.key)
            for x in ready:
                if try_start(x, t):
                    todo.discard(x)
                    progress = True
                    break
        if not todo:
            break
        later = [e for e in end.values() if e > t] + [w[1] for w in windows if w[1] > t]
        if not later:
            break
        t = min(later)
    return start, assigned, sorted(todo, key=inst.idx.get)


# ---- solving ------------------------------------------------------------------------------------------------------------------------


def _run(p: dict, kinds: dict, relaxed: set[str]):
    """Forward pass, then (for ``just-in-time``) the justification pass.  Returns ``(start, units, makespan, left)``."""
    tasks, K = p["tasks"], p["cooks"]
    shown = {k: ({"units": [{"capacity": None} for _ in v["units"]], "tolerance": v.get("tolerance", {})} if k in relaxed else v) for k, v in kinds.items()}
    allocs = [_Alloc(a, shown) for a in p.get("allocs", [])]
    fwd = _Instance(tasks, allocs, shown, K, False)
    level = fwd.bottom_levels()
    fwd.key = lambda i: (-level[i], fwd.idx[i])
    now = p.get("now", 0)
    start, units, left = _schedule(fwd, now)
    if left:
        return None, None, None, left
    dur = fwd.dur
    span = max((start[i] + dur[i] for i in start), default=now)
    result = (start, units, span - now)
    if p.get("style", "just-in-time") == "just-in-time" and not fwd.pin and not any(a.held for a in allocs):
        rev = _Instance(tasks, allocs, shown, K, True)
        rev.key = lambda i: (-(start[i] + dur[i]), -start[i], rev.idx[i])
        rstart, runits, rleft = _schedule(rev, 0)
        if not rleft:
            m2 = max((rstart[i] + dur[i] for i in rstart), default=0)
            if m2 <= span - now:
                result = ({i: m2 - rstart[i] - dur[i] for i in rstart}, runits, m2)
    return result[0], result[1], result[2], []


def solve(problem: dict) -> dict:
    """The plan for a problem (docs/design/derived-plans.md 3.5): ``plan`` (``session.plan``), ``makespan``, ``critical_path``, ``units``, the cook measures
    and ``diagnostics``."""
    p = problem
    tasks, K = p["tasks"], p["cooks"]
    _check_acyclic(tasks)
    kinds = {k: {"units": list(v["units"]), "tolerance": v.get("tolerance", {})} for k, v in p.get("kinds", {}).items()}
    diagnostics: list[dict] = []
    for t in tasks:
        need = t.get("cooks", 1 if min(t.get("active", 0), t["duration"]) else 0)
        if need > K:
            diagnostics.append({"code": "too-many-cooks", "task": t["id"], "needs": need, "have": K})
    relaxed: set[str] = set()
    start, units, makespan, left = _run(p, kinds, relaxed)
    if left:
        stuck = [a["kind"] for a in p.get("allocs", []) if a["kind"] in kinds and (set(a["chain"]) & set(left))]
        relaxed = set(stuck) or set(kinds)
        diagnostics.append({"code": "deadlock", "tasks": left, "kinds": sorted(relaxed)})
        start, units, makespan, left = _run(p, kinds, relaxed)
        if left:
            raise PlanError(f"cannot schedule {left}")
    idx = {t["id"]: i for i, t in enumerate(tasks)}
    dur = {t["id"]: t["duration"] for t in tasks}
    step_of = {t["id"]: t.get("step", t["id"]) for t in tasks}
    auto = {step_of[t["id"]] for t in tasks if t.get("auto")}
    groups: dict[str, list[str]] = {}
    for t in tasks:
        groups.setdefault(step_of[t["id"]], []).append(t["id"])
    plan = []
    for step, members in groups.items():
        if step in auto:
            continue
        s = min(start[m] for m in members)
        e = max(start[m] + dur[m] for m in members)
        plan.append({"step": step, "start": s, "duration": e - s, "_i": idx[members[0]]})
    plan.sort(key=lambda r: (r["start"], r["_i"]))
    for r in plan:
        del r["_i"]
    # measures
    bl = _Instance(tasks, [], kinds, K, False).bottom_levels()
    critical = max(bl.values(), default=0)
    windows = [(start[t["id"]], start[t["id"]] + min(t.get("active", 0), t["duration"]), min(t.get("cooks", 1), K)) for t in tasks if min(t.get("active", 0), t["duration"]) > 0]
    cook_seconds = sum((hi - lo) * n for lo, hi, n in windows)
    span = (max(hi for _, hi, _ in windows) - min(lo for lo, _, _ in windows)) if windows else 0
    efficiency = (cook_seconds * 1000 * 2 + K * span) // (2 * K * span) if span else 0
    # holds are checked, not enforced
    end = {i: start[i] + dur[i] for i in start}
    for h in p.get("holds", []):
        waited = start[h["consumer"]] - end[h["producer"]]
        if waited > h["max"]:
            diagnostics.append({"code": "hold-exceeded", "food": h["food"], "producer": h["producer"], "consumer": h["consumer"], "max": h["max"], "waited": waited})
    for d in p.get("diagnostics", []):         # what prepare already knew (missing equipment, a step done in series)
        diagnostics.append(d)
    diagnostics.sort(key=lambda d: (d["code"], str(d.get("task") or d.get("step") or d.get("food") or d.get("alloc") or "")))
    return {
        "plan": plan, "starts": {i: start[i] for i in sorted(start, key=idx.get)}, "makespan": makespan, "critical_path": critical, "units": {k: v for k, v in sorted(units.items())},
        "cook_seconds": cook_seconds, "span": span, "efficiency": efficiency, "diagnostics": diagnostics,
    }
