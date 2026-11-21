"""Outbound web access for the queue: guarded fetching and web search.

The server fetches pages on behalf of users (and of an LLM acting for them), so every
request is checked: only http(s), only public addresses (no localhost, private ranges or
link-local metadata endpoints), a size cap, a timeout, and the same checks again on every
redirect.  Set ``allow_private=True`` for a trusted deployment that needs internal hosts.
"""

import ipaddress
import json
import logging
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from html import unescape

log = logging.getLogger("feed_me.web")

UA = "Mozilla/5.0 (compatible; feed-me/0.1; +recipe assistant)"
MAX_BYTES = 3_000_000


class BlockedURL(ValueError):
    pass


def check_url(url: str, allow_private: bool = False) -> str:
    """Raise BlockedURL unless ``url`` is a public http(s) URL."""
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise BlockedURL("only http(s) URLs can be fetched")
    if p.username or p.password:
        raise BlockedURL("URLs with credentials are not allowed")
    if allow_private:
        return url
    try:
        infos = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise BlockedURL(f"cannot resolve {p.hostname}: {exc}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise BlockedURL(f"{p.hostname} resolves to a non-public address")
    return url


class _Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_private):
        self.allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl, self.allow_private)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str, allow_private: bool = False, timeout: float = 20, max_bytes: int = MAX_BYTES, headers=None) -> str:
    """GET a page as text."""
    check_url(url, allow_private)
    opener = urllib.request.build_opener(_Redirects(allow_private))
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json;q=0.9,*/*;q=0.5", **(headers or {})})
    with opener.open(req, timeout=timeout) as r:  # noqa: S310 - scheme and host checked above
        raw = r.read(max_bytes)
        enc = r.headers.get_content_charset() or "utf-8"
    return raw.decode(enc, errors="replace")


# -- search -------------------------------------------------------------------------------------
_RESULT = re.compile(r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="[^"]*result__a|$)', re.S)
_SNIPPET = re.compile(r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|td|div)>', re.S)
_TAGS = re.compile(r"<[^>]+>")


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", unescape(_TAGS.sub("", s))).strip()


def _unwrap(href: str) -> str:
    """DuckDuckGo wraps result links in a redirect carrying the real URL in ``uddg``."""
    href = unescape(href)
    if href.startswith("//"):
        href = "https:" + href
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query)
    return q["uddg"][0] if "uddg" in q else href


def parse_duckduckgo(html: str, limit: int) -> list[dict]:
    out = []
    for m in _RESULT.finditer(html):
        url = _unwrap(m.group(1))
        if not url.startswith("http"):
            continue
        sn = _SNIPPET.search(m.group(3))
        out.append({"title": _clean(m.group(2)), "url": url, "snippet": _clean(sn.group(1)) if sn else ""})
        if len(out) >= limit:
            break
    return out


def search(query: str, backend: str = "duckduckgo", limit: int = 6, allow_private: bool = False) -> list[dict]:
    """Web search.  ``backend`` is ``duckduckgo`` or ``searxng:<base url>`` (JSON API enabled)."""
    q = urllib.parse.quote_plus(query)
    if backend.startswith("searxng:"):
        base = backend.split(":", 1)[1].rstrip("/")
        data = json.loads(fetch(f"{base}/search?q={q}&format=json", allow_private=True))
        return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", "")} for r in data.get("results", [])[:limit]]
    if backend != "duckduckgo":
        raise ValueError(f"unknown search backend {backend!r}")
    return parse_duckduckgo(fetch(f"https://html.duckduckgo.com/html/?q={q}", allow_private=allow_private), limit)
