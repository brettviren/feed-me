"""Which requests the HTML views will act on (docs/design/id-auth.md 14).

The views have no login and listen on loopback, which does not protect them from the user's own browser: any page the user has open can
submit a cross-site form to ``http://127.0.0.1:<port>``, and a hostile DNS name can point at the loopback address.  So the server answers only
requests whose ``Host`` is one it was started for, and acts on a change (any method but GET, HEAD and OPTIONS) only when the browser says
the page making it is the server's own.  Clients that send neither ``Origin`` nor ``Sec-Fetch-Site`` (curl, test clients) are not browsers and
are let through.
"""

from urllib.parse import urlsplit

SAFE = ("GET", "HEAD", "OPTIONS")
LOOPBACK = ("localhost", "127.0.0.1", "[::1]")


def allowed_hosts(host: str, port: int, extra=()) -> set[str]:
    """The ``Host`` values for a server bound to ``host:port``: the loopback names (with the port) and any ``extra`` names."""
    names = {*LOOPBACK, *extra}
    if host not in ("", "0.0.0.0", "::"):
        names.add(host if ":" not in host else f"[{host}]")
    return {f"{n}:{port}" for n in names}


def refusal(method: str, headers, hosts: set[str] | None) -> str | None:
    """Why a request must not be served, or ``None``.  ``hosts`` is the set of ``Host`` values allowed (``None``: any loopback name on any port)."""
    host = (headers.get("Host") or "").lower()
    if hosts is None:
        name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
        if name not in LOOPBACK:
            return f"unexpected Host {host!r}"
    elif host not in hosts:
        return f"unexpected Host {host!r}"
    if method in SAFE:
        return None
    origin = headers.get("Origin")
    if origin is not None:
        if origin == "null" or urlsplit(origin).netloc.lower() != host:
            return "a change must come from this server's own pages"
        return None
    site = headers.get("Sec-Fetch-Site")
    if site is not None and site not in ("same-origin", "none"):
        return "a change must come from this server's own pages"
    return None
