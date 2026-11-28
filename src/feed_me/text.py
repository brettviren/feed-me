"""Parse and render the human text format (specification: schema/text/format.md).

``parse`` turns text into a draft body, ``render`` turns a draft body back into text.  Neither validates against the JSON
Schema: run :func:`feed_me.validate.validate_body` on the result.
"""

import re
import uuid
from dataclasses import dataclass, field

from .canon import normalize
from .generations import DEFAULT, Status
from .refs import UUID, VID
from .textcodec import (
    KEY8, SLUG_NAME, WORD, SeqKeys, TextError, fmt_dur, fmt_kv, fmt_name, fmt_qty, norm_dec, parse_dur, parse_int,
    parse_kv, parse_qty, parse_words, parse_yes, quote, random_keys, read_name, split_list, split_marker,
    split_outside_quotes, unquote,
)

__all__ = ["DictResolver", "Resolver", "SeqKeys", "TextDoc", "TextError", "parse", "random_keys", "render"]

ENTITY_TYPES = ("ingredient", "equipment", "recipe", "menu")
BLOCK_KINDS = ("ingredients", "food", "step", "member")
UNSET = object()
_FIELD = re.compile(r"^([a-z][a-z0-9_]*):(?: (.*))?$")


# ---- resolvers ------------------------------------------------------------------------------------------------------


class Resolver:
    """Maps slug names to references and back.  The default knows no slugs, so only ``@id``, ``?text`` and ``+slug`` parse."""

    def to_ref(self, role: str, name: str) -> str | None:
        return None

    def to_slug(self, role: str, ref: str) -> str | None:
        return None


class DictResolver(Resolver):
    """A resolver over ``{(role, name): ref}``."""

    def __init__(self, slugs: dict[tuple[str, str], str]):
        self.fwd = dict(slugs)
        self.rev = {(role, ref): name for (role, name), ref in slugs.items()}

    def to_ref(self, role, name):
        return self.fwd.get((role, name))

    def to_slug(self, role, ref):
        return self.rev.get((role, ref))


@dataclass
class TextDoc:
    body: dict
    slug: str | None = None  # "<type>:<name>" from the slug line, for the envelope


# ---- lexing ---------------------------------------------------------------------------------------------------------


@dataclass
class _Field:
    key: str
    value: str  # single line, or the joined lines of a text block
    line: int


@dataclass
class _Block:
    kind: str
    head: str
    line: int
    fields: list[_Field] = field(default_factory=list)
    items: list[tuple[int, str]] = field(default_factory=list)


def _lex(text: str) -> tuple[list[_Field], list[_Block]]:
    lines = text.split("\n")
    header: list[_Field] = []
    blocks: list[_Block] = []
    i = 0

    def indent_of(raw: str, no: int) -> tuple[int, str]:
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise TextError("tabs are not allowed", no)
        n = len(raw) - len(raw.lstrip(" "))
        return n, raw[n:]

    while i < len(lines):
        raw, no = lines[i], i + 1
        i += 1
        if not raw.strip() or raw.lstrip().startswith("#") and (raw.lstrip() == "#" or raw.lstrip().startswith("# ")):
            continue
        n, body = indent_of(raw, no)
        if n % 2:
            raise TextError("indentation must be a multiple of two spaces", no)
        if n > 2:
            raise TextError("unexpected deeper indentation", no)
        in_blocks = bool(blocks)
        if n == 0:
            m = _FIELD.match(body)
            if not m:
                raise TextError(f"expected 'key: value', got {body!r}", no)
            key, val = m.group(1), m.group(2)
            if key in BLOCK_KINDS and header:
                blocks.append(_Block(key, val or "", no))
                continue
            if in_blocks:
                raise TextError(f"header field {key!r} after the first block", no)
            fld = _Field(key, val or "", no)
        else:
            if not in_blocks:
                raise TextError("indented line outside a block", no)
            cur = blocks[-1]
            if cur.kind == "ingredients":
                cur.items.append((no, body))
                continue
            m = _FIELD.match(body)
            if not m:
                raise TextError(f"expected 'key: value', got {body!r}", no)
            fld = _Field(m.group(1), m.group(2) or "", no)
        if fld.value == "|":
            base = n
            collected: list[str] = []
            while i < len(lines):
                nxt = lines[i]
                if nxt.strip() == "":
                    collected.append("")
                    i += 1
                    continue
                k = len(nxt) - len(nxt.lstrip(" "))
                if k < base + 2:
                    break
                collected.append(nxt[base + 2 :])
                i += 1
            while collected and collected[-1] == "":
                collected.pop()
            if not collected:
                raise TextError("empty text block", no)
            fld.value = "\n".join(collected)
        (header if n == 0 and not in_blocks else blocks[-1].fields).append(fld)
    return header, blocks


# ---- parsing --------------------------------------------------------------------------------------------------------


class _Parser:
    def __init__(self, resolver, keygen, strict):
        self.resolver = resolver or Resolver()
        self.keygen = keygen or random_keys()
        self.strict = strict
        self.used_keys: set[str] = set()
        self.labels: dict[str, str] = {}  # allocation label -> akey
        self.member_labels: dict[str, str] = {}  # member label -> mkey

    def key(self, marker: str | None, line: int) -> str:
        if marker is None:
            while True:
                k = self.keygen()
                if k not in self.used_keys:
                    break
        else:
            k = marker
            if k in self.used_keys:
                raise TextError(f"key {k} used twice", line)
        self.used_keys.add(k)
        return k

    # ---- references
    def ref(self, tok: str, role: str, line: int):
        """A reference token to a ref value (string or unresolved object) and its natural handle."""
        if tok.startswith("@"):
            rid = tok[1:]
            if not (UUID.match(rid) or VID.match(rid)):
                raise TextError(f"@ must be followed by a lineage or version ID, got {tok!r}", line)
            return rid, rid
        if tok.startswith("?"):
            text = unquote(tok[1:], line) if tok[1:2] == '"' else tok[1:]
            if not text:
                raise TextError("empty unresolved reference", line)
            return {"unresolved": text}, text
        if tok.startswith("+"):
            name = tok[1:]
            if not SLUG_NAME.match(name):
                raise TextError(f"+ must be followed by a slug, got {tok!r}", line)
            return {"unresolved": name, "hint": f"{role}:{name}"}, name
        if not SLUG_NAME.match(tok):
            raise TextError(f"{tok!r} is not a slug (use ?\"text\" for free text)", line)
        ref = self.resolver.to_ref(role, tok)
        if ref is None:
            if self.strict:
                raise TextError(f"unknown {role} {tok!r} (write +{tok} to propose it, or ?text)", line)
            return {"unresolved": tok, "hint": f"{role}:{tok}"}, tok
        return ref, tok

    # ---- descriptive block shared by header, foods and steps
    def descriptive(self, obj: dict, f: _Field) -> bool:
        k, v, n = f.key, f.value, f.line
        if k in ("title", "description"):
            obj[k] = v
        elif k == "tags":
            obj["tags"] = parse_words(v, n)
        elif k == "media":
            parts = [p.strip() for p in v.split(" | ")]
            head = parts[0].split()
            if len(head) != 2:
                raise TextError("media is '<bid> <mime> [| alt [| caption]]'", n)
            m = {"bid": head[0], "mime": head[1]}
            if len(parts) > 1 and parts[1]:
                m["alt"] = parts[1]
            if len(parts) > 2 and parts[2]:
                m["caption"] = parts[2]
            obj.setdefault("media", []).append(m)
        elif k == "link":
            parts = [p.strip() for p in v.split(" | ")]
            head = parts[0].split()
            if len(head) == 2:
                link = {"kind": head[0], "url": head[1]}
            elif len(head) == 1:
                link = {"url": head[0]}
            else:
                raise TextError("link is '[kind] <url> [| title]'", n)
            if len(parts) > 1 and parts[1]:
                link["title"] = parts[1]
            obj.setdefault("links", []).append(link)
        else:
            return False
        return True

    # ---- allocation list item
    def alloc(self, raw: str, line: int):
        raw, marker = split_marker(raw)
        toks = split_outside_quotes(raw, None)
        ref, _ = self.ref(toks[0], "equipment", line)
        a = {"akey": self.key(marker, line), "equipment": ref}
        label = None
        state: dict = {}
        for t in toks[1:]:
            if t.startswith("#"):
                label = t[1:]
                if not WORD.match(label):
                    raise TextError(f"bad allocation label {t!r}", line)
            elif t.startswith("@") and t.endswith("C"):
                state["temp_c"] = norm_dec(t[1:-1], line)
            elif "=" in t:
                k, _, v = t.partition("=")
                if not WORD.match(k) or not v:
                    raise TextError(f"bad allocation option {t!r}", line)
                if k == "count":
                    a["count"] = parse_int(v, line)
                elif k == "load":
                    a["load"] = parse_int(v, line)
                else:
                    state[k] = norm_dec(v, line) if re.match(r"^-?[0-9.]+$", v) else v
            else:
                raise TextError(f"unrecognized allocation option {t!r}", line)
        if state:
            a["state"] = state
        if label is not None:
            if label in self.labels:
                raise TextError(f"allocation label #{label} used twice", line)
            self.labels[label] = a["akey"]
        return a

    # ---- the document
    def parse(self, text: str, author, lid) -> TextDoc:
        if "\r" in text:
            raise TextError("carriage returns are not allowed")
        header, blocks = _lex(text)
        if not header or header[0].key not in ENTITY_TYPES:
            raise TextError(f"the first line must be '<type>: <name>' with type one of {', '.join(ENTITY_TYPES)}", 1)
        etype, name = header[0].key, header[0].value
        if not name:
            raise TextError("the entity needs a name", header[0].line)
        body: dict = {"type": etype, "schema": DEFAULT.current, "name": name}
        slug = None
        for f in header[1:]:
            if self.descriptive(body, f):
                continue
            k, v, n = f.key, f.value, f.line
            if k == "slug":
                if not SLUG_NAME.match(v):
                    raise TextError(f"bad slug {v!r}", n)
                slug = f"{etype}:{v}"
            elif k == "lid":
                body["lid"] = v
            elif k == "author":
                body["author"] = v
            elif k == "from":
                body["from"] = v.split()
            elif k == "credit":
                parts = [p.strip() for p in v.split(" | ")]
                head = parts[0].split(None, 1)
                if len(head) != 2:
                    raise TextError("credit is '<role> <name> [| url]'", n)
                c = {"role": head[0], "name": head[1]}
                if len(parts) > 1 and parts[1]:
                    c["url"] = parts[1]
                body.setdefault("credits", []).append(c)
            elif not self._type_field(etype, body, f):
                raise TextError(f"unknown field {k!r} for {etype}", n)
        body.setdefault("lid", lid or str(uuid.uuid4()))
        if "author" not in body:
            if not author:
                raise TextError("no author: give an 'author:' line or pass author=")
            body["author"] = author
        if etype in ("recipe", "menu"):
            self._graph(body, blocks, etype)
        elif blocks:
            raise TextError(f"{etype} has no blocks", blocks[0].line)
        return TextDoc(normalize(body), slug)

    def _type_field(self, etype, body, f: _Field) -> bool:
        k, v, n = f.key, f.value, f.line
        if etype == "ingredient":
            if k in ("aisle", "animal"):
                body[k] = v
            elif k == "allergens":
                body[k] = parse_words(v, n)
            elif k == "staple":
                body[k] = parse_yes(v, n)
            elif k == "density":
                body[k] = norm_dec(v, n)
            elif k in ("grams_per", "nutrition"):
                body[k] = parse_kv(v, n)
            else:
                return False
        elif etype == "equipment":
            if k == "capacity":
                body[k] = parse_int(v, n)
            elif k == "aisle":
                body[k] = v
            elif k == "volume":
                body[k] = parse_qty(v, n)
            elif k == "state":
                toks = v.split()
                if len(toks) < 2:
                    raise TextError("state is '<key> <unit> [tolerance=n]'", n)
                st = {"key": toks[0], "unit": toks[1]}
                for t in toks[2:]:
                    if not t.startswith("tolerance="):
                        raise TextError(f"unknown state option {t!r}", n)
                    st["tolerance"] = norm_dec(t[len("tolerance="):], n)
                body.setdefault("states", []).append(st)
            else:
                return False
        else:  # recipe, menu
            if k == "notes":
                body[k] = v
            elif k == "course":
                body[k] = parse_words(v, n)
            elif k == "culture":
                body.setdefault("origin", {})["cultures"] = parse_words(v, n)
            elif k == "region":
                body.setdefault("origin", {})["region"] = v
            elif k == "difficulty":
                body[k] = parse_int(v, n)
            else:
                return False
        return True

    # ---- graphs
    def _graph(self, body: dict, blocks: list[_Block], etype: str) -> None:
        foods: list[dict] = []
        handles: dict[str, dict] = {}
        members: list[dict] = []
        steps: list[dict] = []
        io: list[tuple[list[tuple[str, int]], list[tuple[str, int]]]] = []
        food_labels: dict[int, list[str]] = {}  # id(food) -> allocation labels from holds
        step_loads: dict[int, dict] = {}  # id(step) -> {label: n}

        def add_food(handle: str, quoted: bool, line: int, key: str, anon: bool | None = None) -> dict:
            if anon is None:
                anon = handle.startswith("_") and not quoted
            if handle in handles:
                raise TextError(f"food {handle!r} declared twice", line)
            f = {"pkey": key, "_seq": UNSET}
            if not anon:
                f["name"] = handle
            foods.append(f)
            handles[handle] = f
            return f

        # pass 1: ingredient lines, food blocks, members (in document order)
        for b in blocks:
            if b.kind == "ingredients":
                if b.head:
                    raise TextError("'ingredients:' takes no value", b.line)
                for no, raw in b.items:
                    raw, marker = split_marker(raw)
                    left, eq, right = raw.partition(" = ")
                    if not eq:
                        raise TextError("an ingredient line is '<ingredient> = <qty>'", no)
                    m = re.match(r"^(\S+ \S+)(?: as (.+))?$", right.strip())
                    if not m:
                        raise TextError("an ingredient line is '<ingredient> = <qty> [as <handle>]'", no)
                    ref, natural = self.ref(left.strip(), "ingredient", no)
                    handle, quoted = read_name(m.group(2).strip(), no) if m.group(2) else (natural, True)
                    f = add_food(handle, quoted, no, self.key(marker, no), anon=False)
                    f.pop("name", None)
                    f["ingredient"] = ref
                    f["qty"] = parse_qty(m.group(1), no)
            elif b.kind == "food":
                head, marker = split_marker(b.head)
                if not head:
                    raise TextError("a food block needs a handle", b.line)
                handle, quoted = read_name(head, b.line)
                f = add_food(handle, quoted, b.line, self.key(marker, b.line))
                for fl in b.fields:
                    self._food_field(f, fl, food_labels)
            elif b.kind == "member":
                if etype != "menu":
                    raise TextError("members belong to menus", b.line)
                head, marker = split_marker(b.head)
                if not WORD.match(head):
                    raise TextError(f"bad member label {head!r}", b.line)
                if head in self.member_labels:
                    raise TextError(f"member {head} declared twice", b.line)
                m = {"mkey": self.key(marker, b.line)}
                self.member_labels[head] = m["mkey"]
                for fl in b.fields:
                    if fl.key == "recipe":
                        m["recipe"], _ = self.ref(fl.value, "recipe", fl.line)
                    elif fl.key == "scale":
                        m["scale"] = norm_dec(fl.value, fl.line)
                    else:
                        raise TextError(f"unknown member field {fl.key!r}", fl.line)
                if "recipe" not in m:
                    raise TextError("a member needs a recipe", b.line)
                members.append(m)

        # pass 2: steps
        for b in blocks:
            if b.kind != "step":
                continue
            head, marker = split_marker(b.head)
            s = {"pkey": self.key(marker, b.line), "_seq": UNSET}
            if head:
                s["name"] = read_name(head, b.line)[0]
            ins: list[tuple[str, int]] = []
            outs: list[tuple[str, int]] = []
            for fl in b.fields:
                k, v, n = fl.key, fl.value, fl.line
                if self.descriptive(s, fl):
                    continue
                if k == "text":
                    s["text"] = v
                elif k == "seq":
                    s["_seq"] = None if v == "-" else parse_int(v, n)
                elif k == "time":
                    m = re.match(r"^(\S+)(?: active (\S+))?$", v)
                    if not m:
                        raise TextError("time is '<duration> [active <duration>]'", n)
                    s["duration"] = parse_dur(m.group(1), n)
                    if m.group(2):
                        s["active"] = parse_dur(m.group(2), n)
                elif k == "cooks":
                    s["cooks"] = parse_int(v, n)
                elif k == "auto":
                    s["auto"] = parse_yes(v, n)
                elif k == "scaling":
                    s["scaling"] = parse_kv(v, n)
                elif k == "loads":
                    step_loads[id(s)] = parse_kv(v, n, value=parse_int)
                elif k == "with":
                    s.setdefault("equipment", []).extend(self.alloc(item, n) for item in split_list(v, n))
                elif k == "in":
                    ins += [(item, n) for item in split_list(v, n)]
                elif k == "out":
                    for item in split_list(v, n):
                        item, marker = split_marker(item)
                        handle, quoted = read_name(item, n)
                        if handle not in handles:
                            add_food(handle, quoted, n, self.key(marker, n))
                        elif marker:
                            raise TextError(f"{handle!r} is declared elsewhere, so its key marker goes there", n)
                        outs.append((handle, n))
                else:
                    raise TextError(f"unknown step field {k!r}", n)
            if "duration" not in s:
                raise TextError("a step needs 'time:'", b.line)
            steps.append(s)
            io.append((ins, outs))

        # resolve step edges
        producers: dict[int, int] = {}
        consumer_steps: dict[int, list[int]] = {}
        for si, (s, (ins, outs)) in enumerate(zip(steps, io, strict=True)):
            for handle, n in outs:
                f = handles[handle]
                if id(f) in producers:
                    raise TextError(f"food {handle!r} is produced by two steps", n)
                producers[id(f)] = si
                s.setdefault("out", []).append(f["pkey"])
            for item, n in ins:
                raw, _marker = split_marker(item)
                handle, quoted = read_name(raw, n)
                f = handles.get(handle)
                if f is not None:
                    if f["pkey"] in s.get("in", []):
                        raise TextError(f"{handle!r} listed twice in one step", n)
                    s.setdefault("in", []).append(f["pkey"])
                    consumer_steps.setdefault(id(f), []).append(si)
                    continue
                label, dot, pk = handle.partition(".")
                if dot and label in self.member_labels and KEY8.match(pk):
                    s.setdefault("in", []).append(f"{self.member_labels[label]}.{pk}")
                    continue
                raise TextError(f"unknown food {handle!r}", n)

        # partitions: a food consumed by several steps gets a partition step before its first consumer
        inserts: list[tuple[int, dict]] = []
        for f in foods:
            cs = consumer_steps.get(id(f), [])
            if len(cs) < 2:
                continue
            p = {"pkey": self.key(None, 0), "duration": 0, "auto": True, "in": [f["pkey"]], "out": [], "_seq": UNSET}
            for si in cs:
                g = {"pkey": self.key(None, 0), "_seq": UNSET}
                foods.append(g)
                producers[id(g)] = -1
                p["out"].append(g["pkey"])
                st = steps[si]
                st["in"] = [g["pkey"] if x == f["pkey"] else x for x in st["in"]]
            inserts.append((cs[0], p))
        for si, p in sorted(inserts, key=lambda t: -t[0]):
            steps.insert(si, p)
        # (inserting from the back keeps earlier insertion indexes valid; a partition of a partition is not generated)

        # allocation labels -> keys
        for f in foods:
            if id(f) in food_labels:
                try:
                    f["holds"] = [self.labels[x] for x in food_labels[id(f)]]
                except KeyError as e:
                    raise TextError(f"holds names unknown allocation #{e.args[0]}") from None
        for s in steps:
            if id(s) in step_loads:
                try:
                    s["loads"] = {self.labels[k]: v for k, v in step_loads[id(s)].items()}
                except KeyError as e:
                    raise TextError(f"loads names unknown allocation #{e.args[0]}") from None

        # seq: explicit value wins, otherwise the rank in document order (steps; initial foods)
        for i, s in enumerate(steps, 1):
            seq = s.pop("_seq")
            if seq is UNSET:
                seq = i
            if seq is not None:
                s["seq"] = seq
        rank = 0
        for f in foods:
            seq = f.pop("_seq")
            initial = id(f) not in producers
            if initial:
                rank += 1
            if seq is UNSET:
                seq = rank if initial else None
            if seq is not None:
                f["seq"] = seq

        if foods:
            body["foods"] = foods
        if steps:
            body["steps"] = steps
        if members:
            body["members"] = members

    def _food_field(self, f: dict, fl: _Field, food_labels: dict) -> None:
        k, v, n = fl.key, fl.value, fl.line
        if self.descriptive(f, fl):
            return
        if k == "ingredient":
            f["ingredient"], _ = self.ref(v, "ingredient", n)
        elif k == "qty":
            f["qty"] = parse_qty(v, n)
        elif k == "virtual":
            f["virtual"] = parse_yes(v, n)
        elif k == "holds":
            food_labels[id(f)] = v.split()
        elif k == "max_hold":
            f["max_hold"] = parse_dur(v, n)
        elif k == "nutrition":
            f["nutrition"] = parse_kv(v, n)
        elif k == "seq":
            f["_seq"] = None if v == "-" else parse_int(v, n)
        else:
            raise TextError(f"unknown food field {k!r}", n)


def parse(text: str, *, resolver: Resolver | None = None, keygen=None, author: str | None = None,
          lid: str | None = None, strict: bool = True) -> TextDoc:
    """Parse one entity from text into a draft body.

    ``resolver`` maps slugs to references.  ``keygen`` makes keys for parts without a ``^key`` marker (default random;
    :class:`SeqKeys` for reproducible output).  ``author`` and ``lid`` fill in what the text leaves out.  With
    ``strict=False`` a slug the resolver does not know becomes an unresolved reference instead of an error.
    """
    return _Parser(resolver, keygen, strict).parse(text, author, lid)


# ---- rendering ------------------------------------------------------------------------------------------------------


def _text_lines(key: str, value: str, indent: str) -> list[str]:
    if "\n" in value or value == "|":
        return [f"{indent}{key}: |"] + [(indent + "  " + ln) if ln else "" for ln in value.split("\n")]
    return [f"{indent}{key}: {value}"]


def _seqkey(node: dict):
    s = node.get("seq")
    return (s is None, s or 0, node["pkey"])


class _Renderer:
    def __init__(self, resolver, keys: bool):
        self.resolver = resolver or Resolver()
        self.keys = keys
        self.out: list[str] = []

    def mark(self, key: str) -> str:
        return f" ^{key}" if self.keys else ""

    def ref_token(self, ref, role: str) -> str:
        if isinstance(ref, dict):
            text, hint = ref["unresolved"], ref.get("hint")
            if hint is None:
                return "?" + (quote(text) if re.search(r'[\s"]', text) or not text else text)
            if hint == f"{role}:{text}" and SLUG_NAME.match(text):
                return "+" + text
            raise TextError(f"cannot write an unresolved reference with hint {hint!r}")
        slug = self.resolver.to_slug(role, ref)
        return slug if slug else "@" + ref

    def natural_handle(self, ref) -> str:
        if isinstance(ref, dict):
            return ref["unresolved"]
        return self.resolver.to_slug("ingredient", ref) or ref

    def descriptive(self, obj: dict, indent: str) -> list[str]:
        out: list[str] = []
        for k in ("title", "description"):
            if k in obj:
                out += _text_lines(k, obj[k], indent)
        if "tags" in obj:
            out.append(f"{indent}tags: {' '.join(obj['tags'])}")
        for m in obj.get("media", []):
            s = f"{m['bid']} {m['mime']}"
            if "alt" in m or "caption" in m:
                s += f" | {m.get('alt', '')}"
            if "caption" in m:
                s += f" | {m['caption']}"
            out.append(f"{indent}media: {s}")
        for ln in obj.get("links", []):
            s = (ln["kind"] + " " if "kind" in ln else "") + ln["url"]
            if "title" in ln:
                s += f" | {ln['title']}"
            out.append(f"{indent}link: {s}")
        return out


def render(body: dict, *, resolver: Resolver | None = None, slug: str | None = None, keys: bool = False,
           ids: bool = True) -> str:
    """Write a draft body as text.

    ``keys=True`` writes ``^key`` markers so that parsing returns the identical body (use it when editing a stored draft).
    ``ids=False`` leaves out the ``lid`` and ``author`` lines.  ``slug`` is the envelope's slug (``type:name``).
    """
    view = DEFAULT.view(body)
    if view.status is Status.NEWER:
        raise TextError(f"the text format cannot show generation {view.source}; this software understands up to {DEFAULT.current}")
    body = view.body  # an older body is shown through its upcast, so the text is always the current generation
    t = body["type"]
    if t not in ENTITY_TYPES:
        raise TextError(f"the text format does not cover {t}")
    r = _Renderer(resolver, keys)
    lines = [f"{t}: {body['name']}"]
    if slug:
        if not slug.startswith(t + ":"):
            raise TextError(f"slug {slug!r} is not a {t} slug")
        lines.append(f"slug: {slug.split(':', 1)[1]}")
    if ids:
        lines += [f"lid: {body['lid']}", f"author: {body['author']}"]
    if "from" in body:
        lines.append(f"from: {' '.join(body['from'])}")
    lines += r.descriptive(body, "")
    for c in body.get("credits", []):
        lines.append(f"credit: {c['role']} {c['name']}" + (f" | {c['url']}" if "url" in c else ""))
    lines += _type_lines(body)
    if t in ("recipe", "menu"):
        lines += _graph_lines(r, body)
    return "\n".join(lines) + "\n"


def _type_lines(body: dict) -> list[str]:
    t, out = body["type"], []
    if t == "ingredient":
        for k in ("aisle", "animal"):
            if k in body:
                out.append(f"{k}: {body[k]}")
        if "allergens" in body:
            out.append(f"allergens: {' '.join(body['allergens'])}")
        if body.get("staple"):
            out.append("staple: yes")
        if "density" in body:
            out.append(f"density: {body['density']}")
        for k in ("grams_per", "nutrition"):
            if k in body:
                out.append(f"{k}: {fmt_kv(body[k])}")
    elif t == "equipment":
        if "capacity" in body:
            out.append(f"capacity: {body['capacity']}")
        for st in body.get("states", []):
            out.append(f"state: {st['key']} {st['unit']}" + (f" tolerance={st['tolerance']}" if "tolerance" in st else ""))
        if "volume" in body:
            out.append(f"volume: {fmt_qty(body['volume'])}")
        if "aisle" in body:
            out.append(f"aisle: {body['aisle']}")
    else:
        if "notes" in body:
            out += _text_lines("notes", body["notes"], "")
        if "course" in body:
            out.append(f"course: {' '.join(body['course'])}")
        o = body.get("origin", {})
        if "cultures" in o:
            out.append(f"culture: {' '.join(o['cultures'])}")
        if "region" in o:
            out.append(f"region: {o['region']}")
        if "difficulty" in body:
            out.append(f"difficulty: {body['difficulty']}")
    return out


def _graph_lines(r: _Renderer, body: dict) -> list[str]:
    foods = {f["pkey"]: f for f in body.get("foods", [])}
    steps = sorted(body.get("steps", []), key=_seqkey)
    members = body.get("members", [])
    member_label = {m["mkey"]: f"m{i}" for i, m in enumerate(members, 1)}

    producer: dict[str, dict] = {}
    consumer: dict[str, dict] = {}
    for s in steps:
        for ref in s.get("out", []):
            producer[ref] = s
        for ref in s.get("in", []):
            consumer[ref] = s
    step_rank = {s["pkey"]: i for i, s in enumerate(steps, 1)}

    # ---- partitions that can be folded back into the text (never when keys are written)
    folded: dict[str, dict] = {}  # partition pkey -> step
    if not r.keys:
        for s in steps:
            if not _plain_partition(s, foods, consumer, step_rank):
                continue
            consumers = [consumer[g] for g in s["out"]]
            first = min(step_rank[c["pkey"]] for c in consumers)
            if step_rank[s["pkey"]] + 1 != first or s.get("seq") != step_rank[s["pkey"]]:
                continue
            if any(c.get("auto") for c in consumers):
                continue
            folded[s["pkey"]] = s
    via: dict[str, str] = {}  # output of a folded partition -> its input food
    for p in folded.values():
        for g in p["out"]:
            via[g] = p["in"][0]

    # ---- handles
    handles: dict[str, str] = {}
    anon: set[str] = set()
    used: set[str] = set()
    live = [f for pk, f in foods.items() if pk not in via]
    initial = sorted((f for f in live if f["pkey"] not in producer), key=_seqkey)
    produced = sorted((f for f in live if f["pkey"] in producer), key=lambda f: f["pkey"])

    # compact ingredient lines vs blocks among initial foods (a fixpoint, since ranks depend on the split)
    def compact_ok(f):
        return "name" not in f and "ingredient" in f and "qty" in f and not (set(f) - {"pkey", "ingredient", "qty", "seq"})

    compact = [f for f in initial if compact_ok(f)]
    while True:
        order = compact + [f for f in initial if f not in compact]
        keep = [f for f in compact if f.get("seq") == order.index(f) + 1]
        if len(keep) == len(compact):
            break
        compact = keep
    order = compact + [f for f in initial if f not in compact]
    rank_of = {f["pkey"]: i for i, f in enumerate(order, 1)}

    def claim(h: str, line_hint: str) -> str:
        if h in used:
            raise TextError(f"two foods share the handle {h!r} ({line_hint}); the text format needs unique food names")
        used.add(h)
        return h

    for f in sorted(live, key=_seqkey):
        if "name" in f:
            handles[f["pkey"]] = claim(f["name"], "a named food")
    for f in initial:
        if "name" not in f and f in compact:
            base, n = r.natural_handle(f["ingredient"]), 1
            h = base
            while h in used:
                n += 1
                h = f"{base}-{n}"
            handles[f["pkey"]] = claim(h, "an ingredient")
    anon_n = 0
    for f in order + produced:
        if f["pkey"] not in handles:
            anon_n += 1
            while f"_{anon_n}" in used:
                anon_n += 1
            handles[f["pkey"]] = claim(f"_{anon_n}", "anonymous")
            anon.add(f["pkey"])

    def disp(pkey: str, in_list: bool) -> str:
        return handles[pkey] if pkey in anon else fmt_name(handles[pkey], in_list)

    def implicit(f):
        return f["pkey"] in producer and not (set(f) - {"pkey", "name"})

    def handle_ref(pkey: str) -> str:
        if pkey in via:
            pkey = via[pkey]
        if "." in pkey:
            mk, pk = pkey.split(".")
            return f"{member_label[mk]}.{pk}"
        return disp(pkey, True)

    # ---- allocation labels
    referenced: set[str] = set()
    for f in foods.values():
        referenced.update(f.get("holds", []))
    for s in steps:
        referenced.update(s.get("loads", {}))
    labels: dict[str, str] = {}
    for s in steps:
        for a in s.get("equipment", []):
            if a["akey"] in referenced:
                labels[a["akey"]] = f"a{len(labels) + 1}"
    for k in referenced:
        if k not in labels:
            raise TextError(f"allocation {k} is referenced but never acquired")

    out: list[str] = []
    # ---- ingredient lines
    if compact:
        out += ["", "ingredients:"]
        for f in compact:
            h = handles[f["pkey"]]
            tok = r.ref_token(f["ingredient"], "ingredient")
            line = f"  {tok} = {fmt_qty(f['qty'])}"
            natural = r.natural_handle(f["ingredient"])
            if h != natural:
                line += f" as {fmt_name(h)}"  # never anonymous: compact foods have natural handles
            out.append(line + r.mark(f["pkey"]))

    # ---- food blocks
    for f in order + produced:
        if f in compact or implicit(f):
            continue
        out += [""]
        h = handles[f["pkey"]]
        out.append(f"food: {disp(f['pkey'], False)}{r.mark(f['pkey'])}")
        if "ingredient" in f:
            out.append(f"  ingredient: {r.ref_token(f['ingredient'], 'ingredient')}")
        if "qty" in f:
            out.append(f"  qty: {fmt_qty(f['qty'])}")
        if f.get("virtual"):
            out.append("  virtual: yes")
        if "holds" in f:
            out.append(f"  holds: {' '.join(labels[k] for k in f['holds'])}")
        if "max_hold" in f:
            out.append(f"  max_hold: {fmt_dur(f['max_hold'])}")
        if "nutrition" in f:
            out.append(f"  nutrition: {fmt_kv(f['nutrition'])}")
        _emit_seq(out, f, rank_of.get(f["pkey"]), "  ")
        out += r.descriptive(f, "  ")

    # ---- members
    for m in members:
        out += ["", f"member: {member_label[m['mkey']]}{r.mark(m['mkey'])}", f"  recipe: {r.ref_token(m['recipe'], 'recipe')}"]
        if "scale" in m:
            out.append(f"  scale: {m['scale']}")

    # ---- steps
    visible = [s for s in steps if s["pkey"] not in folded]
    full_rank = step_rank
    for s in visible:
        out += [""]
        head = "step:"
        if "name" in s:
            head += " " + fmt_name(s["name"])
        out.append(head + r.mark(s["pkey"]))
        t = fmt_dur(s["duration"]) + (f" active {fmt_dur(s['active'])}" if "active" in s else "")
        out.append(f"  time: {t}")
        if "cooks" in s:
            out.append(f"  cooks: {s['cooks']}")
        if s.get("in"):
            out.append("  in: " + ", ".join(handle_ref(x) for x in s["in"]))
        outs = []
        for x in s.get("out", []):
            f = foods[x]
            item = disp(x, True)
            if implicit(f):
                item += r.mark(x)
            outs.append(item)
        if outs:
            out.append("  out: " + ", ".join(outs))
        if "equipment" in s:
            out.append("  with: " + ", ".join(_alloc(r, a, labels) for a in s["equipment"]))
        if "loads" in s:
            out.append("  loads: " + " ".join(f"{labels[k]}={v}" for k, v in s["loads"].items()))
        if "scaling" in s:
            out.append(f"  scaling: {fmt_kv(s['scaling'])}")
        if s.get("auto"):
            out.append("  auto: yes")
        _emit_seq(out, s, full_rank[s["pkey"]], "  ")
        out += r.descriptive(s, "  ")
        if "text" in s:
            out += _text_lines("text", s["text"], "  ")
    return out


def _emit_seq(out: list[str], node: dict, rank: int | None, indent: str) -> None:
    if node.get("seq") != rank:
        out.append(f"{indent}seq: {node['seq'] if 'seq' in node else '-'}")


def _alloc(r: _Renderer, a: dict, labels: dict[str, str]) -> str:
    parts = [r.ref_token(a["equipment"], "equipment")]
    state = dict(a.get("state", {}))
    if set(state) == {"temp_c"} and re.match(r"^-?[0-9.]+$", state["temp_c"]):
        parts.append(f"@{state.pop('temp_c')}C")
    if "count" in a:
        parts.append(f"count={a['count']}")
    if "load" in a:
        parts.append(f"load={a['load']}")
    parts += [f"{k}={v}" for k, v in state.items()]
    if a["akey"] in labels:
        parts.append(f"#{labels[a['akey']]}")
    return " ".join(parts) + r.mark(a["akey"])


def _plain_partition(s: dict, foods: dict, consumer: dict, step_rank: dict) -> bool:
    """Is ``s`` a partition the parser would recreate from a food with several consumers?"""
    if set(s) - {"pkey", "duration", "auto", "in", "out", "seq"}:
        return False
    if not (s.get("auto") and s["duration"] == 0 and len(s.get("in", [])) == 1 and len(s.get("out", [])) >= 2):
        return False
    if "." in s["in"][0]:
        return False
    for g in s["out"]:
        f = foods.get(g)
        if f is None or set(f) != {"pkey"} or g not in consumer:
            return False
    return len({consumer[g]["pkey"] for g in s["out"]}) == len(s["out"])
