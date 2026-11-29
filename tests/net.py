"""One backend and the people who use it, for tests of accounts, kitchens and sharing: a store, an authenticator and a hub on a clock the
test moves."""

from types import SimpleNamespace

from feed_me.auth import Auth, Policy, credential
from feed_me.sharing import Hub
from feed_me.store import Store
from libs import clocked


class Net:
    """One backend (a store, an authenticator, a hub) and the people who use it."""

    def __init__(self, **policy):
        self.env, self.clock = clocked(1)
        self.store = Store()
        self.auth = Auth(self.store, self.env, secret=b"k" * 32, policy=Policy(**policy))
        self.hub = Hub(self.store, self.env, auth=self.auth)

    def device(self, label="phone"):
        token, cred = credential()
        return SimpleNamespace(id=self.env.uuid(), token=token, cred=cred, label=label)

    def enroll(self, inv, dev, uid=None, handle=None, **kw):
        return self.auth.enroll(code=inv.code, handle=handle or inv.handle, uid=uid, device_id=dev.id, label=dev.label, cred_hash=dev.cred, **kw)

    def person(self, handle, label="phone"):
        """A new account, made the ratified way: the admin's code, redeemed by the person's first device with its own uid."""
        uid, dev = self.env.uuid(), self.device(label)
        self.enroll(self.auth.admin_invite(handle), dev, uid=uid)
        return SimpleNamespace(handle=handle, uid=uid, dev=dev, p=self.auth.authenticate(dev.token))

    def second_device(self, who, scope="full", kitchen=None, label="tablet", **kw):
        dev = self.device(label)
        inv = self.auth.admin_invite(who.handle, scope=scope, kitchen=kitchen)
        return dev, self.enroll(inv, dev, **kw)
