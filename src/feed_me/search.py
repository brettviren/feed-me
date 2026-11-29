"""Keyword and constraint search over a library (docs/design/initial-design.org, Search).

A query is a handful of keywords plus constraints, written in one line or built from form fields::

    apple pie                                  keywords: recipes whose name, description or text have the words, or which use
                                               an ingredient or piece of equipment whose name has them
    "olive oil" -butter                        a phrase, and a word that must not match
    tag:dessert course:main culture:japan      tags (the recipe's own and yours; a tag you made a kind of another counts), course, origin
    ingredient:flour -ingredient:"brown sugar" uses / does not use (equivalent ingredients count as one)
    equipment:oven -equipment:microwave
    time<45m  time>=1h30m                      total time along the longest chain of steps (recipes that state no time never match)
    diet:vegetarian  allergen:milk             from what the ingredients *declare* (an ingredient that declares nothing is unknown)
    in:Dessert                                 filed in a catalog or folder of that name
    type:ingredient                            return ingredients (or equipment, menus) instead of recipes

Keywords match with the store's FTS5 index (:meth:`feed_me.store.Store.fts`), the other constraints with its derived tables
(tags, ingredient and equipment use) and the facts of :mod:`feed_me.facts`.  Everything is read from current versions, and every
constraint is applied to what the query says exactly, so there is one place (this module) that defines what "vegetarian" means.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field, fields, replace

from .facts import DIETS, Facts, KindReader, facts_of
from .reconcile import normalize_name
from .textcodec import TextError, parse_dur

TYPES = ("recipe", "menu", "ingredient", "equipment")
COURSES = ("breakfast", "snack", "appetizer", "soup", "salad", "side", "main", "dessert", "drink")
KEYS = {"tag": "tag", "course": "course", "culture": "culture", "cuisine": "culture", "origin": "culture",
        "ingredient": "ingredient", "with": "ingredient", "equipment": "equipment", "using": "equipment", "time": "time",
        "diet": "diet", "allergen": "allergen", "free": "allergen", "type": "type", "in": "where", "catalog": "where",
        "folder": "where"}
NEGATABLE = {"tag", "ingredient", "equipment"}
_TOKEN = re.compile(r"""(?P<neg>-?)(?:(?P<key>[A-Za-z_]+)(?P<op><=|>=|<|>|:)(?P<val>"[^"]*"|\S+)|(?P<phrase>"[^"]*")|(?P<word>\S+))""")


@dataclass(frozen=True)
class Query:
    text: str = ""  # keywords: words, "phrases" and -excluded words
    types: tuple[str, ...] = ("recipe",)
    tags: tuple[str, ...] = ()
    not_tags: tuple[str, ...] = ()
    courses: tuple[str, ...] = ()  # any of
    cultures: tuple[str, ...] = ()  # any of
    ingredients: tuple[str, ...] = ()  # all of (names or slugs)
    not_ingredients: tuple[str, ...] = ()
    equipment: tuple[str, ...] = ()
    not_equipment: tuple[str, ...] = ()
    max_time: int | None = None  # seconds
    min_time: int | None = None
    diet: str | None = None
    allergen_free: tuple[str, ...] = ()
    where: str | None = None  # catalog or folder name

    @property
    def constrained(self) -> bool:
        return self != Query(text=self.text, types=self.types)

    def to_text(self) -> str:
        """The one-line form of this query: ``parse(q.to_text())`` is ``q``."""
        q = lambda v: f'"{v}"' if re.search(r"\s", v) or not v else v  # noqa: E731
        parts = [self.text] if self.text else []
        if self.types != ("recipe",):
            parts += [f"type:{t}" for t in self.types]
        for key, vals, neg in (("tag", self.tags, ""), ("tag", self.not_tags, "-"), ("course", self.courses, ""),
                               ("culture", self.cultures, ""), ("ingredient", self.ingredients, ""),
                               ("ingredient", self.not_ingredients, "-"), ("equipment", self.equipment, ""),
                               ("equipment", self.not_equipment, "-"), ("allergen", self.allergen_free, "")):
            parts += [f"{neg}{key}:{q(v)}" for v in vals]
        if self.min_time is not None:
            parts.append(f"time>={_dur(self.min_time)}")
        if self.max_time is not None:
            parts.append(f"time<={_dur(self.max_time)}")
        if self.diet:
            parts.append(f"diet:{self.diet}")
        if self.where:
            parts.append(f"in:{q(self.where)}")
        return " ".join(parts)

    def parts(self) -> list[tuple[str, "Query"]]:
        """Each separate demand of this query, as ``(its one-line form, the query without it)``."""
        out = []
        base = Query(types=self.types)
        if self.text:
            out.append((self.text, replace(self, text="")))
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name in ("text", "types") or v in (None, ()):
                continue
            if isinstance(v, tuple):
                for x in v:
                    out.append((replace(base, **{f.name: (x,)}).to_text(), replace(self, **{f.name: tuple(y for y in v if y != x)})))
            else:
                out.append((replace(base, **{f.name: v}).to_text(), replace(self, **{f.name: None})))
        return out

    def describe(self) -> list[str]:
        """What the query asks, one plain sentence each (shown with the results so the reading is never a secret)."""
        out = []
        if self.text:
            out.append(f"keywords: {self.text}")
        out.append("returning " + " and ".join(self.types))
        for label, vals in (("tagged", self.tags), ("not tagged", self.not_tags), ("course", self.courses),
                            ("culture", self.cultures), ("uses", self.ingredients), ("does not use", self.not_ingredients),
                            ("needs equipment", self.equipment), ("without equipment", self.not_equipment),
                            ("free of allergen", self.allergen_free)):
            if vals:
                out.append(f"{label}: " + (" or " if label in ("course", "culture") else ", ").join(vals))
        if self.min_time is not None:
            out.append(f"at least {_dur(self.min_time)}")
        if self.max_time is not None:
            out.append(f"at most {_dur(self.max_time)}")
        if self.diet:
            out.append(f"diet: {self.diet} (by declared ingredients)")
        if self.where:
            out.append(f"filed in: {self.where}")
        return out


def _dur(seconds: int) -> str:
    from .textcodec import fmt_dur

    return fmt_dur(seconds)


def parse_query(text: str) -> tuple[Query, list[str]]:
    """``(query, warnings)`` for one line of search text.  Anything that is not ``key:value`` is a keyword."""
    q: dict = defaultdict(list)
    warnings: list[str] = []
    words: list[str] = []
    for m in _TOKEN.finditer(text or ""):
        neg = bool(m["neg"])
        if m["key"]:
            key = KEYS.get(m["key"].lower())
            val = m["val"].strip('"')
            if key is None or (m["op"] != ":" and key != "time"):
                words.append(m.group(0))  # not one of ours: an ordinary word ("note:fast" searches for note and fast)
                continue
            if neg and key not in NEGATABLE:
                warnings.append(f"'-' does not apply to {m['key']}: ignored")
                continue
            _apply(q, key, val, neg, m["op"], warnings)
        elif m["phrase"]:
            words.append(("-" if neg else "") + m["phrase"])
        else:
            words.append(("-" if neg else "") + m["word"])
    fields = {name: tuple(q.pop(name)) for name in list(q) if isinstance(q[name], list)}
    return Query(text=" ".join(words), **fields, **dict(q)), warnings


def _apply(q: dict, key: str, val: str, neg: bool, op: str, warnings: list[str]) -> None:
    val = val.strip()
    if not val:
        warnings.append(f"{key}: needs a value")
        return
    if key == "tag":
        q["not_tags" if neg else "tags"].append(val.lower())
    elif key == "course":
        if val.lower() not in COURSES:
            warnings.append(f"course {val!r} is not one of {', '.join(COURSES)}")
        q["courses"].append(val.lower())
    elif key == "culture":
        q["cultures"].append(val.lower())
    elif key == "ingredient":
        q["not_ingredients" if neg else "ingredients"].append(val)
    elif key == "equipment":
        q["not_equipment" if neg else "equipment"].append(val)
    elif key == "allergen":
        q["allergen_free"].append(val.lower())
    elif key == "diet":
        if val.lower() not in DIETS:
            warnings.append(f"diet {val!r} is not one of {', '.join(DIETS)}")
        else:
            q["diet"] = val.lower()
    elif key == "where":
        q["where"] = val
    elif key == "type":
        if val.lower() not in TYPES:
            warnings.append(f"type {val!r} is not one of {', '.join(TYPES)}")
        else:
            q["types"] = list(dict.fromkeys([*q.get("types", []), val.lower()]))
    elif key == "time":
        try:
            seconds = parse_dur(val if re.search(r"[a-z]", val) else val + "m")  # a bare number is minutes
        except TextError:
            warnings.append(f"time {val!r} is not a duration like 45m or 1h30m")
            return
        if op in (">", ">="):
            q["min_time"] = seconds + (1 if op == ">" else 0)
        else:
            q["max_time"] = seconds - (1 if op == "<" else 0)


# ---- results ----------------------------------------------------------------------------------------------------------


@dataclass
class Hit:
    lid: str
    vid: str
    type: str
    name: str
    score: float = 0.0
    snippet: str | None = None  # text with Store.MARK_OPEN/MARK_CLOSE around matched words
    why: list[str] = field(default_factory=list)  # "name", "text", "uses ingredient butter", ...
    facts: Facts | None = None


@dataclass
class Result:
    query: Query
    hits: list[Hit]
    total: int  # matches before the limit
    warnings: list[str] = field(default_factory=list)
    relaxed: list[tuple[str, int, int]] = field(default_factory=list)  # no hits: (a part, matches of it alone, matches of the rest)


@dataclass
class _Cand:
    score: float = 0.0
    snippet: str | None = None
    why: list[str] = field(default_factory=list)


def _terms(text: str) -> tuple[list[str], list[str]]:
    """``(wanted, unwanted)``: each a word or a quoted phrase, as an FTS5 operand."""
    want, avoid = [], []
    for m in re.finditer(r'(-?)("[^"]*"|\S+)', text):
        raw = m[2]
        if raw.startswith('"'):
            toks = re.findall(r"\w+", raw)
            operand = '"' + " ".join(toks) + '"' if toks else None
        else:
            toks = re.findall(r"\w+", raw)
            operand = " ".join(f'"{t}"*' if i == len(toks) - 1 else f'"{t}"' for i, t in enumerate(toks)) or None
            if len(toks) > 1:
                operand = "(" + operand + ")"
        if operand:
            (avoid if m[1] else want).append(operand)
    return want, avoid


class _Searcher:
    def __init__(self, lib):
        self.lib, self.store = lib, lib.store
        self.kinds = KindReader(self.store)
        self.canon = {r["member"]: r["canonical"] for r in self.store.list_relations("equiv", scope=lib.uid)}
        self.warnings: list[str] = []
        self._members: dict[tuple[str, str], set[str]] = {}
        self._closure: dict[str, set[str]] = {}

    def canonical(self, vid: str) -> str:
        return self.canon.get(vid, vid)

    # -- naming a kind in a query

    def kind_members(self, role: str, name: str) -> set[str]:
        """Every version of every ingredient (or equipment) that ``name`` means, with all its equivalents."""
        if (role, name) not in self._members:
            self._members[(role, name)] = self._kind_members(role, name)
        return self._members[(role, name)]

    def _kind_members(self, role: str, name: str) -> set[str]:
        lids: set[str] = set()
        slug = self.lib.lid_for_slug(f"{role}:{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')}") if name else None
        if slug:
            lids.add(slug)
        else:
            want = normalize_name(name)
            toks = re.findall(r"\w+", name)
            if toks:
                match = "name : (" + " ".join(f'"{t}"*' for t in toks) + ")"
                rows = self.store.fts(match, types=[role], limit=2000)
                names = {r["lid"]: normalize_name(self.kinds(r["vid"]).name) for r in rows}
                exact = {lid for lid, n in names.items() if n == want}
                words = set(want.split())
                lids = exact or {lid for lid, n in names.items() if words <= set(n.split())}
                if lids and not exact:
                    self.warnings.append(f"no {role} named {name!r}: using the {role}s whose names contain those words")
        if not lids:
            self.warnings.append(f"no {role} named {name!r}")
            return set()
        members: set[str] = set()
        for lid in lids:
            members |= set(self.store.versions(lid))
        canon = {self.canonical(v) for v in members}
        members |= {m for m, c in self.canon.items() if c in canon}
        return members

    # -- keywords

    def keyword_candidates(self, q: Query) -> dict[str, _Cand] | None:
        """Current recipe (or menu) versions that every wanted word reaches, directly or through an ingredient or equipment; ``None``
        when the query has no keywords."""
        want, avoid = _terms(q.text)
        if not want and not avoid:
            return None
        target = {t for t in q.types if t in ("recipe", "menu")} or {"recipe"}
        heads = set(self.store.head_vids())
        per_term = [self._reach(t, target, heads) for t in want]
        if per_term:
            out = {vid: c for vid, c in per_term[0].items() if all(vid in p for p in per_term[1:])}
            for vid, c in out.items():
                for p in per_term[1:]:
                    other = p[vid]
                    c.score += other.score
                    c.why += [w for w in other.why if w not in c.why]
        else:
            out = {vid: _Cand() for vid in self.store.head_vids("recipe")}
        for t in avoid:
            for vid in self._reach(t, target, heads):
                out.pop(vid, None)
        if avoid and not want:
            self.warnings.append("only excluded words given: showing everything else")
        return out

    def _reach(self, term: str, target: set[str], heads: set[str]) -> dict[str, _Cand]:
        """Versions a single word or phrase reaches: by its own text, or by an ingredient or equipment it names."""
        out: dict[str, _Cand] = {}
        words = re.findall(r"\w+", term.lower())
        seen: set[str] = set()  # equivalent kinds ("Pie pan", "Pie Pan") count once
        for row in self.store.fts(term, types=[*target, "ingredient", "equipment"], limit=5000):
            if row["type"] in target:
                c = out.setdefault(row["vid"], _Cand())
                c.score += row["score"]
                c.snippet = row["snippet"]
                name = re.findall(r"\w+", self.store.read_view(row["vid"]).body.get("name", "").lower())
                c.why.insert(0, "name has it" if all(any(n.startswith(w) for n in name) for w in words) else "text has it")
            elif self.canonical(row["vid"]) not in seen:
                seen.add(self.canonical(row["vid"]))
                label = self.kinds(row["vid"]).name
                members = set(self.store.versions(row["lid"]))
                canon = {self.canonical(v) for v in members}
                members |= {m for m, c in self.canon.items() if c in canon}
                for vid in self.store.vids_using(row["type"], members) & heads:
                    c = out.setdefault(vid, _Cand())
                    c.score += row["score"] * 0.5
                    c.why.append(f"uses {row['type']} {label}")
        return out

    # -- constraints

    def prefilter(self, q: Query, cands: dict[str, _Cand] | None) -> dict[str, _Cand]:
        """Narrow by the derived tables first (tags, ingredient and equipment use): cheap, and exact for what they cover."""
        types = [t for t in q.types if t in ("recipe", "menu")]
        pool = set(cands) if cands is not None else {v for t in types for v in self.store.head_vids(t)}
        for tag in q.tags:
            pool &= self.tagged(tag)
        for role, names in (("ingredient", q.ingredients), ("equipment", q.equipment)):
            for name in names:
                pool &= self.store.vids_using(role, self.kind_members(role, name))
        if q.where:
            lids = scope_lids(self.lib, q.where)
            if not lids:
                self.warnings.append(f"nothing is filed in a catalog or folder named {q.where!r}")
            pool = {v for v in pool if self.store.lineage_of(v) in lids}
        return {v: (cands or {}).get(v) or _Cand() for v in pool}

    def closure(self, tag: str) -> set[str]:
        if tag not in self._closure:
            self._closure[tag] = self.lib.tag_closure(tag)
        return self._closure[tag]

    def tagged(self, tag: str) -> set[str]:
        """Current versions with the tag, written in them or added by this user, or with a tag that is a kind of it."""
        return self.lib.tagged_vids(tag) | {v for w in self.closure(tag) for v in self.store.vids_tagged(w)}

    def has_tag(self, vid: str, body: dict, tags) -> bool:
        have = set(body.get("tags", [])) | self.lib.external_tags(vid)
        return any(self.closure(t) & have for t in tags)

    def check(self, q: Query, vid: str) -> Facts | None:
        """The facts of ``vid`` if it satisfies every remaining constraint, else ``None``."""
        body = self.store.read_view(vid).body
        if q.courses and not set(q.courses) & set(body.get("course", [])):
            return None
        if q.cultures and not set(q.cultures) & set(body.get("origin", {}).get("cultures", [])):
            return None
        if q.not_tags and self.has_tag(vid, body, q.not_tags):
            return None
        f = facts_of(body, self.kinds)
        used = {self.canonical(i.kind.vid) for i in f.ingredients}
        for name in q.not_ingredients:
            if {self.canonical(v) for v in self.kind_members("ingredient", name)} & used:
                return None
        gear = {self.canonical(e.kind.vid) for e in f.equipment}
        for name in q.not_equipment:
            if {self.canonical(v) for v in self.kind_members("equipment", name)} & gear:
                return None
        if (q.max_time is not None or q.min_time is not None) and f.total_time == 0:
            return None  # no time was stated: it cannot be called quick or slow
        if q.max_time is not None and f.total_time > q.max_time:
            return None
        if q.min_time is not None and f.total_time < q.min_time:
            return None
        if q.diet and not f.animals <= DIETS[q.diet]:
            return None
        if q.allergen_free and set(q.allergen_free) & f.allergens:
            return None
        return f


def scope_lids(lib, name: str) -> set[str]:
    """Lineages filed in a catalog called ``name``, or anywhere under a folder called ``name`` (case does not matter)."""
    want = name.casefold()
    found: set[str] = set()

    def walk(nodes, inside: bool):
        for n in nodes:
            if n["kind"] == "folder":
                walk(n["children"], inside or n["name"].casefold() == want)
            elif inside:
                found.add(n["lid"])

    for cat in lib.catalogs():
        walk(lib.tree(cat["name"]), cat["name"].casefold() == want)
    return found


def search(lib, query: Query | str, *, limit: int = 50) -> Result:
    """Run a query (a :class:`Query` or the text of one) against a library's store.  Best matches first; with no keywords, by name."""
    warnings: list[str] = []
    if isinstance(query, str):
        query, warnings = parse_query(query)
    s = _Searcher(lib)
    if any(t in ("ingredient", "equipment") for t in query.types):
        hits = _kind_hits(s, query)
    else:
        cands = s.keyword_candidates(query)
        pool = s.prefilter(query, cands)
        hits = []
        for vid, c in pool.items():
            f = s.check(query, vid)
            if f is None:
                continue
            lid = s.store.lineage_of(vid)
            hits.append(Hit(lid, vid, s.store.lineage(lid)["type"], s.store.read_view(vid).body["name"], c.score, c.snippet, c.why, f))
    hits.sort(key=lambda h: (-h.score, h.name.casefold(), h.vid))
    for h in hits[:limit]:
        if h.facts is None and h.type in ("recipe", "menu"):
            h.facts = facts_of(s.store.read_view(h.vid).body, s.kinds)
    result = Result(query, hits[:limit], len(hits), warnings + s.warnings)
    if not hits:
        result.warnings += [f"{t!r} is a course, not a tag: try course:{t}" for t in query.tags if t in COURSES]
        if len(query.parts()) > 1:
            result.relaxed = _relaxed(lib, query)
    return result


def _relaxed(lib, query: Query) -> list[tuple[str, int, int]]:
    """For a query that found nothing: for each part, ``(part, matches with only that part, matches with every other part)``."""
    out = []
    for text, rest in query.parts():
        alone = replace(Query(types=query.types), **{f.name: getattr(query, f.name) for f in fields(query)
                                                      if getattr(query, f.name) != getattr(rest, f.name) and f.name != "types"})
        out.append((text, search(lib, alone, limit=0).total, search(lib, rest, limit=0).total if rest.text or rest.constrained else 0))
    return out


def _kind_hits(s: _Searcher, q: Query) -> list[Hit]:
    """Ingredients or equipment that match the keywords (constraints on recipes do not apply to them, except tags)."""
    want, avoid = _terms(q.text)
    kinds = [t for t in q.types if t in ("ingredient", "equipment")]
    pool: dict[str, _Cand] = {}
    if want:
        match = " AND ".join(want) + "".join(f" NOT {a}" for a in avoid)
        for row in s.store.fts(match, types=kinds, limit=5000):
            pool[row["vid"]] = _Cand(row["score"], row["snippet"], ["name or text has it"])
    else:
        pool = {v: _Cand() for t in kinds for v in s.store.head_vids(t)}
    for tag in q.tags:
        pool = {v: c for v, c in pool.items() if v in s.tagged(tag)}
    out = []
    for vid, c in pool.items():
        if q.not_tags and s.has_tag(vid, s.store.read_view(vid).body, q.not_tags):
            continue
        lid = s.store.lineage_of(vid)
        out.append(Hit(lid, vid, s.store.lineage(lid)["type"], s.kinds(vid).name, c.score, c.snippet, c.why))
    return out


def with_fields(q: Query, **fields) -> Query:
    """A copy of ``q`` with tuple fields extended and scalar fields replaced (how form fields join a typed query)."""
    changes = {}
    for k, v in fields.items():
        if v in (None, "", ()):
            continue
        cur = getattr(q, k)
        changes[k] = tuple(dict.fromkeys([*cur, *v])) if isinstance(cur, tuple) else v
    return replace(q, **changes)
