"""feed-me doctor: catalog ingredients and equipment that are drawn by a default, and giving them SVG drawings of their own."""
import json
import re
import shutil
import subprocess

import click
import pytest

from feed_me import catalog, doctor, svg_art

from .test_doctor import cli

PEAR = """<svg viewBox="0 0 64 64">
  <path d="M32 14 Q22 24 20 38 Q20 54 32 54 Q44 54 44 38 Q42 24 32 14Z" fill="#c9d65a" stroke="#2a1a0c" stroke-opacity=".38" stroke-width="1.1"/>
  <ellipse cx="27" cy="36" rx="2.5" ry="6" fill="#fff" fill-opacity=".3"/>
</svg>"""
PEAR_INNER = svg_art.sanitize(PEAR)
SQUARE = '<svg viewBox="0 0 64 64"><rect x="12" y="12" width="40" height="40" fill="#8aa"/></svg>'


def patch(root, filename, slug, mutate):
    """Change one entry of a catalog file, in the file's one-entry-per-line layout."""
    path = root / filename
    lines = path.read_text().split("\n")
    n = next(i for i, l in enumerate(lines) if l.startswith(f'"{slug}":'))
    comma = "," if lines[n].endswith(",") else ""
    entry = json.loads("{" + lines[n].rstrip(",") + "}")[slug]
    mutate(entry)
    lines[n] = f'"{slug}": {json.dumps(entry)}{comma}'
    path.write_text("\n".join(lines))


def entries(root, filename="ingredients.json"):
    return json.loads((root / filename).read_text())


@pytest.fixture
def root(tmp_path):
    """A scratch catalog in which every item has a drawing except a few that the tests choose."""
    dst = tmp_path / "catalog"
    shutil.copytree(catalog.HERE, dst)
    for kind, name in (("ingredient", "ingredients.json"), ("equipment", "equipment.json")):
        for slug, e in entries(dst, name).items():
            if svg_art.is_default(kind, e.get("art")):
                svg_art.set_art(kind, slug, PEAR_INNER, dst)
    patch(dst, "ingredients.json", "onion", lambda e: e.update(art={"k": "nonesuch"}))  # a motif the app does not have
    patch(dst, "ingredients.json", "garlic", lambda e: e.pop("art"))  # none at all
    patch(dst, "equipment.json", "tongs", lambda e: e.update(art={"k": "tool"}))  # the plain default of equipment
    catalog.refresh()
    return dst


@pytest.fixture
def finding(store, root):
    doctor.run_checks(store, "item-art", root)
    return store.finding("item-art")


def keys(f):
    return {i["slug"]: i["n"] for i in f["items"]}


def answer_line(text, n, answer, below=""):
    """The form with the answer of numbered line ``n`` replaced, and ``below`` (a drawing) put under it."""
    out = []
    for raw in text.splitlines():
        if raw.startswith(f"  {n}: "):
            out += [raw.split("=>")[0] + "=> " + answer, *below.splitlines()]
        else:
            out.append(raw)
    return "\n".join(out) + "\n"


# -- the SVG checker --------------------------------------------------------------------------------------------------
def test_a_drawing_is_rewritten_from_an_allow_list():
    inkscape = ('<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
                'viewBox="0 0 128 128" width="100%"><metadata>x</metadata><defs/><title>t</title>'
                '<g inkscape:label="layer" id="a" style="fill:#fff;stroke:rgb(1,2,3);stroke-width:2;font-family:x"><path id="p" d="M2 2 L20 20Z" style="fill:#e6c27a"/>'
                '<circle cx="5" cy="5" r="2" class="c" onclick="x()"/></g></svg>')
    out = svg_art.sanitize(inkscape)
    assert out == ('<g transform="translate(0 0) scale(0.5)"><g fill="#fff" stroke="#010203" stroke-width="2">'
                   '<path d="M2 2 L20 20Z" fill="#e6c27a"/><circle cx="5" cy="5" r="2"/></g></g>')
    assert svg_art.sanitize(SQUARE) == '<rect x="12" y="12" width="40" height="40" fill="#8aa"/>'
    wide = svg_art.sanitize('<svg viewBox="0 0 100 50"><rect width="100" height="50"/></svg>')
    assert 'translate(0 16) scale(0.64)' in wide  # fitted and centred in the square


@pytest.mark.parametrize("bad, why", [
    ('<svg><script>alert(1)</script></svg>', "<script> is not supported"),
    ('<svg><text>hi</text></svg>', "<text>"), ('<svg><image href="x.png"/></svg>', "<image>"),
    ('<svg><a href="javascript:x"><rect width="1" height="1"/></a></svg>', "<a>"),
    ('<svg><path d="M0 0" fill="url(#g)"/></svg>', "flat colour"), ('<svg><rect width="1" height="1" fill="javascript:x"/></svg>', "flat colour"),
    ('<svg><rect width="5%" height="1"/></svg>', "plain number"), ('<svg><path d="M0 0 <b>"/></svg>', "well-formed"),
    ('<svg><path d="M0 0 x"/></svg>', "path data"), ('<svg><g transform="url(#a)"><rect width="1" height="1"/></g></svg>', "transform"),
    ('<svg><rect width="1" height="1" filter="url(#f)"/></svg>', "filter is not supported"),
    ('<svg><defs><linearGradient id="g"/></defs><rect width="1" height="1"/></svg>', "defs"),
    ('<!DOCTYPE svg [<!ENTITY a "b">]><svg><rect width="1" height="1"/></svg>', "DOCTYPE"), ('<svg></svg>', "no shapes"), ('<svg><g/></svg>', "no shapes"),
    ('<div/>', "one <svg>"), ('not xml', "well-formed"), ('<svg viewBox="0 0 0 0"><rect width="1" height="1"/></svg>', "viewBox"),
    ("<svg>" + '<rect width="1" height="1"/>' * 81 + "</svg>", "more than 80"),
    ("<svg>" + '<path d="' + "M0 0 " * 3000 + '"/></svg>', "too long"),
])
def test_what_is_not_a_plain_flat_drawing_is_refused(bad, why):
    with pytest.raises(svg_art.SvgError) as exc:
        svg_art.sanitize(bad)
    assert why in str(exc.value)


def test_files_are_read_checked_and_size_limited(tmp_path):
    f = tmp_path / "pear.svg"
    f.write_text("﻿" + PEAR, encoding="utf-8")
    assert svg_art.read_file(str(f)) == PEAR_INNER
    with pytest.raises(svg_art.SvgError, match="cannot read"):
        svg_art.read_file(str(tmp_path / "nope.svg"))
    f.write_text(PEAR + " " * (svg_art.MAX_SIZE + 1))
    with pytest.raises(svg_art.SvgError, match="larger"):
        svg_art.read_file(str(f))
    f.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(svg_art.SvgError):
        svg_art.read_file(str(f))


def test_set_art_rewrites_only_that_entry(root):
    before = (root / "ingredients.json").read_text().split("\n")
    svg_art.set_art("ingredient", "garlic", PEAR_INNER, root)
    after = (root / "ingredients.json").read_text().split("\n")
    changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
    assert len(before) == len(after) and len(changed) == 1 and after[changed[0]].startswith('"garlic":')
    assert catalog.load(root)["entities"]["cat:ingredient:garlic"]["art"] == {"svg": PEAR_INNER}
    svg_art.set_art("equipment", "tongs", PEAR_INNER, root)
    assert entries(root, "equipment.json")["tongs"]["art"] == {"svg": PEAR_INNER}
    for kind, slug in (("ingredient", "no-such"), ("equipment", "no-such")):
        with pytest.raises(svg_art.SvgError, match="not in"):
            svg_art.set_art(kind, slug, PEAR_INNER, root)


def test_what_counts_as_a_default_drawing():
    assert svg_art.is_default("ingredient", None) and svg_art.is_default("ingredient", {"k": "nonesuch"}) and svg_art.is_default("equipment", {})
    assert svg_art.is_default("equipment", {"k": "tool"}) and svg_art.is_default("ingredient", {"k": "tool"})  # a motif of equipment only
    assert not svg_art.is_default("ingredient", {"k": "ball"}) and not svg_art.is_default("equipment", {"k": "pot"})
    assert not svg_art.is_default("ingredient", {"svg": "<path/>"}) and svg_art.is_default("ingredient", {"svg": "  "})


# -- the check ---------------------------------------------------------------------------------------------------
def test_the_check_finds_items_with_no_drawing_of_their_own(store, root, finding):
    assert {(i["kind"], i["slug"]) for i in finding["items"]} == {("ingredient", "onion"), ("ingredient", "garlic"), ("equipment", "tongs")}
    assert doctor.run_checks(store, "item-art", root)[0]["new"] == 0  # a second run neither duplicates nor renumbers
    text = doctor.to_text(store, finding, root=root)
    assert "64 x 64" in text and "Yellow onion  (ingredient, produce aisle)" in text and "Answers you can use" not in text
    assert "# Equipment (@catalog)" in text and "# Ingredients (@catalog)" in text


def test_the_admin_draws_in_the_form_or_names_a_file(store, root, finding, tmp_path):
    n = keys(finding)
    mine = tmp_path / "tongs.svg"
    mine.write_text(SQUARE)
    form = doctor.to_text(store, finding, root=root)
    form = answer_line(form, n["onion"], "keep")
    form = answer_line(form, n["garlic"], "svg", PEAR)  # the drawing under the line
    form = answer_line(form, n["tongs"], str(mine))  # a file of the admin's own
    decisions, problems = doctor.from_text(store, finding, form, root=root, files=True)
    assert problems == [] and decisions[n["onion"]] == ("keep",)
    assert decisions[n["garlic"]] == ("ref", PEAR_INNER) and decisions[n["tongs"]] == ("ref", svg_art.sanitize(SQUARE))
    assert doctor.apply(store, finding, decisions, root=root) == {"fixed": 2, "kept": 1, "delegated": 0, "new ingredients": 0, "proposed": 0}
    assert entries(root)["garlic"]["art"] == {"svg": PEAR_INNER} and entries(root, "equipment.json")["tongs"]["art"]["svg"] == svg_art.sanitize(SQUARE)
    assert [(i["slug"], i["state"]) for i in store.finding("item-art")["items"]] == [("onion", "kept")]
    assert doctor.run_checks(store, "item-art", root)[0]["queued"] == 0  # drawn items do not come back; kept ones stay kept


def test_a_drawing_can_be_written_on_the_line_itself(store, root, finding):
    n = keys(finding)
    one_line = " ".join(PEAR.split())
    decisions, problems = doctor.from_text(store, finding, f"  {n['onion']}: Yellow onion => {one_line}\n", root=root)
    assert problems == [] and decisions == {n["onion"]: ("ref", PEAR_INNER)}  # the # of the colours is not taken for a comment


def test_bad_drawings_and_files_are_reported_and_the_good_ones_still_count(store, root, finding, tmp_path):
    n = keys(finding)
    form = (f"  {n['onion']}: x => svg\n<svg><script>1</script></svg>\n  {n['garlic']}: x => svg\n{PEAR}\n"
            f"  {n['tongs']}: x => {tmp_path}/missing.svg\n  99: x => svg\n{PEAR}\n")
    decisions, problems = doctor.from_text(store, finding, form, root=root, files=True)
    assert list(decisions) == [n["garlic"]]
    assert len(problems) == 3 and "<script>" in problems[0] and "cannot read" in problems[1] and "no item 99" in problems[2]
    # a file is not read unless the form is the admin's own, and a bare `svg` with nothing under it is an error
    assert "only taken from the form" in doctor.from_text(store, finding, f"  {n['tongs']}: x => /etc/x.svg\n", root=root)[1][0]
    assert "under the line" in doctor.from_text(store, finding, f"  {n['tongs']}: x => svg\n", root=root)[1][0]
    assert "not the path" in doctor.from_text(store, finding, f"  {n['tongs']}: x => pear\n", root=root)[1][0]


def test_drawings_in_comments_and_unfinished_ones_are_not_answers(store, root, finding):
    n = keys(finding)
    header_only = doctor.to_text(store, finding, root=root)  # its help shows an example <svg ... </svg>
    assert doctor.from_text(store, finding, header_only, root=root) == ({}, [])
    _, problems = doctor.from_text(store, finding, f"  {n['onion']}: x => svg\n<svg><rect width=\"1\" height=\"1\"/>\n", root=root)
    assert any("not closed" in p for p in problems)
    assert "before any numbered line" in doctor.from_text(store, finding, PEAR, root=root)[1][0]
    assert "more than one" in doctor.from_text(store, finding, f"  {n['onion']}: x => svg\n{PEAR}\n{PEAR}\n", root=root)[1][0]


def test_a_catalog_file_that_cannot_be_written_leaves_the_item_queued(store, root, finding, monkeypatch):
    n = keys(finding)
    decisions, _ = doctor.from_text(store, finding, f"  {n['garlic']}: x => svg\n{PEAR}\n", root=root)
    def read_only(*a, **k):
        raise OSError("read-only file system")
    monkeypatch.setattr(svg_art, "set_art", read_only)
    assert doctor.apply(store, finding, decisions, root=root)["fixed"] == 0
    item = next(i for i in store.finding("item-art")["items"] if i["slug"] == "garlic")
    assert item["state"] == "open" and "could not be saved" in item["why"]


# -- the LLM ---------------------------------------------------------------------------------------------------------
def llm_drew(slugs, n, extra=""):
    return "".join(f"  {n[s]}: x => svg\n{PEAR}\n" for s in slugs) + extra


def test_llm_drawings_wait_for_the_admin(store, root, finding):
    n = keys(finding)
    assert doctor.delegate_all(store, finding, root) == 3
    prompts = []

    def llm(prompt):
        prompts.append(prompt)
        return llm_drew(["onion", "garlic"], n, f"  {n['tongs']}: x => /etc/hosts.svg\n")  # a file named by the LLM is never read

    r = doctor.run_llm(store, store.finding("item-art"), llm, root)
    assert r == {"asked": 3, "fixed": 0, "proposed": 2, "unplaced": 1}
    assert "Draw the item" in prompts[0] and "<svg" in prompts[0] and "Reply with ONLY the completed lines, each followed by its <svg> drawing" in prompts[0]
    assert "Lines starting with #" not in prompts[0] and "Yellow onion" in prompts[0]
    assert entries(root)["garlic"].get("art") is None  # only proposed
    f = store.finding("item-art")
    by = {i["slug"]: i for i in f["items"]}
    assert by["onion"]["state"] == by["garlic"]["state"] == "open" and by["onion"]["draft"] == {"svg": PEAR_INNER} and by["onion"]["guess"] == "svg"
    assert "only taken from the form" in by["tongs"]["why"]
    assert doctor.counts(f)["proposed"] == 2
    # the form shows each proposal under its line, with the ? that makes it only a suggestion
    text = doctor.to_text(store, f, root=root)
    assert text.count("=> ?svg") == 2 and text.count('<svg viewBox="0 0 64 64">') >= 2 and 'fill="#c9d65a"' in text
    assert doctor.from_text(store, f, text, root=root)[0] == {}
    # deleting the ? accepts that one, as written in the form (and so also as edited there)
    lines = text.splitlines()
    at = next(i for i, l in enumerate(lines) if l.startswith(f"  {by['garlic']['n']}:"))
    lines[at] = lines[at].replace("=> ?svg", "=> svg")
    lines[at + 1:at + 6] = [l.replace("#c9d65a", "#aabbcc") for l in lines[at + 1:at + 6]]  # and the drawing edited, as in an editor
    decisions, problems = doctor.from_text(store, f, "\n".join(lines), root=root)
    assert problems == [] and list(decisions) == [by["garlic"]["n"]] and "#aabbcc" in decisions[by["garlic"]["n"]][1]


def test_the_llm_is_asked_a_few_drawings_at_a_time_and_may_not_keep(store, root, finding, monkeypatch):
    n = keys(finding)
    monkeypatch.setattr(doctor.CHECKS["item-art"], "batch", 2)
    doctor.delegate_all(store, finding, root)
    asked = []

    def llm(prompt):
        ask = [s for s in n if f"  {n[s]}: " in prompt]
        asked.append(ask)
        return llm_drew(ask[:1], n)  # it draws only the first of those it is asked about

    r = doctor.run_llm(store, store.finding("item-art"), llm, root)
    assert [len(a) for a in asked] == [2, 1] and r == {"asked": 3, "fixed": 0, "proposed": 2, "unplaced": 1}
    assert "found no match" in next(i for i in store.finding("item-art")["items"] if "draft" not in i)["why"]
    refused = doctor.run_llm(store, store.finding("item-art"), lambda p: "", root)
    assert refused["asked"] == 0
    _, problems = doctor.from_text(store, store.finding("item-art"), f"  {n['onion']}: x => keep\n", allow=(), new="hold", root=root)
    assert "not allowed" in problems[0]


def test_accept_proposed_takes_every_proposal_at_once(store, root, finding):
    n = keys(finding)
    doctor.delegate_all(store, finding, root)
    doctor.run_llm(store, store.finding("item-art"), lambda p: llm_drew(["onion", "garlic", "tongs"], n), root)
    f = store.finding("item-art")
    assert doctor.counts(f)["proposed"] == 3 and doctor.delegate_all(store, f, root) == 0  # nothing left to ask the LLM
    assert doctor.accept_proposed(store, f, root)["fixed"] == 3
    assert all(entries(root)[s]["art"] == {"svg": PEAR_INNER} for s in ("onion", "garlic")) and entries(root, "equipment.json")["tongs"]["art"] == {"svg": PEAR_INNER}
    assert store.finding("item-art")["items"] == [] and doctor.accept_proposed(store, store.finding("item-art"), root) == {"fixed": 0}


def test_the_preview_page_shows_only_what_was_proposed(store, root, finding):
    n = keys(finding)
    assert doctor.preview_html(finding) is None
    doctor.delegate_all(store, finding, root)
    doctor.run_llm(store, store.finding("item-art"), lambda p: llm_drew(["onion"], n), root)
    page = doctor.preview_html(store.finding("item-art"))
    assert "1 proposed drawing(s)" in page and 'fill="#c9d65a"' in page and "Yellow onion" in page and "Garlic" not in page
    assert doctor.preview_html({"check_name": "ingredient-ref", "items": []}) is None


# -- the command -----------------------------------------------------------------------------------------------------
def test_cli_the_llm_draws_and_the_admin_accepts_in_the_review(cfg, store, root, monkeypatch):
    monkeypatch.setattr(doctor, "default_llm", lambda c: lambda prompt: llm_drew(
        [s for s in ("onion", "garlic", "tongs") if re.search(rf"  {keys(store.finding('item-art'))[s]}: ", prompt)], keys(store.finding("item-art"))))
    out = cli(cfg, "doctor", "-d", str(root), "--check", "item-art").output
    assert "3 to look at (3 new)" in out
    r = cli(cfg, "doctor", "-d", str(root), "review", "item-art", input="d\ny\nv\na\n")  # delegate and ask; view; accept all
    assert "delegated 3 item(s)" in r.output and "3 proposed to confirm" in r.output and "doctor-preview.html" in r.output, r.output
    assert "applied: 3 fixed" in r.output and "nothing left to do" in r.output, r.output
    assert entries(root)["onion"]["art"] == {"svg": PEAR_INNER}
    assert (cfg.state_dir / "doctor-preview.html").exists()


def test_cli_accept_and_preview_commands(cfg, store, root, finding, tmp_path):
    n = keys(finding)
    assert "nothing has been proposed" in cli(cfg, "doctor", "-d", str(root), "accept").output
    assert cli(cfg, "doctor", "preview", "item-art").exit_code != 0  # nothing to show yet
    doctor.delegate_all(store, finding, root)
    doctor.run_llm(store, store.finding("item-art"), lambda p: llm_drew(["onion", "garlic"], n), root)
    assert "(2 proposed)" in cli(cfg, "doctor", "list").output
    out = tmp_path / "view.html"
    assert "wrote" in cli(cfg, "doctor", "preview", "item-art", "-o", str(out)).output and "<svg" in out.read_text()
    r = cli(cfg, "doctor", "-d", str(root), "accept", "item-art")
    assert "applied: 2 fixed" in r.output and entries(root)["garlic"]["art"]["svg"] == PEAR_INNER


def test_cli_edit_form_with_a_file_and_the_prompt_for_an_agent(cfg, store, root, finding, tmp_path, monkeypatch):
    mine = tmp_path / "tongs.svg"
    mine.write_text(SQUARE)
    n = keys(finding)
    monkeypatch.setattr(click, "edit", lambda text, **kw: answer_line(text, n["tongs"], str(mine)))
    r = cli(cfg, "doctor", "-d", str(root), "review", "item-art", input="e\nl\n")
    assert "applied: 1 fixed" in r.output, r.output
    assert entries(root, "equipment.json")["tongs"]["art"]["svg"] == svg_art.sanitize(SQUARE)
    prompt = cli(cfg, "doctor", "-d", str(root), "prompt", "item-art").output
    assert "Draw the item" in prompt and "Yellow onion" in prompt and "Tongs" not in prompt  # tongs is done
    reply = llm_drew(["garlic"], {"garlic": n["garlic"]})
    r = cli(cfg, "doctor", "-d", str(root), "apply", "item-art", input=reply)
    assert "applied: 1 fixed" in r.output and entries(root)["garlic"]["art"]["svg"] == PEAR_INNER


# -- the drawings and the PWA ----------------------------------------------------------------------------------------
ART_JS = catalog.HERE.parent / "pwa" / "js" / "art.js"


def test_the_motif_lists_are_those_of_the_pwa():
    js = ART_JS.read_text()
    assert svg_art.INGREDIENT_MOTIFS == re.findall(r"^M\.(\w+) =", js, re.M)
    assert svg_art.EQUIPMENT_MOTIFS == re.findall(r"^E\.(\w+) =", js, re.M)


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_what_python_stores_is_what_the_pwa_accepts(tmp_path):
    drawings = [PEAR_INNER, svg_art.sanitize(SQUARE), svg_art.sanitize('<svg viewBox="0 0 24 24" fill="#fff"><polygon points="1,2 3,4 5,6" stroke="red" stroke-width="1.5"/>'
                                                                       '<line x1="0" y1="0" x2="5" y2="5" stroke-linecap="round"/><g transform="rotate(20 5 5)"><circle cx="3" cy="3" r="1" opacity=".5"/></g></svg>')]
    probe = tmp_path / "probe.mjs"
    probe.write_text(f"import {{ safeSvg }} from '{ART_JS}';\nconst d = JSON.parse(process.argv[2]);\nprocess.stdout.write(JSON.stringify(d.map((x) => safeSvg(x) === x)));\n")
    out = subprocess.run(["node", str(probe), json.dumps(drawings)], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [True, True, True]


def test_the_example_in_the_prompt_is_itself_an_acceptable_drawing():
    (example,) = doctor.SVG_RE.findall(doctor.ART_EXAMPLE)
    assert svg_art.sanitize(example).count("<") == 3  # three shapes, as written
