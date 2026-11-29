"""A backend served by the protocol layer, and the people who use it: for tests that talk to it the way a frontend does."""

import hashlib

from feed_me.api import Backend, create_app
from feed_me.auth import Policy
from feed_me.store import Store
from libs import clocked
from pwa_client import FakePwa, attach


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
        device_id = self.env.uuid()
        return FakePwa(self.client, label=label, uid=self.env.uuid(), device_id=device_id,
                       token="fm_" + hashlib.sha256(("token:" + device_id).encode()).hexdigest()[:43])  # repeatable: transcripts are compared

    def person(self, handle: str, label="phone", lib=None) -> FakePwa:
        """A new account made the ratified way: the admin's code redeemed by a device that brings its own uid (a library's, if given)."""
        d = self.pwa(label)
        if lib is not None:
            d.uid = lib.uid
            attach(d, lib)
        r = d.link(self.auth.admin_invite(handle).code, handle=handle)
        assert r.status == 200 and r.body["state"] == "active", r.body
        return d

    def device_of(self, who: FakePwa, label="tablet", scope="full", lib=None, kitchen=None) -> FakePwa:
        """Another device of the same person, linked with an admin code, with its own empty library unless one is given."""
        from feed_me.env import Env
        from feed_me.library import Library
        from feed_me.store import Store

        d = self.pwa(label)
        d.uid = who.uid
        d.lib = lib or Library(Store(), who.uid, Env.deterministic(label))
        attach(d, d.lib)
        code = self.auth.admin_invite(self.auth.account(who.uid)["handle"], scope=scope, kitchen=kitchen).code
        r = d.link(code, handle=self.auth.account(who.uid)["handle"], uid=who.uid)
        assert r.status == 200, r.body
        return d
