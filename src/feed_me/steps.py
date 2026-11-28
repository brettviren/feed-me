"""Recipe steps as tasks of a Resource-Constrained Project Scheduling Problem.

A step (in a recipe entity) has, besides its text:

``active``, ``wait``  minutes of hands-on work (done by one cook, at the start of the step) and of unattended time
``after``             ids of the steps whose results it needs
``equipment``         equipment refs (``cat:equipment:oven``) the step occupies for its whole duration
``env``               ``{equipment slug: {"temp_c": 200}}``, the state the equipment must be in (an oven's temperature)
``load``              ``{equipment slug: n}``, how much of the equipment's capacity the step's food takes (default 1)
``uses``              ``[{name, qty, unit}]``, the recipe ingredients combined in the step
``makes``             a short name for what the step produces ("candied pecans"), which later steps use
``start_within``      ``{step id: minutes}``: the step starts at most that long after that earlier step ends (0: at
                      once, like turning food when a timed roast ends; a step not named: any time)
``ahead``             hours ahead the step's result can be made

Each kind of equipment (see ``catalog/equipment.json``) may say how many the kitchen has (``count``), how much each
holds at once (``capacity``) and which environment keys apply to it (``env``, eg an oven's ``temp_c``).  Equipment with
no ``count`` is not a constraint (knives, boards).

This module holds the logic shared by the catalog, the importer and :mod:`feed_me.solver`.
"""

import re

TEMP_TOLERANCE_C = 10  # two things share an oven when their temperatures differ by at most this much


def slug_of(ref: str) -> str:
    return str(ref).split(":")[-1]


_TEMP = re.compile(r"(\d{2,3})\s*°?\s*(C|F)\b", re.I)


def guess_temp_c(text: str) -> int | None:
    """The first oven temperature mentioned in a step's text, in Celsius (Celsius preferred when both are given)."""
    found = [(int(n), u.upper()) for n, u in _TEMP.findall(str(text))]
    for n, u in found:
        if u == "C" and 30 <= n <= 300:
            return n
    for n, u in found:
        if u == "F" and 90 <= n <= 575:
            return round((n - 32) * 5 / 9 / 5) * 5
    return None


def fill_env(step: dict, env_equipment: set[str]) -> None:
    """Give a step that uses an oven-like appliance but states no temperature the one in its text, if any."""
    env = step.get("env") or {}
    for ref in step.get("equipment") or []:
        s = slug_of(ref)
        if s in env_equipment and not (env.get(s) or {}).get("temp_c"):
            t = guess_temp_c(step.get("text", ""))
            if t:
                env[s] = {**env.get(s, {}), "temp_c": t}
    if env:
        step["env"] = env


def env_compatible(a: dict | None, b: dict | None) -> bool:
    """Can two uses of one piece of equipment, with environments ``a`` and ``b``, overlap?  Unknown never shares."""
    if not a or not b or set(a) != set(b):
        return False
    for k, va in a.items():
        vb = b[k]
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            if abs(va - vb) > TEMP_TOLERANCE_C:
                return False
        elif va != vb:
            return False
    return True


def claims(tasks: list[dict], resources: dict) -> list[dict]:
    """Group task uses of equipment into claims: one piece of equipment held from the first use to the last.

    Within one group (a recipe instance), a step that uses equipment E joins the claim of its nearest earlier steps
    using E (found through dependencies on steps that do not use E) when E is in the same environment, or one of them
    states none (and so is taken to be in the other's).  So a sheet pan
    is held from lining it to taking the food off, and an oven stays at 200 C from preheating until the roast that
    needed the preheat goes in and comes out.  Only constrained equipment (with a ``count``) makes claims.

    ``tasks``: [{id, group, deps, eq, env}].  Returns [{eq, tasks: [ids], env, load}].
    """
    by_id = {t["id"]: t for t in tasks}
    parent: dict[tuple, tuple] = {}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def uses(t, e):
        return e in t.get("eq", [])

    for t in tasks:
        for e in dict.fromkeys(t.get("eq", [])):
            if e in resources and resources[e].get("count"):
                parent[(t["id"], e)] = (t["id"], e)
    for t in tasks:
        for e in dict.fromkeys(t.get("eq", [])):
            if (t["id"], e) not in parent:
                continue
            seen, stack = set(), list(t.get("deps", []))
            while stack:
                d = stack.pop()
                if d in seen or d not in by_id:
                    continue
                seen.add(d)
                p = by_id[d]
                if p.get("group") != t.get("group"):
                    continue
                if uses(p, e):
                    a, b = (p.get("env") or {}).get(e), (t.get("env") or {}).get(e)
                    if not resources[e].get("env") or not a or not b or env_compatible(a, b):
                        parent[find((t["id"], e))] = find((p["id"], e))
                else:
                    stack.extend(p.get("deps", []))
    groups: dict[tuple, list] = {}
    for key in parent:
        groups.setdefault(find(key), []).append(key)
    out = []
    for keys in groups.values():
        e = keys[0][1]
        ids = [k[0] for k in keys]
        env = next(((by_id[i].get("env") or {}).get(e) for i in ids if (by_id[i].get("env") or {}).get(e)), None)
        load = max(int((by_id[i].get("load") or {}).get(e, 1)) for i in ids)
        out.append({"eq": e, "tasks": ids, "env": env, "load": load})
    return out
