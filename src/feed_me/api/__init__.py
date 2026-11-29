"""The backend's side of the feed-me protocol (docs/design/protocol.md): HTTP and JSON over the hub's operations.

The data rules live in :mod:`feed_me.sharing`, :mod:`feed_me.kitchens` and :mod:`feed_me.auth`; this package only authenticates a request,
maps a message onto them, and maps their results and refusals back onto the wire.  :func:`create_app` makes the Flask app.
"""

from .app import create_app
from .backend import Backend, Limits

__all__ = ["Backend", "Limits", "create_app"]
