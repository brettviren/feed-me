"""Library: lineages, drafts, slugs, finalizing, deriving, catalogs, annotations."""

import pytest

from feed_me import derive, finalize
from feed_me.canon import canonical_bytes
from feed_me.draft import Draft
from feed_me.env import uuid5
from feed_me.library import Library, LibraryError
from feed_me.validate import validate_line
from libs import kind, pie, user

NOBODY = "00000000-0000-4000-8000-000000000099"


@pytest.fixture
def ann():
    return user("ann")


def versions(lib, lid):
    return lib.store.versions(lid)


# ---- slugs -----------------------------------------------------------------------------------------------------------------


def test_slugs_are_per_namespace_bindings_to_lineages(ann):
    a = ann.create("recipe", "Apple Pie")
    b = ann.create("recipe", "Apple pie")
    assert ann.slug_of(a.lid) == "recipe:apple-pie" and ann.slug_of(b.lid) == "recipe:apple-pie-2"
    assert ann.lid_for_slug("recipe:apple-pie") == a.lid
    with pytest.raises(LibraryError, match="already bound"):
        ann.bind_slug("recipe:apple-pie", b.lid)
    ann.bind_slug("recipe:apple-pie", a.lid)  # the same binding again is fine
    with pytest.raises(LibraryError, match="must start with recipe:"):
        ann.bind_slug("ingredient:apple-pie", a.lid)
    with pytest.raises(LibraryError, match="unknown lineage"):
        ann.bind_slug("recipe:x", NOBODY)
    ann.unbind_slug("recipe:apple-pie")
    assert ann.lid_for_slug("recipe:apple-pie") is None and ann.slug_of(a.lid) is None
    ann.bind_slug("recipe:the-pie", a.lid)
    assert ann.slugs() == {"recipe:apple-pie-2": b.lid, "recipe:the-pie": a.lid}


def test_a_slug_given_at_creation_is_used(ann):
    d = ann.create("recipe", "Whatever", slug="pie")
    assert ann.slug_of(d.lid) == "recipe:pie"


def test_slugs_belong_to_one_user():
    ann, ben = user("ann", 1), user("ben", 2)
    a = ann.create("recipe", "Pie")
    b = ben.create("recipe", "Pie")
    assert ann.slug_of(a.lid) == ben.slug_of(b.lid) == "recipe:pie", "no conflict: namespaces are separate"


# ---- drafts ----------------------------------------------------------------------------------------------------------------


def test_create_save_open_and_list(ann):
    d = ann.create("ingredient", "Flour", aisle="baking")
    assert ann.draft(d.lid).body == d.snapshot()
    d.set(description="Plain.")
    ann.save(d)
    assert ann.draft(d.lid).body["description"] == "Plain."
    assert [x["name"] for x in ann.drafts()] == ["Flour"]
    info = ann.info(d.lid)
    assert info["mine"] and info["has_draft"] and info["versions"] == 0 and info["slug"] == "ingredient:flour"
    with pytest.raises(LibraryError, match="unknown entity type"):
        ann.create("soup", "x")


def test_discarding_a_never_finalized_lineage_leaves_nothing(ann):
    d = ann.create("recipe", "Pie")
    ann.discard(d.lid)
    assert ann.draft(d.lid) is None and ann.slugs() == {} and ann.store.lineage(d.lid) is None


def test_discarding_after_finalizing_keeps_the_versions_and_revise_starts_over(ann):
    flour = kind(ann, "ingredient", "Flour")
    d = ann.revise(flour)
    d.set(description="draft only")
    ann.save(d)
    ann.discard(flour)
    assert ann.draft(flour) is None and len(versions(ann, flour)) == 1 and ann.slug_of(flour)
    d2 = ann.revise(flour)
    assert "description" not in d2.body and d2.base == ann.heads(flour)[0]


def test_one_cannot_keep_a_working_copy_of_someone_elses_lineage(ann):
    ben = user("ben", 2)
    flour = kind(ben, "ingredient", "Flour")
    ann.store.import_lines(ben.store.export_lines())
    with pytest.raises(LibraryError, match="belongs to someone else"):
        ann.revise(flour)
    d = ben.revise(flour)
    with pytest.raises(LibraryError, match="only the author"):
        ann.save(d)


def test_a_draft_written_by_newer_software_is_not_opened(ann):
    d = ann.create("ingredient", "Flour", aisle="baking")
    line = ann.store.get_draft(d.lid)
    line["body"]["schema"] = 2
    line["body"]["future_field"] = 1
    ann.store.put_draft(line)
    with pytest.raises(LibraryError, match="newer than this software"):
        ann.draft(d.lid)


def test_keys_of_finalized_versions_are_never_reused(ann):
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    ann.finalize(p)
    used = ann.used_keys(p)
    assert used
    d = ann.revise(p)
    d.remove("Bake")
    d.remove("Pie")
    for _ in range(20):
        assert d.new_key() not in used
    assert used <= ann.used_keys(p)


def test_import_ids_make_repeat_imports_collide(ann):
    lid = uuid5(ann.uid, "recipe", "ora:42")
    d = ann.create("recipe", "Imported", lid=lid)
    assert d.lid == lid
    with pytest.raises(LibraryError, match="already exists"):
        ann.create("recipe", "Imported again", lid=lid)


# ---- finalizing ----------------------------------------------------------------------------------------------------------


def test_finalize_makes_one_version_and_is_idempotent(ann):
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    plan = ann.plan_finalize(p)
    assert plan.ok and [i.lid for i in plan.creates] == [p] and plan.item(p).action == "new" and plan.item(flour).action == "unchanged"
    assert versions(ann, p) == [], "a plan changes nothing"
    r = ann.finalize(p)
    assert r.versions == [plan.vid]
    line = ann.store.get_version(r.vid)
    assert validate_line(line) == [] and line["body"]["prev"] == []
    assert line["env"]["slug"] == "recipe:pie" and line["env"]["device"] == ann.env.device
    again = ann.finalize(p)
    assert again.versions == [] and again.vid == r.vid
    assert ann.plan_finalize(p).item(p).reason == "no changes"
    assert ann.draft(p).base == r.vid


def test_finalizing_pins_dependencies_and_dependencies_are_finalized_first(ann):
    flour = ann.create("ingredient", "Flour", aisle="baking").lid  # never finalized
    pan = kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    plan = ann.plan_finalize(p)
    assert [i.lid for i in plan.creates] == [flour, p], "dependencies come first"
    assert plan.item(flour).action == "new" and plan.item(flour).reason.startswith("first version")
    r = ann.finalize(p)
    body = ann.store.get_version(r.vid)["body"]
    food = next(f for f in body["foods"] if "ingredient" in f)
    assert food["ingredient"] == ann.store.heads(flour)[0]
    assert ann.resolve(food["ingredient"]) == food["ingredient"]


def test_the_plan_predicts_exactly_what_finalizing_makes(ann):
    flour, pan = ann.create("ingredient", "Flour", aisle="baking").lid, ann.create("equipment", "Pan").lid
    p = pie(ann, flour, pan)
    plan = ann.plan_finalize(p)
    predicted = [i.vid for i in plan.creates]
    assert ann.finalize(p, plan_=plan).versions == predicted


def test_a_changed_working_copy_makes_a_new_version_that_continues_the_lineage(ann):
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    v1 = ann.finalize(p).vid
    d = ann.revise(p)
    d.step("Bake")["duration"] = 4200
    ann.save(d)
    assert ann.info(p)["dirty"] is True
    plan = ann.plan_finalize(p)
    assert plan.item(p).action == "revise" and plan.item(p).prev == [v1] and plan.item(p).reason == "changed"
    v2 = ann.finalize(p).vid
    assert ann.heads(p) == [v2] and ann.store.get_version(v2)["body"]["prev"] == [v1]
    assert [h["vid"] for h in ann.history(p)] == [v1, v2]
    assert ann.ancestors(v2) == [v1] and ann.descendants(v1) == [v2]
    assert ann.info(p)["dirty"] is False


def test_changing_back_to_an_existing_version_makes_nothing(ann):
    flour = kind(ann, "ingredient", "Flour")
    v1 = ann.heads(flour)[0]
    d = ann.revise(flour)
    d.set(description="x")
    ann.save(d)
    v2 = ann.finalize(flour).vid
    d = ann.revise(flour, base=v1)
    assert "description" not in d.body
    assert ann.plan_finalize(flour).item(flour).reason == "no changes"
    assert v2 != v1


def test_a_dirty_dependency_is_finalized_with_its_user_or_pinned_at_its_head(ann):
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    v1 = ann.finalize(p).vid
    d = ann.revise(flour)
    d.set(description="Stone ground.")
    ann.save(d)
    default = ann.plan_finalize(p)
    assert [i.lid for i in default.creates] == [flour, p], "by default the dependency's changes are finalized too"
    assert "because something that depends on it" in default.item(flour).reason
    head_pin = ann.plan_finalize(p, choices={flour: "head"})
    assert head_pin.creates == [] and head_pin.item(flour).reason == "pinned to its last version" and head_pin.vid == v1
    ann.finalize(p, choices={flour: "head"})
    assert len(versions(ann, flour)) == 1 and ann.draft(flour).base == ann.heads(flour)[0], "nothing was finalized, nothing rebased"
    r = ann.finalize(p)
    assert len(versions(ann, flour)) == 2 and len(r.versions) == 2
    assert ann.store.get_version(ann.heads(p)[0])["body"]["prev"] == [v1]


def test_plan_problems_block_everything(ann):
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    d = ann.draft(p)
    food = next(f for f in d.body["foods"] if "ingredient" in f)

    food["ingredient"] = {"unresolved": "granny smith"}
    ann.save(d)
    plan = ann.plan_finalize(p)
    assert not plan.ok and "unresolved ('granny smith')" in plan.problems[0]
    with pytest.raises(LibraryError, match="cannot finalize: .*unresolved"):
        ann.finalize(p)
    assert versions(ann, p) == []

    food["ingredient"] = "sha256:" + "a" * 64
    ann.save(d)
    assert "a version this library does not hold" in ann.plan_finalize(p).problems[0]

    food["ingredient"] = pan  # an equipment where an ingredient belongs
    ann.save(d)
    assert "must be a ingredient, not a equipment" in ann.plan_finalize(p).problems[0]

    food["ingredient"] = flour
    ann.save(d)
    ann.unbind_slug("recipe:pie")
    assert "needs a slug" in ann.plan_finalize(p).problems[0]
    ann.bind_slug("recipe:pie", p)
    assert ann.plan_finalize(p).ok

    never = ann.create("ingredient", "Unfinished", aisle="other")
    never.set(name="Unfinished")
    ann.save(never)
    other = pie(ann, never.lid, pan, name="Other")
    assert ann.plan_finalize(other).ok, "an unfinalized dependency is finalized along with its user"
    assert "has never been finalized" in ann.plan_finalize(other, choices={never.lid: "head"}).problems[0]


def test_validation_problems_of_the_final_body_are_plan_problems(ann):
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    d = ann.draft(p)
    next(f for f in d.body["foods"] if "ingredient" in f).pop("qty")  # fine for a draft, not for a version
    ann.save(d)
    plan = ann.plan_finalize(p)
    assert not plan.ok and "needs a quantity" in plan.problems[0]


def test_dishes_must_name_the_lineage_of_what_they_cook(ann):
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    ann.finalize(p)
    dish = ann.new_dish(p)
    dish.body["of_lid"] = flour
    ann.save(dish)
    assert "of_lid does not match" in ann.plan_finalize(dish.lid).problems[0]


# ---- heads, merging ----------------------------------------------------------------------------------------------------------


def test_diverged_heads_need_a_choice_and_merge_with_both_as_parents(ann):
    flour = kind(ann, "ingredient", "Flour")
    v1 = ann.heads(flour)[0]
    d = ann.revise(flour)
    d.set(description="phone")
    ann.save(d)
    a = ann.finalize(flour).vid
    d = ann.revise(flour, base=v1)
    d.set(description="laptop")
    ann.save(d)
    b = ann.finalize(flour).vid
    assert sorted(ann.heads(flour)) == sorted([a, b]), "two versions grew from v1: divergence is allowed and visible"
    ann.discard(flour)
    with pytest.raises(LibraryError, match="2 heads; pass base"):
        ann.revise(flour)
    d = ann.revise(flour, base=a)
    d.set(description="phone and laptop")
    ann.save(d)
    plan = ann.plan_finalize(flour, merge=True)
    assert sorted(plan.item(flour).prev) == sorted([a, b]) and "merging heads" in plan.item(flour).reason
    m = ann.finalize(flour, merge=True).vid
    assert ann.heads(flour) == [m] and sorted(ann.store.get_version(m)["body"]["prev"]) == sorted([a, b])
    with pytest.raises(LibraryError):
        ann.revise(flour, base="sha256:" + "0" * 64)


def test_a_dependency_with_diverged_heads_blocks_its_users(ann):
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    v1 = ann.heads(flour)[0]
    for text in ("a", "b"):
        d = ann.revise(flour, base=v1)
        d.set(description=text)
        ann.save(d)
        ann.finalize(flour)
    ann.discard(flour)
    p = pie(ann, flour, pan)
    assert "diverged heads" in ann.plan_finalize(p).problems[0]


# ---- deriving --------------------------------------------------------------------------------------------------------------


def test_fork_cites_the_original_and_leaves_it_alone(ann):
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    v1 = ann.finalize(p).vid
    f = ann.fork(p, name="Pie, my way")
    assert f.body["from"] == [v1] and f.lid != p and f.body["author"] == ann.uid and "prev" not in f.body
    assert ann.slug_of(f.lid) == "recipe:pie-my-way"
    assert f.problems() == []
    fv = ann.finalize(f.lid).vid
    body = ann.store.get_version(fv)["body"]
    assert body["from"] == [v1] and body["prev"] == []
    assert ann.origin(f.lid) == [v1]
    assert ann.heads(p) == [v1] and len(versions(ann, p)) == 1
    assert ann.variants(p) == [{"lid": f.lid, "from": v1, "children": []}]
    g = ann.fork(fv, name="Pie, my way, twice")
    ann.finalize(g.lid)
    assert ann.variants(p)[0]["children"][0]["lid"] == g.lid
    assert ann.variants(f.lid)[0]["lid"] == g.lid


def test_forking_someone_elses_version_pins_their_dependencies():
    ann, ben = user("ann", 1), user("ben", 2)
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    v1 = ann.finalize(p).vid
    ben.store.import_lines(ann.store.export_lines())
    f = ben.fork(v1, name="Ben's pie")
    assert f.body["author"] == ben.uid and f.body["from"] == [v1]
    food = next(x for x in f.body["foods"] if "ingredient" in x)
    assert food["ingredient"].startswith("sha256:"), "the fork keeps Ann's exact flour"
    ben.finalize(f.lid)
    assert ben.store.lineage(f.lid)["author"] == ben.uid
    with pytest.raises(LibraryError, match="does not hold"):
        ben.fork("sha256:" + "f" * 64)


def test_update_references_moves_pins_forward(ann):
    ben = user("ben", 2)
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    v1 = ann.finalize(p).vid
    ben.store.import_lines(ann.store.export_lines())
    f = ben.fork(v1)
    ben.finalize(f.lid)
    d = ann.revise(flour)
    d.set(description="improved")
    ann.save(d)
    ann.finalize(flour)
    ben.store.import_lines(ann.store.export_lines())
    changes = ben.update_references(f.lid)
    new_flour = ben.heads(flour)[0]
    assert len(changes) == 1 and changes[0]["to"] == new_flour and changes[0]["from"] != new_flour
    assert ben.update_references(f.lid) == [], "nothing left to move"
    r = ben.finalize(f.lid)
    food = next(x for x in ben.store.get_version(r.vid)["body"]["foods"] if "ingredient" in x)
    assert food["ingredient"] == new_flour
    only = ben.update_references(f.lid, only={"someone-else"})
    assert only == []


def test_references_to_my_own_lineages_become_floating_again(ann):
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    v1 = ann.finalize(p).vid
    f = ann.fork(v1)
    d = ann.revise(flour)
    d.set(description="x")
    ann.save(d)
    ann.finalize(flour)
    (change,) = [c for c in ann.update_references(f.lid) if c["to"] == flour]
    assert change["to"] == flour


def test_menus_and_dishes(ann):
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    ann.finalize(p)
    (final,) = derive.final_foods(ann, p)
    assert final["name"] == "Pie" and final["qty"] == {"v": "4", "u": "portion"}
    m = ann.compose_menu("Dinner", [(p, "2")])
    mk = m.body["members"][0]["mkey"]
    assert m.body["members"][0]["recipe"] == p, "my own recipe stays floating until finalize pins it"
    s = m.add_step("Serve", duration=60, outs=[m.add_food("Meal")])
    m.consume_member_food(s, mk, final["pkey"])
    ann.save(m)
    mv = ann.finalize(m.lid).vid
    body = ann.store.get_version(mv)["body"]
    assert body["members"][0]["recipe"] == ann.heads(p)[0] and body["members"][0]["scale"] == "2"
    with pytest.raises(LibraryError, match="only recipes"):
        ann.compose_menu("Bad", [(flour, None)])
    dish = ann.new_dish(p, name="Cooked")
    assert dish.type == "dish" and dish.body["of_lid"] == p and dish.body["of"] == p
    dish.set(prepare={"notes": "good"})
    ann.save(dish)
    dv = ann.finalize(dish.lid).vid
    assert ann.store.get_version(dv)["body"]["of"] == ann.heads(p)[0]
    meal = ann.new_dish(m.lid)
    assert meal.type == "meal"
    with pytest.raises(LibraryError, match="dish is made from a recipe"):
        ann.new_dish(flour)
    # a dish named by version stays pinned to that version even if the recipe moves on
    d2 = ann.revise(p)
    d2.step("Bake")["duration"] = 4000
    ann.save(d2)
    v2 = ann.finalize(p).vid
    old_dish = ann.new_dish(ann.store.get_version(dv)["body"]["of"])
    assert old_dish.body["of"].startswith("sha256:") and old_dish.body["of"] != v2


def test_conflict_copies(ann):
    flour = kind(ann, "ingredient", "Flour")
    d = ann.revise(flour)
    d.set(description="mine")
    ann.save(d)
    c = derive.conflict_copy(ann, flour)
    assert c.lid != flour and c.body["name"] == "Flour (conflict)" and "from" not in c.body
    assert c.body["description"] == "mine" and ann.slug_of(c.lid) == "ingredient:flour-conflict"
    with pytest.raises(LibraryError):
        derive.conflict_copy(ann, NOBODY)


# ---- catalogs --------------------------------------------------------------------------------------------------------------


def test_catalog_tree(ann):
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    ann.finalize(p)
    e = ann.file(p, "Dessert/Baked")
    assert ann.folder("Dessert/Baked") == ann.folder("Dessert/Baked"), "folders are found, not duplicated"
    ann.file(kind(ann, "ingredient", "Rye"), "Dessert")
    ann.file(flour)
    tree = ann.tree()
    names = [(n["kind"], n["name"]) for n in tree]
    assert names == [("folder", "Dessert"), ("entry", "Flour")], "folders first, then entries by name"
    dessert = tree[0]
    assert [(c["kind"], c["name"]) for c in dessert["children"]] == [("folder", "Baked"), ("entry", "Rye")]
    entry = dessert["children"][0]["children"][0]
    assert entry["eid"] == e and entry["name"] == "Pie" and entry["vid"] is None and entry["state"] == "mine" and entry["type"] == "recipe"
    assert [x["eid"] for x in ann.entries(p)] == [e]


def test_catalog_moves_and_removals(ann):
    flour = kind(ann, "ingredient", "Flour")
    a, b = ann.folder("A"), ann.folder("A/B")
    e = ann.file(flour, "A/B")
    ann.move(e, a)
    assert [c["name"] for c in ann.tree()[0]["children"]] == ["B", "Flour"]
    with pytest.raises(LibraryError, match="into itself"):
        ann.move(a, b)
    with pytest.raises(LibraryError, match="no such catalog item"):
        ann.move(ann.env.uuid(), None)
    with pytest.raises(LibraryError, match="folder is not in this catalog"):
        ann.move(e, ann.env.uuid())
    with pytest.raises(LibraryError, match="parent must be a folder"):
        ann.add_folder("X", e)
    ann.move(e, None)
    ann.remove_item(a)
    assert [n["name"] for n in ann.tree()] == ["Flour"], "removing a folder removes what is inside it"
    rec = ann.catalog()
    assert any(i.get("deleted") for i in rec["items"]), "tombstones stay so replicas can learn of the removal"
    ann.remove_item(e)
    assert ann.tree() == []
    assert ann.entries(flour) == []
    with pytest.raises(LibraryError):
        ann.remove_item(NOBODY)
    with pytest.raises(LibraryError, match="belongs to someone else|unknown"):
        ann.file(NOBODY)


def test_several_catalogs_and_follow_and_repin(ann):
    flour = kind(ann, "ingredient", "Flour")
    e = ann.add_entry({"lid": flour}, catalog="For review")
    assert sorted(c["name"] for c in ann.catalogs()) == ["For review"]
    ann.set_follow(e, True, catalog="For review")
    assert ann.tree("For review")[0]["follow"] is True
    ann.set_follow(e, False, catalog="For review")
    assert ann.tree("For review")[0]["follow"] is False
    d = ann.revise(flour)
    d.set(description="x")
    ann.save(d)
    v2 = ann.finalize(flour).vid
    ann.repin(e, v2, catalog="For review")
    assert ann.tree("For review")[0]["vid"] == v2
    other = kind(ann, "ingredient", "Rye")
    with pytest.raises(LibraryError, match="another lineage"):
        ann.repin(e, ann.heads(other)[0], catalog="For review")


# ---- annotations ----------------------------------------------------------------------------------------------------------


def test_annotations_follow_their_target_scope(ann):
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    v1 = ann.finalize(p).vid
    pkey = next(s["pkey"] for s in ann.store.get_version(v1)["body"]["steps"])
    t1 = ann.tag({"lid": p}, "favorite")
    r1 = ann.rate({"vid": v1}, "ease", 4)
    n1 = ann.note({"lid": p, "pkey": pkey}, "Use less salt")
    n2 = ann.note({"vid": v1, "pkey": pkey}, "This version only")
    d = ann.revise(p)
    d.step("Bake")["duration"] = 4000
    ann.save(d)
    v2 = ann.finalize(p).vid
    scopes = {a["id"]: a["scope"] for a in ann.attributes_for(v1)}
    assert scopes == {t1: "lineage", r1: "version", n1: "part-of-lineage", n2: "part-of-version"}
    assert {a["id"]: a["scope"] for a in ann.attributes_for(v2)} == {t1: "lineage", n1: "part-of-lineage"}
    assert [a["id"] for a in ann.tagged("favorite")] == [t1]
    ann.unannotate(t1)
    assert t1 not in {a["id"] for a in ann.attributes_for(v1)} and ann.tagged("favorite") == []
    with pytest.raises(LibraryError, match="no such annotation"):
        ann.unannotate(t1 + "x")


def test_annotations_are_owned_by_their_writer(ann):
    ben = user("ben", 2)
    flour = kind(ann, "ingredient", "Flour")
    ben.store.import_lines(ann.store.export_lines())
    ann.tag({"lid": flour}, "mine")
    ben.tag({"lid": flour}, "his")
    v = ann.heads(flour)[0]
    assert [a["value"] for a in ann.attributes_for(v)] == ["mine"]
    assert [a["value"] for a in ben.attributes_for(v)] == ["his"]
    assert not any(a["owner"] != ann.uid for a in ann.store.list_records("attribute"))


# ---- text ------------------------------------------------------------------------------------------------------------------


def test_text_round_trip_through_the_library(ann):
    kind(ann, "ingredient", "Flour")
    kind(ann, "equipment", "Pan")
    d = ann.parse_text("recipe: Toast\nslug: toast\ningredients:\n  flour = 100 g\nfood: Toast\n  qty: 1 portion\nstep: Bake\n  time: 5m\n  in: flour\n  out: Toast\n  with: pan\n")
    assert ann.slug_of(d.lid) == "recipe:toast" and d.problems() == []
    text = ann.render_text(d.lid, keys=True)
    assert "flour = 100 g ^" in text and "with: pan ^" in text
    edited = text.replace("time: 5m", "time: 7m")
    d2 = ann.edit_text(d.lid, edited)
    assert d2.step("Bake")["duration"] == 420 and d2.step("Bake")["pkey"] == d.step("Bake")["pkey"]
    assert ann.finalize(d.lid).versions
    text2 = ann.render_text(d.lid)
    assert "lid:" in text2 and "^" not in text2
    with pytest.raises(LibraryError, match="already exists"):
        ann.parse_text(text)
    other = ann.create("equipment", "Other")
    with pytest.raises(LibraryError, match="different lineage"):
        ann.edit_text(other.lid, text)
    with pytest.raises(LibraryError, match="cannot change"):
        ann.edit_text(d.lid, text.replace("recipe: Toast", "menu: Toast").replace("ingredients:\n  flour = 100 g ^", "ingredients:\n  flour = 100 g ^", 1))


def test_text_with_unknown_slugs(ann):
    with pytest.raises(Exception, match="unknown ingredient"):
        ann.parse_text("recipe: R\ningredients:\n  mystery = 1 each\n")
    d = ann.parse_text("recipe: R\ningredients:\n  mystery = 1 each\n", strict=False)
    food = next(f for f in d.body["foods"] if "ingredient" in f)
    assert food["ingredient"] == {"unresolved": "mystery", "hint": "ingredient:mystery"}
    assert not ann.plan_finalize(d.lid).ok


def test_finalize_module_functions_agree_with_the_library(ann):
    flour = kind(ann, "ingredient", "Flour")
    assert finalize.plan(ann, flour).items[0].lid == flour
    assert canonical_bytes(ann.store.get_version(ann.heads(flour)[0])["body"])
    assert isinstance(ann.revise(flour), Draft) and isinstance(ann, Library)


# ---- comparing, usage, media, offline sharing --------------------------------------------------------------------------------


def test_compare_versions_by_part(ann):
    from feed_me import diff

    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    p = pie(ann, flour, pan)
    v1 = ann.finalize(p).vid
    d = ann.revise(p)
    d.step("Bake")["duration"] = 4200
    d.set(description="Now with notes.", tags=["easy"])
    extra = d.add_food("Crumbs")
    flour_food = next(f["pkey"] for f in d.body["foods"] if "ingredient" in f)
    d.add_step("Crumble", duration=60, ins=[flour_food], outs=[extra])  # flour is now used twice: a partition appears
    d.remove_alloc("Bake", d.step("Bake")["equipment"][0]["akey"])
    ann.save(d)
    v2 = ann.finalize(p).vid
    c = ann.compare(v1, v2)
    assert c["fields"] == {"description": {"old": None, "new": "Now with notes."}, "tags": {"old": None, "new": ["easy"]}}
    bake = d.step("Bake")["pkey"]
    assert c["steps"]["changed"][bake]["duration"] == {"old": 3600, "new": 4200}
    assert c["steps"]["changed"][bake]["equipment"]["new"] is None
    assert sorted(s.get("name", "(partition)") for s in c["steps"]["added"]) == ["(partition)", "Crumble"]
    assert "Crumbs" in [f.get("name") for f in c["foods"]["added"]]
    assert "removed" not in c["steps"] and diff.diff(ann.view(v1).body, ann.view(v1).body) == {}
    lines = diff.summary(c)
    assert "added step Crumble" in lines and any(l.startswith("step") and "duration: 3600 -> 4200" in l for l in lines)
    d.remove("Crumble")
    d.remove("Crumbs")
    ann.save(d)
    v3 = ann.finalize(p).vid
    assert sorted(s.get("name", "(partition)") for s in ann.compare(v2, v3)["steps"]["removed"]) == ["(partition)", "Crumble"]


def test_where_a_kind_is_used(ann):
    flour, pan, rye = (kind(ann, t, n) for t, n in (("ingredient", "Flour"), ("equipment", "Pan"), ("ingredient", "Rye")))
    p = pie(ann, flour, pan)
    ann.finalize(p)
    assert ann.used_by(flour) == [p] and ann.used_by(pan) == [p] and ann.used_by(rye) == [] and ann.used_by(p) == []


def test_media_and_renaming_slugs(ann):
    flour = kind(ann, "ingredient", "Flour")
    m = ann.add_blob(b"\x89PNG...", "image/png")
    assert m["bid"].startswith("sha256:") and ann.add_blob(b"\x89PNG...", "image/png") == m
    d = ann.revise(flour)
    d.set(media=[{**m, "alt": "A bag of flour"}])
    ann.save(d)
    v2 = ann.finalize(flour).vid
    assert ann.store.blobs_of(v2) == [m["bid"]]
    ann.rename_slug("ingredient:flour", "ingredient:white-flour")
    assert ann.slug_of(flour) == "ingredient:white-flour" and ann.lid_for_slug("ingredient:flour") is None
    with pytest.raises(LibraryError, match="no slug"):
        ann.rename_slug("ingredient:flour", "ingredient:x")


def test_sharing_a_file_instead_of_through_a_hub(ann):
    ben = user("ben", 2)
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    flour_d = ann.revise(flour)
    flour_d.set(media=[{**ann.add_blob(b"pic", "image/png")}])
    ann.save(flour_d)
    ann.finalize(flour)
    p = pie(ann, flour, pan)
    v1 = ann.finalize(p).vid
    lines = ann.export_bundle([v1])
    assert [l["kind"] for l in lines] == ["blob", "version", "version", "version"]
    r = ben.import_bundle(lines, folder="From a file", follow=True)
    assert r.lineages == [p] and r.versions == 3 and len(r.entries) == 1 and r.mapped == 2
    assert ben.store.get_version(v1) == ann.store.get_version(v1) and ben.tree()[0]["children"][0]["follow"]
    assert sorted(ben.slugs()) == ["equipment:pan", "ingredient:flour", "recipe:pie"]
    again = ben.import_bundle(lines)
    assert again.versions == 0 and again.entries == []
    with pytest.raises(LibraryError, match="no versions"):
        ben.import_bundle([])
    with pytest.raises(LibraryError, match="does not hold"):
        ann.export_bundle(["sha256:" + "0" * 64])
    bad = [dict(lines[1], id="sha256:" + "0" * 64)]
    with pytest.raises(Exception, match="does not match the hash"):
        ben.import_bundle(bad)
