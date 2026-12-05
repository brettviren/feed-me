"""The ``feed-me`` command line.  Thin: every command calls into the library modules."""

import sys
from pathlib import Path

import click

from . import files
from .text import TextError

CONTEXT = {"help_option_names": ["-h", "--help"]}


class Group(click.Group):
    """A group that prints its help when run with no command."""

    def parse_args(self, ctx, args):
        if not args:
            click.echo(self.get_help(ctx))
            ctx.exit()
        return super().parse_args(ctx, args)


@click.group(cls=Group, context_settings=CONTEXT)
def cli():
    """feed-me: recipes, food preparation graphs, shopping lists and meal prep timelines."""


@cli.command(context_settings=CONTEXT)
@click.option("--mode", type=click.Choice(["final", "draft"]), default="final", show_default=True,
              help="How to check a bare body (objects with a `kind` say for themselves).")
@click.argument("paths", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
def validate(mode, paths):
    """Validate .json or .jsonl files against the schema (levels 1 and 2)."""
    bad = 0
    for path in paths:
        for n, p in files.validate_file(path, mode):
            click.echo(f"{path}:{n}: {p}")
            bad += 1
    if bad:
        raise SystemExit(1)
    click.echo("ok")


@cli.command(context_settings=CONTEXT)
@click.argument("paths", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
def vid(paths):
    """Print the version ID (hash) of each body or version in the files."""
    for path in paths:
        for v in files.hash_file(path):
            click.echo(v)


@cli.command("text-to-json", context_settings=CONTEXT)
@click.option("--author", help="Author UUID, when the text has no author line.")
@click.option("--lid", help="Lineage UUID, when the text has no lid line (default: a new one).")
@click.option("--lenient", is_flag=True, help="Treat unknown slugs as unresolved references instead of errors.")
@click.argument("path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def text_to_json(author, lid, lenient, path):
    """Convert a text-format document to a draft JSON line."""
    from .jsonl import dumps_line

    try:
        line, problems = files.text_to_draft(path.read_text(encoding="utf-8"), author=author, lid=lid, strict=not lenient)
    except TextError as e:
        raise click.ClickException(str(e)) from e
    for p in problems:
        click.echo(f"warning: {p}", err=True)
    click.echo(dumps_line(line))
    if problems:
        raise SystemExit(1)


@cli.command("json-to-text", context_settings=CONTEXT)
@click.option("--keys", is_flag=True, help="Write ^key markers so that editing preserves part identity.")
@click.option("--no-ids", is_flag=True, help="Leave out the lid and author lines.")
@click.argument("path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def json_to_text(keys, no_ids, path):
    """Convert a draft or version JSON file to the text format."""
    (_, obj), *_rest = files.load_objects(path)
    try:
        click.echo(files.draft_to_text(obj, keys=keys, ids=not no_ids), nl=False)
    except TextError as e:
        raise click.ClickException(str(e)) from e


@cli.command(context_settings=CONTEXT)
@click.argument("name")
def schema(name):
    """Print a schema file: `sql`, `text`, or a JSON Schema name such as `body` or `record`."""
    try:
        sys.stdout.write(files.schema_text(name))
    except KeyError as e:
        raise click.ClickException(e.args[0]) from e


@cli.command(context_settings=CONTEXT)
def generations():
    """List the schema generations this software knows and the table layout."""
    from .generations import DEFAULT

    for g in files.generations_table():
        click.echo(f"{g['n']}{'*' if g['current'] else ' '} {g['compat']:<9} {g['summary']}")
    click.echo(f"current generation {DEFAULT.current}, table layout {DEFAULT.layout}")


@cli.command(context_settings=CONTEXT)
@click.option("--to", type=int, help="Generation to upcast to (default: the current one).")
@click.argument("path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def upcast(to, path):
    """Print the bodies and records in a file brought forward to a newer generation (views: their IDs no longer apply)."""
    from .generations import GenerationError
    from .jsonl import dumps_line

    try:
        for obj in files.upcast_file(path, to):
            click.echo(dumps_line(obj))
    except (GenerationError, ValueError) as e:
        raise click.ClickException(str(e)) from e


@cli.command(context_settings=CONTEXT)
@click.option("--check", is_flag=True, help="Only report what the database holds; change nothing.")
@click.option("--drafts", is_flag=True, help="Also migrate drafts to the current generation.")
@click.option("--records", is_flag=True, help="Also migrate class P records to the current generation.")
@click.option("--no-backup", is_flag=True, help="Do not copy the file before migrating its layout.")
@click.argument("path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def migrate(check, drafts, records, no_backup, path):
    """Bring a database up to this software: layout, indexes, and optionally drafts and records."""
    import json

    from .store import MigrationError, StoreTooNew

    try:
        report = files.inspect_database(path) if check else files.migrate_database(path, drafts=drafts, records=records, backup=not no_backup)
    except (StoreTooNew, MigrationError) as e:
        raise click.ClickException(str(e)) from e
    click.echo(json.dumps(report, indent=2, sort_keys=True))


@cli.command("import", context_settings=CONTEXT)
@click.argument("fmt", metavar="FORMAT", type=click.Choice(["open-recipe-archive", "anymeal"]))
@click.argument("paths", nargs=-1, required=True, type=click.Path(exists=True, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), help="Write the JSONL here (default: standard output).")
@click.option("--uid", help="The importing user's UUID: author of what is made, and namespace of its lineages (default: a fixed importer).")
@click.option("--handle", default="importer", show_default=True, help="Handle for the user record.")
@click.option("--limit", type=int, help="Stop after this many recipes have been added.")
@click.option("--skip", type=int, default=0, show_default=True, help="Read past this many recipes of the source first.")
def import_(fmt, paths, output, uid, handle, limit, skip):
    """Convert recipes of another format to feed-me JSONL.

    FORMAT is open-recipe-archive (recipes.jsonl files, or a collection directory) or anymeal (Meal-Master text).  Importing the
    same source again with the same --uid gives the same lineages and versions, so loading it twice adds nothing.
    """
    import json

    from .importers import IMPORTER_UID
    from .importers import run as runner
    from .jsonl import write_lines

    lines, report = runner.run(fmt, list(paths), uid=uid or IMPORTER_UID, handle=handle, limit=limit, skip=skip)
    if output:
        with output.open("w", encoding="utf-8") as f:
            write_lines(lines, f)
    else:
        write_lines(lines, sys.stdout)
    summary = report.as_dict()
    skipped = summary.pop("skipped")
    click.echo(json.dumps(summary, sort_keys=True), err=True)
    for item in skipped[:20]:
        click.echo(f"skipped {item['title']!r}: {item['why']}", err=True)
    if len(skipped) > 20:
        click.echo(f"... and {len(skipped) - 20} more skipped", err=True)


def _library_options(f):
    f = click.option("--user", help="Whose library to open: a handle or user ID (not needed when the store has one user).")(f)
    f = click.option("--jsonl", "jsonl", multiple=True, type=click.Path(exists=True, dir_okay=False, path_type=Path),
                     help="Load these JSONL files into memory (repeat the option for several).")(f)
    return click.option("--db", type=click.Path(exists=True, dir_okay=False, path_type=Path), help="A database file.")(f)


def _open(db, jsonl, user):
    from .serve import OpenError, open_library

    try:
        return open_library(db, jsonl, user)
    except OpenError as e:
        raise click.UsageError(str(e)) from e


@cli.command(context_settings={**CONTEXT, "ignore_unknown_options": True})
@_library_options
@click.option("--limit", type=int, default=20, show_default=True, help="At most this many results.")
@click.argument("query", nargs=-1, required=True)
def search(db, jsonl, user, limit, query):
    """Search a library by keywords and constraints, e.g. `search apple course:dessert -ingredient:butter "time<1h"` (quote anything with < or >).

    Constraints: tag: course: culture: ingredient: -ingredient: equipment: -equipment: time<45m diet:vegetarian allergen:milk
    in:CATALOG type:ingredient.  Keywords also match the names of ingredients and equipment a recipe uses."""
    from . import pages

    lib = _open(db, jsonl, user)
    page = pages.search_page(lib, {"q": " ".join(query), "limit": str(limit), "go": "1"})
    for w in page["warnings"]:
        click.echo(f"warning: {w}", err=True)
    click.echo("; ".join(page["described"]), err=True)
    for h in page["hits"]:
        extra = "  ".join(x for x in (h["time"], h["diet"], "; ".join(h["why"])) if x)
        click.echo(f"{h['type']:<10} {h['name']}  [{h['lid'][:8]}]  {extra}")
    click.echo(f"{page['total']} result(s)", err=True)
    if page["relaxed"]:
        click.echo("what each part of the query finds:", err=True)
        for part, alone, rest in page["relaxed"]:
            click.echo(f"  {part}: {alone} alone; the rest without it: {rest}", err=True)


def _find(lib, ref, types):
    """A lineage of one of ``types`` from what a person types: its ID (or the start of one), a slug (``apple-pie`` or ``recipe:apple-pie``) or its name."""
    from .refs import UUID

    found = []
    for li in lib.store.lineages():
        if li["type"] not in types:
            continue
        name = lib.name_of(li["lid"]) or ""
        slugs = [n for n, lid in lib.slugs().items() if lid == li["lid"]]
        if ref == li["lid"] or (len(ref) >= 6 and li["lid"].startswith(ref) and not UUID.match(ref)) or ref in slugs or any(n.split(":", 1)[1] == ref for n in slugs) or name.lower() == ref.lower():
            found.append(li["lid"])
    if len(found) != 1:
        raise click.UsageError(f"{ref!r} names {len(found)} {'/'.join(types)}; say which (a slug, a name or the start of an ID)")
    return found[0]


def _kitchen(lib, name):
    """A kitchen of this library by name or ID, or ``None`` when no name is given."""
    if not name:
        return None
    ks = [k for k in lib.store.list_records("kitchen") if not k.get("deleted") and name in (k["id"], k["name"]) or k["id"].startswith(name) and len(name) >= 6]
    if len(ks) != 1:
        raise click.UsageError(f"kitchen {name!r}: {len(ks)} match")
    return ks[0]


def _clock(seconds, start):
    if start is None:
        return f"{seconds // 3600}:{seconds % 3600 // 60:02d}"
    t = start + seconds
    return f"{t // 3600 % 24:02d}:{t % 3600 // 60:02d}"


def _hhmm(text):
    h, _, m = text.partition(":")
    if not h.isdigit() or not (m.isdigit() or m == "") or int(h) > 23 or int(m or 0) > 59:
        raise click.UsageError(f"a time is like 18:30, not {text!r}")
    return int(h) * 3600 + int(m or 0) * 60


@cli.command(context_settings=CONTEXT)
@_library_options
@click.option("--scale", default="1", show_default=True, help="Portions multiplier.")
@click.option("--kitchen", help="A kitchen of this library (name or ID): its cooks and equipment limit the plan.  Without one nothing limits it.")
@click.option("--cooks", type=int, help="How many people cook at once (default: the kitchen's).")
@click.option("--asap", is_flag=True, help="Start everything as early as possible (default: as late as the rest allows, so food is fresh).")
@click.option("--start", "start_at", help="Show clock times from HH:MM.")
@click.option("--ready-by", "ready_by", help="Show clock times so that everything is done by HH:MM.")
@click.option("--json", "as_json", is_flag=True, help="Print the problem and the plan as JSON.")
@click.argument("recipe")
def plan(db, jsonl, user, scale, kitchen, cooks, asap, start_at, ready_by, as_json, recipe):
    """Plan when each step of a recipe or menu starts: `plan apple-pie --kitchen Home --scale 2 --ready-by 18:30`.

    The timeline honors the cooks, the number and capacity of each oven, and how long food may wait (docs/design/derived-plans.md)."""
    import json

    from . import planning
    from .plan import solve

    lib = _open(db, jsonl, user)
    lid = _find(lib, recipe, ("recipe", "menu"))
    k = _kitchen(lib, kitchen)
    try:
        problem = planning.prepare(lib, lid, kitchen=k, scale=scale, cooks=cooks, style="asap" if asap else "just-in-time")
    except (planning.PrepareError, ValueError) as e:
        raise click.ClickException(str(e)) from e
    result = solve(problem)
    if as_json:
        click.echo(json.dumps({"problem": problem, "result": result}, indent=1))
        return
    start = _hhmm(start_at) if start_at else (_hhmm(ready_by) - result["makespan"] if ready_by else None)
    names = {t["id"]: t.get("name") or t["id"] for t in problem["tasks"]}
    click.echo(f"{lib.name_of(lid)} ×{scale}: {result['makespan'] // 60} min with {problem['cooks']} cook(s); the longest chain alone is {result['critical_path'] // 60} min; "
               f"cooks busy {result['efficiency'] / 10:.0f}%")
    for s in result["plan"]:
        gear = [f"{a}" for a, u in result["units"].items() if any(c == s["step"] or c.startswith(s["step"] + "~") for c in next(x for x in problem["allocs"] if x["id"] == a)["chain"])]
        click.echo(f"{_clock(s['start'], start):>6}  {names[s['step']]}  ({s['duration'] // 60} min){'  [' + ', '.join(gear) + ']' if gear else ''}")
    for d in result["diagnostics"]:
        click.echo("note: " + ", ".join(f"{k_} {v}" for k_, v in d.items()), err=True)


@cli.command("list", context_settings=CONTEXT)
@_library_options
@click.option("--kitchen", help="A kitchen of this library: what it has is not bought again.")
@click.option("--store", "store_name", help="A store of this library: its aisles order the list.")
@click.option("--json", "as_json", is_flag=True, help="Print the derivation as JSON.")
@click.argument("sources", nargs=-1, required=True)
def list_(db, jsonl, user, kitchen, store_name, as_json, sources):
    """What to buy for recipes and menus: `list apple-pie:2 dinner --kitchen Home`.  A source is a slug or name, with `:SCALE` to cook more or less."""
    import json

    from . import shoplist

    lib = _open(db, jsonl, user)
    srcs = []
    for text in sources:
        ref, _, scale = text.rpartition(":") if text.rpartition(":")[2].replace(".", "").isdigit() else (text, "", "")
        lid = _find(lib, ref, ("recipe", "menu"))
        srcs.append({"eid": lid, "target": {"lid": lid}, "scale": scale or "1"})
    st = next((r for r in lib.store.list_records("store") if store_name in (r["name"], r["id"])), None) if store_name else None
    if store_name and st is None:
        raise click.UsageError(f"no store {store_name!r}")
    r = shoplist.derive_list(lib, srcs, _kitchen(lib, kitchen), st)
    if as_json:
        click.echo(json.dumps(r, indent=1))
        return
    aisle = None
    for i in r["items"]:
        if i["aisle"] != aisle:
            aisle = i["aisle"]
            click.echo(f"\n{aisle}")
        click.echo(f"  {i['qty']['v']} {i['qty']['u']}  {i['name']}{'  (check you have it)' if i['staple'] else ''}")
    for c in r["covered"]:
        click.echo(f"  have enough: {c['name']}", err=True)
    for sk in r["skipped"]:
        click.echo(f"skipped {sk['source'][:8]}: {sk['reason']}", err=True)
    for n in r["notes"]:
        click.echo(f"note: {n['name']}: the supply is in {n['have']['u']}, which cannot be compared with {n['need_unit']}", err=True)


@cli.command(context_settings=CONTEXT)
@_library_options
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", type=int, default=5000, show_default=True)
@click.option("--allow-host", "allow_host", multiple=True, help="Another Host name to answer to (repeat for several); others are refused.")
@click.option("--debug", is_flag=True, help="Flask debug mode (reloads on change).")
def web(db, jsonl, user, host, port, allow_host, debug):
    """Serve plain HTML views of a library: catalogs, folders, recipes, menus, dishes, ingredients, equipment and search.

    The pages show the data and what search can do, and let you make menus, record what you cooked, and add your own tags,
    ratings, notes and links.  With --db the changes are kept in the file.  The server answers only to its own host names and acts on a
    change only when it comes from its own pages, since the browser is the one thing on loopback that others can steer."""
    from .web import create_app

    lib = _open(db, jsonl, user)
    if db is None:
        click.echo("note: this library is in memory, so what you change is gone when the server stops (use --db FILE to keep it)", err=True)
    from .web import guard

    if host not in ("127.0.0.1", "localhost", "::1"):
        click.echo("warning: serving beyond this machine, and these pages have no login", err=True)
    create_app(lib, guard.allowed_hosts(host, port, allow_host)).run(host=host, port=port, debug=debug)


@cli.command(context_settings=CONTEXT)
@click.option("--db", required=True, type=click.Path(dir_okay=False, path_type=Path), help="The hub's database file (made if missing).")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", type=int, default=5001, show_default=True)
@click.option("--base-path", default="", help="Serve under this path prefix (behind a proxy), for the API and the PWA alike.")
@click.option("--url", "urls", multiple=True, help="Another base URL of this same hub, listed in `ping` (repeat for several).")
@click.option("--registration", type=click.Choice(["invite", "open"]), default="invite", show_default=True, help="Whether anyone may make an account.")
def hub(db, host, port, base_path, urls, registration):
    """Serve the feed-me protocol (docs/design/protocol.md): accounts, devices, sync, sharing, search and the PWA at /app/.

    Make the first account with `feed-me user add HANDLE --db FILE`; the printed code links a device (the PWA's Welcome page, or any client
    that speaks the protocol).  Credentials travel over TLS or loopback only: put a TLS proxy in front before serving beyond this machine."""
    from .api import Backend, create_app
    from .auth import Policy
    from .env import Env
    from .store import Store

    if host not in ("127.0.0.1", "localhost", "::1"):
        click.echo("warning: serving beyond this machine without TLS: devices must not send credentials over plain http", err=True)
    store = Store(db, shared=True)
    backend = Backend(store, Env.system(), Policy(registration=registration), urls=tuple(urls))
    click.echo(f"hub {backend.auth.backend_id()} serving {db} at http://{host}:{port}{('/' + base_path.strip('/')) if base_path.strip('/') else ''}/ (PWA at /app/)", err=True)
    create_app(backend, base_path=base_path).run(host=host, port=port)


@cli.group(cls=Group, context_settings=CONTEXT)
def pwa():
    """The PWA shell (docs/design/pwa.md): what it is called, and a static copy to host elsewhere."""


@pwa.command("export", context_settings=CONTEXT)
@click.argument("dest", type=click.Path(file_okay=False, path_type=Path))
def pwa_export(dest):
    """Write the PWA as a static site into DEST, for a host with no backend (GitHub Pages, any web server).

    The site is the same files `feed-me web` serves under /app/, with the service worker and build constants rendered; it runs in
    stand-alone mode.  Set SOURCE_DATE_EPOCH to stamp a reproducible build date (a checkout's file times are not meaningful)."""
    from . import pwa as shell

    b = shell.Shell().export(dest)
    click.echo(f"wrote {len(b.files) - 1} files to {dest}: feed-me {b.version} build {b.build} built {b.built}")


@cli.group(cls=Group, context_settings=CONTEXT)
def user():
    """Accounts, their devices and invitations, for the backend's database (docs/design/id-auth.md).

    These commands act as the administrator: whoever can open the database file can run them."""


def _db_option(f):
    return click.option("--db", required=True, type=click.Path(dir_okay=False, path_type=Path), help="The backend's database file (made if missing).")(f)


def _auth(db):
    from .auth import Auth
    from .env import Env
    from .store import Store

    return Auth.for_store(Store(db), Env.system())


def _fail(e):
    raise click.ClickException(f"{e.reason}: {e}")


def _show_invite(inv, handle):
    click.echo(f"invite code: {inv.code}")
    click.echo(f"for: {handle}   purpose: {inv.purpose}   valid until: {inv.expires}   one use")
    click.echo("On the new device enter the handle and the code." if inv.kind == "typed" else "Give the whole code to the new device.")


@user.command("add", context_settings=CONTEXT)
@_db_option
@click.option("--long", "long_", is_flag=True, help="A long code (for a link or QR) instead of a typed one.")
@click.option("--ttl-hours", type=float, help="Valid for this long (at most the configured ceiling, a week).")
@click.argument("handle")
def user_add(db, long_, ttl_hours, handle):
    """Invite a new person: print a one-time code that creates the account HANDLE from their first device."""
    from .auth import AuthError

    auth = _auth(db)
    if auth.by_handle(handle) is not None:
        raise click.ClickException(f"{handle} exists; use `user invite {handle}` to add a device")
    try:
        _show_invite(auth.admin_invite(handle, kind="long" if long_ else "typed", ttl=int(ttl_hours * 3600) if ttl_hours else None), handle)
    except AuthError as e:
        _fail(e)


@user.command("invite", context_settings=CONTEXT)
@_db_option
@click.option("--long", "long_", is_flag=True, help="A long code (for a link or QR) instead of a typed one.")
@click.option("--ttl-hours", type=float)
@click.option("--scope", type=click.Choice(["full", "cook", "view"]), default="full", show_default=True)
@click.option("--kitchen", help="The kitchen a cook device is bound to (its ID).")
@click.argument("handle")
def user_invite(db, long_, ttl_hours, scope, kitchen, handle):
    """Print a code that adds a device to the existing account HANDLE (for example after they lost every device)."""
    from .auth import AuthError

    auth = _auth(db)
    if auth.by_handle(handle) is None:
        raise click.ClickException(f"no account {handle}; use `user add {handle}`")
    try:
        inv = auth.admin_invite(handle, kind="long" if long_ else "typed", ttl=int(ttl_hours * 3600) if ttl_hours else None, scope=scope, kitchen=kitchen)
    except AuthError as e:
        _fail(e)
    _show_invite(inv, handle)


@user.command("list", context_settings=CONTEXT)
@_db_option
def user_list(db):
    """List accounts with their uids and devices."""
    auth = _auth(db)
    for a in auth.accounts():
        devs = [d for d in auth.admin_devices(a["handle"]) if d["state"] != "revoked"]
        click.echo(f"{a['handle']:<20} {a['uid']}  {len(a['uids'])} uid(s)  {len(devs)} device(s)")


@user.command("devices", context_settings=CONTEXT)
@_db_option
@click.argument("handle", required=False)
def user_devices(db, handle):
    """List devices (of one account, or all) with their scope, state and when they were last used."""
    from .auth import AuthError

    try:
        rows = _auth(db).admin_devices(handle)
    except AuthError as e:
        _fail(e)
    for d in rows:
        bound = f" kitchen {d['kitchen']}" if d["kitchen"] else ""
        click.echo(f"{d['id']}  {d['state']:<8} {d['scope']:<5} {d['label']:<20} last seen {d['last_seen']}{bound}")


@user.command("pending", context_settings=CONTEXT)
@_db_option
def user_pending(db):
    """List device enrollments made with your codes that wait for your approval."""
    for a in _auth(db).admin_approvals():
        click.echo(f"{a['id']}  device {a['data'].get('label') or a['requester']}  check {a['check']}  asked {a['created']}")


@user.command("approve", context_settings=CONTEXT)
@_db_option
@click.option("--deny", is_flag=True, help="Refuse it instead.")
@click.argument("approval_id")
def user_approve(db, deny, approval_id):
    """Approve (or --deny) a pending enrollment.  Check that the check digits match what the person's device shows."""
    from .auth import AuthError

    try:
        a = _auth(db).decide_admin(approval_id, not deny)
    except AuthError as e:
        _fail(e)
    click.echo(a["state"])


@user.command("revoke", context_settings=CONTEXT)
@_db_option
@click.argument("device_id")
def user_revoke(db, device_id):
    """Revoke a device: its token stops working at once."""
    from .auth import AuthError

    try:
        _auth(db).admin_revoke(device_id)
    except AuthError as e:
        _fail(e)
    click.echo("revoked")


@user.command("allow", context_settings=CONTEXT)
@_db_option
@click.option("--off", is_flag=True, help="Take the capability away.")
@click.argument("handle")
@click.argument("capability", type=click.Choice(["publish", "public_share", "invite_user", "llm"]))
def user_allow(db, off, handle, capability):
    """Give an account a capability (or --off take it away): publish, public_share, invite_user, llm."""
    from .auth import AuthError

    try:
        _auth(db).set_capability(handle, capability, not off)
    except AuthError as e:
        _fail(e)
    click.echo(f"{handle}: {capability} {'off' if off else 'on'}")


@user.command("rm", context_settings=CONTEXT)
@_db_option
@click.confirmation_option(prompt="Remove the account and revoke its devices (what it authored stays, under a retired name)?")
@click.argument("handle")
def user_rm(db, handle):
    """Remove an account: its devices stop working and its profile is retired.  Versions it authored stay valid."""
    from .auth import AuthError

    try:
        _auth(db).remove_account(handle)
    except AuthError as e:
        _fail(e)
    click.echo("removed")


def main() -> None:
    cli()
