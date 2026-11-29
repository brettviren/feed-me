"""The fields and record type that docs/design/kitchens.md and id-auth.md add to generation 1, with valid and invalid examples."""

import pytest

from feed_me.store import Store, StoreError
from feed_me.validate import validate_record

U = lambda n: f"00000000-0000-4000-8000-{n:012d}"  # noqa: E731
T = "2026-03-01T09:00:00Z"
BASE = {"kind": "record", "owner": U(1), "created": T, "stamp": "s1"}


def rec(type_, id_, **fields):
    return {**BASE, "type": type_, "id": U(id_), **fields}


def problems(r):
    return [str(p) for p in validate_record(r)]


def test_a_membership_may_end():
    k = rec("kitchen", 2, name="Home", members=[{"eid": U(3), "stamp": "s", "uid": U(1), "role": "owner"},
                                                 {"eid": U(4), "stamp": "s", "uid": U(5), "role": "guest", "until": "2026-03-08T09:00:00Z"}])
    assert problems(k) == []
    k["members"][1]["until"] = "next friday"
    assert problems(k)


def test_a_list_may_name_its_kitchen():
    assert problems(rec("shopping_list", 2, name="Groceries", kitchen=U(9))) == []
    assert problems(rec("shopping_list", 2, name="Groceries")) == [], "and need not"
    assert problems(rec("shopping_list", 2, name="Groceries", kitchen="home"))


def test_a_session_may_be_planned_and_may_have_participants():
    s = rec("session", 2, of={"lid": U(7), "vid": "sha256:" + "a" * 64}, kitchen=U(9), state="planned", participants=[U(1), U(5)])
    assert problems(s) == []
    assert problems({**s, "state": "paused"})
    assert problems({**s, "participants": []}), "an empty list is absent"
    assert problems({**s, "participants": [U(1), U(1)]}), "no repeats"
    assert problems({**s, "participants": ["ben"]})


def test_a_grant_may_be_accepted():
    g = rec("share_grant", 2, grantee=U(5), selector={"lineage": U(7)}, accepted=T)
    assert problems(g) == [] and problems({k: v for k, v in g.items() if k != "accepted"}) == []
    assert problems({**g, "accepted": "yes"})


def test_a_contact_is_a_record_with_who_how_and_when():
    c = rec("contact", 2, other=U(5), handle="ben", display_name="Ben", petname="Benny", how="code", formed=T, verified=True, trusted=True)
    assert problems(c) == []
    assert problems({**c, "how": "telepathy"})
    assert problems({k: v for k, v in c.items() if k != "other"})
    assert problems({k: v for k, v in c.items() if k != "formed"})
    assert problems({**c, "verified": False}), "present means true"
    assert problems({**c, "extra": 1})


def test_the_store_keeps_contacts_and_the_new_fields_as_they_were_written():
    s = Store()
    c = rec("contact", 2, other=U(5), handle="ben", how="scan", formed=T, verified=True, removed=T)
    s.put_record(c)
    assert s.get_record(c["id"]) == c
    assert [r["id"] for r in s.list_records("contact", owner=U(1))] == [c["id"]]
    lst = rec("shopping_list", 3, name="G", kitchen=U(9))
    s.put_record(lst)
    assert s.get_record(lst["id"])["kitchen"] == U(9)
    with pytest.raises(StoreError):
        s.put_record({**c, "how": "nope"})


def test_the_auth_tables_exist_in_a_new_store_and_in_an_old_one(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    Store(path).close()
    db = sqlite3.connect(path)
    for t in ("account", "account_uid", "device", "invite", "approval", "notice", "auth_failure", "scan", "usage"):
        db.execute(f"DROP TABLE {t}")  # a database made before the tables existed
    db.commit()
    db.close()
    s = Store(path)  # opening applies the (idempotent) script again
    for t in ("account", "device", "invite", "approval", "notice"):
        assert s.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone() == (0,)
    Store(path)  # and opening twice is harmless
