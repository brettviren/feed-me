"""The HTML views act only on requests from their own pages and answer only to their own host names (docs/design/id-auth.md 14)."""

from pathlib import Path

import pytest
from click.testing import CliRunner

from feed_me.cli import cli
from feed_me.serve import open_library
from feed_me.web import create_app, guard

DATA = Path(__file__).parent / "fodder" / "data"


@pytest.fixture
def lib():
    return open_library(jsonl=[DATA / "ann.jsonl"], user="ann")


def catalogs(lib):
    return len(lib.store.list_records("catalog"))


def test_a_cross_site_form_post_changes_nothing(lib):
    c = create_app(lib).test_client()
    n = catalogs(lib)
    for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
        r = c.post("/catalog/new", data={"name": "planted"}, headers=headers)
        assert r.status_code == 403, headers
    assert catalogs(lib) == n


def test_a_post_from_the_servers_own_pages_works(lib):
    c = create_app(lib).test_client()
    n = catalogs(lib)
    r = c.post("/catalog/new", data={"name": "mine too"}, headers={"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 302 and catalogs(lib) == n + 1
    r = c.post("/catalog/new", data={"name": "no headers"})  # curl and test clients are not browsers
    assert r.status_code == 302 and catalogs(lib) == n + 2


def test_another_host_name_is_refused_even_to_read(lib):
    c = create_app(lib).test_client()
    assert c.get("/", headers={"Host": "attacker.example"}).status_code == 403, "a name that resolves to loopback (DNS rebinding)"
    assert c.get("/", headers={"Host": "localhost:5000"}).status_code == 200
    assert c.get("/", headers={"Host": "127.0.0.1:5000"}).status_code == 200


def test_the_origin_must_match_the_host_it_was_sent_to(lib):
    c = create_app(lib, guard.allowed_hosts("127.0.0.1", 5000)).test_client()
    ok = c.post("/catalog/new", data={"name": "a"}, headers={"Host": "127.0.0.1:5000", "Origin": "http://127.0.0.1:5000"})
    assert ok.status_code == 302
    bad = c.post("/catalog/new", data={"name": "b"}, headers={"Host": "127.0.0.1:5000", "Origin": "http://localhost:5000"})
    assert bad.status_code == 403, "even another loopback name is another origin"
    assert c.get("/", headers={"Host": "127.0.0.1:9999"}).status_code == 403, "and another port is another server"


def test_allowed_hosts_name_the_bound_address_and_what_was_added():
    assert guard.allowed_hosts("127.0.0.1", 5000) == {"localhost:5000", "127.0.0.1:5000", "[::1]:5000"}
    assert "kitchen.lan:8080" in guard.allowed_hosts("0.0.0.0", 8080, ["kitchen.lan"])
    assert "192.168.1.5:80" in guard.allowed_hosts("192.168.1.5", 80)


def test_the_web_command_says_who_it_will_answer_to():
    r = CliRunner().invoke(cli, ["web", "-h"])
    assert "--allow-host" in r.output and "only when it comes from its own pages" in " ".join(r.output.split())
