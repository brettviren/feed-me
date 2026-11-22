"""Drawings for catalog ingredients and equipment that are SVG, for ``feed-me doctor``.

The PWA normally draws an item from a tiny ``art`` spec (``{"k": "ball", "c": "#e0402f"}``).  An item that no motif fits can
instead carry ``{"art": {"svg": "<path .../>..."}}``: the inside of a 64 x 64 drawing.  The drawing may come from the LLM or
from a file the admin supplies, and every user of the app will render it, so it is not stored as given.  :func:`sanitize`
reads it as XML and writes it again from an allow-list: a few shape elements and presentation attributes, with values of
a fixed shape and flat colours only.  Anything else (scripts, styles, links, images, text, gradients, filters) is
refused or, if it is only editor metadata, left out.  ``art.js`` checks the stored text once more before drawing it.
"""

import json
import os
import re
from pathlib import Path
from xml.etree import ElementTree as ET

from . import catalog

SVG_NS = "http://www.w3.org/2000/svg"
MAX_SIZE = 200_000  # bytes of an SVG file read from disk
MAX_OUT = 8000  # characters of drawing stored
MAX_ELEMENTS = 80
MAX_DEPTH = 6

# the motifs of art.js (a test keeps these in step with it); an item with none of them is drawn by a default
INGREDIENT_MOTIFS = ("ball cluster long pods sprig leafy bulb knob cap florets strip bottle jar can sack shaker pile cube wedge "
                     "tub carton egg loaf pita stack meat fish nut drop bean disc").split()
EQUIPMENT_MOTIFS = "appliance pot pan tray bowl jug knife board whisk colander tool".split()
EQUIPMENT_DEFAULT = "tool"  # the drawing equipment gets when it has no other

SHAPES = {"g", "path", "circle", "ellipse", "rect", "line", "polyline", "polygon"}
HARMLESS = {"title", "desc", "metadata"}  # carry no picture
NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
NUM_RE = re.compile(rf"^({NUMBER})(?:px)?$")
UNIT_RE = re.compile(r"^(?:0|1|0?\.\d+|0\.\d+|1\.0+)$")
COLOR_RE = re.compile(r"^(?:none|#[0-9a-fA-F]{3,8}|[a-zA-Z]{3,20})$")
RGB_RE = re.compile(r"^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$")
PATH_RE = re.compile(r"^[MmLlHhVvCcSsQqTtAaZz0-9eE+\-.,\s]+$")
POINTS_RE = re.compile(r"^[0-9eE+\-.,\s]+$")
TRANSFORM_RE = re.compile(r"^(?:(?:translate|scale|rotate|skewX|skewY|matrix)\([0-9eE+\-.,\s]+\)\s*)+$")
GEOMETRY = {"x", "y", "cx", "cy", "r", "rx", "ry", "x1", "y1", "x2", "y2", "width", "height"}
UNSUPPORTED = {"clip-path", "mask", "filter", "marker-start", "marker-mid", "marker-end"}
ENUMS = {"stroke-linecap": {"butt", "round", "square"}, "stroke-linejoin": {"miter", "round", "bevel"}, "fill-rule": {"nonzero", "evenodd"}}
PRESENTATION = {"fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin", "fill-opacity", "stroke-opacity", "opacity", "fill-rule"}


class SvgError(Exception):
    pass


def _local(name: str) -> str | None:
    """The plain name of an element or attribute, or None when it belongs to some other XML namespace (editor metadata)."""
    if name.startswith("{"):
        ns, _, local = name[1:].partition("}")
        return local if ns == SVG_NS else None
    return name


def _num(text: str, what: str) -> str:
    m = NUM_RE.match(text.strip())
    if not m:
        raise SvgError(f"{what}: {text!r} is not a plain number (no percentages or units)")
    x = float(m.group(1))
    return str(int(x)) if x.is_integer() else f"{x:.4g}"


def _check_value(name: str, value: str) -> str:
    v = value.strip()
    if "url(" in v.replace(" ", "").lower() or "javascript" in v.lower():
        raise SvgError(f"{name}={value!r}: references (gradients, patterns) are not supported; use one flat colour")
    if name in GEOMETRY:
        return _num(v, name)
    if name == "stroke-width":
        return _num(v, name)
    if name in ("fill-opacity", "stroke-opacity", "opacity"):
        if not UNIT_RE.match(v):
            raise SvgError(f"{name}: {value!r} should be a number from 0 to 1")
        return v
    if name in ("fill", "stroke"):
        m = RGB_RE.match(v)
        if m:
            return "#" + "".join(f"{min(255, int(g)):02x}" for g in m.groups())
        if not COLOR_RE.match(v):
            raise SvgError(f"{name}: {value!r} is not a flat colour (#rrggbb, a colour name or none)")
        return v
    if name in ENUMS:
        if v not in ENUMS[name]:
            raise SvgError(f"{name}: {value!r} should be one of {', '.join(sorted(ENUMS[name]))}")
        return v
    if name == "d":
        if not PATH_RE.match(v) or len(v) > 3000:
            raise SvgError("d: the path data has characters that do not belong in a path, or is too long")
        return re.sub(r"\s+", " ", v)
    if name == "points":
        if not POINTS_RE.match(v):
            raise SvgError("points: expected numbers")
        return re.sub(r"\s+", " ", v)
    if name == "transform":
        if not TRANSFORM_RE.match(v):
            raise SvgError(f"transform: {value!r} is not translate/scale/rotate/skew/matrix of numbers")
        return re.sub(r"\s+", " ", v)
    raise SvgError(f"attribute {name} is not supported")  # not reached: the caller only passes allowed names


def _attributes(el: ET.Element, only: set | None = None) -> dict[str, str]:
    """The allowed attributes of an element (just ``only``, if given), vetted; a ``style`` attribute is read as presentation attributes."""
    raw: dict[str, str] = {}
    for key, value in el.attrib.items():
        name = _local(key)
        if name is None or name.startswith("xmlns"):
            continue
        if name == "style":
            for decl in value.split(";"):
                prop, _, val = decl.partition(":")
                if prop.strip().lower() in PRESENTATION | UNSUPPORTED:
                    raw[prop.strip().lower()] = val.strip()
        elif name not in raw:
            raw[name] = value
    out = {}
    for name, value in raw.items():
        if name in UNSUPPORTED:
            if value.strip() not in ("", "none"):
                raise SvgError(f"{name} is not supported (flat shapes only)")
        elif name in GEOMETRY | PRESENTATION | {"d", "points", "transform"} and (only is None or name in only):
            out[name] = _check_value(name, value)
    return out


def _text(attrs: dict[str, str]) -> str:
    return "".join(f' {k}="{v}"' for k, v in attrs.items())


def _write(el: ET.Element, depth: int, count: list[int]) -> str:
    tag = _local(el.tag)
    if tag is None or tag in HARMLESS:
        return ""
    if tag == "defs":
        if len(el):
            raise SvgError("<defs> with definitions in it is not supported (no gradients, clips or reused shapes)")
        return ""
    if tag not in SHAPES:
        raise SvgError(f"<{tag}> is not supported: draw with path, circle, ellipse, rect, line, polyline, polygon and g, in flat colours")
    count[0] += 1
    if count[0] > MAX_ELEMENTS:
        raise SvgError(f"more than {MAX_ELEMENTS} elements: simplify the drawing")
    if depth > MAX_DEPTH:
        raise SvgError("groups are nested too deeply")
    attrs = _attributes(el)
    if tag == "path" and "d" not in attrs:
        return ""
    if el.attrib.get("display", "").strip() == "none":
        return ""
    inner = "".join(_write(c, depth + 1, count) for c in el)
    if tag == "g" and not inner:
        return ""
    return f"<{tag}{_text(attrs)}>{inner}</{tag}>" if inner else f"<{tag}{_text(attrs)}/>"


def _frame(root: ET.Element) -> tuple[float, str]:
    """The scale and the offset that bring the drawing's own coordinates into 64 x 64 (``viewBox``, else width and height)."""
    vb = root.attrib.get("viewBox")
    box = None
    if vb:
        nums = re.findall(NUMBER, vb)
        if len(nums) != 4 or float(nums[2]) <= 0 or float(nums[3]) <= 0:
            raise SvgError(f"viewBox {vb!r} should be four numbers: min-x min-y width height")
        box = [float(x) for x in nums]
    else:
        w, h = (NUM_RE.match(root.attrib.get(k, "").strip()) for k in ("width", "height"))
        if w and h and float(w.group(1)) > 0 and float(h.group(1)) > 0:
            box = [0.0, 0.0, float(w.group(1)), float(h.group(1))]
    if box is None or box == [0.0, 0.0, 64.0, 64.0]:
        return 1.0, ""
    x, y, w, h = box
    scale = 64 / max(w, h)
    tx, ty = (64 - w * scale) / 2 - x * scale, (64 - h * scale) / 2 - y * scale
    return scale, f"translate({tx:.4g} {ty:.4g}) scale({scale:.5g})"


def sanitize(text: str) -> str:
    """The drawing in ``text`` (an ``<svg>`` document) as the markup to store, or :class:`SvgError` saying what is wrong."""
    text = text.strip()
    if "<!" in text.replace("<!--", "") or "<?" in text.replace("<?xml", ""):
        raise SvgError("the drawing has a DOCTYPE, entity or processing instruction; it should be a plain <svg> element")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise SvgError(f"it is not well-formed SVG ({exc})") from exc
    if _local(root.tag) != "svg":
        raise SvgError("the drawing should be one <svg> element")
    _, transform = _frame(root)
    count = [0]
    inner = "".join(_write(c, 1, count) for c in root)
    if not inner:
        raise SvgError("the drawing has no shapes in it")
    wrap = _attributes(root, PRESENTATION)  # fill or stroke set on <svg> itself apply to everything in it
    if transform:
        wrap["transform"] = transform
    if wrap:
        inner = f"<g{_text(wrap)}>{inner}</g>"
    if len(inner) > MAX_OUT:
        raise SvgError(f"the drawing is {len(inner)} characters; the limit is {MAX_OUT}: simplify it")
    return inner


def read_file(path: str) -> str:
    """The checked drawing in an SVG file the admin supplies."""
    p = Path(path).expanduser()
    try:
        if p.stat().st_size > MAX_SIZE:
            raise SvgError(f"{p} is larger than {MAX_SIZE // 1000} KB")
        return sanitize(p.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise SvgError(f"cannot read {path}: {exc.strerror or exc}") from exc
    except UnicodeDecodeError as exc:
        raise SvgError(f"{path} is not a text file") from exc


# -- showing a drawing ------------------------------------------------------------------------------------------
def pretty(inner: str) -> list[str]:
    """A stored drawing as the lines of an ``<svg>`` document, one element per line."""
    out, depth = ['<svg viewBox="0 0 64 64">'], 1
    for tok in re.findall(r"<[^>]+>", inner):
        if tok.startswith("</"):
            depth -= 1
        out.append("  " * depth + tok)
        if not tok.startswith("</") and not tok.endswith("/>"):
            depth += 1
    return out + ["</svg>"]


def document(inner: str, size: int = 96) -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="{size}" height="{size}">{inner}</svg>'


# -- the catalog files -----------------------------------------------------------------------------------------
FILES = {"ingredient": "ingredients.json", "equipment": "equipment.json"}


def set_art(kind: str, slug: str, inner: str, root: Path | None = None) -> Path:
    """Make ``inner`` the drawing of a catalog ingredient or equipment item, rewriting only that entry's line of the file."""
    path = Path(root or catalog.HERE) / FILES[kind]
    lines = path.read_text(encoding="utf-8").split("\n")
    head = f"{json.dumps(slug)}:"
    hits = [n for n, line in enumerate(lines) if line.startswith(head)]
    if len(hits) != 1:
        raise SvgError(f"{slug} is not on a line of its own in {path.name}" if hits else f"{slug} is not in {path.name}")
    n = hits[0]
    comma = "," if lines[n].rstrip().endswith(",") else ""
    try:
        entry = json.loads("{" + lines[n].rstrip().rstrip(",") + "}")[slug]
    except ValueError as exc:
        raise SvgError(f"{slug}'s line of {path.name} is not one JSON entry: {exc}") from exc
    entry["art"] = {"svg": inner}
    lines[n] = f"{head} {json.dumps(entry, ensure_ascii=False)}{comma}"
    new = "\n".join(lines)
    try:
        json.loads(new)
        if kind == "ingredient":
            catalog.expand_ingredient(slug, entry)
    except ValueError as exc:
        raise SvgError(f"{path.name} would not be valid JSON: {exc}") from exc
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(new, encoding="utf-8")
    os.replace(tmp, path)
    catalog.refresh()
    return path


def is_default(kind: str, art) -> bool:
    """True when the item is drawn by a default: it has no art, art of no known motif, or (equipment) the plain ``tool``."""
    if isinstance(art, dict) and isinstance(art.get("svg"), str) and art["svg"].strip():
        return False
    if not isinstance(art, dict):
        return True
    k = art.get("k")
    if kind == "equipment":
        return k not in EQUIPMENT_MOTIFS or k == EQUIPMENT_DEFAULT
    return k not in INGREDIENT_MOTIFS
