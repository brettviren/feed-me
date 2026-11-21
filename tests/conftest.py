import pytest

from feed_me import config
from feed_me.api import create_app
from feed_me.store import Store


@pytest.fixture
def pwa_dir(tmp_path):
    d = tmp_path / "pwa"
    d.mkdir()
    (d / "index.html").write_text("<html>hi</html>")
    (d / "app.js").write_text("console.log(1)")
    (d / "sw.js").write_text("const B='__BUILD__';const F=__FILES__;")
    return d


@pytest.fixture
def cfg(tmp_path, pwa_dir):
    c = config.Config()
    c.data_dir, c.state_dir, c.pwa_dir = tmp_path / "data", tmp_path / "state", pwa_dir
    c.registration = "invite"
    return c


@pytest.fixture
def store(cfg):
    return Store(cfg.db_path)


@pytest.fixture
def app(cfg, store):
    return create_app(cfg, store)


class Client:
    """A user's device talking to the API."""

    def __init__(self, app, store, name):
        self.http, self.name = app.test_client(), name
        if not store.user_exists(name):
            store.add_user(name)
        code = store.make_invite(name)
        r = self.http.post("/api/claim", json={"name": name, "code": code, "label": "test"})
        assert r.status_code == 200, r.json
        self.token = r.json["token"]
        self.cursor, self.vis = 0, None

    def call(self, method, path, **kw):
        return getattr(self.http, method)(path, headers={"Authorization": f"Bearer {self.token}"}, **kw)

    def sync(self, push=(), ack=()):
        r = self.call("post", "/api/sync", json={"since": self.cursor, "vis": self.vis, "push": list(push),
                                                  "ack": list(ack)})
        assert r.status_code == 200, r.json
        self.cursor, self.vis = r.json["cursor"], r.json["vis"]
        return r.json


@pytest.fixture
def make_client(app, store):
    return lambda name: Client(app, store, name)


def ent(eid, typ="recipe", **kw):
    d = {"id": eid, "type": typ, "updated": "2026-01-01T00:00:00.000Z", "name": eid, "tags": []}
    d.update(kw)
    return d
