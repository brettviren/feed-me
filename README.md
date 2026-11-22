# feed-me

Recipes, meal prep and sharing. The main interface is a stand-alone, offline-capable
PWA (Firefox and Chrome) that keeps all of your data in the browser. An optional
Python backend serves the PWA, backs data up, and shares recipes, ratings and
shopping lists between users. See `docs/concept.md` for the original concept and
`docs/design.md` for how it was built and what is still open.

## Quick start

```sh
uv sync
uv run feed-me user add alice          # prints an invite code (optional: only for backend features)
uv run feed-me serve                   # http://127.0.0.1:8765/  (-d to daemonize, -k to stop)
```

Open the URL, press **Load all starter recipes**, and go. A service worker needs
`localhost` or HTTPS; for a phone on your LAN put the server behind HTTPS or set
`tls_cert`/`tls_key` in the config.

To use the backend features open **Settings → Backend account** and link the
device with the username and invite code (the PWA then holds the token and applies it
transparently). More devices: *Add another device* shows a new code.

### Several addresses, several URLs, reverse proxies

* **Listen on more than one address** (say the LAN and the tailnet): `feed-me serve -b 192.168.1.10:8765 -b 100.64.1.2:8765`,
  or `bind = [...]` under `[server]` in the config. `-b` may be repeated; IPv6 is `[::1]:8765`. (`0.0.0.0` already covers every
  address.) TLS settings apply to all of them, so a certificate only fits the names it was issued for.
* **Give the PWA every URL**: in *Settings → Backend account* put one URL per line. Linking tries them in order and uses the first
  that answers and accepts the invite code; afterwards, when the URL in use stops answering (the device moved from the LAN to the
  tailnet) the app switches to the first other one that answers and accepts its token, and carries on. The API sends CORS headers
  (bearer tokens, no cookies) so a page loaded from one URL can use another. A page served over `https:` cannot call an `http:`
  URL (mixed content), so give every URL the same scheme as the one you load the app from.
* **Behind a reverse proxy** (Apache `ProxyPass`, nginx, `tailscale serve`) the app works under any host, port and path prefix
  because it only uses relative URLs. Set `proxy_hops = 1` (or `--proxy-hops 1`) so the real client address from `X-Forwarded-For`
  is used (the invite-code rate limit is per client; without this every user looks like the proxy). If the proxy keeps its prefix
  when forwarding (`ProxyPass /feed-me/ http://127.0.0.1:8765/feed-me/`) set `base_path = "/feed-me"`; if it strips it
  (`ProxyPass /feed-me/ http://127.0.0.1:8765/`) leave it alone. Opening `/feed-me` without the slash redirects to `/feed-me/`.
  `base_path` also accepts requests that arrive without the prefix, so when unsure whether a proxy (eg `tailscale serve`
  with a path) strips it, set it.
  Only set `proxy_hops` when every request really comes through your proxy: otherwise a client can forge the header.

## CLI

```
feed-me [-c CONFIG] [-l LEVEL] [-L SINK] COMMAND
  serve [-d|--detach] [-k|--kill] [-b HOST[:PORT]]... [--host H] [--port P] [--proxy-hops N] [--base-path /P]
  queue show|run|start|stop|add|retry|clear
  user  add|invite|list|devices|revoke|rm
  export USER [-o FILE] [-t TYPE]...      import USER FILE
  catalog check|list|suggestions|review|dump         config
```

* `-l debug|info|warning|…` (default `info`: PWA API calls and queue push/pop),
  `-L stderr|stdout|syslog|FILE`.
* Config is TOML, default `$XDG_CONFIG_HOME/feed-me/config.toml` (see
  `feed_me/config.py` for every key).
* `serve` re-examines the PWA files on every request: edit a file while it runs and the
  build id changes; the PWA's *Check for updates* button (or the automatic check) then
  offers **Update now**. *Settings → Apply updates automatically* skips the click.
* The queue converts imports (URL, text, photo) into recipes, and carries **directives**: free-text
  requests ("find three easy vegan Indian dinners and make them a work-week batch") handled by an LLM
  agent that can search the web, read pages and use a few safe tools (find/get recipes, create recipes,
  meals and batches, add tags and notes, read your kitchen). It only ever writes to the requester's own
  data, never deletes or overwrites, and has hard budgets (`max_tool_calls`, `max_created`); web fetches
  refuse non-public addresses. Two LLM backends (`[queue] backend`): `"llm"` (the `llm` package; a
  tool-capable model and API key) or `"claude-code"`, which runs the logged-in `claude -p` CLI, so a
  Claude subscription pays instead of an API key. With `claude-code`, `claude_model = "haiku"` is
  cheap and quick; Claude's own WebSearch is used, and feed-me's tools reach it over a small MCP
  server (`feed_me.mcp_tools`) so the same guards apply. See `config`. Pages with schema.org recipe
  markup are parsed directly; everything else goes through [`llm`](https://llm.datasette.io)
  (configure a model and key with `llm` as usual; `[queue] model = "…"`).
  `queue add USER directive "…"` queues one from the shell. `queue start` / `queue stop` toggle automatic processing in a running server, `queue run`
  drains it by hand.
* **Catalog suggestions.** Users can tick "Suggest for the feed-me catalog" on a recipe, meal or batch (and give it a
  slug, the future file name); everything the assistant creates is suggested automatically. `catalog suggestions`
  lists the queue and `catalog review` walks through it: accept (writes `recipes/SLUG.json` or `meals/SLUG.json` in the
  catalog directory, `-d DIR` to use another), edit (a plain-text form in `$VISUAL`/`$EDITOR`), drop, or leave for later.
  `catalog dump` rewrites the files of accepted items. Commit the new files to keep them.

## Tests

```sh
uv run pytest                       # backend, sharing/ACL, sync, CLI and headless-Chromium PWA tests
node --test tests/js/*.test.mjs     # PWA logic: units, nutrition, shopping, timeline, constraints, search
```

The browser tests need a Chromium (`FEEDME_CHROMIUM=/path` to choose one) and are skipped
without it.

## Layout

```
src/feed_me/         backend: cli, api (Flask), store (sqlite), sync, acl, catalog, importer, jobs
src/feed_me/catalog/ built-in ingredients, equipment, recipes/*.json, meals/*.json
src/feed_me/pwa/     the PWA: index.html, sw.js (template), js/ (ES modules, no build step), css/
tests/               pytest + tests/js (node:test)
```
