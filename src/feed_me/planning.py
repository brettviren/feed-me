"""Preparing a timeline problem (docs/design/derived-plans.md 3.3): read a recipe or menu, a scale and a kitchen from the library and make the plain JSON problem
that :func:`feed_me.plan.solve` solves.  This is the half of planning that touches the store.

What it decides is what the solver should not have to know: which steps exist and what they wait for, how long each takes at this scale, which equipment each
holds through which steps, which units the kitchen really has (each with its own capacity), and, from those capacities, how many units an allocation holds
and how many times a step must be done in series.
"""

import math
from fractions import Fraction

from . import derive, kitchens
from .library import Library
from .reconcile import resolve_through
from .refs import UUID, VID

INF = math.inf
DEFAULT_ACTIVE, DEFAULT_PASSIVE, DEFAULT_LOAD = Fraction("0.4"), Fraction(0), Fraction(1)


class PrepareError(ValueError):
    """Something that cannot be planned (not a recipe or menu, unreadable)."""


def _scaled_seconds(base: int, scale: Fraction, exponent: Fraction) -> int:
    """``round(base × scale^exponent)`` to the nearest second, halves up, with the platform's double precision."""
    if base == 0 or scale == 1 or exponent == 0:
        return base
    return math.floor(base * math.pow(float(scale), float(exponent)) + 0.5)


def _scaled_load(load: int, scale: Fraction, exponent: Fraction) -> int:
    """``ceil(load × scale^exponent)``; a load of 0 stays 0."""
    if load == 0 or scale == 1 or exponent == 0:
        return load
    return math.ceil(load * math.pow(float(scale), float(exponent)) - 1e-9)


class _Instance:
    """One graph in the plan: a recipe, or a menu's member recipe, or the menu's own steps."""

    def __init__(self, prefix: str, body: dict, scale: Fraction, members: dict[str, "_Instance"] | None = None):
        self.prefix, self.body, self.scale = prefix, body, scale
        self.steps = sorted(body.get("steps", []), key=lambda s: (s.get("seq", 0), s["pkey"]))
        self.by_key = {s["pkey"]: s for s in self.steps}
        self.producer = {o: s["pkey"] for s in self.steps for o in s.get("out", [])}
        self.consumer = {i: s["pkey"] for s in self.steps for i in s.get("in", [])}
        self.foods = {f["pkey"]: f for f in body.get("foods", [])}
        self.members = members or {}

    def tid(self, pkey: str) -> str:
        return self.prefix + pkey

    def producer_of(self, ref: str) -> str | None:
        """The task that makes a food this graph's step consumes (``"mkey.pkey"`` refers to a member's food)."""
        if "." in ref:
            mkey, pk = ref.split(".", 1)
            m = self.members.get(mkey)
            return m.tid(m.producer[pk]) if m is not None and pk in m.producer else None
        return self.tid(self.producer[ref]) if ref in self.producer else None


def _chain(inst: _Instance, step: dict, alloc: dict) -> list[str]:
    """The steps an allocation is held through: the step that acquires it, then each step that consumes a food that holds it and keeps it, to the last."""
    akey, chain, cur = alloc["akey"], [step["pkey"]], step
    while True:
        held = [inst.foods[o] for o in cur.get("out", []) if akey in inst.foods[o].get("holds", [])]
        nxt = inst.consumer.get(held[0]["pkey"]) if held else None
        if nxt is None or nxt in chain:
            return chain
        chain.append(nxt)
        cur = inst.by_key[nxt]


def _water_fill(caps: list[float], slots: int) -> list[int]:
    """Spread ``slots`` loads over units one at a time, each to the unit with the most room left (ties: the first)."""
    got = [0] * len(caps)
    for _ in range(slots):
        room = [c - g for c, g in zip(caps, got)]
        best = max(range(len(caps)), key=lambda i: (room[i], -i))
        got[best] += 1
    return got


def _kitchen_kinds(lib: Library, kitchen: dict | None, scopes: list[str]) -> tuple[dict, dict]:
    """``(kinds, versions)``: the kitchen's equipment as ``{canonical vid: {"units": [...], "tolerance": {...}}}``, and ``{canonical vid: body}``."""
    kinds: dict[str, dict] = {}
    bodies: dict[str, dict] = {}
    if kitchen is None:
        return kinds, bodies
    for item in kitchen.get("equipment", []):
        if item.get("deleted"):
            continue
        pin = item["equipment"]
        vid = pin.get("vid") or (lib.store.heads(pin["lid"]) or [None])[-1]
        if vid is None or not lib.store.has_version(vid):
            continue
        canon = resolve_through(lib.store, vid, scopes)
        body = lib.view(canon).body if lib.store.has_version(canon) else lib.view(vid).body
        cap = item.get("capacity", body.get("capacity"))
        k = kinds.setdefault(canon, {"units": [], "tolerance": {s["key"]: s["tolerance"] for s in body.get("states", []) if "tolerance" in s}})
        bodies[canon] = body
        k["units"] += [{"capacity": cap}] * max(1, item.get("count", 1))
    for k in kinds.values():       # largest capacity first, unconstrained last, ties in the kitchen's order
        k["units"] = [u for _, u in sorted(enumerate(k["units"]), key=lambda iu: (iu[1]["capacity"] is None, -(iu[1]["capacity"] or 0), iu[0]))]
    return kinds, bodies


def _cooks_of(kitchen: dict | None, now: str, override: int | None) -> int:
    if override:
        return override
    if kitchen is None:
        return 1
    if kitchen.get("cooks"):
        return kitchen["cooks"]
    return max(1, sum(1 for m in kitchens.members(kitchen, now) if m["role"] in ("owner", "cook")))


def prepare(lib: Library, of: str, *, kitchen: dict | None = None, scale: str = "1", cooks: int | None = None, style: str = "just-in-time",
            substitutes: dict[str, str] | None = None, done: tuple[str, ...] = (), running: dict[str, int] | None = None) -> dict:
    """The problem for planning ``of`` (a recipe or menu: a version ID, or a lineage) at ``scale`` in ``kitchen`` (a kitchen record, or ``None``: no equipment
    limits).  ``substitutes`` maps an equipment version to another to use instead; ``done`` and ``running`` (step id -> seconds already done) replan from now."""
    vid = derive._version_of(lib, of)
    view = lib.view(vid)
    if not view.readable or view.body["type"] not in ("recipe", "menu"):
        raise PrepareError("only a recipe or a menu can be planned")
    top = view.body
    s0 = Fraction(scale)
    members: dict[str, _Instance] = {}
    for m in sorted(top.get("members", []), key=lambda m: m["mkey"]):
        ref = m["recipe"]
        mvid = ref if VID.match(ref) else (lib.store.heads(ref) or [None])[-1]
        mview = mvid and lib.store.has_version(mvid) and lib.view(mvid)
        if not mview or not mview.readable:
            continue
        members[m["mkey"]] = _Instance(m["mkey"] + ".", mview.body, Fraction(m.get("scale", "1")) * s0)
    insts = list(members.values()) + [_Instance("", top, s0, members)]
    uids = {lib.uid}
    scopes = ([kitchen["id"]] if kitchen else []) + sorted(uids)
    now = lib.env.now()
    kinds, kind_bodies = _kitchen_kinds(lib, kitchen, scopes)
    diagnostics: list[dict] = []
    substitutes = substitutes or {}

    # ---- tasks, in input order
    tasks: list[dict] = []
    seconds: dict[str, tuple[int, int]] = {}
    for inst in insts:
        for s in inst.steps:
            sc = s.get("scaling", {})
            active = _scaled_seconds(min(s.get("active", 0), s["duration"]), inst.scale, Fraction(sc.get("active", DEFAULT_ACTIVE)))
            passive = _scaled_seconds(s["duration"] - min(s.get("active", 0), s["duration"]), inst.scale, Fraction(sc.get("passive", DEFAULT_PASSIVE)))
            t = {"id": inst.tid(s["pkey"]), "duration": active + passive, "after": sorted({p for i in s.get("in", []) if (p := inst.producer_of(i))}, key=str)}
            if active:
                t["active"] = active
                if s.get("cooks", 1) != 1:
                    t["cooks"] = s["cooks"]
            if s.get("auto"):
                t["auto"] = True
            if s.get("name"):
                t["name"] = s["name"]
            tasks.append(t)
            seconds[t["id"]] = (active, passive)
    by_id = {t["id"]: t for t in tasks}

    # ---- allocations: chains, capacity planning, rounds
    rounds: dict[str, int] = {t["id"]: 1 for t in tasks}
    plans: list[dict] = []
    for inst in insts:
        for s in inst.steps:
            for a in s.get("equipment", []):
                eq = substitutes.get(a["equipment"], a["equipment"])
                if not VID.match(eq):
                    eq = (lib.store.heads(eq) or [eq])[-1] if UUID.match(eq) else eq
                canon = resolve_through(lib.store, eq, scopes) if VID.match(eq) else eq
                chain = _chain(inst, s, a)
                aid = inst.prefix + a["akey"]
                if canon not in kinds:
                    if kitchen is not None:
                        name = lib.view(eq).body.get("name", "?") if VID.match(eq) and lib.store.has_version(eq) else "?"
                        diagnostics.append({"code": "missing-equipment", "alloc": aid, "equipment": eq, "name": name})
                    continue
                units = kinds[canon]["units"]
                caps = [INF if u["capacity"] is None else u["capacity"] for u in units]
                count = a.get("count", 1)
                base = a.get("load", 1)
                raw = {}
                for tid in chain:
                    st = inst.by_key[tid]
                    w = st.get("loads", {}).get(a["akey"], base)
                    el = Fraction(st.get("scaling", {}).get("load", DEFAULT_LOAD))
                    raw[tid] = count * _scaled_load(w, inst.scale, el)
                peak = max(raw.values())
                if all(c == INF for c in caps):
                    plans.append({"alloc": aid, "kind": canon, "count": min(count, len(caps)), "state": a.get("state", {}), "chain": [inst.tid(t) for t in chain],
                                  "loads": {inst.tid(t): 1 for t in chain}, "load": 1, "rounds": {inst.tid(t): 1 for t in chain}, "slots": {}})
                    continue
                k = next((i for i in range(1, len(caps) + 1) if sum(caps[:i]) >= peak), len(caps))
                n = min(max(count, k), len(caps))
                cap_n = sum(caps[:n])
                r = {t: (max(1, math.ceil(raw[t] / cap_n)) if raw[t] and cap_n != INF else 1) for t in chain}
                plans.append({"alloc": aid, "kind": canon, "count": n, "state": a.get("state", {}), "chain": [inst.tid(t) for t in chain],
                              "slots": {inst.tid(t): raw[t] for t in chain}, "rounds": {inst.tid(t): r[t] for t in chain}, "caps": caps[:n], "cap_n": cap_n})
                for t in chain:
                    rounds[inst.tid(t)] = max(rounds[inst.tid(t)], r[t])
                    if r[t] > 1:
                        diagnostics.append({"code": "in-series", "step": inst.tid(t), "rounds": r[t], "kind": canon, "load": raw[t], "capacity": cap_n})

    # ---- split steps done in series, and rewrite everything that names them
    ids_of = {tid: ([tid] + [f"{tid}~{j}" for j in range(2, n + 1)]) for tid, n in rounds.items()}
    out_tasks: list[dict] = []
    for t in tasks:
        parts = ids_of[t["id"]]
        for j, pid in enumerate(parts):
            u = dict(t, id=pid)
            u["after"] = sorted((ids_of[q][-1] for q in t["after"]), key=str) if j == 0 else [parts[j - 1]]
            if len(parts) > 1:
                u["step"] = t["id"]
            out_tasks.append(u)
    allocs: list[dict] = []
    for pl in plans:
        chain = [p for t in pl["chain"] for p in ids_of[t]]
        loads: dict[str, object] = {}
        for t in pl["chain"]:
            remaining = pl["slots"].get(t, 0)
            for part in ids_of[t]:
                if "caps" in pl:               # a round carries what the units can hold; the loads spread over the units held
                    take = min(remaining, pl["cap_n"])
                    remaining -= take
                    loads[part] = _water_fill(pl["caps"], take)
                else:
                    loads[part] = 1
        allocs.append({"id": pl["alloc"], "kind": pl["kind"], "count": pl["count"], **({"state": pl["state"]} if pl["state"] else {}), "chain": chain, "loads": loads})
    holds = []
    for inst in insts:
        for f in inst.foods.values():
            if "max_hold" in f and f["pkey"] in inst.producer and f["pkey"] in inst.consumer:
                holds.append({"food": inst.prefix + f["pkey"], "producer": ids_of[inst.tid(inst.producer[f["pkey"]])][-1], "consumer": ids_of[inst.tid(inst.consumer[f["pkey"]])][0],
                              "max": f["max_hold"]})

    problem = {"cooks": _cooks_of(kitchen, now, cooks), "kinds": {k: v for k, v in kinds.items() if any(a["kind"] == k for a in allocs)},
               "tasks": out_tasks, "allocs": allocs, "holds": holds, "style": style, "diagnostics": sorted(diagnostics, key=lambda d: (d["code"], str(d.get("step") or d.get("alloc"))))}
    if done or running:
        problem = _replan(problem, set(done), running or {})
    return problem


def _replan(p: dict, done: set[str], running: dict[str, int]) -> dict:
    """The problem for what is left: done steps are dropped, running ones are pinned at 0 with what remains, allocations already held are taken at 0."""
    gone = {t["id"] for t in p["tasks"] if t.get("step", t["id"]) in done}
    tasks = []
    for t in p["tasks"]:
        if t["id"] in gone:
            continue
        u = dict(t, after=[q for q in t.get("after", []) if q not in gone])
        step = t.get("step", t["id"])
        if step in running and t["id"] == step:
            elapsed = running[step]
            remaining_active = max(0, t.get("active", 0) - elapsed)
            u["duration"] = max(0, t["duration"] - elapsed)
            if remaining_active:
                u["active"] = remaining_active
            else:
                u.pop("active", None)
                u.pop("cooks", None)
            u["pin"] = 0
        tasks.append(u)
    alive = {t["id"] for t in tasks}
    allocs = []
    for a in p["allocs"]:
        chain = [c for c in a["chain"] if c in alive]
        if not chain:
            continue
        b = dict(a, chain=chain, loads={k: v for k, v in a["loads"].items() if k in alive})
        gone_first = a["chain"][0] in gone
        if gone_first:
            last_done = [c for c in a["chain"] if c in gone][-1]
            b["held"] = True
            b["load_now"] = a["loads"][last_done]
        allocs.append(b)
    holds = [h for h in p["holds"] if h["producer"] in alive and h["consumer"] in alive]
    return dict(p, tasks=tasks, allocs=allocs, holds=holds, style="asap")
