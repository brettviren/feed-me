"""Sharing between users through a hub: replicate, publish, grant, adopt, follow, advise."""

import copy

import pytest

from feed_me import contacts
from feed_me.canon import canonical_bytes
from feed_me.library import LibraryError
from feed_me.sharing import AccessDenied, SharingError
from feed_me.versions import make_version
from libs import hub as new_hub
from libs import kind, pie, user


class Trio:
    """Ann has a finalized pie (flour, pan) filed under Dessert/Baked; Ben and Cy have nothing; everything is replicated."""

    def __init__(self):
        self.hub = new_hub()
        self.ann, self.ben, self.cy = user("ann", 1), user("ben", 2), user("cy", 3)
        a = self.ann
        self.flour, self.pan = kind(a, "ingredient", "Flour"), kind(a, "equipment", "Pan")
        self.pie = pie(a, self.flour, self.pan)
        self.v1 = a.finalize(self.pie).vid
        a.file(self.pie, "Dessert/Baked")
        self.dessert = a.folder("Dessert")
        self.sync()
        us = (self.ann, self.ben, self.cy)  # everyone has met everyone and trusts them, so a grant takes effect at once
        for i, x in enumerate(us):
            for y in us[i + 1:]:
                contacts.form(self.hub.store, self.hub.env, x.uid, y.uid, "code")
        for x in us:
            for y in us:
                if x is not y:
                    contacts.set_trusted(self.hub.store, self.hub.env, x.uid, y.uid, True)

    def sync(self, *libs):
        for lib in libs or (self.ann, self.ben, self.cy):
            self.hub.replicate(lib)

    def revise_pie(self, **step):
        d = self.ann.revise(self.pie)
        d.step("Bake")["duration"] = step.get("duration", 4200)
        self.ann.save(d)
        return self.ann.finalize(self.pie).vid


@pytest.fixture
def t():
    return Trio()


# ---- replication: a user's own copies ---------------------------------------------------------------------------------


def test_replicating_copies_everything_and_only_the_owner_can_see_it(t):
    r = t.hub.replicate(t.ann)
    assert r["versions"] == 0 and r["rejected"] == [], "the first sync in the fixture already copied them (and a second adds nothing)"
    for lib in (t.ann,):
        assert {l["id"] for l in lib.store.export_lines() if l["kind"] == "version"} <= set(t.hub.store.versions(t.pie) + t.hub.store.versions(t.flour)
                                                                                           + t.hub.store.versions(t.pan))
    assert t.hub.can_read(t.ann.uid, t.v1)
    assert not t.hub.can_read(t.ben.uid, t.v1)
    assert t.hub.visible(t.ben.uid).all() == set()
    with pytest.raises(AccessDenied):
        t.hub.read(t.ben.uid, t.v1)
    with pytest.raises(AccessDenied):
        t.hub.bundle(t.ben.uid, [t.v1])


def test_new_devices_restore_everything_of_theirs(t):
    d = t.ann.draft(t.pie)
    d.set(description="work in progress")
    t.ann.save(d)
    t.ann.tag({"lid": t.pie}, "favorite")
    t.sync(t.ann)
    phone = user("ann-phone", 9)
    phone.uid = t.ann.uid
    phone.restore_from(t.hub)
    assert phone.store.heads(t.pie) == [t.v1] and phone.slugs() == t.ann.slugs()
    assert phone.draft(t.pie).body["description"] == "work in progress"
    assert [e["name"] for e in phone.tree()] == ["Dessert"] and phone.tagged("favorite")
    assert phone.classes() == t.ann.classes()
    assert phone.sync_state[t.pie] == t.ann.store.get_draft(t.pie)["stamp"]


def test_a_second_device_editing_the_same_draft_makes_a_conflict_copy(t):
    d = t.ann.revise(t.pie)
    d.set(description="laptop")
    t.ann.save(d)
    t.sync(t.ann)
    phone = user("phone", 9, start="2026-03-01T00:00:00Z")
    phone.uid = t.ann.uid
    phone.restore_from(t.hub)
    d = t.ann.draft(t.pie)
    d.set(description="laptop again")
    t.ann.save(d)
    t.sync(t.ann)
    d = phone.draft(t.pie)
    d.set(description="phone")
    phone.save(d)
    r = phone.replicate_to(t.hub)
    (c,) = r["conflicts"]
    assert c["lid"] == t.pie and c["kept"] == "this device", "the later stamp wins"
    assert t.hub.store.get_draft(t.pie)["body"]["description"] == "phone"
    copy_ = t.hub.store.get_draft(c["copy"])
    assert copy_["body"]["description"] == "laptop again" and copy_["body"]["name"] == "Pie (conflict)" and copy_["body"]["author"] == t.ann.uid
    t.ann.restore_from(t.hub)
    assert t.ann.slug_of(c["copy"]) == "recipe:pie-conflict" and t.ann.draft(c["copy"]) is not None


def test_a_stale_device_that_lost_does_not_overwrite(t):
    d = t.ann.revise(t.pie)
    d.set(description="first")
    t.ann.save(d)
    t.sync(t.ann)
    stale = user("stale", 9, start="2025-01-01T00:00:00Z")
    stale.uid = t.ann.uid
    stale.restore_from(t.hub)
    d = t.ann.draft(t.pie)
    d.set(description="newer on the laptop")
    t.ann.save(d)
    t.sync(t.ann)
    d = stale.draft(t.pie)
    d.set(description="old phone edit")
    stale.save(d)
    (c,) = stale.replicate_to(t.hub)["conflicts"]
    assert c["kept"] == "hub" and t.hub.store.get_draft(t.pie)["body"]["description"] == "newer on the laptop"
    assert t.hub.store.get_draft(c["copy"])["body"]["description"] == "old phone edit", "the loser is kept, not lost"


def test_drafts_never_replicate_down_a_generation(t):
    line = t.hub.store.get_draft(t.pie)
    newer = copy.deepcopy(line)
    newer["body"]["schema"] = 2
    t.hub.store.put_draft(newer)
    d = t.ann.draft(t.pie)
    d.set(description="old software")
    t.ann.save(d)
    r = t.hub.replicate(t.ann)
    assert r["conflicts"] == [] and t.hub.store.get_draft(t.pie)["body"]["schema"] == 2


def test_records_replace_unless_the_hubs_is_newer(t):
    t.ann.tag({"lid": t.pie}, "a")
    t.sync(t.ann)
    cat = t.ann.catalog()
    t.ann.store.put_record({**cat, "stamp": "2000-01-01T00:00:00Z-0001-old"})
    t.hub.replicate(t.ann)
    assert t.hub.store.get_record(cat["id"])["stamp"] == cat["stamp"], "an older copy does not replace the hub's"
    t.ann.store.put_record({**cat, "name": "Renamed", "stamp": "2099-01-01T00:00:00Z-0001-new"})
    t.hub.replicate(t.ann)
    assert t.hub.store.get_record(cat["id"])["name"] == "Renamed"


def test_the_hub_refuses_a_version_that_claims_someone_elses_lineage(t):
    forged = t.ann.store.get_version(t.v1)["body"].copy()
    forged.update(author=t.ben.uid, prev=[t.v1], description="I wrote this")
    line = make_version(forged)
    t.ben.store.put_version(line)  # Ben's own store has never heard of Ann's lineage, so it cannot object
    r = t.hub.replicate(t.ben)
    (bad,) = r["rejected"]
    assert bad["id"] == line["id"] and "lineage claim conflict" in bad["why"]
    assert t.hub.store.lineage(t.pie)["author"] == t.ann.uid and not t.hub.store.has_version(line["id"])


# ---- publishing and grants -----------------------------------------------------------------------------------------


def test_only_the_author_publishes_and_only_what_the_hub_has(t):
    assert t.hub.published(t.ann.uid) == []
    with pytest.raises(AccessDenied, match="only the author"):
        t.hub.publish(t.ben.uid, [t.v1])
    with pytest.raises(SharingError, match="replicate first"):
        t.hub.publish(t.ann.uid, ["sha256:" + "0" * 64])
    (row,) = t.hub.publish(t.ann.uid, [t.v1])
    assert row["vid"] == t.v1 and t.hub.published(t.ann.uid) == [t.v1]
    t.hub.publish(t.ann.uid, [t.v1])
    assert t.hub.published(t.ann.uid) == [t.v1]
    t.hub.withdraw(t.ann.uid, t.v1)
    assert t.hub.published(t.ann.uid) == []
    t.hub.publish(t.ann.uid, [t.v1])
    assert t.hub.published(t.ann.uid) == [t.v1], "publishing again undoes a withdrawal"
    with pytest.raises(SharingError, match="not published"):
        t.hub.withdraw(t.ann.uid, t.hub.store.versions(t.flour)[0])


def test_a_grant_shows_published_versions_and_what_they_depend_on(t):
    g = t.hub.grant(t.ann.uid, t.ben.uid, {"lineage": t.pie})
    assert t.hub.visible(t.ben.uid).all() == set(), "nothing is published yet"
    t.hub.publish(t.ann.uid, [t.v1])
    vis = t.hub.visible(t.ben.uid)
    flour_v, pan_v = t.ann.heads(t.flour)[0], t.ann.heads(t.pan)[0]
    assert vis.roots == {t.v1} and vis.versions == {t.v1, flour_v, pan_v}, "the closure rides along"
    assert t.hub.can_read(t.ben.uid, flour_v) and not t.hub.can_read(t.cy.uid, t.v1)
    assert t.hub.read(t.ben.uid, t.v1)["id"] == t.v1
    v2 = t.revise_pie()
    t.sync(t.ann)
    assert v2 not in t.hub.visible(t.ben.uid).all(), "a new version is private until published"
    t.hub.publish(t.ann.uid, [v2])
    assert v2 in t.hub.visible(t.ben.uid).roots
    t.hub.withdraw(t.ann.uid, v2)
    assert v2 not in t.hub.visible(t.ben.uid).all()
    t.hub.revoke(t.ann.uid, g["id"])
    assert t.hub.visible(t.ben.uid).all() == set()


def test_grant_rules(t):
    with pytest.raises(SharingError, match="not a user"):
        t.hub.grant(t.ann.uid, "00000000-0000-4000-8000-000000000001", {"lineage": t.pie})
    with pytest.raises(SharingError, match="reaches nothing of yours"):
        t.hub.grant(t.ben.uid, t.cy.uid, {"lineage": t.pie})
    g = t.hub.grant(t.ann.uid, t.ben.uid, {"lineage": t.pie})
    with pytest.raises(AccessDenied):
        t.hub.revoke(t.ben.uid, g["id"])
    assert [x["id"] for x in t.hub.grants(t.ann.uid)] == [g["id"]]
    t.hub.publish(t.ann.uid, [t.v1])
    t.hub.grant(t.ann.uid, "*", {"lineage": t.pie})
    assert t.v1 in t.hub.visible(t.cy.uid).roots and t.v1 in t.hub.visible(t.ben.uid).roots
    assert t.hub.visible(t.ann.uid).roots == set(), "grants to others are not grants to oneself"


def test_grants_by_folder_catalog_and_kinds(t):
    t.hub.publish(t.ann.uid, [t.v1])
    cat = t.ann.catalog()["id"]
    t.hub.grant(t.ann.uid, t.ben.uid, {"folder": t.ann.folder("Dessert/Baked")})
    t.hub.grant(t.ann.uid, t.cy.uid, {"kinds_of": {"catalog": cat}, "types": ["ingredient"]})
    t.sync(t.ann)
    assert t.hub.visible(t.ben.uid).roots == {t.v1}
    cy = t.hub.visible(t.cy.uid)
    assert cy.roots == {t.ann.heads(t.flour)[0]}, "Cy gets just the ingredient, not the recipe or the equipment"
    assert not t.hub.can_read(t.cy.uid, t.v1) and not t.hub.can_read(t.cy.uid, t.ann.heads(t.pan)[0])


def test_listing_what_is_shared(t):
    t.hub.publish(t.ann.uid, [t.v1])
    t.hub.grant(t.ann.uid, t.ben.uid, {"lineage": t.pie})
    v2 = t.revise_pie()
    t.sync(t.ann)
    t.hub.publish(t.ann.uid, [v2])
    (item,) = t.hub.listing(t.ben.uid)
    assert item["lid"] == t.pie and item["handle"] == "ann" and item["name"] == "Pie" and item["versions"] == [t.v1, v2] and item["latest"] == v2
    shared = t.ben.shared_with_me(t.hub)
    assert shared[0]["adopted"] is False and shared[0]["pinned"] == []


def test_follow_new_publishes_new_versions_when_the_author_syncs(t):
    t.hub.publish(t.ann.uid, [t.v1])
    t.hub.grant(t.ann.uid, t.ben.uid, {"lineage": t.pie}, follow_new=True)
    v2 = t.revise_pie()
    r = t.hub.replicate(t.ann)
    assert r["published"] == 1 and v2 in t.hub.visible(t.ben.uid).roots
    assert t.hub.replicate(t.ann)["published"] == 0, "once"
    t.hub.withdraw(t.ann.uid, v2)
    assert t.hub.replicate(t.ann)["published"] == 0, "a withdrawn version stays withdrawn until the author publishes it again"


# ---- adopting --------------------------------------------------------------------------------------------------------------


def share_pie(t, follow_new=False):
    t.hub.publish(t.ann.uid, [t.v1])
    return t.hub.grant(t.ann.uid, t.ben.uid, {"lineage": t.pie}, follow_new=follow_new)


def test_adopting_copies_the_closure_and_pins_the_entry(t):
    share_pie(t)
    r = t.ben.adopt(t.hub, {"lineage": t.pie}, folder="From Ann")
    assert r.lineages == [t.pie] and r.versions == 3 and len(r.entries) == 1
    assert t.ben.heads(t.pie) == [t.v1] and t.ben.store.get_version(t.v1) == t.ann.store.get_version(t.v1), "the very same bytes"
    (e,) = t.ben.entries(t.pie)
    assert e["target"] == {"lid": t.pie, "vid": t.v1} and not e.get("follow")
    assert t.ben.tree()[0]["name"] == "From Ann" and t.ben.tree()[0]["children"][0]["state"] == "adopted"
    assert sorted(r.aliases.values()) == ["equipment:pan", "ingredient:flour", "recipe:pie"]
    assert t.ben.slug_of(t.pie) == "recipe:pie"
    assert t.ben.store.check_integrity() == []
    assert t.ben.draft(t.pie) is None and t.ben.info(t.pie)["mine"] is False
    with pytest.raises(LibraryError, match="belongs to someone else"):
        t.ben.revise(t.pie)


def test_adopting_twice_changes_nothing(t):
    share_pie(t)
    t.ben.adopt(t.hub, {"lineage": t.pie})
    before = t.ben.store.export_lines()
    r = t.ben.adopt(t.hub, {"lineage": t.pie})
    assert r.entries == [] and r.versions == 0 and t.ben.store.export_lines() == before


def test_adopted_slugs_get_suffixes_when_the_name_is_taken(t):
    mine = kind(t.ben, "ingredient", "Flour")
    my_pie = pie(t.ben, mine, kind(t.ben, "equipment", "Pan"), slug="pie")
    t.ben.finalize(my_pie)
    share_pie(t)
    r = t.ben.adopt(t.hub, {"lineage": t.pie})
    assert t.ben.slug_of(my_pie) == "recipe:pie" and t.ben.slug_of(t.pie) == "recipe:pie-2"
    assert r.aliases[t.ann.heads(t.flour) and t.flour] == "ingredient:flour-2"
    assert "equipment:pan-2" in r.aliases.values()


def test_adopting_maps_equivalent_kinds_into_one_class(t):
    mine = kind(t.ben, "ingredient", "flours")
    share_pie(t)
    r = t.ben.adopt(t.hub, {"lineage": t.pie})
    theirs = t.ann.heads(t.flour)[0]
    assert t.ben.resolve(theirs) == theirs or t.ben.resolve(theirs) == t.ben.heads(mine)[0]
    assert t.ben.resolve(theirs) == t.ben.resolve(t.ben.heads(mine)[0]), "'flours' and 'Flour' are the same ingredient"
    assert r.mapped == 2, 'the new flour and pan got rows'
    assert t.ben.classes()[t.ben.resolve(theirs)] == sorted([theirs, t.ben.heads(mine)[0]])


def test_nothing_is_adopted_that_is_not_visible(t):
    with pytest.raises(LibraryError, match="nothing visible"):
        t.ben.adopt(t.hub, {"lineage": t.pie})
    t.hub.grant(t.ann.uid, t.ben.uid, {"lineage": t.pie})
    with pytest.raises(LibraryError, match="nothing visible"):
        t.ben.adopt(t.hub, {"lineage": t.pie}), "granted but not published"
    with pytest.raises(LibraryError, match="unknown"):
        t.ben.adopt(t.hub, {"folder": t.ben.env.uuid()})


def test_adopting_a_folder_recreates_its_structure(t):
    other = kind(t.ann, "ingredient", "Rye")
    t.ann.file(other, "Dessert")
    t.sync(t.ann)
    t.hub.publish(t.ann.uid, [t.v1, t.ann.heads(other)[0]])
    t.hub.grant(t.ann.uid, t.ben.uid, {"folder": t.dessert})
    r = t.ben.adopt(t.hub, {"folder": t.dessert}, folder="Ann/Desserts", follow=True)
    assert len(r.entries) == 2
    ann_node = t.ben.tree()[0]
    assert ann_node["name"] == "Ann" and ann_node["children"][0]["name"] == "Desserts"
    desserts = ann_node["children"][0]["children"]
    assert [(c["kind"], c["name"]) for c in desserts] == [("folder", "Baked"), ("entry", "Rye")]
    assert desserts[0]["children"][0]["name"] == "Pie" and all(c["follow"] for c in desserts[1:] + desserts[0]["children"])


def test_adopting_a_catalog_and_just_the_kinds(t):
    t.hub.publish(t.ann.uid, [t.v1])
    t.hub.grant(t.ann.uid, t.ben.uid, {"catalog": t.ann.catalog()["id"]})
    r = t.ben.adopt(t.hub, {"catalog": t.ann.catalog()["id"]})
    assert r.lineages == [t.pie]
    t.hub.grant(t.ann.uid, t.cy.uid, {"kinds_of": {"lineage": t.pie}, "types": ["ingredient", "equipment"]})
    r = t.cy.adopt(t.hub, {"kinds_of": {"lineage": t.pie}, "types": ["ingredient", "equipment"]}, folder="Pantry")
    assert sorted(r.lineages) == sorted([t.flour, t.pan]) and t.cy.store.lineage(t.pie) is None
    assert [c["name"] for c in t.cy.tree()[0]["children"]] == ["Flour", "Pan"]
    r2 = user("dee", 4)
    t.hub.replicate(r2)
    contacts.form(t.hub.store, t.hub.env, t.ann.uid, r2.uid, "code")
    contacts.set_trusted(t.hub.store, t.hub.env, r2.uid, t.ann.uid, True)
    t.hub.grant(t.ann.uid, r2.uid, {"lineage": t.pie})
    only_deps = r2.adopt(t.hub, {"lineage": t.pie}, entries=False)
    assert only_deps.entries == [] and r2.tree() == [] and r2.store.has_version(t.v1)


def test_revoking_does_not_take_back_what_was_adopted(t):
    g = share_pie(t)
    t.ben.adopt(t.hub, {"lineage": t.pie})
    t.hub.revoke(t.ann.uid, g["id"])
    assert t.hub.visible(t.ben.uid).roots == set()
    assert t.ben.store.has_version(t.v1) and t.ben.entries(t.pie)
    f = t.ben.fork(t.pie, name="Ben's pie")
    assert t.ben.finalize(f.lid).versions, "a fork of an adopted recipe still finalizes: its pins are in Ben's library"
    t.ben.replicate_to(t.hub)
    assert t.hub.can_read(t.ben.uid, t.v1), "what Ben holds is his, at the hub too"
    assert not t.hub.can_read(t.cy.uid, t.v1)


def test_what_a_user_holds_stays_readable_to_them_at_the_hub(t):
    g = share_pie(t)
    t.ben.adopt(t.hub, {"lineage": t.pie})
    t.sync(t.ben)  # the hub now sees Ben's catalog pin
    t.hub.revoke(t.ann.uid, g["id"])
    assert t.hub.can_read(t.ben.uid, t.v1) and t.v1 in t.hub.holdings(t.ben.uid)
    assert not t.hub.can_read(t.cy.uid, t.v1) and t.v1 not in t.hub.holdings(t.cy.uid)


# ---- updates -----------------------------------------------------------------------------------------------------------------


def test_followed_entries_report_newer_versions_and_can_move(t):
    share_pie(t, follow_new=True)
    t.ben.adopt(t.hub, {"lineage": t.pie}, follow=True)
    assert t.ben.updates(t.hub) == []
    v2 = t.revise_pie()
    t.hub.replicate(t.ann)
    (u,) = t.ben.updates(t.hub)
    assert u["lid"] == t.pie and u["pinned"] == t.v1 and u["newer"] == [v2] and u["latest"] == v2
    got = t.ben.accept_update(t.hub, u["eid"])
    assert got == v2 and t.ben.store.has_version(v2) and t.ben.entries(t.pie)[0]["target"]["vid"] == v2
    assert t.ben.updates(t.hub) == []
    assert t.ben.store.has_version(t.v1), "the old version stays"


def test_unfollowed_entries_are_not_reported_unless_asked(t):
    share_pie(t, follow_new=True)
    t.ben.adopt(t.hub, {"lineage": t.pie})
    t.revise_pie()
    t.hub.replicate(t.ann)
    assert t.ben.updates(t.hub) == []
    (u,) = t.ben.updates(t.hub, only_followed=False)
    t.ben.set_follow(u["eid"], True)
    assert len(t.ben.updates(t.hub)) == 1


def test_updates_ignore_my_own_lineages_and_what_i_cannot_see(t):
    share_pie(t)
    t.ben.adopt(t.hub, {"lineage": t.pie}, follow=True)
    v2 = t.revise_pie()
    t.hub.replicate(t.ann)
    assert t.ben.updates(t.hub) == [], "v2 is not published, so not visible"
    with pytest.raises(LibraryError, match="no such newer version"):
        eid = t.ben.entries(t.pie)[0]["eid"]
        t.ben.accept_update(t.hub, eid)
    t.hub.publish(t.ann.uid, [v2])
    eid = t.ben.entries(t.pie)[0]["eid"]
    with pytest.raises(LibraryError, match="no such newer version"):
        t.ben.accept_update(t.hub, eid, "sha256:" + "0" * 64)
    with pytest.raises(LibraryError, match="not an adopted entry"):
        t.ben.accept_update(t.hub, t.ben.env.uuid())
    mine = kind(t.ben, "ingredient", "Rye")
    e = t.ben.file(mine)
    t.ben.set_follow(e, True)
    assert all(u["lid"] != mine for u in t.ben.updates(t.hub))


# ---- advisories, privacy ---------------------------------------------------------------------------------------------------


def test_advisories_reach_the_people_who_hold_the_version(t):
    share_pie(t)
    t.ben.adopt(t.hub, {"lineage": t.pie})
    with pytest.raises(AccessDenied):
        t.hub.advise(t.ben.uid, t.v1, "unsafe", "I disagree")
    a = t.hub.advise(t.ann.uid, t.v1, "unsafe", "Undercooked at the stated time.")
    assert t.ben.advisories(t.v1) == []
    got = t.ben.pull_advisories(t.hub)
    assert [x["id"] for x in got] == [a["id"]] and [x["advice"] for x in t.ben.advisories(t.v1)] == ["unsafe"]
    assert t.cy.pull_advisories(t.hub) == [], "Cy holds nothing it is about"
    assert t.hub.advisories(t.cy.uid, [t.v1]) == []
    b = t.hub.advise(t.ann.uid, t.v1, "superseded", "Fixed.", by="sha256:" + "1" * 64)
    assert {x["id"] for x in t.ben.pull_advisories(t.hub)} == {a["id"], b["id"]}


def test_what_a_user_writes_about_content_stays_theirs(t):
    share_pie(t)
    t.ben.adopt(t.hub, {"lineage": t.pie})
    t.ben.rate({"lid": t.pie}, "enjoyment", 2)
    t.ben.note({"vid": t.v1}, "too sweet")
    t.ann.rate({"lid": t.pie}, "enjoyment", 5)
    t.sync()
    owners = sorted(a["owner"] for a in t.hub.store.list_records("attribute"))
    assert owners == sorted([t.ben.uid, t.ben.uid, t.ann.uid])
    assert all(a["owner"] != t.ann.uid for a in t.ben.store.list_records("attribute"))
    assert all(a["owner"] != t.ben.uid for a in t.ann.store.list_records("attribute"))
    assert [a["value"] for a in t.ann.attributes_for(t.v1)] == [{"dim": "enjoyment", "score": 5}]
    assert len(t.ben.attributes_for(t.v1)) == 2
    t.ann.restore_from(t.hub)
    assert len(t.ann.attributes_for(t.v1)) == 1, "restoring brings back my own annotations, not other people's"
    assert canonical_bytes({"x": 1})