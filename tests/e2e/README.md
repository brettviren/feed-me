Browser checks for the PWA, run by hand (they are not part of `uv run pytest`).  They drive a real headless Chromium over the
DevTools protocol and need `chromium` and Node 20+:

    export HOME=/some/scratch/dir          # Chromium keeps its profile here
    node --experimental-websocket tests/e2e/shell.mjs    # install, offline start, an update found, offered and applied
    node --experimental-websocket tests/e2e/static.mjs   # the exported static site served from a sub-folder, offline start
    node --experimental-websocket tests/e2e/store.mjs    # the adapter contract on real IndexedDB, persistence, measurements
    node --experimental-websocket tests/e2e/data.mjs     # the Data and Browse pages: load a file, browse, offline, delete
    node --experimental-websocket tests/e2e/yours.mjs    # Start here, and tags, ratings and notes, kept across a reload
    node --experimental-websocket tests/e2e/cook.mjs     # cook mode: Guided and List, timers, an alarm that comes due, Finish
    node --experimental-websocket tests/e2e/net.mjs      # two browsers linked to the real hub: link, search and browse available, Load all, sync between devices
    node --experimental-websocket tests/e2e/inbox.mjs    # an offer, accepting, Shared, Keep, the share taken back, a device approval, marking read
    node --experimental-websocket tests/e2e/catalogs.mjs # catalogs and folders: make, file a recipe, move, rename, remove
    node --experimental-websocket tests/e2e/editor.mjs   # the draft editor: a recipe from nothing, finalize with its plan, revise, fork, discard
    node --experimental-websocket tests/e2e/menus.mjs    # a menu, a meal, a dish from a recipe and from a finished cooking session
    node --experimental-websocket tests/e2e/planning.mjs # a kitchen with ovens, a plan in series and in parallel, ready-by, saved plans, a shopping list
    node --experimental-websocket tests/e2e/pages.mjs    # Search, Recipe and Ingredient pages and the Back chip, over real IndexedDB

`store.mjs` takes `SYNTH=n` (default 5000) for the size of the synthetic library.  `shell.mjs`, `store.mjs` and `data.mjs` start and stop
their own `feed-me web` on port 8765 through `serve.sh`; `shell.mjs` edits and restores `css/app.css` to make a second build.
`cdp.mjs` is the small protocol driver they share.  The fast, DOM-free tests are `tests/js/*.test.mjs`, run by `tests/test_js.py`.

`net.mjs` needs the hub (`feed-me hub`) and starts it, with seeded data, through `hub.sh` (port 8767; it writes its database under /tmp, or `TMPDIR`).
