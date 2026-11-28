"""Structural rules of a food/step graph (docs/design/schema.md 3.1 to 3.4): the level 2 checks JSON Schema cannot express.

Two profiles:

``draft``  a working copy may be incomplete.  Checks only what makes the document unusable: unique keys, references that
           point at nothing, producer/consumer multiplicity, cycles, and the typing of food nodes.
``final``  everything, including completeness (every initial food is an ingredient or virtual, at least one final food,
           one connected graph) and the allocation chain rules.
"""

from collections import defaultdict, deque

from .problem import Problem, pointer


def _problem(path, msg) -> Problem:
    return Problem(2, pointer(path), msg)


def check_graph(body: dict, final: bool) -> list[Problem]:
    """Level 2 problems in the graph part of a recipe or menu body."""
    out: list[Problem] = []
    foods = body.get("foods", [])
    steps = body.get("steps", [])
    members = body.get("members", [])
    is_menu = body.get("type") == "menu"

    # ---- keys -----------------------------------------------------------------------------------------------
    seen: dict[str, list] = {}

    def claim(key, path, what):
        if key in seen:
            out.append(_problem(path, f"{what} key {key} already used at {pointer(seen[key])}"))
        else:
            seen[key] = path

    for i, f in enumerate(foods):
        claim(f["pkey"], ["foods", i, "pkey"], "food")
    for i, s in enumerate(steps):
        claim(s["pkey"], ["steps", i, "pkey"], "step")
        for j, a in enumerate(s.get("equipment", [])):
            claim(a["akey"], ["steps", i, "equipment", j, "akey"], "allocation")
    for i, m in enumerate(members):
        claim(m["mkey"], ["members", i, "mkey"], "member")

    food_at = {f["pkey"]: i for i, f in enumerate(foods)}
    step_at = {s["pkey"]: i for i, s in enumerate(steps)}
    member_keys = {m["mkey"] for m in members}

    # ---- edges ----------------------------------------------------------------------------------------------
    producers: dict[str, list[int]] = defaultdict(list)  # food ref -> step indexes
    consumers: dict[str, list[int]] = defaultdict(list)

    def resolve(ref, path, direction):
        """Classify a node reference; returns the key to record it under, or None if it is bad."""
        if "." in ref:
            mkey = ref.split(".")[0]
            if not is_menu:
                out.append(_problem(path, f"member reference {ref} outside a menu"))
            elif mkey not in member_keys:
                out.append(_problem(path, f"unknown member {mkey}"))
            elif direction == "out":
                out.append(_problem(path, f"a step may not produce a member's food {ref}"))
            else:
                return ref
            return None
        if ref in food_at:
            return ref
        what = "a step, not a food" if ref in step_at else "nothing"
        out.append(_problem(path, f"{ref} refers to {what}"))
        return None

    for i, s in enumerate(steps):
        for j, ref in enumerate(s.get("in", [])):
            r = resolve(ref, ["steps", i, "in", j], "in")
            if r:
                consumers[r].append(i)
        for j, ref in enumerate(s.get("out", [])):
            r = resolve(ref, ["steps", i, "out", j], "out")
            if r:
                producers[r].append(i)

    for ref, who in producers.items():
        if len(who) > 1:
            out.append(_problem(["foods", food_at[ref]], f"food {ref} has {len(who)} producers (at most one allowed)"))
    for ref, who in consumers.items():
        if len(who) > 1:
            where = ["foods", food_at[ref]] if ref in food_at else ["steps", who[1], "in"]
            out.append(_problem(where, f"food {ref} has {len(who)} consumers (use a partition step)"))

    # ---- cycles ---------------------------------------------------------------------------------------------
    succ: dict[int, set[int]] = defaultdict(set)
    for ref, ps in producers.items():
        for p in ps:
            for c in consumers.get(ref, []):
                succ[p].add(c)
    indeg = {i: 0 for i in range(len(steps))}
    for cs in succ.values():
        for c in cs:
            indeg[c] += 1
    queue = deque(i for i, d in indeg.items() if d == 0)
    done = 0
    while queue:
        n = queue.popleft()
        done += 1
        for c in succ.get(n, ()):
            indeg[c] -= 1
            if indeg[c] == 0:
                queue.append(c)
    if done < len(steps):
        stuck = sorted(steps[i]["pkey"] for i, d in indeg.items() if d > 0)
        out.append(_problem(["steps"], f"the graph has a cycle through steps {', '.join(stuck)}"))

    # ---- typing of food nodes -------------------------------------------------------------------------------
    for i, f in enumerate(foods):
        path = ["foods", i]
        produced = f["pkey"] in producers
        if f.get("virtual"):
            for bad in ("ingredient", "qty", "nutrition"):
                if bad in f:
                    out.append(_problem(path + [bad], f"a virtual food has no {bad}"))
        if produced and "ingredient" in f:
            out.append(_problem(path + ["ingredient"], "a produced food is not bound to an ingredient"))
        if "nutrition" in f and "ingredient" not in f:
            out.append(_problem(path + ["nutrition"], "nutrition overrides apply to ingredient-bound foods only"))
        if "ingredient" in f and f.get("qty", {}).get("u") == "portion":
            out.append(_problem(path + ["qty", "u"], "portion is for produced food, not an ingredient"))
        if final and not produced:
            if not f.get("virtual"):
                if "ingredient" not in f:
                    out.append(_problem(path, "an initial food must be bound to an ingredient or be virtual"))
                elif "qty" not in f:
                    out.append(_problem(path, "an ingredient-bound food needs a quantity"))

    # ---- steps ----------------------------------------------------------------------------------------------
    for i, s in enumerate(steps):
        if s.get("active", 0) > s["duration"]:
            out.append(_problem(["steps", i, "active"], "active time exceeds the duration"))

    if final:
        out += _check_allocations(foods, steps, producers, consumers)
        out += _check_complete(body, foods, steps, members, producers, consumers, is_menu)
    return out


def _check_allocations(foods, steps, producers, consumers) -> list[Problem]:
    """Retention rules of schema.md 3.4: a ``holds`` is legal only if the producing step acquired it or its input held it."""
    out: list[Problem] = []
    acquired_by: dict[str, int] = {}
    for i, s in enumerate(steps):
        for a in s.get("equipment", []):
            acquired_by[a["akey"]] = i
    holds_of = {f["pkey"]: set(f.get("holds", [])) for f in foods}

    held_in_step: dict[int, set[str]] = {}
    for i, s in enumerate(steps):
        held = {a["akey"] for a in s.get("equipment", [])}
        for ref in s.get("in", []):
            held |= holds_of.get(ref, set())  # member refs hold nothing
        held_in_step[i] = held

    for i, f in enumerate(foods):
        for j, akey in enumerate(f.get("holds", [])):
            path = ["foods", i, "holds", j]
            if akey not in acquired_by:
                out.append(_problem(path, f"allocation {akey} is never acquired"))
                continue
            ps = producers.get(f["pkey"])
            if not ps:
                out.append(_problem(path, "an initial food cannot hold an allocation"))
            elif akey not in held_in_step[ps[0]]:
                out.append(_problem(path, f"allocation {akey} is not held by the step that produces this food"))

    for i, s in enumerate(steps):
        passed: dict[str, str] = {}
        for ref in s.get("out", []):
            for akey in holds_of.get(ref, ()):
                if akey in passed:
                    out.append(_problem(["steps", i, "out"], f"allocation {akey} is passed on by both {passed[akey]} and {ref}"))
                passed[akey] = ref
        for akey in s.get("loads", {}):
            if akey not in held_in_step[i]:
                out.append(_problem(["steps", i, "loads", akey], f"step does not hold allocation {akey}"))
    return out


def _check_complete(body, foods, steps, members, producers, consumers, is_menu) -> list[Problem]:
    """Completeness of a finalized graph: content present, a final product, one connected graph."""
    out: list[Problem] = []
    if is_menu and not members:
        out.append(_problem(["members"], "a menu needs at least one member"))
    if not steps:
        out.append(_problem(["steps"], "a graph needs at least one step"))
        return out
    if not any(f["pkey"] not in consumers and not f.get("virtual") for f in foods):
        # a menu may serve a member's final food directly, so only demand a local one for a recipe
        if not is_menu:
            out.append(_problem(["foods"], "a recipe needs at least one final (unconsumed, non-virtual) food"))

    # weak connectivity, with each menu member collapsed to one vertex
    parent: dict[str, str] = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        parent[find(a)] = find(b)

    def vertex(ref):
        return ref.split(".")[0] if "." in ref else ref

    for f in foods:
        find(f["pkey"])
    for m in members:
        find(m["mkey"])
    for s in steps:
        find(s["pkey"])
        for ref in s.get("in", []) + s.get("out", []):
            union(s["pkey"], vertex(ref))
    roots = {find(x) for x in list(parent)}
    if len(roots) > 1:
        out.append(_problem([], f"the graph is not connected ({len(roots)} separate parts)"))
    return out
