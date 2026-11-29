"""``feed-me user``: the administrator's commands over the backend's database (docs/design/id-auth.md 5.1)."""

import pytest
from click.testing import CliRunner

from feed_me.auth import Auth, credential
from feed_me.cli import cli
from feed_me.env import Env
from feed_me.store import Store


@pytest.fixture
def run(tmp_path):
    db = tmp_path / "feed.db"
    runner = CliRunner()
    return lambda *args, **kw: runner.invoke(cli, ["user", *[str(a) for a in args], *(["--db", str(db)] if kw.get("db", True) else [])], input=kw.get("input")), db


def code_of(output: str) -> str:
    return next(l for l in output.splitlines() if l.startswith("invite code:")).split(": ", 1)[1].strip()


def test_no_arguments_prints_help():
    r = CliRunner().invoke(cli, ["user"])
    assert r.exit_code == 0 and "Commands:" in r.output and "approve" in r.output


def test_add_prints_a_code_that_creates_the_account(run):
    runner, db = run
    r = runner("add", "ann")
    assert r.exit_code == 0 and "valid until" in r.output
    code = code_of(r.output)
    auth = Auth.for_store(Store(db), Env.system())
    token, cred = credential()
    uid, dev = Env.system().uuid(), Env.system().uuid()
    en = auth.enroll(code=code, handle="ann", uid=uid, device_id=dev, label="phone", cred_hash=cred)
    assert en.state == "active" and auth.authenticate(token).handle == "ann"
    again = runner("add", "ann")
    assert again.exit_code != 0 and "user invite ann" in again.output


def test_invite_adds_a_device_and_list_and_devices_show_it(run):
    runner, db = run
    assert runner("invite", "ghost").exit_code != 0
    code = code_of(runner("add", "ann").output)
    auth = Auth.for_store(Store(db), Env.system())
    token, cred = credential()
    auth.enroll(code=code, handle="ann", uid=Env.system().uuid(), device_id="d1", label="phone", cred_hash=cred)
    second = runner("invite", "ann", "--long")
    assert second.exit_code == 0 and code_of(second.output).startswith("fmi_")
    assert "ann" in runner("list").output and "1 device(s)" in runner("list").output
    out = runner("devices", "ann").output
    assert "phone" in out and "active" in out and "full" in out
    assert runner("devices", "nobody").exit_code != 0


def test_revoke_and_remove(run):
    runner, db = run
    code = code_of(runner("add", "ann").output)
    auth = Auth.for_store(Store(db), Env.system())
    token, cred = credential()
    dev = Env.system().uuid()
    auth.enroll(code=code, handle="ann", uid=Env.system().uuid(), device_id=dev, label="phone", cred_hash=cred)
    assert runner("revoke", dev).output.strip() == "revoked"
    assert "revoked" in runner("devices", "ann").output
    assert runner("revoke", "nope").exit_code != 0
    assert runner("rm", "ann", input="n\n").exit_code != 0
    assert runner("rm", "ann", input="y\n").exit_code == 0
    assert "ann" not in runner("list").output


def test_capabilities_can_be_given_and_taken_away(run):
    runner, db = run
    code = code_of(runner("add", "ann").output)
    auth = Auth.for_store(Store(db), Env.system())
    auth.enroll(code=code, handle="ann", uid=Env.system().uuid(), device_id="d", label="p", cred_hash=credential()[1])
    assert runner("allow", "ann", "llm").output.strip() == "ann: llm on"
    assert Auth.for_store(Store(db), Env.system()).can(auth.by_handle("ann")["uid"], "llm")
    assert runner("allow", "ann", "llm", "--off").output.strip() == "ann: llm off"
    assert runner("allow", "ann", "bogus").exit_code != 0


def test_pending_and_approve_when_the_admins_codes_need_approval(run):
    from feed_me.auth import Policy

    runner, db = run
    code = code_of(runner("add", "ann").output)
    auth = Auth.for_store(Store(db), Env.system(), Policy(admin_approval=True))
    token, cred = credential()
    en = auth.enroll(code=code, handle="ann", uid=Env.system().uuid(), device_id="dev-1", label="pixel", cred_hash=cred)
    assert en.state == "pending"
    out = runner("pending").output
    assert en.approval in out and en.check in out and "pixel" in out
    assert runner("approve", en.approval).output.strip() == "approved"
    assert Auth.for_store(Store(db), Env.system()).authenticate(token).device == "dev-1"
    assert runner("approve", en.approval).exit_code != 0, "already decided"
