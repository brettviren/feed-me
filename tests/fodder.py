"""Test fodder: three users with small catalogs, sharing and changing small graphs.  ``python tests/fodder.py`` writes the data.

The story is short on purpose; every step exists to exercise a code path (the README beside the data lists which).

  Ann cooks: kinds, two recipes, a menu, a dish, a folder tree, private tags and ratings.
  Ben has near-duplicate kinds ("Flour", "Apples", "Pie Pan") and his own apple-pie slug.
  Ann publishes and shares her Dessert folder with Ben (new versions follow), just its ingredients and equipment with Cy,
  and one recipe with everyone.  Ben adopts the folder, accepts Ann's revision, forks the pie without butter.
  Ann marks the first pie version superseded.  Ann revokes Cy's grant (Cy keeps what was adopted).
  Ann's phone and laptop edit one draft at once.
"""

import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

from feed_me import contacts, derive  # noqa: E402
from feed_me.env import Env  # noqa: E402
from feed_me.jsonl import dumps_line  # noqa: E402
from feed_me.library import Library  # noqa: E402
from feed_me.sharing import Hub  # noqa: E402
from feed_me.store import Store  # noqa: E402

DATA = HERE / "fodder" / "data"


def documents(name: str) -> list[str]:
    """The text documents of a fodder file (comment lines and separators removed)."""
    out = []
    for doc in (HERE / "fodder" / name).read_text().split("\n----\n"):
        lines = [l for l in doc.split("\n") if not l.startswith("# ")]
        if "".join(lines).strip():
            out.append("\n".join(lines).strip("\n") + "\n")
    return out


def party(name: str, seed: int, start: str = "2026-01-01T00:00:00Z") -> Library:
    env = Env.deterministic(seed, start=start)
    lib = Library(Store(), env.uuid(), env)
    lib.ensure_user(name)
    return lib


@dataclass
class Fodder:
    hub: Hub
    ann: Library
    ben: Library
    cy: Library
    phone: Library  # Ann's second device
    ids: dict = field(default_factory=dict)

    def exports(self) -> dict[str, list[dict]]:
        return {"ann": self.ann.store.export_lines(), "ben": self.ben.store.export_lines(), "cy": self.cy.store.export_lines(),
                "hub": self.hub.store.export_lines()}


def build() -> Fodder:
    hub = Hub(Store(), Env.deterministic("hub"))
    ann, ben, cy = party("ann", 1), party("ben", 2), party("cy", 3)
    ids: dict = {}

    # -- Ann: kinds and recipes from text, finalized (kinds first, automatically), filed in a folder tree
    for src in documents("ann.txt"):
        ann.parse_text(src)
    s = ann.slugs()
    aloo, pie = s["recipe:apple-pie".replace("apple-pie", "aloo-gobi")], s["recipe:apple-pie"]
    ann.finalize(aloo)
    ann.finalize(pie)
    ann.file(aloo, "Weeknight")
    ann.file(pie, "Dessert")
    ann.tag({"lid": pie}, "favorite")
    ann.rate({"lid": pie}, "enjoyment", 5)
    ids.update(ann_aloo=aloo, ann_pie=pie, ann_pie_v1=ann.store.heads(pie)[0], ann_dessert=ann.folder("Dessert"))

    # -- Ann: a menu of both recipes, and a dish (a record of cooking the pie)
    menu = derive.compose_menu(ann, "Dinner", [(aloo, None), (pie, "2")])
    mk_aloo, mk_pie = [m["mkey"] for m in menu.body["members"]]
    serve = menu.add_step("Serve", duration=300, active=300, outs=[menu.add_food("Dinner", amount="6 portion")])
    menu.consume_member_food(serve, mk_aloo, derive.final_foods(ann, aloo)[0]["pkey"])
    menu.consume_member_food(serve, mk_pie, derive.final_foods(ann, pie)[0]["pkey"])
    ann.save(menu)
    ann.finalize(menu.lid)
    ann.file(menu.lid, "Weeknight")
    dish = ann.new_dish(pie, name="Pie for Sunday")
    dish.set(prepare={"began": "2026-01-04T16:00:00Z", "duration": 6300, "notes": "Used Granny Smith."}, product={"enjoyment": 4})
    ann.save(dish)
    ann.finalize(dish.lid)
    ann.file(dish.lid, "Dessert/Cooked")
    ids.update(ann_menu=menu.lid, ann_dish=dish.lid)

    # -- Ben: near-duplicate kinds and a recipe that already owns the slug recipe:apple-pie
    for src in documents("ben.txt"):
        ben.parse_text(src)
    ben_pie = ben.slugs()["recipe:apple-pie"]
    ben.finalize(ben_pie)
    ben.finalize(ben.slugs()["ingredient:plain-flour"])  # a kind no recipe uses yet, and not the same as "Flour"
    ben.file(ben_pie, "Dinner")
    ids.update(ben_pie=ben_pie)

    # -- everyone replicates; Ann publishes and shares
    for lib in (ann, ben, cy):
        hub.replicate(lib)
    hub.publish(ann.uid, ann.store.heads(aloo) + ann.store.heads(pie))
    for other in (ben, cy):  # Ann has met Ben and Cy (an introduction code each).  Ben trusts Ann; Cy does not, so Cy will accept
        contacts.form(hub.store, hub.env, ann.uid, other.uid, "code")
    contacts.set_trusted(hub.store, hub.env, ben.uid, ann.uid, True)
    grants = {
        "ben": hub.grant(ann.uid, ben.uid, {"folder": ids["ann_dessert"]}, follow_new=True),
        "cy": hub.grant(ann.uid, cy.uid, {"kinds_of": {"folder": ids["ann_dessert"]}, "types": ["ingredient", "equipment"]}),
        "all": hub.grant(ann.uid, "*", {"lineage": aloo}),
    }
    ids["grants"] = {k: g["id"] for k, g in grants.items()}
    hub.accept_grant(cy.uid, grants["cy"]["id"])  # an offer to a contact who does not trust Ann waits until Cy accepts it

    # -- Ben adopts the folder (follow), Cy adopts just the ingredients and equipment, then Ann revokes Cy's grant
    ben_report = ben.adopt(hub, {"folder": ids["ann_dessert"]}, folder="Dinner/From Ann", follow=True)
    cy.adopt(hub, {"kinds_of": {"folder": ids["ann_dessert"]}, "types": ["ingredient", "equipment"]}, folder="Pantry")
    hub.revoke(ann.uid, grants["cy"]["id"])
    ids.update(ben_adopt=ben_report)

    # -- Ann revises the pie (a longer bake); replicating publishes the new version to the following grant
    d = ann.revise(pie)
    d.step("Bake")["duration"] = 3000
    ann.save(d)
    ann.finalize(pie)
    ann.replicate_to(hub)
    ids["ann_pie_v2"] = ann.store.heads(pie)[0]
    hub.advise(ann.uid, ids["ann_pie_v1"], "superseded", "The bake time was too short.", by=ids["ann_pie_v2"])

    # -- Ben takes the update and the advisory, rates privately, and forks the pie replacing butter with margarine
    (upd,) = ben.updates(hub)
    ben.accept_update(hub, upd["eid"])
    ben.pull_advisories(hub)
    adopted_pie = ben_report.lineages[0]
    ben.rate({"lid": adopted_pie}, "enjoyment", 4)
    vegan = ben.fork(adopted_pie, name="Vegan apple pie", slug="vegan-pie")
    butter = next(f["pkey"] for f in vegan.body["foods"]
                  if f.get("ingredient") and ben.store.get_version(f["ingredient"])["body"]["name"] == "Butter")
    vegan.retarget(butter, ben.slugs()["ingredient:margarine"])
    ben.save(vegan)
    ben.finalize(vegan.lid)
    ben.file(vegan.lid, "Dinner")
    ben.replicate_to(hub)
    ids.update(ben_adopted_pie=adopted_pie, ben_vegan=vegan.lid)

    # -- Ann's phone restores from the hub; both devices edit the same draft of the curry before either syncs
    phone = Library(Store(), ann.uid, Env.deterministic(11, start="2026-02-01T00:00:00Z"))
    laptop_edit = ann.revise(aloo)
    laptop_edit.set(description="Edited on the laptop.")
    ann.save(laptop_edit)
    ann.replicate_to(hub)
    phone.restore_from(hub)
    ann_edit = ann.draft(aloo)
    ann_edit.set(description="Edited on the laptop again.")
    ann.save(ann_edit)
    phone_edit = phone.draft(aloo)
    phone_edit.set(description="Edited on the phone.")
    phone.save(phone_edit)
    ann.replicate_to(hub)
    ids["conflict"] = phone.replicate_to(hub)["conflicts"]
    ann.restore_from(hub)
    return Fodder(hub, ann, ben, cy, phone, ids)


def write() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    for name, lines in build().exports().items():
        (DATA / f"{name}.jsonl").write_text("".join(dumps_line(l) + "\n" for l in lines))
        print(f"{name}: {len(lines)} lines")


if __name__ == "__main__":
    write()
