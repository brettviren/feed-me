"""Kitchens as first-class contexts (docs/design/kitchens.md): membership, roles, per-item merge, visibility, sync, equivalence."""

import pytest

from feed_me import contacts, kitchens, reconcile
from feed_me.auth import AuthError
from feed_me.library import Library
from feed_me.sharing import AccessDenied, SharingError
from feed_me.store import Store
from libs import clocked, kind
from net import Net


def library_for(net, who, seed=None):
    env, _ = clocked(seed or int(who.uid[:4], 16))
    lib = Library(Store(), who.uid, env)
    lib.ensure_user(who.handle)
    return lib


class House:
    """Ann owns Home (an oven and flour pinned).  Ben is a guest, Cy a cook, Dee an outsider.  Everyone has an account and a library."""

    def __init__(self):
        self.net = n = Net()
        self.ann, self.ben, self.cy, self.dee = (n.person(h) for h in ("ann", "ben", "cy", "dee"))
        self.alib = library_for(n, self.ann)
        self.flour, self.oven = kind(self.alib, "ingredient", "Flour"), kind(self.alib, "equipment", "Oven")
        n.hub.replicate(self.alib, actor=self.ann.uid)
        pin = lambda lid: {"lid": lid, "vid": self.alib.heads(lid)[0]}  # noqa: E731
        self.k = k = n.hub.create_kitchen(self.ann.uid, "Home")
        self.kid = k["id"]
        rec = self.edit(self.ann, equipment=[self.item(equipment=pin(self.oven), count=1)],
                        supply=[self.item(ingredient=pin(self.flour), qty={"v": "2", "u": "kg"})])
        assert rec.applied == 2
        for who, role in ((self.ben, "guest"), (self.cy, "cook")):
            self.join(who, role)

    # -- helpers
    def item(self, **fields):
        return {"eid": self.net.env.uuid(), "stamp": self.net.env.stamp(), **fields}

    def stamp(self):
        return self.net.env.stamp()

    def edit(self, who, **changes):
        """``who`` sends their copy of Home with ``changes`` (collections replace the listed items; ``fields`` change the record)."""
        cur = self.net.store.get_record(self.kid)
        rec = {**cur, "stamp": self.stamp()}
        for coll, items in changes.items():
            if coll == "fields":
                rec.update(items)
            else:
                rec[coll] = list({i["eid"]: i for i in [*cur.get(coll, []), *items]}.values())
        return kitchens.merge(self.net.store, self.net.env, self.net.auth.uids_of(who.uid), rec)

    def join(self, who, role, until=None, issuer=None):
        issuer = issuer or self.ann
        inv = self.net.auth.create_invite(issuer.p, "kitchen", kitchen=self.kid, role=role, until=until)
        self.net.auth.redeem(who.p, inv.code, handle=issuer.handle)
        (a,) = [a for a in self.net.auth.approvals(issuer.p) if a["requester"] == who.uid]
        return self.net.auth.decide(issuer.p, a["id"], True)

    def role(self, who):
        return kitchens.role_of(kitchens.kitchen(self.net.store, self.kid), self.net.auth.uids_of(who.uid), self.net.env.now())

    def new_list(self, who, **fields):
        rec = {"kind": "record", "type": "shopping_list", "id": self.net.env.uuid(), "owner": who.uid, "created": self.net.env.now(),
               "stamp": self.stamp(), "name": "Groceries", "kitchen": self.kid, **fields}
        rep = kitchens.merge(self.net.store, self.net.env, {who.uid}, rec)
        return rec, rep

    def send(self, who, rec, **changes):
        cur = self.net.store.get_record(rec["id"])
        new = {**cur, "stamp": self.stamp(), **changes}
        return kitchens.merge(self.net.store, self.net.env, self.net.auth.uids_of(who.uid), new)

    def new_session(self, who, **fields):
        recipe = self.alib.heads(self.flour)[0]
        rec = {"kind": "record", "type": "session", "id": self.net.env.uuid(), "owner": who.uid, "created": self.net.env.now(),
               "stamp": self.stamp(), "of": {"lid": self.flour, "vid": recipe}, "kitchen": self.kid, "state": "active", **fields}
        return rec, kitchens.merge(self.net.store, self.net.env, {who.uid}, rec)


@pytest.fixture
def h():
    return House()


# ---- joining, roles and the end of a membership ------------------------------------------------------------------------------


def test_a_kitchen_starts_with_its_creator_as_the_only_owner(h):
    assert h.role(h.ann) == "owner" and h.role(h.ben) == "guest" and h.role(h.cy) == "cook" and h.role(h.dee) is None
    assert [m["role"] for m in h.net.hub.kitchen_members(h.ann.uid, h.kid)] == ["owner", "guest", "cook"]
    assert h.net.hub.kitchen_members(h.ben.uid, h.kid)[1]["handle"] == "ben", "any member may see who is in the kitchen"
    with pytest.raises(AccessDenied):
        h.net.hub.kitchen_members(h.dee.uid, h.kid)
    assert [k["id"] for k in h.net.hub.kitchens(h.ben.uid)] == [h.kid] and h.net.hub.kitchens(h.dee.uid) == []


def test_joining_makes_a_contact_with_the_inviter_and_tells_both(h):
    assert contacts.are_contacts(h.net.store, h.ann.uid, h.ben.uid)
    assert not contacts.are_contacts(h.net.store, h.ben.uid, h.cy.uid), "membership does not connect the members to each other"
    for who in (h.ann, h.ben):
        assert "member-added" in [n["kind"] for n in h.net.auth.notices(who.p)]


def test_only_an_owner_of_the_kitchen_may_invite_to_it(h):
    for who in (h.ben, h.cy, h.dee):
        with pytest.raises(AuthError, match="only an owner"):
            h.net.auth.create_invite(who.p, "kitchen", kitchen=h.kid, role="guest")


def test_joining_a_kitchen_you_are_in_is_refused(h):
    inv = h.net.auth.create_invite(h.ann.p, "kitchen", kitchen=h.kid, role="cook")
    with pytest.raises(AuthError, match="already a member"):
        h.net.auth.redeem(h.ben.p, inv.code, handle="ann")


def test_the_owner_role_needs_a_contact_verified_in_person():
    h = House()
    inv = h.net.auth.create_invite(h.ann.p, "kitchen", kitchen=h.kid, role="owner")
    h.net.auth.redeem(h.dee.p, inv.code, handle="ann")
    (a,) = [a for a in h.net.auth.approvals(h.ann.p) if a["requester"] == h.dee.uid]
    with pytest.raises(AuthError) as e:
        h.net.auth.decide(h.ann.p, a["id"], True)
    assert e.value.reason == "verification" and h.role(h.dee) is None, "nothing happened, and the question is still open"
    contacts.scan(h.net.store, h.net.env, h.ann.uid, h.dee.uid)
    contacts.scan(h.net.store, h.net.env, h.dee.uid, h.ann.uid)
    h.net.auth.decide(h.ann.p, a["id"], True)
    assert h.role(h.dee) == "owner"


def test_any_owner_may_decide_a_join_not_only_the_inviter():
    h = House()
    contacts.scan(h.net.store, h.net.env, h.ann.uid, h.cy.uid)
    contacts.scan(h.net.store, h.net.env, h.cy.uid, h.ann.uid)
    h.net.hub.set_member(h.ann.uid, h.kid, h.cy.uid, role="owner")
    inv = h.net.auth.create_invite(h.ann.p, "kitchen", kitchen=h.kid, role="guest")
    h.net.auth.redeem(h.dee.p, inv.code, handle="ann")
    (a,) = h.net.auth.approvals(h.cy.p)
    assert a["requester"] == h.dee.uid
    h.net.auth.decide(h.cy.p, a["id"], True)
    assert h.role(h.dee) == "guest"
    assert h.net.auth.approvals(h.ben.p) == [], "a guest decides nothing"


def test_a_membership_ends_on_its_own_and_an_owner_can_extend_it():
    h = House()
    h.join(h.dee, "guest", until=h.net.env.offset(3 * 86400))
    assert h.role(h.dee) == "guest"
    assert h.net.hub.kitchen_lines(h.dee.uid, h.kid)
    h.net.clock.advance(4 * 86400)
    assert h.role(h.dee) is None and h.net.hub.kitchens(h.dee.uid) == []
    with pytest.raises(AccessDenied):
        h.net.hub.kitchen_lines(h.dee.uid, h.kid)
    assert h.net.hub.restore(h.dee.uid) == [l for l in h.net.hub.restore(h.dee.uid) if l.get("id") != h.kid], "its records are no longer served"
    h.net.hub.set_member(h.ann.uid, h.kid, h.dee.uid, until=h.net.env.offset(86400))
    assert h.role(h.dee) == "guest", "extended"
    h.net.hub.set_member(h.ann.uid, h.kid, h.dee.uid, until=None)
    h.net.clock.advance(400 * 86400)
    assert h.role(h.dee) == "guest", "no end date"


def test_owners_change_roles_and_the_last_owner_stays(h):
    with pytest.raises(kitchens.KitchenError, match="only an owner"):
        h.net.hub.set_member(h.cy.uid, h.kid, h.ben.uid, role="cook")
    h.net.hub.set_member(h.ann.uid, h.kid, h.ben.uid, role="cook")
    assert h.role(h.ben) == "cook"
    with pytest.raises(kitchens.KitchenError, match="verified"):
        h.net.hub.set_member(h.ann.uid, h.kid, h.ben.uid, role="owner")
    with pytest.raises(kitchens.KitchenError, match="at least one owner"):
        h.net.hub.set_member(h.ann.uid, h.kid, h.ann.uid, role="cook")
    with pytest.raises(kitchens.KitchenError, match="at least one owner"):
        h.net.hub.remove_member(h.ann.uid, h.kid, h.ann.uid)


def test_a_member_may_leave_an_owner_may_remove_and_the_removed_is_told(h):
    h.net.hub.remove_member(h.ben.uid, h.kid, h.ben.uid)
    assert h.role(h.ben) is None and "access-ended" in [n["kind"] for n in h.net.auth.notices(h.ben.p)]
    with pytest.raises(kitchens.KitchenError, match="only an owner"):
        h.net.hub.remove_member(h.cy.uid, h.kid, h.ann.uid)
    h.net.hub.remove_member(h.ann.uid, h.kid, h.cy.uid)
    assert h.role(h.cy) is None
    items = {m["uid"]: m for m in h.net.store.get_record(h.kid)["members"]}
    assert items[h.ben.uid]["deleted"] and items[h.cy.uid]["deleted"], "who was a member stays on record"


# ---- who may write what: the per-item merge ------------------------------------------------------------------------------------


@pytest.mark.parametrize("who,coll,allowed", [
    ("ann", "equipment", True), ("cy", "equipment", True), ("ben", "equipment", False), ("dee", "equipment", False),
    ("ann", "supply", True), ("cy", "supply", True), ("ben", "supply", False), ("dee", "supply", False),
])
def test_equipment_and_supply_are_written_by_owners_and_cooks(h, who, coll, allowed):
    pin = {"lid": h.flour if coll == "supply" else h.oven, "vid": h.alib.heads(h.flour if coll == "supply" else h.oven)[0]}
    extra = h.item(**({"ingredient": pin, "qty": {"v": "1", "u": "kg"}} if coll == "supply" else {"equipment": pin, "count": 2}))
    rep = h.edit(getattr(h, who), **{coll: [extra]})
    assert (rep.applied == 1) is allowed
    assert bool(rep.rejected) is not allowed
    assert (extra["eid"] in {i["eid"] for i in h.net.store.get_record(h.kid)[coll]}) is allowed


def test_only_an_owner_renames_the_kitchen(h):
    assert h.edit(h.cy, fields={"name": "Cy's"}).rejected and h.net.store.get_record(h.kid)["name"] == "Home"
    assert h.edit(h.ann, fields={"name": "Ann's home"}).applied == 1


def test_people_are_added_by_invitation_not_by_writing_a_member_item(h):
    rep = h.edit(h.ann, members=[h.item(uid=h.dee.uid, role="owner")])
    assert rep.applied == 0 and "invitation" in rep.rejected[0]["why"] and h.role(h.dee) is None
    assert h.edit(h.cy, members=[{**h.net.store.get_record(h.kid)["members"][0], "role": "guest", "stamp": h.stamp()}]).rejected


def test_a_member_may_leave_by_tombstoning_their_own_item_but_the_last_owner_may_not(h):
    mine = next(m for m in h.net.store.get_record(h.kid)["members"] if m["uid"] == h.ben.uid)
    rep = h.edit(h.ben, members=[{**mine, "deleted": True, "stamp": h.stamp()}])
    assert rep.applied == 1 and h.role(h.ben) is None
    owner = next(m for m in h.net.store.get_record(h.kid)["members"] if m["uid"] == h.ann.uid)
    rep = h.edit(h.ann, members=[{**owner, "deleted": True, "stamp": h.stamp()}])
    assert h.role(h.ann) == "owner" and any("at least one owner" in r["why"] for r in rep.rejected)


def test_a_newer_write_wins_per_item_and_an_older_one_is_ignored(h):
    eq = h.net.store.get_record(h.kid)["equipment"][0]
    newer = {**eq, "count": 3, "stamp": h.stamp()}
    older = {**eq, "count": 9, "stamp": eq["stamp"]}
    assert h.edit(h.cy, equipment=[newer]).applied == 1
    assert h.edit(h.ann, equipment=[older]).applied == 0
    assert h.net.store.get_record(h.kid)["equipment"][0]["count"] == 3
    gone = {**newer, "deleted": True, "stamp": newer["stamp"]}
    assert h.edit(h.ann, equipment=[gone]).applied == 1, "a tombstone beats a write with the same stamp"


def test_a_guest_can_add_and_tick_list_items_but_not_change_the_list(h):
    lst, rep = h.new_list(h.ann)
    assert rep.created
    flour = {"lid": h.flour, "vid": h.alib.heads(h.flour)[0]}
    item = h.item(ingredient=flour, qty={"v": "1", "u": "kg"}, manual=True)
    cur = h.net.store.get_record(lst["id"])
    assert h.send(h.ben, lst, items=[item]).applied == 1
    ticked = {**item, "stamp": h.stamp(), "checked": {"by": h.ben.uid, "at": h.net.env.now()}}
    assert h.send(h.ben, lst, items=[ticked]).applied == 1
    forged = {**item, "stamp": h.stamp(), "checked": {"by": h.cy.uid, "at": h.net.env.now()}}
    rep = h.send(h.ben, lst, items=[forged])
    assert rep.applied == 0 and "ticking" in rep.rejected[0]["why"]
    assert h.send(h.ben, lst, name="Ben's").rejected, "a guest does not rename someone else's list"
    assert h.send(h.cy, lst, name="Cooks' list").applied == 1, "a cook does"
    assert h.net.store.get_record(lst["id"])["name"] == "Cooks' list" and cur["owner"] == h.ann.uid


def test_a_guest_owns_and_edits_the_lists_they_make_for_the_kitchen(h):
    lst, rep = h.new_list(h.ben, name="Ben's shopping")
    assert rep.created and h.send(h.ben, lst, name="Ben's weekly").applied == 1
    assert [x["id"] for x in h.net.store.list_records("shopping_list")] == [lst["id"]]


def test_a_list_for_a_kitchen_you_are_not_in_is_refused_and_a_list_may_not_move_kitchens(h):
    lst, rep = h.new_list(h.dee)
    assert not rep.created and "not a member" in rep.rejected[0]["why"]
    mine, _ = h.new_list(h.ann)
    other = h.net.hub.create_kitchen(h.ann.uid, "Cabin")
    rep = h.send(h.ann, mine, kitchen=other["id"])
    assert rep.rejected and h.net.store.get_record(mine["id"])["kitchen"] == h.kid


def test_a_list_with_no_kitchen_is_private_to_its_owner(h):
    rec = {"kind": "record", "type": "shopping_list", "id": h.net.env.uuid(), "owner": h.ann.uid, "created": h.net.env.now(),
           "stamp": h.stamp(), "name": "Mine"}
    assert kitchens.merge(h.net.store, h.net.env, {h.ann.uid}, rec).created
    assert kitchens.may_read(h.net.store, {h.ann.uid}, rec, h.net.env.now())
    assert not kitchens.may_read(h.net.store, {h.cy.uid}, rec, h.net.env.now())
    assert h.send(h.cy, rec, name="Hijacked").rejected
    assert kitchens.merge(h.net.store, h.net.env, {h.cy.uid}, {**rec, "owner": h.cy.uid, "stamp": h.stamp()}).rejected, "an ID is one record's"


def test_sessions_belong_to_their_creator_and_the_people_they_name(h):
    s, rep = h.new_session(h.ben, state="planned")
    assert rep.created
    now = h.net.env.now()
    assert kitchens.may_read(h.net.store, {h.ben.uid}, s, now) and not kitchens.may_read(h.net.store, {h.cy.uid}, s, now), "members do not see each other's sessions"
    assert h.send(h.ben, s, participants=[h.cy.uid]).applied == 1
    assert kitchens.may_read(h.net.store, {h.cy.uid}, h.net.store.get_record(s["id"]), now)
    ev = h.item(step="22222224", kind="start", at=now, by=h.cy.uid)
    assert h.send(h.cy, s, events=[ev]).applied == 1
    forged = h.item(step="22222224", kind="done", at=now, by=h.ben.uid)
    rep = h.send(h.cy, s, events=[forged])
    assert rep.applied == 0 and "author" in rep.rejected[0]["why"]
    assert h.send(h.cy, s, state="finished").rejected, "only the creator changes the session itself"
    assert h.send(h.ann, s, events=[h.item(step="22222224", kind="skip", at=now, by=h.ann.uid)]).rejected, "an owner of the kitchen is not a participant"


def test_participants_must_be_active_members(h):
    s, _ = h.new_session(h.ben)
    rep = h.send(h.ben, s, participants=[h.dee.uid])
    assert rep.rejected and "active members" in rep.rejected[0]["why"]
    bad, rep2 = h.new_session(h.ben, participants=[h.dee.uid])
    assert not rep2.created


def test_a_creator_keeps_reading_their_own_records_after_leaving_but_cannot_write(h):
    lst, _ = h.new_list(h.ben)
    s, _ = h.new_session(h.ben)
    h.net.hub.remove_member(h.ben.uid, h.kid, h.ben.uid)
    now = h.net.env.now()
    assert kitchens.may_read(h.net.store, {h.ben.uid}, h.net.store.get_record(lst["id"]), now)
    assert not kitchens.may_read(h.net.store, {h.ben.uid}, h.net.store.get_record(h.kid), now)
    assert h.send(h.ben, lst, name="After leaving").rejected and h.send(h.ben, s, state="abandoned").rejected
    assert any(r["id"] == lst["id"] for r in h.net.hub.restore(h.ben.uid))
    assert not any(r.get("id") == h.kid for r in h.net.hub.restore(h.ben.uid))
    assert h.net.store.get_record(lst["id"])["name"] == "Groceries", "the refused write changed nothing"


# ---- what a member can read ----------------------------------------------------------------------------------------------------


def test_members_read_what_the_kitchen_pins_and_nothing_else_of_the_owner(h):
    ann_recipe_lib = h.alib
    secret = kind(ann_recipe_lib, "ingredient", "Secret spice")
    h.net.hub.replicate(ann_recipe_lib, actor=h.ann.uid)
    oven_v, flour_v, spice_v = (ann_recipe_lib.heads(x)[0] for x in (h.oven, h.flour, secret))
    for who in (h.ben, h.cy):
        assert h.net.hub.can_read(who.uid, oven_v) and h.net.hub.can_read(who.uid, flour_v)
        assert not h.net.hub.can_read(who.uid, spice_v), "membership is not access to the owner's library"
    assert not h.net.hub.can_read(h.dee.uid, oven_v)


def test_a_participant_reads_the_sessions_recipe_only_while_it_runs(h):
    recipe_vid = h.alib.heads(h.flour)[0]
    rare_lid = kind(h.alib, "ingredient", "Rare saffron")
    rare = h.alib.heads(rare_lid)[0]
    h.net.hub.replicate(h.alib, actor=h.ann.uid)
    rec = {"kind": "record", "type": "session", "id": h.net.env.uuid(), "owner": h.ann.uid, "created": h.net.env.now(), "stamp": h.stamp(),
           "of": {"lid": rare_lid, "vid": rare}, "kitchen": h.kid, "state": "planned", "participants": [h.ben.uid]}
    assert kitchens.merge(h.net.store, h.net.env, {h.ann.uid}, rec).created
    assert h.net.hub.can_read(h.ben.uid, rare) and not h.net.hub.can_read(h.cy.uid, rare) and recipe_vid
    h.send(h.ann, rec, state="finished")
    assert not h.net.hub.can_read(h.ben.uid, rare), "it was a window onto the recipe for the session, nothing more"


def test_a_kitchen_subscription_carries_what_a_device_needs(h):
    lst, _ = h.new_list(h.ann)
    private, _ = h.new_session(h.ann)
    lines = h.net.hub.kitchen_lines(h.ben.uid, h.kid)
    kinds = [(l["kind"], l.get("type")) for l in lines]
    assert ("record", "kitchen") in kinds and ("record", "shopping_list") in kinds
    assert not any(l.get("id") == private["id"] for l in lines), "Ann's session is not Ben's to see"
    vids = {l["id"] for l in lines if l["kind"] == "version"}
    assert {h.alib.heads(h.oven)[0], h.alib.heads(h.flour)[0]} <= vids
    assert kinds.index(("record", "kitchen")) > max(i for i, (k, _t) in enumerate(kinds) if k == "version"), "versions first, so pins resolve"
    with pytest.raises(AccessDenied):
        h.net.hub.kitchen_lines(h.dee.uid, h.kid)


def test_restore_gives_each_kitchen_its_own_subscription(h):
    other = h.net.hub.create_kitchen(h.ben.uid, "Ben's")
    both = {l["id"] for l in h.net.hub.restore(h.ben.uid) if l["kind"] == "record" and l["type"] == "kitchen"}
    assert both == {h.kid, other["id"]}, "his own and the one he is a guest in"
    only_mine = {l["id"] for l in h.net.hub.restore(h.ben.uid, kitchen_ids=[other["id"]]) if l["kind"] == "record" and l["type"] == "kitchen"}
    assert only_mine == {other["id"]}, "a visitor can drop the friend's kitchen without touching their own"
    assert not [l for l in h.net.hub.restore(h.ben.uid, kitchen_ids=[]) if l.get("id") == h.kid]


# ---- kitchen-scope equivalence -------------------------------------------------------------------------------------------------


def test_a_kitchen_matches_your_things_to_its_own_and_its_table_wins(h):
    blib = library_for(h.net, h.ben)
    mine = kind(blib, "ingredient", "Flours")  # Ben's "Flours" is Ann's "Flour": the same equivalence key
    other = kind(blib, "ingredient", "Cornflour")
    h.net.hub.replicate(blib, actor=h.ben.uid)
    a_v, b_v, c_v = h.alib.heads(h.flour)[0], blib.heads(mine)[0], blib.heads(other)[0]
    assert h.net.hub.resolve_in(h.ben.uid, h.kid, b_v) == b_v, "no table yet"
    rows = h.net.hub.kitchen_reconcile(h.cy.uid, h.kid, [a_v, b_v, c_v])
    assert len(rows) == 3 and {r["scope"] for r in rows} == {h.kid}
    assert h.net.hub.resolve_in(h.ben.uid, h.kid, b_v) == h.net.hub.resolve_in(h.cy.uid, h.kid, a_v), "the two flours are one here"
    assert h.net.hub.resolve_in(h.ben.uid, h.kid, c_v) == c_v
    h.net.hub.kitchen_equate(h.ann.uid, h.kid, c_v, a_v)
    assert h.net.hub.resolve_in(h.ben.uid, h.kid, c_v) == h.net.hub.resolve_in(h.ben.uid, h.kid, a_v), "a decision of the kitchen"
    assert {r["method"] for r in h.net.store.list_relations("equiv", scope=h.kid, member=c_v)} == {"manual"}
    with pytest.raises(AccessDenied):
        h.net.hub.kitchen_reconcile(h.ben.uid, h.kid, [b_v])  # a guest does not write the kitchen's table
    with pytest.raises(AccessDenied):
        h.net.hub.resolve_in(h.dee.uid, h.kid, a_v)


def test_resolution_tries_the_kitchen_first_then_the_person(h):
    s = h.net.store
    a, b, c = (f"sha256:{x * 64}" for x in "abc")
    reconcile._write_row(s, h.net.env, h.ann.uid, h.ann.uid, a, b, "manual", "ingredient/1")  # my own table: a -> b
    assert reconcile.resolve_through(s, a, [h.kid, h.ann.uid]) == b
    reconcile._write_row(s, h.net.env, h.ann.uid, h.kid, a, c, "manual", "ingredient/1")  # the kitchen says a -> c
    assert reconcile.resolve_through(s, a, [h.kid, h.ann.uid]) == c
    assert reconcile.resolve_through(s, a, [h.ann.uid]) == b and reconcile.resolve_through(s, "sha256:" + "d" * 64, [h.kid, h.ann.uid]) == "sha256:" + "d" * 64


# ---- replication from a library ------------------------------------------------------------------------------------------------


def test_a_members_library_sends_their_ticks_through_the_merge(h):
    lst, _ = h.new_list(h.ann)
    blib = library_for(h.net, h.ben)
    blib.store.import_lines(h.net.hub.kitchen_lines(h.ben.uid, h.kid))
    copy = blib.store.get_record(lst["id"])
    flour = {"lid": h.flour, "vid": h.alib.heads(h.flour)[0]}
    item = h.item(ingredient=flour, qty={"v": "1", "u": "kg"}, manual=True, checked={"by": h.ben.uid, "at": h.net.env.now()})
    blib.store.put_record({**copy, "stamp": h.stamp(), "items": [item]})
    report = h.net.hub.replicate(blib, actor=h.ben.uid)
    assert not [r for r in report["rejected"] if r["kind"] == "shopping_list"]
    assert [i["eid"] for i in h.net.store.get_record(lst["id"])["items"]] == [item["eid"]]


def test_replication_refuses_what_must_go_through_the_hub(h):
    blib = library_for(h.net, h.ben)
    now = h.net.env.now()
    grant = {"kind": "record", "type": "share_grant", "id": h.net.env.uuid(), "owner": h.ben.uid, "created": now, "stamp": h.stamp(),
             "grantee": h.cy.uid, "selector": {"lineage": h.flour}}
    forged_contact = {"kind": "record", "type": "contact", "id": h.net.env.uuid(), "owner": h.ben.uid, "created": now, "stamp": h.stamp(),
                      "other": h.dee.uid, "how": "scan", "verified": True, "formed": now}
    bad_equiv = {"kind": "record", "type": "equiv", "owner": h.ben.uid, "stamp": h.stamp(), "scope": h.kid, "member": "sha256:" + "a" * 64,
                 "canonical": "sha256:" + "b" * 64, "method": "manual", "profile": "ingredient/1", "decided": now}
    for rec in (grant, forged_contact, bad_equiv):
        blib.store.put_record(rec)
    report = h.net.hub.replicate(blib, actor=h.ben.uid)
    assert {r["kind"] for r in report["rejected"]} == {"share_grant", "contact", "equiv"}
    assert h.net.store.get_record(grant["id"]) is None and h.net.store.get_record(forged_contact["id"]) is None
    assert h.net.store.list_relations("equiv", scope=h.kid) == []
    assert not contacts.are_contacts(h.net.store, h.ben.uid, h.dee.uid)


def test_a_device_edits_its_own_notes_on_a_contact_and_nothing_else(h):
    mine = contacts.get(h.net.store, h.ben.uid, h.ann.uid)
    blib = library_for(h.net, h.ben)
    blib.store.put_record({**mine, "stamp": h.stamp(), "petname": "Landlady", "verified": True, "how": "scan"})
    h.net.hub.replicate(blib, actor=h.ben.uid)
    got = contacts.get(h.net.store, h.ben.uid, h.ann.uid)
    assert got["petname"] == "Landlady" and "verified" not in got and got["how"] == "code", "only petname and trusted come from a device"
    blib.store.put_record({**got, "stamp": h.stamp(), "other": h.dee.uid})
    report = h.net.hub.replicate(blib, actor=h.ben.uid)
    assert any(r["kind"] == "contact" for r in report["rejected"]) and contacts.get(h.net.store, h.ben.uid, h.ann.uid)["other"] == h.ann.uid
    got = contacts.get(h.net.store, h.ben.uid, h.ann.uid)
    contacts.remove(h.net.store, h.net.env, h.ann.uid, h.ben.uid)
    revive = {**got, "stamp": h.stamp()}
    revive.pop("removed", None)
    blib.store.put_record(revive)
    h.net.hub.replicate(blib, actor=h.ben.uid)
    assert not contacts.are_contacts(h.net.store, h.ben.uid, h.ann.uid), "a device cannot revive a contact"


def test_a_user_cannot_take_another_accounts_handle_by_replicating(h):
    blib = library_for(h.net, h.ben)
    me = blib.store.get_record(h.ben.uid)
    blib.store.put_record({**me, "handle": "ann", "stamp": h.stamp()})
    report = h.net.hub.replicate(blib, actor=h.ben.uid)
    assert any("handle" in r["why"] for r in report["rejected"]) and h.net.hub.handle_of(h.ben.uid) == "ben"


def test_replicate_needs_the_library_to_belong_to_the_account(h):
    with pytest.raises(AccessDenied, match="not the account"):
        h.net.hub.replicate(library_for(h.net, h.ben), actor=h.cy.uid)


# ---- grants between contacts ---------------------------------------------------------------------------------------------------


class Shared:
    """Ann has a published recipe; Ben is her contact; Cy is not."""

    def __init__(self):
        from libs import pie

        self.net = n = Net()
        self.ann, self.ben, self.cy = (n.person(x) for x in ("ann", "ben", "cy"))
        self.lib = library_for(n, self.ann)
        flour, pan = kind(self.lib, "ingredient", "Flour"), kind(self.lib, "equipment", "Pan")
        self.pie = pie(self.lib, flour, pan)
        self.v = self.lib.finalize(self.pie).vid
        n.hub.replicate(self.lib, actor=self.ann.uid)
        n.hub.publish(self.ann.uid, [self.v])
        contacts.form(n.store, n.env, self.ann.uid, self.ben.uid, "code")


def test_a_grant_goes_to_a_contact_and_waits_to_be_accepted():
    s = Shared()
    with pytest.raises(SharingError, match="a contact"):
        s.net.hub.grant(s.ann.uid, s.cy.uid, {"lineage": s.pie})
    g = s.net.hub.grant(s.ann.uid, s.ben.uid, {"lineage": s.pie})
    assert "accepted" not in g and s.net.hub.visible(s.ben.uid).roots == set()
    assert [o["id"] for o in s.net.hub.offers(s.ben.uid)] == [g["id"]]
    assert "grant-offered" in [n["kind"] for n in s.net.auth.notices(s.ben.p)]
    with pytest.raises(AccessDenied):
        s.net.hub.accept_grant(s.cy.uid, g["id"])
    s.net.hub.accept_grant(s.ben.uid, g["id"])
    assert s.v in s.net.hub.visible(s.ben.uid).roots and s.net.hub.offers(s.ben.uid) == []
    assert "grant-accepted" in [n["kind"] for n in s.net.auth.notices(s.ann.p)]
    with pytest.raises(SharingError, match="already"):
        s.net.hub.accept_grant(s.ben.uid, g["id"])


def test_a_grant_from_someone_you_trust_takes_effect_at_once():
    s = Shared()
    contacts.set_trusted(s.net.store, s.net.env, s.ben.uid, s.ann.uid, True)
    g = s.net.hub.grant(s.ann.uid, s.ben.uid, {"lineage": s.pie})
    assert "accepted" in g and s.v in s.net.hub.visible(s.ben.uid).roots


def test_a_declined_offer_never_takes_effect():
    s = Shared()
    g = s.net.hub.grant(s.ann.uid, s.ben.uid, {"lineage": s.pie})
    s.net.hub.decline_grant(s.ben.uid, g["id"])
    assert s.net.hub.offers(s.ben.uid) == [] and s.net.hub.visible(s.ben.uid).roots == set()
    with pytest.raises(AccessDenied):
        s.net.hub.accept_grant(s.ben.uid, g["id"])


def test_what_an_accepted_grant_showed_stays_after_the_contact_is_removed():
    s = Shared()
    s.net.hub.accept_grant(s.ben.uid, s.net.hub.grant(s.ann.uid, s.ben.uid, {"lineage": s.pie})["id"])
    contacts.remove(s.net.store, s.net.env, s.ann.uid, s.ben.uid)
    assert s.v in s.net.hub.visible(s.ben.uid).roots
    with pytest.raises(SharingError, match="a contact"):
        s.net.hub.grant(s.ann.uid, s.ben.uid, {"lineage": s.pie})


def test_public_grants_are_never_offered_and_need_the_capability():
    s = Shared()
    s.net.auth.set_capability("ann", "public_share", False)
    with pytest.raises(AccessDenied, match="public_share"):
        s.net.hub.grant(s.ann.uid, "*", {"lineage": s.pie})
    s.net.auth.set_capability("ann", "public_share", True)
    g = s.net.hub.grant(s.ann.uid, "*", {"lineage": s.pie})
    assert "accepted" in g and s.v in s.net.hub.visible(s.cy.uid).roots


def test_publishing_needs_the_capability():
    s = Shared()
    s.net.auth.set_capability("ann", "publish", False)
    with pytest.raises(AccessDenied, match="publish"):
        s.net.hub.publish(s.ann.uid, [s.v])


# ---- one account, several uids ---------------------------------------------------------------------------------------------------


def test_an_account_with_two_uids_is_one_author_to_the_hub():
    from libs import pie

    net = Net()
    ann, ben = net.person("ann"), net.person("ben")
    tablet_uid = net.env.uuid()
    inv = net.auth.create_invite(ann.p, "device", confirmation=True)
    dev = net.device("tablet")
    en = net.enroll(inv, dev, uid=tablet_uid)
    net.auth.decide(ann.p, en.approval, True)
    tablet = library_for(net, SimpleUser(tablet_uid, "ann"))
    flour, pan = kind(tablet, "ingredient", "Flour"), kind(tablet, "equipment", "Pan")
    recipe = pie(tablet, flour, pan)
    v = tablet.finalize(recipe).vid
    report = net.hub.replicate(tablet, actor=ann.uid)
    assert report["versions"] and not report["rejected"], "the tablet's own uid authored this, and the account owns it"
    contacts.form(net.store, net.env, ann.uid, ben.uid, "code")
    contacts.set_trusted(net.store, net.env, ben.uid, ann.uid, True)
    net.hub.publish(ann.uid, [v])
    assert net.hub.published(tablet_uid) == [v] == net.hub.published(ann.uid), "either uid names the same account"
    net.hub.grant(tablet_uid, ben.uid, {"lineage": recipe})
    assert v in net.hub.visible(ben.uid).roots
    assert net.hub.can_read(ann.uid, v) and net.hub.can_read(tablet_uid, v)
    with pytest.raises(AccessDenied, match="only the author"):
        net.hub.publish(ben.uid, [v])
    assert {l["id"] for l in net.hub.restore(ann.uid) if l["kind"] == "version"} >= {v}, "a new device of the account gets the tablet's work"
    assert net.hub.grants(ann.uid) == net.hub.grants(tablet_uid)


class SimpleUser:
    def __init__(self, uid, handle):
        self.uid, self.handle = uid, handle


# ---- notices for what ends -----------------------------------------------------------------------------------------------------


def test_a_membership_that_ends_by_date_is_told_once():
    h = House()
    h.join(h.dee, "guest", until=h.net.env.offset(86400))
    assert h.net.hub.end_expired() == 0
    h.net.clock.advance(2 * 86400)
    assert h.net.hub.end_expired() == 1 and h.net.hub.end_expired() == 0
    (n,) = [n for n in h.net.auth.notices(h.dee.p) if n["kind"] == "access-ended"]
    assert n["subject"] == h.kid and n["data"]["why"] == "expired"


def test_revoking_a_grant_tells_the_grantee():
    s = Shared()
    g = s.net.hub.grant(s.ann.uid, s.ben.uid, {"lineage": s.pie}, accepted=True)
    s.net.hub.revoke(s.ann.uid, g["id"])
    assert "grant-revoked" in [n["kind"] for n in s.net.auth.notices(s.ben.p)]
