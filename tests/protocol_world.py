"""A backend served by the protocol layer, and the people who use it: for tests that talk to it the way a frontend does."""

from feed_me.api import Backend, create_app
from feed_me.auth import Policy
from feed_me.store import Store
from libs import clocked
from pwa_client import FakePwa


class Server:
    def __init__(self, **policy):
        self.env, self.clock = clocked(7)
        self.store = Store(shared=True)
        self.backend = Backend(self.store, self.env, Policy(**policy))
        self.app = create_app(self.backend)
        self.client = self.app.test_client()

    @property
    def auth(self):
        return self.backend.auth

    @property
    def hub(self):
        return self.backend.hub

    def pwa(self, label="phone") -> FakePwa:
        return FakePwa(self.client, label=label, uid=self.env.uuid(), device_id=self.env.uuid())

    def person(self, handle: str, label="phone") -> FakePwa:
        """A new account made the ratified way: the admin's code redeemed by a device that brings its own uid."""
        d = self.pwa(label)
        r = d.link(self.auth.admin_invite(handle).code, handle=handle)
        assert r.status == 200 and r.body["state"] == "active", r.body
        return d
