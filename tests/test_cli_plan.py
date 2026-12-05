"""`feed-me plan` and `feed-me list` on the fodder."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from feed_me.cli import cli

ANN = str(Path(__file__).parent / "fodder" / "data" / "ann.jsonl")


@pytest.fixture
def run():
    runner = CliRunner()
    return lambda *args: runner.invoke(cli, [str(a) for a in args] + ["--jsonl", ANN, "--user", "ann"])


def test_help():
    runner = CliRunner()
    for cmd in ("plan", "list"):
        r = runner.invoke(cli, [cmd, "-h"])
        assert r.exit_code == 0 and "Usage:" in r.output


def test_plan_prints_an_agenda_with_clock_times(run):
    r = run("plan", "apple-pie", "--start", "17:00")
    assert r.exit_code == 0 and r.stdout.startswith("Apple pie ×1: ") and "17:00  Crust" in r.stdout and "Preheat" in r.stdout and "Bake" in r.stdout


def test_ready_by_ends_at_the_time(run):
    r = run("plan", "apple-pie", "--ready-by", "18:30", "--json")
    out = json.loads(r.stdout)
    assert r.exit_code == 0 and out["result"]["makespan"] > 0
    text = run("plan", "apple-pie", "--ready-by", "18:30").stdout
    assert any(l.strip().startswith(("17:", "18:")) for l in text.splitlines()[1:])


def test_plan_json_has_the_problem_and_the_result(run):
    out = json.loads(run("plan", "dinner", "--scale", "2", "--json").stdout)
    assert {"problem", "result"} == set(out) and out["problem"]["tasks"] and out["result"]["plan"]


def test_an_unknown_recipe_is_a_usage_error(run):
    r = run("plan", "nonesuch")
    assert r.exit_code == 2 and "names 0" in r.stderr


def test_list_groups_by_aisle_and_scales(run):
    one = run("list", "apple-pie").stdout
    two = run("list", "apple-pie:2").stdout
    assert "baking" in one and "Flour" in one
    assert json.loads(run("list", "apple-pie:2", "--json").stdout)["items"][0]["qty"] != json.loads(run("list", "apple-pie", "--json").stdout)["items"][0]["qty"]
    assert one != two
