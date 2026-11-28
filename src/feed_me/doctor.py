"""``feed-me doctor``: find problems in the database and work through fixing them.

A *check* looks through the stored data and reports problem *items*.  All the items one check finds are collected
into one *finding*, which is a row of the admin's review queue (the ``findings`` table).  The admin works through a
finding as a plain-text form: each item is a numbered line with ``=>`` after it, and writing an answer there decides it.
A form may be returned half finished.  Items that were answered are applied to the database and drop out; the rest stay
queued, so a finding is worked on over as many sittings as it takes.  What an answer can be:

* a value that fixes the item (for the ingredient check, an ingredient slug or name, or ``+slug`` for an ingredient the
  catalog lacks, which a block of the form describes and which is then added to the catalog; for the art check, the path of
  an SVG file or ``svg`` with the drawing written under the line);
* ``keep``: it is fine as it is, stop reporting it;
* ``llm``: leave it to the LLM, which ``feed-me doctor llm`` (or the review menu) asks to fill in the answers;
* nothing, to decide later.

The same form is the prompt for an outside agent (:func:`agent_prompt`): the agent fills it in and its reply is applied
with ``feed-me doctor apply``, so every route goes through one parser and one set of validity checks.

What the LLM proposes that would become a permanent catalog entry (a new ingredient, a drawing) is not applied at once: it stays
with the item as a *draft*, shown in the form as a ``?guess`` with its block or drawing, and the admin accepts it by deleting the
``?`` or all at once with :func:`accept_proposed`.

Checks are classes registered in :data:`CHECKS`; this module holds what is common to all of them.
"""

import copy
import html
import logging
import re
from pathlib import Path

from . import catalog, importer, new_ingredient, suggest, svg_art, sync
from .store import Store, now_iso

log = logging.getLogger("feed_me.doctor")

EDITOR = "feed-me-doctor"  # who the owner of a repaired recipe is told made the change
LINE_RE = re.compile(r"^\s*(\d+)\s*:(.*)=>(.*)$")
OPEN, DELEGATED, KEPT = "open", "delegated", "kept"


class DoctorError(Exception):
    pass


def _num(x) -> str:
    if x is None or x == "":
        return ""
    return str(int(x)) if isinstance(x, (int, float)) and float(x).is_integer() else str(x)


def _resolves(store: Store, cat: dict, ref: str | None) -> bool:
    """Whether a recipe line's ``ref`` leads to an ingredient (a catalog one, or one a user made that is not deleted)."""
    if not ref:
        return False
    if ref in cat["entities"]:
        return True
    e = store.get_entity(ref)
    return bool(e) and not e.get("deleted")


# -- the ingredient check ----------------------------------------------------------------------------------
class IngredientRef:
    """Recipe ingredient lines that are not linked (``ref``) to an ingredient, or whose link leads to no ingredient.

    Without the link a line has no nutrition, diet, aisle or price, and the shopping list cannot merge it with
    the same ingredient in other recipes.  Some lines honestly are free text (an ingredient the catalog lacks);
    those are answered ``keep``.
    """

    name = "ingredient-ref"
    title = "Recipe ingredients that are not linked to an ingredient"
    answer_help = ("an ingredient: its slug (eg olive-oil) or its name, to link the line to it", "an ingredient the user made themselves is its id")
    unit_noun = "line"
    reply_what = "completed lines (and the block of each new ingredient you propose)"
    reply_example = "  7: 1 tbsp extra virgin olive oil  => olive-oil"
    batch = None  # the LLM gets all the lines at once
    holds_answers = False  # its links are applied at once; only the new ingredients it proposes are held
    extra_answers = ["+slug    an ingredient the catalog lacks (eg +poppy-seeds), described in a block at the end of the form"]
    header_notes = ["To add an ingredient the catalog lacks, answer +slug and describe it in a block like this one (more in the README).",
                    "Only name and aisle are needed.  Without nutrition the ingredient has none, so give it when you can.",
                    "  +poppy-seeds", "    name: Poppy seeds", f"    aisle: spices   ({', '.join(new_ingredient.AISLES)})",
                    "    animal: none", "    nutrition: kcal=525 protein=18 carb=28 fat=42 satfat=4.5 fiber=19.5 sugar=3 sodium=26 chol=0 calcium=1438 iron=9.8 potassium=719 vitc=1 vita=0",
                    "    desc: Tiny blue-grey seeds."]

    def find(self, store: Store, cat: dict) -> list[dict]:
        out = []
        for ent in store.entities_of_type("recipe"):
            if ent.get("deleted"):
                continue
            seen = set()
            for line in ent.get("ingredients") or []:
                name = str(line.get("name") or "").strip()
                if _resolves(store, cat, line.get("ref")) or not name or name.lower() in seen:
                    continue
                seen.add(name.lower())
                out.append({"key": f"{ent['id']}#{name.lower()}", "entity": ent["id"], "owner": ent["owner"],
                            "where": str(ent.get("name") or ent["id"]), "name": name, "qty": line.get("qty"),
                            "unit": line.get("unit") or "", "note": line.get("note") or "",
                            "broken": line.get("ref")})  # always set, so a rerun updates it
        return out

    def guess(self, item: dict, cat: dict) -> str | None:
        ref = importer.match_ingredient(item["name"], cat)
        return ref.removeprefix("cat:ingredient:") if ref else None

    def describe(self, item: dict) -> str:
        qty = " ".join(x for x in (_num(item.get("qty")), item.get("unit")) if x)
        text = f"{qty} {item['name']}".strip() + (f"  ({item['note']})" if item.get("note") else "")
        return text + (f"  [links to missing {item['broken']}]" if item.get("broken") else "")

    def vocabulary(self, cat: dict) -> list[tuple[str, str]]:
        return sorted((i.removeprefix("cat:ingredient:"), e["name"]) for i, e in cat["entities"].items() if e["type"] == "ingredient")

    def resolve(self, store: Store, cat: dict, item: dict, token: str, payload: str | None = None, files: bool = False) -> str:
        """The ``ref`` an answer stands for, or :class:`DoctorError`."""
        t = token.strip()
        low = t.lower().removeprefix("cat:ingredient:")
        if f"cat:ingredient:{low}" in cat["entities"]:
            return f"cat:ingredient:{low}"
        for i, e in cat["entities"].items():
            if e["type"] == "ingredient" and low in [e["name"].lower(), *[a.lower() for a in e.get("aka", [])]]:
                return i
        own = store.get_entity(t)
        if own and own["type"] == "ingredient" and not own.get("deleted") and own["owner"] == item["owner"]:
            return t
        raise DoctorError(f"{token!r} is not an ingredient slug, name or id (see the list at the bottom of the form)")

    def define(self, slug: str, fields: dict, cat: dict) -> dict:
        """The catalog entry a ``+slug`` block describes, or :class:`DoctorError`."""
        try:
            return new_ingredient.build_doc(slug, fields, cat)
        except new_ingredient.NewIngredientError as exc:
            raise DoctorError(str(exc))

    def create(self, news: dict[str, dict], root: Path | None) -> tuple[set[str], dict[str, str]]:
        """Add the ingredients to the catalog: ``(slugs added, {slug: why not})``."""
        done, failed = set(), {}
        for slug, doc in news.items():
            try:
                new_ingredient.add_to_catalog(slug, doc, root)
                done.add(slug)
                log.info("doctor: added ingredient %s (%s) to the catalog", slug, doc["name"])
            except (new_ingredient.NewIngredientError, OSError) as exc:
                failed[slug] = str(exc)
        return done, failed

    def hold(self, item: dict, slug: str, doc: dict) -> None:
        """Keep a proposed new ingredient with the line, for the admin to confirm."""
        item.update(state=OPEN, guess=f"+{slug}", draft={"slug": slug, "doc": doc},
                    why="proposed as a new ingredient: check the block at the end, then delete the ? to accept")

    def accept(self, item: dict, cat: dict) -> tuple:
        """The decision that accepts the item's proposal.  If the ingredient has been added for another line meanwhile, just link."""
        slug = item["draft"]["slug"]
        if f"cat:ingredient:{slug}" in cat["entities"]:
            return ("ref", f"cat:ingredient:{slug}")
        return ("new", slug, item["draft"]["doc"])

    def appendix(self, items: list[dict]) -> list[str]:
        """The blocks of the proposed ingredients, once each, for the end of the form."""
        drafts = {}
        for i in sorted(items, key=lambda i: i["n"]):
            if i.get("draft"):
                drafts.setdefault(i["draft"]["slug"], i["draft"]["doc"])
        if not drafts:
            return []
        out = ["", "# New ingredients that have been proposed.  Delete the ? before its +slug on a line to accept it; edit the block first if it is wrong.", ""]
        for slug, doc in drafts.items():
            out += [*new_ingredient.block_text(slug, doc), ""]
        return out[:-1]

    def after_line(self, item: dict) -> list[str]:
        return []

    def fix(self, store: Store, cat: dict, fixes: list[tuple[dict, str]], root: Path | None = None) -> dict[str, str]:
        """Link the lines.  Each recipe is saved once, as a new revision the owner is told about."""
        by_recipe: dict[str, dict[str, str]] = {}
        for item, ref in fixes:
            by_recipe.setdefault(item["entity"], {})[item["name"].lower()] = ref

        for eid, wanted in by_recipe.items():
            def mutate(rec, wanted=wanted):
                changed = False
                for line in rec.get("ingredients") or []:
                    ref = wanted.get(str(line.get("name") or "").strip().lower())
                    if ref and not _resolves(store, cat, line.get("ref")):
                        line["ref"] = ref
                        changed = True
                if changed and "diet" in rec:  # the diet follows the ingredients, as when the app saves a recipe
                    ents = cat["entities"]
                    level = max([catalog.ANIMAL_LEVEL.get((ents.get(l.get("ref")) or store.get_entity(l.get("ref") or "") or {}).get("animal", "none"), 0)
                                 for l in rec["ingredients"] if l.get("ref")] or [0])
                    rec["diet"] = catalog.SPECTRUM[level]
                return changed

            edit_entity(store, eid, mutate)
        return {}

    def task(self) -> str:
        return ("Each numbered line is an ingredient in someone's recipe that is not yet linked to an ingredient in the feed-me "
                "catalog.  After the `=>` write the slug of the catalog ingredient that IS that ingredient (use only slugs "
                "from the list at the end), or leave it empty.  Link only when it is clearly the same thing: a wrong link is "
                "worse than none.  Never invent slugs.  If the line is a distinct, ordinary ingredient that the catalog really lacks (not a variant that an existing "
                "ingredient clearly covers), you may propose it as a new ingredient instead.\n\n" + new_ingredient.SPEC)


# -- the art check -----------------------------------------------------------------------------------------------
SVG_RE = re.compile(r"<svg\b.*?</svg\s*>", re.S | re.I)
ITEM_RE = re.compile(r"^[ \t]*(\d+)[ \t]*:", re.M)
ART_STYLE = ["A drawing is 64 x 64 and made of flat shapes: path, circle, ellipse, rect, line, polyline, polygon and g.  No gradients, text,",
             "styles, images or scripts.  It is checked and rewritten, so anything else is refused (an editor's metadata is simply dropped).",
             "To write one here answer svg and put the <svg> lines under the numbered line.  To use a file answer its path (~/art/sage.svg).",
             "  7: Dried sage (ingredient, spices aisle)  => svg",
             '  <svg viewBox="0 0 64 64"> ... </svg>']
ART_EXAMPLE = """\
  7: Pears (ingredient, produce aisle)  => svg
  <svg viewBox="0 0 64 64">
    <path d="M32 14 Q22 24 20 38 Q20 54 32 54 Q44 54 44 38 Q42 24 32 14Z" fill="#c9d65a" stroke="#2a1a0c" stroke-opacity=".38" stroke-width="1.1" stroke-linejoin="round"/>
    <path d="M32 14 Q33 8 38 6" fill="none" stroke="#6a4a2a" stroke-width="2" stroke-linecap="round"/>
    <ellipse cx="27" cy="36" rx="2.5" ry="6" fill="#fff" fill-opacity=".3"/>
  </svg>"""


class ItemArt:
    """Catalog ingredients and equipment that are drawn by a default: no art of their own, or the plain ``tool`` of equipment.

    The picture is the item's face wherever the app lists it, and the default (every unknown ingredient looks like its aisle's
    stand-in; every unknown utensil like the same rod with a knob) makes items hard to tell apart.  The fix is a drawing of the
    particular item: an SVG the LLM drew, or a file the admin supplies, stored as the item's ``art`` in the catalog file.
    """

    name = "item-art"
    title = "Ingredients and equipment drawn by a default picture"
    answer_help = ("the path of an SVG file of your own (eg ~/art/baking-soda.svg), or `svg` with the drawing under the line",
                   "it is checked, and rewritten as flat shapes")
    unit_noun = "item"
    reply_what = "completed lines, each followed by its <svg> drawing"
    reply_example = ART_EXAMPLE
    batch = 6  # drawings are long, so the LLM is asked a few at a time
    holds_answers = True  # a drawing is permanent, and only looking at it tells whether it is any good
    payload_answer = "svg"
    extra_answers = ["svg      the drawing, written as <svg> lines under the numbered line"]
    header_notes = ART_STYLE

    def find(self, store: Store, cat: dict) -> list[dict]:
        out = []
        for ident, e in cat["entities"].items():
            if e["type"] in ("ingredient", "equipment") and svg_art.is_default(e["type"], e.get("art")):
                out.append({"key": ident, "kind": e["type"], "slug": ident.rsplit(":", 1)[-1], "owner": "@catalog",
                            "where": "Ingredients" if e["type"] == "ingredient" else "Equipment", "name": e["name"],
                            "aisle": e.get("aisle") or "", "desc": e.get("desc") or ""})
        return sorted(out, key=lambda i: (i["kind"], i["slug"]))

    def guess(self, item: dict, cat: dict) -> None:
        return None

    def describe(self, item: dict) -> str:
        what = item["kind"] + (f", {item['aisle']} aisle" if item.get("aisle") else "")
        return f"{item['name']}  ({what})" + (f"  {item['desc']}" if item.get("desc") else "")

    def vocabulary(self, cat: dict) -> list:
        return []

    def extract(self, text: str) -> tuple[str, dict[int, str], list[str]]:
        """Take the ``<svg>`` drawings out of a form: ``(the text without them, {n: drawing}, problems)``.

        A drawing belongs to the numbered line it follows (or is written on).  One written after the ``=>`` is replaced by the
        word ``svg``, so the line reads as an answer.  Comment lines are not looked at.
        """
        text = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
        payloads: dict[int, str] = {}
        problems: list[str] = []

        def take(m):
            before = list(ITEM_RE.finditer(text, 0, m.start()))
            if not before:
                problems.append("a drawing comes before any numbered line")
                return ""
            n = int(before[-1].group(1))
            if n in payloads:
                problems.append(f"{n}: has more than one drawing")
            payloads[n] = m.group(0)
            return "svg" if "=>" in text[text.rfind("\n", 0, m.start()) + 1:m.start()] else ""

        out = SVG_RE.sub(take, text)
        if len(re.findall(r"<svg\b", out, re.I)):
            problems.append("an <svg> drawing is not closed with </svg>")
        return out, payloads, problems

    def resolve(self, store: Store, cat: dict, item: dict, token: str, payload: str | None = None, files: bool = False) -> str:
        """The checked drawing an answer stands for, or :class:`DoctorError`."""
        t = token.strip()
        try:
            if t.lower() == "svg":
                if payload is not None:
                    return svg_art.sanitize(payload)
                if item.get("draft"):
                    return item["draft"]["svg"]
                raise DoctorError("`svg` needs the <svg> drawing written under the line")
            if t.lower().endswith(".svg"):
                if not files:
                    raise DoctorError("a file name is only taken from the form you edit or apply yourself, not from the LLM")
                return svg_art.read_file(t)
        except svg_art.SvgError as exc:
            raise DoctorError(str(exc))
        raise DoctorError(f"{token!r} is not the path of an .svg file; write svg and put the drawing under the line")

    def hold(self, item: dict, svg: str) -> None:
        item.update(state=OPEN, guess="svg", draft={"svg": svg},
                    why="a drawing was proposed (under the line; `feed-me doctor preview` shows them): delete the ? to accept it")

    def accept(self, item: dict, cat: dict) -> tuple:
        return ("ref", item["draft"]["svg"])

    def appendix(self, items: list[dict]) -> list[str]:
        return []

    def after_line(self, item: dict) -> list[str]:
        return ["  " + l for l in svg_art.pretty(item["draft"]["svg"])] if item.get("draft") else []

    def preview(self, item: dict) -> str | None:
        return svg_art.document(item["draft"]["svg"]) if item.get("draft") else None

    def fix(self, store: Store, cat: dict, fixes: list[tuple[dict, str]], root: Path | None = None) -> dict[str, str]:
        """Store the drawings in the catalog files.  Returns ``{item key: why not}`` for any that could not be."""
        failed = {}
        for item, svg in fixes:
            try:
                svg_art.set_art(item["kind"], item["slug"], svg, root)
                log.info("doctor: drew %s %s", item["kind"], item["slug"])
            except (svg_art.SvgError, OSError) as exc:
                failed[item["key"]] = str(exc)
        return failed

    def task(self) -> str:
        return ("Each numbered line is an ingredient or a piece of equipment of the feed-me catalog that has no drawing of its own, so the "
                "app shows a generic picture for it.  Draw the item: write `svg` after the `=>` and put the drawing under the line.  "
                "Draw the thing itself, recognisable at 32 pixels: one subject, centred, filling most of the 64 x 64 canvas, in a few "
                "flat colours with a soft dark outline (stroke=\"#2a1a0c\" stroke-opacity=\".38\" stroke-width=\"1.1\" "
                "stroke-linejoin=\"round\") and a pale highlight, like the example.  Use only path, circle, ellipse, rect, line, "
                "polyline, polygon and g, with plain attributes: fill, stroke, stroke-width, stroke-linecap, stroke-linejoin, "
                "fill-opacity, stroke-opacity, opacity, transform.  No gradients, filters, text, style elements, images or "
                "scripts, at most about 20 shapes.  A line you cannot draw well, leave empty.")


CHECKS = {c.name: c for c in (IngredientRef(), ItemArt())}


def edit_entity(store: Store, eid: str, mutate) -> bool:
    """Change a stored entity as a new revision (so devices pull it and the owner gets a notice).  False if nothing changed."""
    with store.tx():
        old = store.get_entity(eid)
        if not old or old.get("deleted"):
            return False
        new = copy.deepcopy(old)
        if not mutate(new):
            return False
        new["rev"], new["updated"] = old["rev"] + 1, now_iso()
        suggest.stamp(store, new, new["owner"])
        store.put_entity(new, EDITOR)
        suggest.register(store, new)
    sync.notify(store, EDITOR, old, new)
    log.info("doctor: revised %s (%s) to rev %d", eid, new.get("name"), new["rev"])
    return True


# -- findings -------------------------------------------------------------------------------------------------
def _status(items: list[dict]) -> str:
    return "pending" if any(i["state"] in (OPEN, DELEGATED) for i in items) else "clean"


def run_checks(store: Store, only: str | None = None, root: Path | None = None) -> list[dict]:
    """Run the checks and bring each one's finding up to date.  Returns ``[{check, finding, found, new, queued}]``.

    Items still present keep their number and any decision (``keep``, ``llm``); new ones are appended; ones that
    have been repaired some other way (or whose recipe is gone) drop out.
    """
    if only and only not in CHECKS:
        raise DoctorError(f"no such check {only!r}; the checks are: {', '.join(CHECKS)}")
    cat = catalog.load(root)
    out = []
    for name, check in CHECKS.items():
        if only and name != only:
            continue
        row = store.finding(name)
        old = {i["key"]: i for i in row["items"]} if row else {}
        n = row["next_n"] if row else 1
        items, new = [], 0
        for it in check.find(store, cat):
            if it["key"] in old:
                items.append({**old[it["key"]], **it})
                continue
            guess = check.guess(it, cat)
            items.append({**it, "n": n, "state": OPEN, **({"guess": guess} if guess else {})})
            n += 1
            new += 1
        fid = store.save_finding(name, items, _status(items), n)
        out.append({"check": name, "finding": fid, "found": len(items), "new": new,
                    "queued": sum(i["state"] in (OPEN, DELEGATED) for i in items)})
    return out


def counts(finding: dict) -> dict[str, int]:
    c = {OPEN: 0, DELEGATED: 0, KEPT: 0, "proposed": 0}
    for i in finding["items"]:
        c[i["state"]] += 1
        c["proposed"] += bool(i.get("draft") and i["state"] == OPEN)
    return c


# -- the text form --------------------------------------------------------------------------------------------
def to_text(store: Store, finding: dict, header: bool = True, states: tuple = (OPEN, DELEGATED), root: Path | None = None,
            only: set | None = None) -> str:
    """The form.  ``only`` limits it to those item numbers."""
    check, cat = CHECKS[finding["check_name"]], catalog.load(root)
    items = [i for i in finding["items"] if i["state"] in states and (only is None or i["n"] in only)]
    out = []
    if header:
        what, extra = check.answer_help
        out += [f"# {check.title}", f"# {len(items)} {check.unit_noun}(s) are waiting.  Answer the ones you can; the rest stay in the queue.",
                "# After each => write ONE of:", f"#   {what}", f"#       ({extra})",
                *[f"#   {line}" for line in check.extra_answers],
                "#   keep     it is fine as it is; stop reporting it",
                "#   llm      leave it for the LLM to fill in (`feed-me doctor llm`)",
                "#   (empty)  decide later.   `?x` is only a suggestion and counts as empty: delete the ? to accept it.",
                "# Lines starting with # are ignored.  Keep the numbers as they are.", "",
                *[f"# {line}" for line in check.header_notes], ""]
    last = None
    for i in sorted(items, key=lambda i: (i["where"].lower(), i["n"])):
        if i["where"] != last:
            out.append(f"# {i['where']} ({i['owner']})")
            last = i["where"]
        answer = "llm" if i["state"] == DELEGATED else f"?{i['guess']}" if i.get("guess") else ""
        note = f"    # {i['why']}" if i.get("why") else ""
        out += [f"  {i['n']}: {check.describe(i)}  => {answer}{note}", *check.after_line(i)]
    out += check.appendix(items)
    vocabulary = check.vocabulary(cat)
    if vocabulary:
        out += ["", "# Answers you can use (slug, name):", *[f"#   {slug:<28} {name}" for slug, name in vocabulary]]
    return "\n".join(out) + "\n"


def from_text(store: Store, finding: dict, text: str, allow: tuple = ("keep", "llm"), new: str = "apply",
              root: Path | None = None, files: bool = False) -> tuple[dict, list[str]]:
    """Read a (possibly half-filled) form: ``({n: ('ref', value) | ('new', slug, doc) | ('draft', ...) | ('keep',) | ('llm',)}, problems)``.

    Empty answers and ``?guesses`` are left out.  A bad answer is reported and left out too; the rest still count.
    ``+slug`` answers need a block describing the new ingredient (or one proposed earlier and kept with the item).
    ``new`` says what to make of what would become a permanent catalog entry: ``apply`` carries it out (``'new'``, or a ``'ref'``
    for a drawing), ``hold`` only proposes it for the admin to confirm (``'draft'``, what the LLM gets), and anything else does
    not allow it.  ``files`` allows answers that name a file on this computer (only from a form the admin wrote).
    """
    check, cat = CHECKS[finding["check_name"]], catalog.load(root)
    items = {i["n"]: i for i in finding["items"]}
    decisions, problems = {}, []
    payloads: dict[int, str] = {}
    if hasattr(check, "extract"):
        text, payloads, found = check.extract(text)
        problems += found
    blocks, block_problems = new_ingredient.parse_blocks(text) if hasattr(check, "define") else ({}, [])
    problems += block_problems
    docs: dict[str, dict | DoctorError] = {}  # each block is checked once, however many lines use it

    def described(slug: str, item: dict) -> dict:
        if slug not in docs:
            if slug in blocks:
                try:
                    docs[slug] = check.define(slug, blocks[slug], cat)
                except DoctorError as exc:
                    docs[slug] = exc
            elif (item.get("draft") or {}).get("slug") == slug:
                docs[slug] = item["draft"]["doc"]
            else:
                docs[slug] = DoctorError(f"+{slug} has no block describing it (see the top of the form)")
        if isinstance(docs[slug], DoctorError):
            raise docs[slug]
        return docs[slug]

    for raw in text.splitlines():
        m = LINE_RE.match(raw)
        if not m or raw.lstrip().startswith("#"):
            continue
        n, ans = int(m.group(1)), m.group(3).split("#")[0].strip()
        if n in payloads and not ans:
            ans = check.payload_answer  # a drawing under an empty answer is the answer
        if n not in items:
            problems.append(f"{n}: there is no item {n}")
        elif not ans or ans.startswith("?"):
            continue
        elif ans.lower() in ("keep", "llm"):
            if ans.lower() in allow:
                decisions[n] = (ans.lower(),)
            else:
                problems.append(f"{n}: {ans!r} is not allowed here")
        elif ans.startswith("+"):
            slug = ans[1:].strip().lower()
            if f"cat:ingredient:{slug}" in cat["entities"] and slug not in blocks:
                decisions[n] = ("ref", f"cat:ingredient:{slug}")  # +slug of an ingredient that is there (eg proposed, and since added for another line)
                continue
            try:
                if new not in ("apply", "hold") or not hasattr(check, "define"):
                    raise DoctorError(f"{ans!r} is not allowed here")
                decisions[n] = ("new" if new == "apply" else "draft", slug, described(slug, items[n]))
            except DoctorError as exc:
                problems.append(f"{n}: {exc}")
        else:
            try:
                value = check.resolve(store, cat, items[n], ans, payloads.get(n), files and new != "hold")
                decisions[n] = ("draft", value) if check.holds_answers and new == "hold" else ("ref", value)
            except DoctorError as exc:
                problems.append(f"{n}: {exc}")
    return decisions, problems


def apply(store: Store, finding: dict, decisions: dict, notes: dict | None = None, root: Path | None = None) -> dict[str, int]:
    """Carry out decisions.  Items that were answered with a value leave the queue; ``notes`` ({n: text}) attach to items.

    Ingredients the answers ask for are added to the catalog first, once however many lines use them, and then the lines
    are linked to them.  If one cannot be added (or a fix cannot be saved) its items stay queued with the reason.
    """
    check = CHECKS[finding["check_name"]]
    notes = dict(notes or {})
    with store.tx():
        fresh = store.finding(finding["id"])  # the queue may have moved on while the editor was open
        by_n = {i["n"]: i for i in fresh["items"]}
        links = {n: d[1] for n, d in decisions.items() if d[0] == "ref" and n in by_n}
        wanted = {d[1]: d[2] for n, d in decisions.items() if d[0] == "new" and n in by_n}
        created, failed = check.create(wanted, root) if wanted else (set(), {})
        for n, d in decisions.items():
            if d[0] == "new" and n in by_n:
                if d[1] in created:
                    links[n] = f"cat:ingredient:{d[1]}"
                else:
                    notes[n] = f"could not add +{d[1]}: {failed[d[1]]}"
        if links:
            not_saved = check.fix(store, catalog.load(root), [(by_n[n], value) for n, value in links.items()], root)
            for n in [n for n in links if by_n[n]["key"] in not_saved]:
                notes[n] = f"could not be saved: {not_saved[by_n[n]['key']]}"
                del links[n]
        tally = {"fixed": len(links), "kept": 0, "delegated": 0, "new ingredients": len(created), "proposed": 0}
        for n, d in decisions.items():
            if n not in by_n or n in links:
                continue
            item = by_n[n]
            if d[0] in ("keep", "llm"):
                item["state"] = KEPT if d[0] == "keep" else DELEGATED
                item.pop("why", None)
                tally["kept" if d[0] == "keep" else "delegated"] += 1
            elif d[0] == "draft":  # proposed, not decided: shown as a ?guess with what it proposes until the admin accepts it
                check.hold(item, *d[1:])
                notes.pop(n, None)
                tally["proposed"] += 1
        for n, text in notes.items():
            if n in by_n and n not in links:
                by_n[n]["why"] = text
        items = [i for i in fresh["items"] if i["n"] not in links]
        store.save_finding(fresh["check_name"], items, _status(items), fresh["next_n"], checked=False)
    return tally


def accept_proposed(store: Store, finding: dict, root: Path | None = None) -> dict[str, int]:
    """Accept every proposal the LLM left with the items, as if the admin had deleted each ``?``."""
    check, cat = CHECKS[finding["check_name"]], catalog.load(root)
    decisions = {i["n"]: check.accept(i, cat) for i in finding["items"] if i.get("draft") and i["state"] == OPEN}
    return apply(store, finding, decisions, root=root) if decisions else {"fixed": 0}


def preview_html(finding: dict) -> str | None:
    """A page that shows the proposed drawings of a finding (None if there are none), for the admin to look at before accepting."""
    check = CHECKS[finding["check_name"]]
    if not hasattr(check, "preview"):
        return None
    cards = [(i, check.preview(i)) for i in sorted(finding["items"], key=lambda i: (i["where"], i["n"])) if i.get("draft")]
    if not cards:
        return None
    body = "".join(f'<figure><div class="big">{svg}</div><div class="small">{svg_art.document(i["draft"]["svg"], 32)}</div>'
                   f'<figcaption><b>{i["n"]}</b> {html.escape(i["name"])}<br><small>{html.escape(i["kind"])}</small></figcaption></figure>' for i, svg in cards)
    return ("<!doctype html><meta charset=utf-8><title>Proposed drawings</title>"
            "<style>body{font:16px system-ui;margin:1.5rem;background:#fffaf0;color:#2a1a0c}h1{font-size:1.2rem}"
            "main{display:flex;flex-wrap:wrap;gap:1rem}figure{margin:0;padding:.7rem;background:#fff;border:1px solid #e3d5bb;border-radius:8px;width:160px;text-align:center}"
            ".big svg{width:128px;height:128px}.small{margin:.3rem 0}</style>"
            f"<h1>{len(cards)} proposed drawing(s)</h1><main>{body}</main>")


# -- the LLM ------------------------------------------------------------------------------------------------------
def agent_prompt(store: Store, finding: dict, states: tuple = (OPEN, DELEGATED), root: Path | None = None, only: set | None = None) -> str:
    """The form wrapped in instructions, for an LLM or an agent the admin runs themselves."""
    check = CHECKS[finding["check_name"]]
    return (f"You are helping to maintain the database of feed-me, a recipe app.  {check.task()}\n\n"
            f"Reply with ONLY the {check.reply_what}, in the same form, each keeping its number, for example:\n"
            f"{check.reply_example}\n"
            "Leave the text before `=>` as it is.  Do not add commentary.\n\n"
            "----- the form -----\n" + to_text(store, finding, header=False, states=states, root=root, only=only))


def default_llm(cfg):
    """``prompt -> reply text`` using the backend the queue uses."""
    if cfg is not None and cfg.backend == "claude-code":
        from . import claude_code

        return lambda prompt: claude_code.text_call(prompt, cfg.claude_model, None, cfg,
                                                    system="You are a careful data-cleaning assistant.  Reply with only what is asked for.")
    return lambda prompt: importer.call_llm(prompt, getattr(cfg, "llm_model", None))


def delegate_all(store: Store, finding: dict, root: Path | None = None) -> int:
    """Mark every open item as left to the LLM (not the ones it has already proposed an answer for)."""
    return apply(store, finding, {i["n"]: ("llm",) for i in finding["items"] if i["state"] == OPEN and not i.get("draft")}, root=root)["delegated"]


def run_llm(store: Store, finding: dict, llm_call, root: Path | None = None) -> dict[str, int]:
    """Ask the LLM to answer the delegated items and apply whatever valid answers come back.

    A link is applied at once.  What would become a permanent catalog entry (a new ingredient, a drawing) is only kept with
    the item as a ``?guess`` with the proposal, for the admin to confirm: its numbers or picture come from the model's
    memory and imagination.  An item the LLM cannot place goes back to ``open`` with a note saying so, so it is not asked
    about again and again.  The LLM never decides ``keep`` on the admin's behalf.  A check with a ``batch`` size asks about
    that many items per call.
    """
    check = CHECKS[finding["check_name"]]
    total = {"asked": 0, "fixed": 0, "proposed": 0, "unplaced": 0}
    todo = [i["n"] for i in finding["items"] if i["state"] == DELEGATED]
    size = check.batch or len(todo) or 1
    for start in range(0, len(todo), size):
        part = set(todo[start:start + size])
        finding = store.finding(finding["id"])
        reply = llm_call(agent_prompt(store, finding, (DELEGATED,), root, only=part))
        decisions, problems = from_text(store, finding, reply, allow=(), new="hold", root=root)
        bad = {int(p.split(":")[0]): p.split(": ", 1)[1] for p in problems if p.split(":")[0].isdigit()}
        decisions = {n: d for n, d in decisions.items() if n in part}
        notes = {n: ("the LLM found no match" if n not in bad else f"the LLM said {bad[n]}") for n in part if n not in decisions}
        apply(store, finding, decisions, notes, root)
        fresh = store.finding(finding["id"])
        for i in fresh["items"]:  # unplaced ones are not delegated any more
            if i["n"] in notes:
                i["state"] = OPEN
        store.save_finding(fresh["check_name"], fresh["items"], _status(fresh["items"]), fresh["next_n"], checked=False)
        proposed = sum(d[0] == "draft" for d in decisions.values())
        for k, v in {"asked": len(part), "fixed": len(decisions) - proposed, "proposed": proposed, "unplaced": len(notes)}.items():
            total[k] += v
    return total
