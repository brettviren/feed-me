"""A view of the hub's store that shows only a set of versions, so the existing search engine can search "what this account may see through
shared and available content" without knowing about access (protocol.md 6.4).

Only the operations the engine uses to *find* things are filtered (:meth:`head_vids`, :meth:`fts`, :meth:`vids_using`, :meth:`vids_tagged`);
everything else reads through, because the engine reaches it only from something already found.
"""

from ..store import Store


class ScopedStore:
    def __init__(self, store: Store, visible: set[str]):
        self._store, self._visible = store, visible

    def __getattr__(self, name):
        return getattr(self._store, name)

    def head_vids(self, type: str | None = None) -> list[str]:
        return [v for v in self._store.head_vids(type) if v in self._visible]

    def fts(self, match: str, *, types=None, limit: int = 500) -> list[dict]:
        rows = self._store.fts(match, types=types, limit=max(limit, 20000))
        return [r for r in rows if r["vid"] in self._visible][:limit]

    def vids_using(self, role: str, targets) -> set[str]:
        return {v for v in self._store.vids_using(role, targets) if v in self._visible}

    def vids_tagged(self, tag: str) -> set[str]:
        return {v for v in self._store.vids_tagged(tag) if v in self._visible}
