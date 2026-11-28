"""feed-me doctor: finding unlinked ingredient lines, and working through them in the admin's queue."""
import json
import shutil

import click
import pytest
from click.testing import CliRunner

from feed_me import catalog, doctor, new_ingredient, sync
from feed_me.cli import main as cli_main

from .conftest import ent


def push(store, user, e):
    if not store.user_exists(user):
        store.add_user(user)
    return sync.push_entity(store, user, dict(e, base=0))


def line(name, ref=None, qty=1, unit="each", **kw):
    return {"name": name, "qty": qty, "unit": unit, **({"ref": ref} if ref else {}), **kw}


@pytest.fixture
def kitchen(store):
    push(store, "ann", ent("r1", name="Chicken stew", diet="vegan", ingredients=[
        line("Chicken thighs"), line("Olive oil"), line("Onion", "cat:ingredient:onion"), line("Fairy dust")]))
    push(store, "bob", ent("r2", name="Salad", diet="vegan", ingredients=[line("Cucumber"), line("Fairy dust")]))
    push(store, "bob", ent("r3", name="Deleted", ingredients=[line("Nothing")], deleted=True))
    return store


def queued(store):
    return {i["n"]: i for i in store.finding("ingredient-ref")["items"]}


def by_name(store):
    return {(i["where"], i["name"]): i["n"] for i in store.finding("ingredient-ref")["items"]}


def test_check_collects_every_unlinked_line_into_one_finding(kitchen):
    (r,) = doctor.run_checks(kitchen, "ingredient-ref")
    assert (r["found"], r["new"], r["queued"]) == (5, 5, 5)
    f = kitchen.finding("ingredient-ref")
    assert f["status"] == "pending"
    assert sorted((i["where"], i["name"]) for i in f["items"]) == [
        ("Chicken stew", "Chicken thighs"), ("Chicken stew", "Fairy dust"), ("Chicken stew", "Olive oil"),
        ("Salad", "Cucumber"), ("Salad", "Fairy dust")]
    assert all(i["state"] == "open" for i in f["items"])
    # a second run neither duplicates nor renumbers
    (r,) = doctor.run_checks(kitchen, "ingredient-ref")
    assert (r["found"], r["new"]) == (5, 0)
    assert sorted(queued(kitchen)) == [1, 2, 3, 4, 5]


def test_form_is_partially_applied_and_the_rest_stays_queued(kitchen):
    doctor.run_checks(kitchen, "ingredient-ref")
    n = by_name(kitchen)
    f = kitchen.finding("ingredient-ref")
    text = doctor.to_text(kitchen, f)
    assert "olive-oil" in text and "Chicken stew (ann)" in text
    form = {  # answer some lines, mark some, leave one alone
        n["Chicken stew", "Chicken thighs"]: "chicken-thigh", n["Chicken stew", "Olive oil"]: "Olive oil",
        n["Salad", "Fairy dust"]: "keep", n["Chicken stew", "Fairy dust"]: "llm"}
    lines = []
    for raw in text.splitlines():
        for k, ans in form.items():
            if raw.startswith(f"  {k}: "):
                raw = raw.split("=>")[0] + "=> " + ans
        lines.append(raw)
    decisions, problems = doctor.from_text(kitchen, f, "\n".join(lines))
    assert problems == []
    assert doctor.apply(kitchen, f, decisions) == {"fixed": 2, "kept": 1, "delegated": 1, "new ingredients": 0, "proposed": 0}

    r1 = kitchen.get_entity("r1")
    assert r1["rev"] == 2
    refs = {l["name"]: l.get("ref") for l in r1["ingredients"]}
    assert refs == {"Chicken thighs": "cat:ingredient:chicken-thigh", "Olive oil": "cat:ingredient:olive-oil",
                    "Onion": "cat:ingredient:onion", "Fairy dust": None}
    assert r1["diet"] == "chicken"  # follows the ingredients
    assert kitchen.get_entity("r2")["rev"] == 1  # untouched
    # the owner is told, and devices will pull the new revision
    assert [(x["kind"], x["by"]) for x in kitchen.pending_notices("ann")] == [("edited", doctor.EDITOR)]
    # what was not answered is still queued: the delegated and the undecided (Cucumber); the kept one is not asked about again
    f = kitchen.finding("ingredient-ref")
    assert sorted((i["name"], i["state"]) for i in f["items"]) == [
        ("Cucumber", "open"), ("Fairy dust", "delegated"), ("Fairy dust", "kept")]
    assert f["status"] == "pending"
    again = doctor.to_text(kitchen, f)
    assert "Cucumber" in again and "=> llm" in again and "keep" not in again.split("Answers you can use")[0].split("Lines starting")[1]


def test_bad_answers_are_reported_and_the_good_ones_still_count(kitchen):
    doctor.run_checks(kitchen, "ingredient-ref")
    n = by_name(kitchen)
    f = kitchen.finding("ingredient-ref")
    text = (f"  {n['Salad', 'Cucumber']}: 1 each Cucumber  => cucumber\n  {n['Chicken stew', 'Olive oil']}: x => no-such-thing\n"
            "  99: x => olive-oil\n")
    decisions, problems = doctor.from_text(kitchen, f, text)
    assert list(decisions) == [n["Salad", "Cucumber"]]
    assert len(problems) == 2 and "no-such-thing" in problems[0] and "no item 99" in problems[1]


def test_lines_linked_to_a_missing_ingredient_are_found_and_relinked(store):
    push(store, "ann", ent("gone", "ingredient", name="Old flour", deleted=True))
    push(store, "ann", ent("mine", "ingredient", name="My flour"))
    push(store, "ann", ent("r1", name="Bread", ingredients=[
        line("Flour", "cat:ingredient:no-such-thing"), line("Rye flour", "gone"), line("Spelt", "mine"),
        line("Onion", "cat:ingredient:onion")]))
    (r,) = doctor.run_checks(store, "ingredient-ref")
    assert r["found"] == 2  # the linked ones (to the catalog, or the user's own) are fine
    f = store.finding("ingredient-ref")
    n = {i["name"]: i["n"] for i in f["items"]}
    assert "[links to missing cat:ingredient:no-such-thing]" in doctor.to_text(store, f)
    decisions, problems = doctor.from_text(store, f, f"  {n['Flour']}: x => flour\n  {n['Rye flour']}: x => mine\n")
    assert problems == []
    doctor.apply(store, f, decisions)
    refs = {l["name"]: l["ref"] for l in store.get_entity("r1")["ingredients"]}
    assert refs == {"Flour": "cat:ingredient:flour", "Rye flour": "mine", "Spelt": "mine", "Onion": "cat:ingredient:onion"}
    assert doctor.run_checks(store, "ingredient-ref")[0]["queued"] == 0


def test_answers_by_slug_name_or_own_ingredient_id(kitchen):
    doctor.run_checks(kitchen, "ingredient-ref")
    push(kitchen, "ann", ent("myflour", "ingredient", name="Grandma's flour"))
    push(kitchen, "bob", ent("bobsflour", "ingredient", name="Bob's flour"))
    check = doctor.CHECKS["ingredient-ref"]
    cat = doctor.catalog.load()
    item = {"owner": "ann"}
    for token in ("olive-oil", "Olive Oil", "cat:ingredient:olive-oil", " OLIVE-OIL "):
        assert check.resolve(kitchen, cat, item, token) == "cat:ingredient:olive-oil"
    assert check.resolve(kitchen, cat, item, "myflour") == "myflour"
    with pytest.raises(doctor.DoctorError):
        check.resolve(kitchen, cat, item, "bobsflour")  # someone else's


def test_guesses_need_confirming_and_kept_items_survive_a_rerun(kitchen):
    doctor.run_checks(kitchen, "ingredient-ref")
    n = by_name(kitchen)
    f = kitchen.finding("ingredient-ref")
    assert "=> ?cucumber" in doctor.to_text(kitchen, f)
    decisions, _ = doctor.from_text(kitchen, f, doctor.to_text(kitchen, f))
    assert decisions == {}  # a ?guess is not an answer until the ? is removed
    doctor.apply(kitchen, f, {n["Salad", "Fairy dust"]: ("keep",)})
    # the user links Cucumber themselves; the recipe changes under the queue
    r2 = kitchen.get_entity("r2")
    r2["ingredients"][0]["ref"] = "cat:ingredient:cucumber"
    sync.push_entity(kitchen, "bob", dict(r2, base=r2["rev"], updated="2099-01-01T00:00:00.000Z"))
    (r,) = doctor.run_checks(kitchen, "ingredient-ref")
    left = queued(kitchen)
    assert n["Salad", "Cucumber"] not in left and left[n["Salad", "Fairy dust"]]["state"] == "kept"
    assert r["new"] == 0
    # numbers are never reused, so an old form cannot land on a different item
    push(kitchen, "bob", ent("r4", name="Soup", ingredients=[line("Leek")]))
    doctor.run_checks(kitchen, "ingredient-ref")
    assert max(queued(kitchen)) > max(n.values())


def test_stale_answers_for_a_changed_recipe_are_harmless(kitchen):
    doctor.run_checks(kitchen, "ingredient-ref")
    n = by_name(kitchen)
    f = kitchen.finding("ingredient-ref")
    r2 = kitchen.get_entity("r2")
    sync.push_entity(kitchen, "bob", dict(r2, ingredients=[], base=r2["rev"], updated="2099-01-01T00:00:00.000Z"))
    doctor.apply(kitchen, f, {n["Salad", "Cucumber"]: ("ref", "cat:ingredient:cucumber")})
    assert kitchen.get_entity("r2")["ingredients"] == []
    assert n["Salad", "Cucumber"] not in queued(kitchen)


# -- the LLM -------------------------------------------------------------------------------------------------
def test_llm_answers_are_validated_and_unplaced_items_go_back_with_a_note(kitchen):
    doctor.run_checks(kitchen, "ingredient-ref")
    n = by_name(kitchen)
    f = kitchen.finding("ingredient-ref")
    doctor.delegate_all(kitchen, f)
    assert {i["state"] for i in kitchen.finding("ingredient-ref")["items"]} == {"delegated"}
    seen = []

    def llm(prompt):
        seen.append(prompt)
        return (f"```\n  {n['Salad', 'Cucumber']}: 1 each Cucumber  => cucumber\n  {n['Chicken stew', 'Olive oil']}: 1 each Olive oil => bogus-slug\n"
                f"  {n['Chicken stew', 'Fairy dust']}: x => keep\n  {n['Salad', 'Fairy dust']}: x =>\n```")

    r = doctor.run_llm(kitchen, kitchen.finding("ingredient-ref"), llm)
    assert r == {"asked": 5, "fixed": 1, "proposed": 0, "unplaced": 4}
    assert "never invent slugs" in seen[0].lower() and "cucumber" in seen[0]
    items = queued(kitchen)
    assert n["Salad", "Cucumber"] not in items
    assert kitchen.get_entity("r2")["ingredients"][0]["ref"] == "cat:ingredient:cucumber"
    assert {i["state"] for i in items.values()} == {"open"}  # not delegated again and again
    assert "bogus-slug" in items[n["Chicken stew", "Olive oil"]]["why"]
    assert "not allowed" in items[n["Chicken stew", "Fairy dust"]]["why"]  # the LLM may not decide `keep`
    assert items[n["Salad", "Fairy dust"]]["why"] == "the LLM found no match"
    assert doctor.run_llm(kitchen, kitchen.finding("ingredient-ref"), llm)["asked"] == 0


def test_agent_prompt_is_the_form_with_instructions(kitchen):
    doctor.run_checks(kitchen, "ingredient-ref")
    text = doctor.agent_prompt(kitchen, kitchen.finding("ingredient-ref"))
    assert "Reply with ONLY the completed lines" in text and "Chicken thighs" in text and "chicken-thigh" in text
    assert "Lines starting with #" not in text  # the editor's help is not part of the prompt


# -- the command -----------------------------------------------------------------------------------------------
def cli(cfg, *args, input=None):
    f = cfg.data_dir.parent / "config.toml"
    f.write_text(f'[paths]\ndata="{cfg.data_dir}"\nstate="{cfg.state_dir}"\n')
    return CliRunner().invoke(cli_main, ["-c", str(f), "-L", "stdout", *args], input=input)


@pytest.fixture
def populated(cfg, store, kitchen):
    return cfg


def fill(answers):
    """A stand-in for click.edit that answers lines by recipe and ingredient name."""
    def edit(text, **kw):
        out = []
        for raw in text.splitlines():
            for name, ans in answers.items():
                if raw.startswith("  ") and "=>" in raw and f" {name} " in raw.split("=>")[0] + " ":
                    raw = raw.split("=>")[0] + "=> " + ans
            out.append(raw)
        return "\n".join(out) + "\n"
    return edit


def test_cli_doctor_review_edit_then_come_back_later(populated, store, monkeypatch):
    cfg = populated
    out = cli(cfg, "doctor", "--check", "ingredient-ref").output
    assert "5 to look at (5 new)" in out and "doctor review" in out
    assert "5 open" in cli(cfg, "doctor", "list").output
    monkeypatch.setattr(click, "edit", fill({"Olive oil": "olive-oil", "Cucumber": "cucumber", "Chicken thighs": "llm"}))
    r = cli(cfg, "doctor", "review", input="e\nn\nl\n")  # edit; don't run the LLM now; later
    assert "applied: 2 fixed, 1 delegated" in r.output, r.output
    assert "Ask the LLM to answer the 1 delegated" in r.output
    assert "2 open, 1 with the LLM" in cli(cfg, "doctor", "list").output
    monkeypatch.setattr(click, "edit", lambda *a, **k: None)  # closed without changing anything
    assert "no changes" in cli(cfg, "doctor", "review", input="e\nl\n").output
    assert store.get_entity("r2")["ingredients"][0]["ref"] == "cat:ingredient:cucumber"


def test_cli_doctor_edit_with_a_bad_answer_can_be_left_partial(populated, store, monkeypatch):
    cli(populated, "doctor", "--check", "ingredient-ref")
    monkeypatch.setattr(click, "edit", fill({"Olive oil": "olive-oil", "Cucumber": "not-a-thing"}))
    r = cli(populated, "doctor", "review", input="e\nn\nl\n")  # edit; don't edit again; later
    assert "could not use" in r.output and "not-a-thing" in r.output
    assert "applied: 1 fixed" in r.output and "1 line(s) left as they were" in r.output
    assert "4 open" in cli(populated, "doctor", "list").output


def test_cli_delegate_all_runs_the_llm(populated, store, monkeypatch):
    cli(populated, "doctor", "--check", "ingredient-ref")
    monkeypatch.setattr(doctor, "default_llm", lambda cfg: lambda prompt: "  4: 1 each Cucumber => cucumber\n")
    r = cli(populated, "doctor", "review", input="d\ny\nl\n")
    assert "delegated 5 item(s)" in r.output and "asked the LLM about 5: 1 fixed, 4 it could not place" in r.output, r.output
    assert "4 open, 0 with the LLM" in cli(populated, "doctor", "list").output


def test_cli_llm_failure_leaves_items_delegated(populated, store, monkeypatch):
    cli(populated, "doctor", "--check", "ingredient-ref")
    def boom(prompt):
        raise RuntimeError("no API key")
    monkeypatch.setattr(doctor, "default_llm", lambda cfg: boom)
    r = cli(populated, "doctor", "review", input="d\ny\nl\n")
    assert "the LLM could not be used: no API key" in r.output
    assert "5 with the LLM" in cli(populated, "doctor", "list").output
    assert "asked the LLM" not in cli(populated, "doctor", "llm").output


def test_cli_prompt_then_apply_the_agents_reply(populated, store, tmp_path):
    cli(populated, "doctor", "--check", "ingredient-ref")
    prompt = cli(populated, "doctor", "prompt", "ingredient-ref").output
    assert "Reply with ONLY the completed lines" in prompt and "Olive oil" in prompt
    reply = "  2: 1 each Olive oil  => olive-oil\n  3: 1 each Cucumber => nope\n"
    r = cli(populated, "doctor", "apply", "1", input=reply)
    assert "applied: 1 fixed" in r.output and "nope" in r.output
    f = tmp_path / "prompt.txt"
    cli(populated, "doctor", "prompt", "1", "-o", str(f))
    assert "1 each Olive oil" not in f.read_text()  # already fixed, so no longer asked about
    out = cli(populated, "doctor", "review", input="p\n" + str(tmp_path / "p2.txt") + "\nl\n").output
    assert "feed-me doctor apply 1 FILE" in out and (tmp_path / "p2.txt").exists()


def test_cli_doctor_with_nothing_wrong(cfg):
    assert "nothing to fix" in cli(cfg, "doctor", "--check", "ingredient-ref").output
    assert "nothing is waiting" in cli(cfg, "doctor", "review").output
    assert cli(cfg, "doctor", "apply", "7", input="").exit_code != 0
    assert cli(cfg, "doctor", "--check", "bogus").exit_code != 0


# -- ingredients the catalog lacks ---------------------------------------------------------------------------------
FLAX = """\
+ground-flaxseed
  name: Ground flaxseed
  aisle: baking
  animal: none
  nutrition: kcal=534 protein=18 carb=29 fat=42 satfat=3.7 fiber=27 sugar=1.6 sodium=30 chol=0 calcium=255 iron=5.7 potassium=813 vitc=0.6 vita=0
  desc: Milled flax seeds.
  aka: flax meal, flaxseed meal
  units: tbsp=7
"""
SODA = "+dragonfruit-powder\n  name: Dragonfruit powder\n  aisle: baking\n"


@pytest.fixture
def root(tmp_path):
    """A scratch copy of the catalog, so adding ingredients never touches the real files."""
    dst = tmp_path / "catalog"
    shutil.copytree(catalog.HERE, dst)
    return dst


@pytest.fixture
def baking(store):
    """Two recipes that need the same missing ingredients, and one that needs an animal one."""
    push(store, "ann", ent("c1", name="Cookies", diet="vegan", ingredients=[line("Ground flaxseed", unit="tbsp"), line("Dragonfruit powder"), line("Olive oil")]))
    push(store, "bob", ent("c2", name="Bread", diet="vegan", ingredients=[line("Flaxseed meal", unit="tbsp"), line("Ghee")]))
    doctor.run_checks(store, "ingredient-ref")
    return store


def answer(text, answers):
    """Fill the lines of a form by recipe and ingredient name, then add whatever follows (the blocks)."""
    out = []
    for raw in text.splitlines():
        for name, ans in answers.items():
            if raw.startswith("  ") and "=>" in raw and f" {name} " in raw.split("=>")[0] + " ":
                raw = raw.split("=>")[0] + "=> " + ans
        out.append(raw)
    return "\n".join(out) + "\n"


def catalog_json(root):
    return json.loads((root / "ingredients.json").read_text())


def test_block_round_trips_and_is_checked():
    cat = catalog.load()
    blocks, problems = new_ingredient.parse_blocks("# a comment\n  7: x => +ground-flaxseed\n\n" + FLAX + "\n  8: y =>\n")
    assert problems == [] and list(blocks) == ["ground-flaxseed"]
    doc = new_ingredient.build_doc("ground-flaxseed", blocks["ground-flaxseed"], cat)
    assert doc["n"][0] == 534 and doc["n"][3] == 42 and doc["aka"] == ["flax meal", "flaxseed meal"] and doc["units"] == {"tbsp": 7}
    again, _ = new_ingredient.parse_blocks("\n".join(new_ingredient.block_text("ground-flaxseed", doc)))
    assert new_ingredient.build_doc("ground-flaxseed", again["ground-flaxseed"], cat) == doc

    def bad(slug="x-y", **f):
        with pytest.raises(new_ingredient.NewIngredientError) as exc:
            new_ingredient.build_doc(slug, {"name": "Xy", "aisle": "baking", **f}, cat)
        return str(exc.value)
    assert "already in the catalog" in bad("flour")
    assert "already in the catalog as flour" in bad(name="all-purpose flour")
    assert "aisle" in bad(aisle="aisle 9")
    assert "animal" in bad(animal="unicorn")
    assert "all of kcal" in bad(nutrition="kcal=1 protein=2") and "name=number" in bad(nutrition="kcal")
    assert "above zero" in bad(each="0") and "needs a name" in bad(name="")
    assert "lowercase" in bad("Bad Slug")
    _, problems = new_ingredient.parse_blocks("+a\n  colour: red\n+a\n  name: A")
    assert any("unknown key" in p for p in problems) and any("twice" in p for p in problems)


def test_the_catalog_file_grows_by_one_line_and_still_loads(root):
    before = (root / "ingredients.json").read_text()
    cat = catalog.load(root)
    blocks, _ = new_ingredient.parse_blocks(FLAX)
    new_ingredient.add_to_catalog("ground-flaxseed", new_ingredient.build_doc("ground-flaxseed", blocks["ground-flaxseed"], cat), root)
    after = (root / "ingredients.json").read_text()
    assert after.startswith(before.rstrip()[:-1].rstrip()) and after.count("\n") == before.count("\n") + 1  # only appended
    ing = catalog.load(root)["entities"]["cat:ingredient:ground-flaxseed"]
    assert ing["name"] == "Ground flaxseed" and ing["nutrition"]["fat"] == 42 and ing["contributor"]["via"] == "doctor"
    with pytest.raises(new_ingredient.NewIngredientError):
        new_ingredient.add_to_catalog("ground-flaxseed", {"name": "Again", "aisle": "baking"}, root)  # never replaces
    assert (root / "ingredients.json").read_text() == after


def test_the_admin_supplies_a_new_ingredient_in_the_form(baking, root):
    f = baking.finding("ingredient-ref")
    text = doctor.to_text(baking, f, root=root)
    assert "+slug" in text and "#   +poppy-seeds" in text  # the form says how
    n = by_name(baking)
    form = answer(text, {"Ground flaxseed": "+ground-flaxseed", "Flaxseed meal": "+ground-flaxseed", "Dragonfruit powder": "+dragonfruit-powder",
                         "Olive oil": "olive-oil", "Ghee": "keep"}) + "\n" + FLAX + "\n" + SODA
    decisions, problems = doctor.from_text(baking, f, form, root=root)
    assert problems == [] and decisions[n["Cookies", "Dragonfruit powder"]][:2] == ("new", "dragonfruit-powder")
    tally = doctor.apply(baking, f, decisions, root=root)
    assert tally == {"fixed": 4, "kept": 1, "delegated": 0, "new ingredients": 2, "proposed": 0}  # one entry for the two flaxseed lines
    assert set(catalog_json(root)) >= {"ground-flaxseed", "dragonfruit-powder"}
    refs = {l["name"]: l.get("ref") for l in baking.get_entity("c1")["ingredients"]}
    assert refs == {"Ground flaxseed": "cat:ingredient:ground-flaxseed", "Dragonfruit powder": "cat:ingredient:dragonfruit-powder", "Olive oil": "cat:ingredient:olive-oil"}
    assert baking.get_entity("c2")["ingredients"][0]["ref"] == "cat:ingredient:ground-flaxseed"
    assert baking.get_entity("c1")["rev"] == 2 and [x["by"] for x in baking.pending_notices("bob")] == [doctor.EDITOR]
    assert [i["name"] for i in queued(baking).values()] == ["Ghee"]


def test_animal_ingredients_set_the_recipe_diet(baking, root):
    f = baking.finding("ingredient-ref")
    ghee = "+ghee\n  name: Ghee\n  aisle: dairy\n  animal: dairy\n"
    decisions, problems = doctor.from_text(baking, f, answer(doctor.to_text(baking, f, root=root), {"Ghee": "+ghee"}) + "\n" + ghee, root=root)
    assert problems == []
    doctor.apply(baking, f, decisions, root=root)
    assert baking.get_entity("c2")["diet"] == "vegetarian"


def test_a_new_ingredient_needs_a_block_and_a_fresh_slug(baking, root):
    f = baking.finding("ingredient-ref")
    n = by_name(baking)
    text = answer(doctor.to_text(baking, f, root=root), {"Dragonfruit powder": "+dragonfruit-powder", "Olive oil": "+olive-oil", "Ghee": "+ghee"})
    decisions, problems = doctor.from_text(baking, f, text + "\n+ghee\n  name: Ghee\n  aisle: aisle 3\n", root=root)
    assert decisions == {n["Cookies", "Olive oil"]: ("ref", "cat:ingredient:olive-oil")} and len(problems) == 2  # a + before an existing slug is harmless
    joined = "\n".join(problems)
    assert "+dragonfruit-powder has no block" in joined and "aisle" in joined
    # the same words are refused where new ingredients are not allowed at all
    decisions, problems = doctor.from_text(baking, f, text + "\n" + SODA, new="", root=root)
    assert "not allowed here" in problems[0] and ("new", "dragonfruit-powder") not in [d[:2] for d in decisions.values()]
    assert (root / "ingredients.json").read_text() == (catalog.HERE / "ingredients.json").read_text()  # nothing written


def test_nothing_is_linked_when_the_ingredient_cannot_be_added(baking, root, monkeypatch):
    f = baking.finding("ingredient-ref")
    decisions, _ = doctor.from_text(baking, f, answer(doctor.to_text(baking, f, root=root), {"Dragonfruit powder": "+dragonfruit-powder"}) + SODA, root=root)
    (root / "ingredients.json").write_text("not json")
    tally = doctor.apply(baking, f, decisions, root=root)
    assert tally["fixed"] == 0 and tally["new ingredients"] == 0
    item = queued(baking)[by_name(baking)["Cookies", "Dragonfruit powder"]]
    assert item["state"] == "open" and "could not add +dragonfruit-powder" in item["why"]
    assert not any(l.get("ref") for l in baking.get_entity("c1")["ingredients"])


# -- the LLM proposing ingredients ----------------------------------------------------------------------------------
def test_llm_proposes_new_ingredients_that_wait_for_the_admin(baking, root):
    n = by_name(baking)
    f = baking.finding("ingredient-ref")
    doctor.delegate_all(baking, f, root)
    seen = []

    def llm(prompt):
        seen.append(prompt)
        return (f"  {n['Cookies', 'Ground flaxseed']}: 1 tbsp Ground flaxseed => +ground-flaxseed\n"
                f"  {n['Bread', 'Flaxseed meal']}: 1 tbsp Flaxseed meal => +ground-flaxseed\n"
                f"  {n['Cookies', 'Olive oil']}: 1 each Olive oil => olive-oil\n"
                f"  {n['Cookies', 'Dragonfruit powder']}: 1 each Dragonfruit powder => +dragonfruit-powder\n"  # no block: cannot be used
                f"  {n['Bread', 'Ghee']}: 1 each Ghee => +flour\n\n" + FLAX + "\n+flour\n  name: Plain flour\n  aisle: baking\n")  # a slug that exists is not new

    r = doctor.run_llm(baking, baking.finding("ingredient-ref"), llm, root)
    assert r == {"asked": 5, "fixed": 1, "proposed": 2, "unplaced": 2}
    assert "never invent slugs" in seen[0].lower() and "+poppy-seeds" in seen[0] and "Lines starting with #" not in seen[0]
    assert "ground-flaxseed" not in catalog_json(root)  # only proposed: the catalog is untouched
    items = queued(baking)
    assert items[n["Cookies", "Ground flaxseed"]]["guess"] == "+ground-flaxseed" and items[n["Cookies", "Ground flaxseed"]]["state"] == "open"
    assert "no block" in items[n["Cookies", "Dragonfruit powder"]]["why"] and "already in the catalog" in items[n["Bread", "Ghee"]]["why"]
    assert baking.get_entity("c1")["ingredients"][2]["ref"] == "cat:ingredient:olive-oil"  # plain links are applied at once

    # the admin sees the proposal, once, and accepts it by deleting the ?
    f = baking.finding("ingredient-ref")
    text = doctor.to_text(baking, f, root=root)
    assert text.count("=> ?+ground-flaxseed") == 2 and text.count("\n+ground-flaxseed\n") == 1 and "name: Ground flaxseed" in text
    decisions, problems = doctor.from_text(baking, f, text, root=root)
    assert decisions == {} and problems == []
    decisions, problems = doctor.from_text(baking, f, text.replace("?+ground-flaxseed", "+ground-flaxseed").replace("fat=42", "fat=43"), root=root)
    assert problems == [] and doctor.apply(baking, f, decisions, root=root)["new ingredients"] == 1
    assert catalog_json(root)["ground-flaxseed"]["n"][3] == 43  # the admin's edit won
    assert baking.get_entity("c2")["ingredients"][0]["ref"] == "cat:ingredient:ground-flaxseed"


def test_a_proposal_accepted_on_one_line_links_the_other_later(baking, root):
    n = by_name(baking)
    f = baking.finding("ingredient-ref")
    doctor.apply(baking, f, {n["Cookies", "Ground flaxseed"]: ("draft", "ground-flaxseed", new_ingredient.build_doc(
        "ground-flaxseed", new_ingredient.parse_blocks(FLAX)[0]["ground-flaxseed"], catalog.load(root))),
        n["Bread", "Flaxseed meal"]: ("draft", "ground-flaxseed", {"name": "Ground flaxseed", "aisle": "baking"})}, root=root)
    f = baking.finding("ingredient-ref")
    text = doctor.to_text(baking, f, root=root)
    only_first = "\n".join(l.replace("?+ground-flaxseed", "+ground-flaxseed") if f"  {n['Cookies', 'Ground flaxseed']}:" in l else l for l in text.splitlines())
    doctor.apply(baking, f, doctor.from_text(baking, f, only_first, root=root)[0], root=root)
    # the form that was open for the other line still works, and with the block gone it just links
    late = "\n".join(l.replace("?+ground-flaxseed", "+ground-flaxseed") for l in text.splitlines() if not l.startswith(("+ground", "  name:", "  aisle:", "  animal:", "  nutrition:", "  desc:", "  aka:", "  units:")))
    decisions, problems = doctor.from_text(baking, baking.finding("ingredient-ref"), late, root=root)
    assert problems == [f"{n['Cookies', 'Ground flaxseed']}: there is no item {n['Cookies', 'Ground flaxseed']}"]  # that one is done
    assert decisions[n["Bread", "Flaxseed meal"]] == ("ref", "cat:ingredient:ground-flaxseed")


def test_agent_reply_with_new_ingredients_is_applied_by_doctor_apply(baking, root):
    text = doctor.agent_prompt(baking, baking.finding("ingredient-ref"), root=root)
    assert "+slug" in text and "propose" in text and "block of each new ingredient" in text


def test_cli_edit_adds_the_ingredient(cfg, baking, root, monkeypatch):
    def edit(text, **kw):
        return answer(text, {"Ground flaxseed": "+ground-flaxseed", "Flaxseed meal": "+ground-flaxseed"}) + "\n" + FLAX
    monkeypatch.setattr(click, "edit", edit)
    r = cli(cfg, "doctor", "-d", str(root), "review", input="e\nl\n")
    assert "applied: 2 fixed, 1 new ingredients" in r.output, r.output
    assert "ground-flaxseed" in catalog_json(root) and "ground-flaxseed" not in catalog_json(catalog.HERE)
    assert baking.get_entity("c1")["ingredients"][0]["ref"] == "cat:ingredient:ground-flaxseed"


def test_cli_llm_proposal_then_confirm(cfg, baking, root, monkeypatch):
    reply = "  1: 1 tbsp Ground flaxseed => +ground-flaxseed\n\n" + FLAX
    monkeypatch.setattr(doctor, "default_llm", lambda c: lambda prompt: reply)
    r = cli(cfg, "doctor", "-d", str(root), "review", input="d\ny\nl\n")
    assert "1 proposed" in r.output and "[proposed]" in r.output, r.output
    monkeypatch.setattr(click, "edit", lambda text, **kw: text.replace("?+ground", "+ground"))
    r = cli(cfg, "doctor", "-d", str(root), "review", input="e\nl\n")
    assert "applied: 1 fixed, 1 new ingredients" in r.output, r.output
    assert "ground-flaxseed" in catalog_json(root)


# -- accepting what the LLM proposed ---------------------------------------------------------------------------------
def propose(baking, root, reply_fn=None):
    """Leave two proposed new ingredients (three lines) with the items, as an LLM run does."""
    n = by_name(baking)
    doctor.delegate_all(baking, baking.finding("ingredient-ref"), root)
    reply = (f"  {n['Cookies', 'Ground flaxseed']}: x => +ground-flaxseed\n  {n['Bread', 'Flaxseed meal']}: x => +ground-flaxseed\n"
             f"  {n['Cookies', 'Dragonfruit powder']}: x => +dragonfruit-powder\n  {n['Cookies', 'Olive oil']}: x => olive-oil\n\n" + FLAX + SODA)
    doctor.run_llm(baking, baking.finding("ingredient-ref"), reply_fn or (lambda p: reply), root)
    return n


def test_accept_proposed_adds_every_proposed_ingredient_and_links_all_their_lines(baking, root):
    n = propose(baking, root)
    f = baking.finding("ingredient-ref")
    assert doctor.counts(f)["proposed"] == 3 and "ground-flaxseed" not in catalog_json(root)
    # lines the LLM left alone, and lines it linked outright, are not touched by accepting
    assert doctor.accept_proposed(baking, f, root) == {"fixed": 3, "kept": 0, "delegated": 0, "new ingredients": 2, "proposed": 0}
    assert {"ground-flaxseed", "dragonfruit-powder"} <= set(catalog_json(root))
    assert baking.get_entity("c2")["ingredients"][0]["ref"] == "cat:ingredient:ground-flaxseed"
    assert baking.get_entity("c1")["ingredients"][0]["ref"] == "cat:ingredient:ground-flaxseed"
    left = queued(baking)
    assert [i["name"] for i in left.values()] == ["Ghee"] and doctor.counts(baking.finding("ingredient-ref"))["proposed"] == 0
    assert doctor.accept_proposed(baking, baking.finding("ingredient-ref"), root) == {"fixed": 0}


def test_accept_proposed_links_instead_when_the_ingredient_was_added_meanwhile(baking, root):
    n = propose(baking, root)
    f = baking.finding("ingredient-ref")
    # the admin accepts the proposal on one line in the form; the other proposal for the same slug is still waiting
    text = doctor.to_text(baking, f, root=root)
    one = answer(text, {"Ground flaxseed": "+ground-flaxseed"})
    decisions, _ = doctor.from_text(baking, f, one, root=root)
    doctor.apply(baking, f, decisions, root=root)
    assert baking.get_entity("c2")["ingredients"][0].get("ref") is None
    assert doctor.accept_proposed(baking, baking.finding("ingredient-ref"), root)["fixed"] == 2  # flaxseed meal links, dragonfruit is added
    assert baking.get_entity("c2")["ingredients"][0]["ref"] == "cat:ingredient:ground-flaxseed"


def test_accept_proposed_reports_what_could_not_be_added(baking, root, monkeypatch):
    propose(baking, root)
    real = new_ingredient.add_to_catalog

    def flaky(slug, doc, root=None, via="doctor"):
        if slug == "dragonfruit-powder":
            raise OSError("read-only file system")
        return real(slug, doc, root, via)

    monkeypatch.setattr(new_ingredient, "add_to_catalog", flaky)
    assert doctor.accept_proposed(baking, baking.finding("ingredient-ref"), root)["new ingredients"] == 1
    left = {i["name"]: i for i in baking.finding("ingredient-ref")["items"]}
    assert "could not add +dragonfruit-powder" in left["Dragonfruit powder"]["why"] and left["Dragonfruit powder"].get("draft")  # still proposed
    assert "Ground flaxseed" not in left and baking.get_entity("c1")["ingredients"][0]["ref"] == "cat:ingredient:ground-flaxseed"


def test_cli_review_accepts_the_proposed_in_one_go(cfg, baking, root, monkeypatch):
    n = by_name(baking)
    reply = f"  {n['Cookies', 'Ground flaxseed']}: x => +ground-flaxseed\n\n" + FLAX
    monkeypatch.setattr(doctor, "default_llm", lambda c: lambda prompt: reply)
    r = cli(cfg, "doctor", "-d", str(root), "review", "ingredient-ref", input="d\ny\nl\n")
    assert "[a] accept the 1 proposed" in r.output or "1 proposed" in r.output, r.output
    assert "(1 proposed)" in cli(cfg, "doctor", "list").output
    assert "ground-flaxseed" not in catalog_json(root)
    r = cli(cfg, "doctor", "-d", str(root), "review", "ingredient-ref", input="a\nl\n")
    assert "[a] accept the 1 proposed" in r.output and "applied: 1 fixed, 1 new ingredients" in r.output, r.output
    assert baking.get_entity("c1")["ingredients"][0]["ref"] == "cat:ingredient:ground-flaxseed"
    assert "(1 proposed)" not in cli(cfg, "doctor", "list").output


def test_cli_accept_command(cfg, baking, root):
    propose(baking, root)
    out = cli(cfg, "doctor", "-d", str(root), "accept").output
    assert "ingredient-ref: applied: 3 fixed, 2 new ingredients" in out, out
    assert "nothing has been proposed" in cli(cfg, "doctor", "-d", str(root), "accept").output
