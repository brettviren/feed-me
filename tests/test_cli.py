import json

import pytest
from click.testing import CliRunner

from feed_me.cli import cli
from feed_me.jsonl import dumps_line
import world as wd


@pytest.fixture
def run():
    runner = CliRunner()
    return lambda *args: runner.invoke(cli, [str(a) for a in args])


def test_no_arguments_prints_help(run):
    r = run()
    assert r.exit_code == 0 and "Commands:" in r.output and "validate" in r.output


def test_help_everywhere(run):
    for cmd in ("validate", "vid", "text-to-json", "json-to-text", "schema"):
        r = run(cmd, "-h")
        assert r.exit_code == 0 and "Usage:" in r.output, cmd


@pytest.fixture
def files(tmp_path, world, records):
    good = tmp_path / "good.jsonl"
    good.write_text("\n".join(dumps_line(o) for o in world.lines() + list(records.values())) + "\n")
    bad = tmp_path / "bad.jsonl"
    broken = world.versions["recipe:apple-pie"]
    broken = {**broken, "id": "sha256:" + "0" * 64}
    bad.write_text(dumps_line(world.versions["ingredient:potato"]) + "\n" + dumps_line(broken) + "\n")
    body = tmp_path / "body.json"
    body.write_text(json.dumps(world.body("recipe:apple-pie")))
    draft = tmp_path / "draft.json"
    draft.write_text(json.dumps({"kind": "draft", "lid": world.drafts["recipe:aloo-gobi"]["lid"], "body": world.draft("recipe:aloo-gobi")}))
    return {"good": good, "bad": bad, "body": body, "draft": draft}


def test_validate_good_and_bad_files(run, files):
    r = run("validate", files["good"])
    assert r.exit_code == 0 and r.output.strip() == "ok"
    r = run("validate", files["bad"])
    assert r.exit_code == 1 and "bad.jsonl:2: L2 /id: id does not match" in r.output
    r = run("validate", files["good"], files["bad"])
    assert r.exit_code == 1


def test_validate_a_bare_body_in_both_modes(run, files):
    assert run("validate", files["body"]).exit_code == 0
    r = run("validate", "--mode", "draft", files["body"])
    assert r.exit_code == 1 and "should not be valid" in r.output  # a draft may not have prev


def test_vid_prints_the_version_id(run, files, world):
    r = run("vid", files["body"])
    assert r.output.strip() == world.vid("recipe:apple-pie")
    r = run("vid", files["good"])
    ids = r.output.split()
    assert ids == [v["id"] for v in world.lines()], "records are skipped; each version's id is recomputed from its body"


def test_text_to_json_and_back(run, tmp_path, world):
    src = tmp_path / "aloo.txt"
    src.write_text(world.texts["recipe:aloo-gobi"])
    r = run("text-to-json", "--author", wd.AUTHOR, "--lenient", src)
    assert r.exit_code == 0, r.output
    line = json.loads(r.output)
    assert line["kind"] == "draft" and line["body"]["name"] == "Aloo gobi" and line["lid"] == line["body"]["lid"]
    j = tmp_path / "aloo.json"
    j.write_text(r.output)
    back = run("json-to-text", j)
    assert back.exit_code == 0 and back.output.startswith("recipe: Aloo gobi\n") and "ingredients:" in back.output
    assert "lid:" in back.output and "^" not in back.output
    keyed = run("json-to-text", "--keys", "--no-ids", j)
    assert "lid:" not in keyed.output and "^" in keyed.output


def test_text_to_json_reports_errors(run, tmp_path):
    src = tmp_path / "bad.txt"
    src.write_text("recipe: X\nstep: S\n  time: soon\n")
    r = run("text-to-json", "--author", wd.AUTHOR, src)
    assert r.exit_code == 1 and "line 3: not a duration" in r.output
    src.write_text("recipe: X\n")
    r = run("text-to-json", src)
    assert r.exit_code == 1 and "no author" in r.output


def test_text_to_json_exits_nonzero_for_an_invalid_draft(run, tmp_path):
    src = tmp_path / "cycle.txt"
    src.write_text("recipe: X\nstep: A\n  time: 1m\n  in: B\n  out: A2\nstep: B\n  time: 1m\n  in: A2\n  out: B\n")
    r = run("text-to-json", "--author", wd.AUTHOR, src)
    assert r.exit_code == 1 and "cycle" in r.output


def test_json_to_text_of_a_dish_is_an_error(run, tmp_path, world):
    p = tmp_path / "dish.json"
    p.write_text(json.dumps(world.versions["dish:pie-1"]))
    r = run("json-to-text", p)
    assert r.exit_code == 1 and "does not cover dish" in r.output


def test_schema_command(run):
    r = run("schema", "sql")
    assert r.exit_code == 0 and "CREATE TABLE version" in r.output
    r = run("schema", "text")
    assert r.exit_code == 0 and "# feed-me text format" in r.output
    r = run("schema", "body")
    assert json.loads(r.output)["$id"].endswith("/body.json")
    r = run("schema", "nonsense")
    assert r.exit_code == 1 and "unknown schema" in r.output
