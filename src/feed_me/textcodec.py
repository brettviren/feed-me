"""Lexical helpers and value codecs of the text format (schema/text/format.md): quoting, decimals, durations, keys."""

import re
import secrets
from decimal import Decimal, InvalidOperation


class TextError(ValueError):
    """A text document cannot be parsed, or a body cannot be written as text."""

    def __init__(self, message: str, line: int | None = None):
        super().__init__(f"line {line}: {message}" if line else message)
        self.line = line
        self.reason = message


KEY8 = re.compile(r"^[a-z2-7]{8}$")
MARKER = re.compile(r"(?: |^)\^([a-z2-7]{8})$")
SLUG_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
WORD = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
INT = re.compile(r"^[0-9]+$")
_DEC_IN = re.compile(r"^-?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)$")

_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
_SORTED_ALPHABET = "".join(sorted(_ALPHABET))


def random_keys():
    """A key generator for new parts: 8 random base32 characters."""
    return lambda: "".join(secrets.choice(_ALPHABET) for _ in range(8))


class SeqKeys:
    """Deterministic, increasing keys (``22222223``, ``22222224``, ...) for tests and golden examples."""

    def __init__(self, start: int = 1):
        self.n = start

    def __call__(self) -> str:
        n, out = self.n, []
        self.n += 1
        for _ in range(8):
            n, r = divmod(n, 32)
            out.append(_SORTED_ALPHABET[r])
        return "".join(reversed(out))


# ---- quoting and splitting ------------------------------------------------------------------------------------------


def quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def unquote(raw: str, line: int | None = None) -> str:
    """Decode a double-quoted string."""
    if len(raw) < 2 or raw[0] != '"' or raw[-1] != '"':
        raise TextError(f"bad quoted string {raw}", line)
    out, i, body = [], 0, raw[1:-1]
    while i < len(body):
        c = body[i]
        if c == "\\":
            i += 1
            if i >= len(body) or body[i] not in '\\"':
                raise TextError(f"bad escape in {raw}", line)
            c = body[i]
        elif c == '"':
            raise TextError(f"unescaped quote in {raw}", line)
        out.append(c)
        i += 1
    return "".join(out)


def split_outside_quotes(s: str, sep: str | None) -> list[str]:
    """Split on ``sep`` (a character, or ``None`` for runs of whitespace) outside double quotes.  Items keep their quotes."""
    items, cur, inq, i = [], [], False, 0
    while i < len(s):
        c = s[i]
        if inq:
            cur.append(c)
            if c == "\\" and i + 1 < len(s):
                i += 1
                cur.append(s[i])
            elif c == '"':
                inq = False
        elif c == '"':
            inq = True
            cur.append(c)
        elif (sep is None and c.isspace()) or c == sep:
            items.append("".join(cur))
            cur = []
            if sep is None:
                while i + 1 < len(s) and s[i + 1].isspace():
                    i += 1
        else:
            cur.append(c)
        i += 1
    items.append("".join(cur))
    items = [x.strip() for x in items] if sep is not None else items
    return [x for x in items if x != ""] if sep is None else items


def split_list(s: str, line: int | None = None) -> list[str]:
    """A comma-separated list of items (quotes respected, whitespace around items dropped)."""
    items = split_outside_quotes(s, ",")
    if any(x == "" for x in items):
        raise TextError("empty item in list", line)
    return items


def split_marker(s: str) -> tuple[str, str | None]:
    m = MARKER.search(s)
    return (s[: m.start()], m.group(1)) if m else (s, None)


def needs_quote(name: str, in_list: bool = False) -> bool:
    return (
        name == ""
        or name != name.strip()
        or name[0] in '_"'
        or "\n" in name
        or '"' in name
        or (in_list and "," in name)
        or bool(MARKER.search(name))
    )


def fmt_name(name: str, in_list: bool = False) -> str:
    return quote(name) if needs_quote(name, in_list) else name


def read_name(raw: str, line: int | None = None) -> tuple[str, bool]:
    """A handle or name token to ``(name, quoted)``.  An unquoted leading underscore is the anonymous marker, kept in the name."""
    if raw.startswith('"'):
        return unquote(raw, line), True
    return raw, False


# ---- scalar codecs --------------------------------------------------------------------------------------------------


def norm_dec(s: str, line: int | None = None) -> str:
    """The normalized decimal string for author-written decimal text (``0.50`` -> ``0.5``, ``.5`` -> ``0.5``)."""
    if not _DEC_IN.match(s):
        raise TextError(f"not a decimal number: {s!r}", line)
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise TextError(f"not a decimal number: {s!r}", line) from None
    if d == 0:
        return "0"
    return format(d.normalize(), "f")


_DUR = re.compile(r"^(?:([0-9]+)h)?(?:([0-9]+)m)?(?:([0-9]+)s)?$")


def parse_dur(s: str, line: int | None = None) -> int:
    m = _DUR.match(s)
    if not s or not m:
        raise TextError(f"not a duration (like 1h30m, 45m, 90s): {s!r}", line)
    h, mi, se = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + se


def fmt_dur(n: int) -> str:
    if n == 0:
        return "0s"
    h, rest = divmod(n, 3600)
    m, s = divmod(rest, 60)
    return "".join(f"{v}{u}" for v, u in ((h, "h"), (m, "m"), (s, "s")) if v)


def parse_int(s: str, line: int | None = None) -> int:
    if not INT.match(s):
        raise TextError(f"not an integer: {s!r}", line)
    return int(s)


def parse_qty(s: str, line: int | None = None) -> dict:
    parts = s.split()
    if len(parts) != 2 or not WORD.match(parts[1]):
        raise TextError(f"a quantity is '<number> <unit>', not {s!r}", line)
    if parts[0].startswith("-"):
        raise TextError("a quantity cannot be negative", line)
    return {"v": norm_dec(parts[0], line), "u": parts[1]}


def fmt_qty(q: dict) -> str:
    return f"{q['v']} {q['u']}"


def parse_kv(s: str, line: int | None = None, value=norm_dec) -> dict:
    """``a=1 b=2`` to a dict, values parsed by ``value``."""
    out = {}
    for tok in s.split():
        k, eq, v = tok.partition("=")
        if not eq or not WORD.match(k) or v == "":
            raise TextError(f"expected key=value, got {tok!r}", line)
        if k in out:
            raise TextError(f"{k} given twice", line)
        out[k] = value(v, line) if value is norm_dec else value(v)
    if not out:
        raise TextError("expected key=value pairs", line)
    return out


def fmt_kv(d: dict) -> str:
    return " ".join(f"{k}={v}" for k, v in d.items())


def parse_words(s: str, line: int | None = None) -> list[str]:
    out = s.split()
    for w in out:
        if not WORD.match(w):
            raise TextError(f"not a lowercase word: {w!r}", line)
    if not out:
        raise TextError("expected at least one word", line)
    return out


def parse_yes(s: str, line: int | None = None) -> bool:
    if s != "yes":
        raise TextError(f"expected 'yes', got {s!r}", line)
    return True
