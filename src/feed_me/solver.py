"""Meal prep scheduling as a Resource-Constrained Project Scheduling Problem, solved with OR-Tools CP-SAT.

The PWA builds the task list (every step of every recipe in the meal, see :mod:`feed_me.steps`) and asks the backend
to place them; offline it falls back to its own list scheduler (``pwa/js/timeline.js``).  Constraints:

* a step starts after the steps it depends on have finished;
* each step's hands-on minutes (at its start) are done by one of the cooks, who does one thing at a time;
* each claim on a piece of equipment (see :func:`feed_me.steps.claims`) is on one of the kitchen's units of it, and
  the claims on a unit at any moment fit its capacity;
* claims on a unit at incompatible environments (an oven at 200 C and at 160 C) never overlap;
* a step with ``start_within`` ({earlier step: minutes}) starts at most that long after that step ends.

The objective is the shortest total time, then the least time food waits between one step and the next (so
things are made just before they are needed and the meal ends together).
"""

from ortools.sat.python import cp_model

from .steps import claims as make_claims, env_compatible

MAX_TASKS = 400
MAKESPAN_WEIGHT = 100
FINISH_WEIGHT = 10  # per minute a recipe's last step ends before the meal: the dishes should be ready together


class Unsolvable(ValueError):
    pass


def resources_from(equipment: dict, overrides: dict | None = None) -> dict:
    """``{slug: {count, capacity, env}}`` from catalog equipment entities (by id or slug) plus a kitchen's overrides."""
    out = {}
    for key, e in equipment.items():
        if e.get("count"):
            out[key.split(":")[-1]] = {"count": int(e["count"]), "capacity": int(e.get("capacity", 1)), "env": list(e.get("env", []))}
    for slug, o in (overrides or {}).items():
        base = out.get(slug, {"count": 1, "capacity": 1, "env": []})
        out[slug] = {**base, **{k: v for k, v in o.items() if k in ("count", "capacity")}}
    return out


def pooled(res: dict) -> bool:
    """Several interchangeable pieces that each hold one thing (sheet pans, saucepans, bowls): a step may take several."""
    return int(res.get("count", 1)) > 1 and int(res.get("capacity", 1)) == 1 and not res.get("env")


def number_pieces(claims: list[dict], placed: dict, resources: dict) -> None:
    """Say which pieces of pooled equipment each claim holds (the first is reported as the step's unit)."""
    for e in {c["eq"] for c in claims}:
        free_at = [0] * int(resources[e]["count"])  # minute each piece is free again
        spans = []
        for c in claims:
            if c["eq"] == e:
                spans.append((min(placed[i]["start"] for i in c["tasks"]), max(placed[i]["end"] for i in c["tasks"]), c))
        for s, end, c in sorted(spans, key=lambda x: (x[0], x[1])):
            got = [u for u in range(len(free_at)) if free_at[u] <= s][: max(1, c["demand"])] or [0]
            for u in got:
                free_at[u] = end
            for i in c["tasks"]:
                placed[i]["units"][e] = got[0]


def start_within(t: dict) -> dict:
    """{dep id: minutes}; a plain number applies to every dependency."""
    w = t.get("start_within")
    if isinstance(w, (int, float)) and not isinstance(w, bool) and w >= 0:
        return {d: int(w) for d in t.get("deps", [])}
    if isinstance(w, dict):
        return {str(k): int(v) for k, v in w.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0}
    return {}


def solve(tasks: list[dict], cooks: int = 1, resources: dict | None = None, time_limit: float = 5.0) -> dict:
    """Place ``tasks`` ([{id, group, active, wait, deps, eq, env, load, start_within}]).

    Returns ``{status, makespan, tasks: {id: {start, end, cook, units: {slug: unit}}}}`` with minutes from the
    start (0) of the first task.
    """
    resources = resources or {}
    if len(tasks) > MAX_TASKS:
        raise Unsolvable(f"too many tasks ({len(tasks)} > {MAX_TASKS})")
    cooks = max(1, min(int(cooks or 1), 8))
    ids = {t["id"] for t in tasks}
    if len(ids) != len(tasks):
        raise Unsolvable("task ids must be unique")
    dur = {t["id"]: max(0, int(round(t.get("active", 0)))) + max(0, int(round(t.get("wait", 0)))) for t in tasks}
    act = {t["id"]: max(0, int(round(t.get("active", 0)))) for t in tasks}
    horizon = sum(dur.values()) + 1
    m = cp_model.CpModel()
    start = {i: m.NewIntVar(0, horizon, f"s_{n}") for n, i in enumerate(ids)}
    end = {i: m.NewIntVar(0, horizon, f"e_{n}") for n, i in enumerate(ids)}
    for i in ids:
        m.Add(end[i] == start[i] + dur[i])
    edges = [(d, t["id"]) for t in tasks for d in dict.fromkeys(t.get("deps", [])) if d in ids and d != t["id"]]
    for a, b in edges:
        m.Add(start[b] >= end[a])
    for t in tasks:  # must follow at once (turn the roast, scrape out the hot sugar, plate it while hot)
        for d, w in start_within(t).items():
            if d in ids and d != t["id"]:
                m.Add(start[t["id"]] - end[d] <= w)
    span = m.NewIntVar(0, horizon, "makespan")
    m.AddMaxEquality(span, list(end.values()) or [0])

    # cooks: the hands-on part of each step is done by exactly one of them
    cook_of: dict[str, list] = {}
    hands = [t["id"] for t in tasks if act[t["id"]] > 0]
    if cooks == 1:
        m.AddNoOverlap([m.NewIntervalVar(start[i], act[i], start[i] + act[i], f"h_{i}") for i in hands])
    else:
        per_cook = [[] for _ in range(cooks)]
        for i in hands:
            xs = [m.NewBoolVar(f"c_{i}_{k}") for k in range(cooks)]
            m.AddExactlyOne(xs)
            cook_of[i] = xs
            for k, x in enumerate(xs):
                per_cook[k].append(m.NewOptionalIntervalVar(start[i], act[i], start[i] + act[i], x, f"h_{i}_{k}"))
        if hands:
            m.Add(cook_of[hands[0]][0] == 1)  # symmetry: the cooks are interchangeable
        for ivs in per_cook:
            m.AddNoOverlap(ivs)

    # equipment claims
    cl = make_claims(tasks, resources)
    unit_vars: list[tuple[dict, list]] = []
    by_eq: dict[str, list] = {}
    for n, c in enumerate(cl):
        res = resources[c["eq"]]
        cs, ce = m.NewIntVar(0, horizon, f"gs_{n}"), m.NewIntVar(0, horizon, f"ge_{n}")
        m.AddMinEquality(cs, [start[i] for i in c["tasks"]])
        m.AddMaxEquality(ce, [end[i] for i in c["tasks"]])
        size = m.NewIntVar(0, horizon, f"gz_{n}")
        m.Add(size == ce - cs)
        count = max(1, int(res.get("count", 1)))
        c["pooled"] = pooled(res)
        if c["pooled"] or count == 1:
            ivs, ys = [m.NewIntervalVar(cs, size, ce, f"g_{n}")], [None]
        else:
            ys = [m.NewBoolVar(f"gu_{n}_{u}") for u in range(count)]
            m.AddExactlyOne(ys)
            ivs = [m.NewOptionalIntervalVar(cs, size, ce, y, f"g_{n}_{u}") for u, y in enumerate(ys)]
        c["demand"] = min(int(c["load"]), count if c["pooled"] else int(res.get("capacity", 1)))
        unit_vars.append((c, ys))
        by_eq.setdefault(c["eq"], []).append((c, ivs))
    for e, lst in by_eq.items():
        res = resources[e]
        cap = max(1, int(res.get("capacity", 1)))
        if pooled(res):  # interchangeable pieces each holding one thing: a pool; pieces are numbered afterwards
            m.AddCumulative([ivl[0] for _, ivl in lst], [c["demand"] for c, _ in lst], int(res["count"]))
            continue
        for u in range(max(1, int(res.get("count", 1)))):
            ivs = [ivl[u] for _, ivl in lst]
            dem = [c["demand"] for c, _ in lst]
            if cap == 1 and all(d >= 1 for d in dem):
                m.AddNoOverlap(ivs)
            else:
                m.AddCumulative(ivs, dem, cap)
            if res.get("env"):
                for a in range(len(lst)):
                    for b in range(a + 1, len(lst)):
                        if not env_compatible(lst[a][0]["env"], lst[b][0]["env"]):
                            m.AddNoOverlap([lst[a][1][u], lst[b][1][u]])

    sinks = [i for i in ids if not any(a == i for a, _ in edges)]
    waiting = sum(start[b] - end[a] for a, b in edges) + FINISH_WEIGHT * sum(span - end[i] for i in sinks)
    m.Minimize(MAKESPAN_WEIGHT * span + waiting)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_limit)
    solver.parameters.num_workers = 8
    status = solver.Solve(m)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise Unsolvable(f"no schedule found ({solver.StatusName(status)})")
    out = {i: {"start": solver.Value(start[i]), "end": solver.Value(end[i]), "cook": None, "units": {}} for i in ids}
    for i, xs in cook_of.items():
        out[i]["cook"] = next(k for k, x in enumerate(xs) if solver.Value(x))
    if cooks == 1:
        for i in hands:
            out[i]["cook"] = 0
    for c, ys in unit_vars:
        if c["pooled"]:
            continue
        u = 0 if ys == [None] else next(k for k, y in enumerate(ys) if solver.Value(y))
        for i in c["tasks"]:
            out[i]["units"][c["eq"]] = u
    number_pieces([c for c, _ in unit_vars if c["pooled"]], out, resources)
    return {"status": solver.StatusName(status), "makespan": solver.Value(span), "solver": "cp-sat", "tasks": out,
            "wall_time": round(solver.WallTime(), 3)}
