"""The ``feed-me`` command line."""

import json
import logging
import logging.handlers
import os
import signal
import socket
import sys
import threading
import time
import uuid
from pathlib import Path

import click

from . import catalog, catalog_text, config, doctor, jobs, pwa, suggest, sync
from .store import Store, StoreError, now_iso

log = logging.getLogger("feed_me")
LEVELS = ["debug", "info", "warning", "error", "critical"]


def setup_logging(level: str, sink: str) -> None:
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    if sink in ("stderr", "-"):
        handler = logging.StreamHandler(sys.stderr)
    elif sink == "stdout":
        handler = logging.StreamHandler(sys.stdout)
    elif sink == "syslog":
        handler = logging.handlers.SysLogHandler(address="/dev/log")
    else:
        Path(sink).expanduser().parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(Path(sink).expanduser())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-5s %(name)s: %(message)s", "%H:%M:%S"))
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper()))
    # werkzeug's own per-request lines duplicate ours
    logging.getLogger("werkzeug").setLevel(logging.WARNING)


class Ctx:
    def __init__(self, cfg, level, sink):
        self.cfg, self.level, self.sink = cfg, level, sink
        self.catalog_dir = None  # set by `doctor -d`: where new ingredients are added
        self._store = None

    @property
    def store(self) -> Store:
        if self._store is None:
            self._store = Store(self.cfg.db_path)
        return self._store


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.option("-c", "--config", "cfgfile", type=click.Path(dir_okay=False), default=None,
              help="Config file (default: config.toml in the XDG config dir).")
@click.option("-l", "--log-level", type=click.Choice(LEVELS, case_sensitive=False), default="info",
              show_default=True, help="Python logging level.")
@click.option("-L", "--log-sink", default="stderr", show_default=True,
              help="Where logs go: stderr, stdout, syslog, or a file path.")
@click.pass_context
def main(ctx, cfgfile, log_level, log_sink):
    """feed-me: recipes, shopping lists and meal prep, with an optional sharing backend."""
    try:
        cfg = config.load(cfgfile)
    except (FileNotFoundError, ValueError) as exc:
        raise click.ClickException(str(exc))
    setup_logging(log_level, log_sink)
    ctx.obj = Ctx(cfg, log_level, log_sink)


# -- serve ---------------------------------------------------------------------------
def _url(scheme: str, host: str, port: int, base_path: str = "") -> str:
    shown = f"[{host}]" if ":" in host else host
    return f"{scheme}://{shown}:{port}{base_path}/"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _read_pid(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def _daemonize(cfg) -> None:
    """Classic double fork; the caller's process becomes the daemon."""
    if os.fork() > 0:
        os._exit(0)
    os.setsid()
    if os.fork() > 0:
        os._exit(0)
    os.chdir("/")
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)


@main.command()
@click.option("-d", "--detach", is_flag=True, help="Run as a background daemon.")
@click.option("-k", "--kill", is_flag=True, help="Stop a running daemon and exit.")
@click.option("--host", default=None, help="Bind address (default from config).")
@click.option("--port", type=int, default=None, help="Port (default from config).")
@click.option("-b", "--bind", "binds", multiple=True, metavar="HOST[:PORT]",
              help="Listen here (repeatable, eg the LAN and a tailscale address); IPv6 as [::1]:8765. "
                   "Replaces --host/--port and the config.")
@click.option("--proxy-hops", type=int, default=None,
              help="Number of reverse proxies in front (trust their X-Forwarded-* headers). Default from config.")
@click.option("--base-path", default=None,
              help="URL path prefix the proxy leaves on forwarded requests, eg /feed-me. Default from config.")
@click.pass_obj
def serve(obj, detach, kill, host, port, binds, proxy_hops, base_path):
    """Serve the PWA and its API."""
    cfg = obj.cfg
    if proxy_hops is not None:
        cfg.proxy_hops = proxy_hops
    if base_path is not None:
        cfg.base_path = config.clean_base_path(base_path)
    pidfile = cfg.pid_path
    pid = _read_pid(pidfile)
    if kill:
        if pid is None or not _pid_alive(pid):
            pidfile.unlink(missing_ok=True)
            raise click.ClickException("no running feed-me server found")
        os.kill(pid, signal.SIGTERM)
        for _ in range(100):
            if not _pid_alive(pid):
                break
            time.sleep(0.1)
        else:
            raise click.ClickException(f"pid {pid} did not exit after SIGTERM")
        pidfile.unlink(missing_ok=True)
        click.echo(f"stopped feed-me server (pid {pid})")
        return
    if pid is not None and _pid_alive(pid):
        raise click.ClickException(f"already running as pid {pid} (use -k to stop it)")
    try:
        if binds:
            addrs = [config.parse_bind(b, port or cfg.port) for b in binds]
        elif host or port:
            addrs = [(host or cfg.host, port or cfg.port)]
        else:
            addrs = cfg.binds
    except ValueError as exc:
        raise click.ClickException(str(exc))
    scheme = "https" if cfg.tls_cert else "http"
    # fail early, in the foreground, if a port is unusable
    for h, p in addrs:
        with socket.socket(socket.AF_INET6 if ":" in h else socket.AF_INET) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((h, p))
            except OSError as exc:
                raise click.ClickException(f"cannot bind {h}:{p}: {exc}")
    urls = [_url(scheme, h, p, cfg.base_path) for h, p in addrs]
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    if detach:
        sink = obj.sink
        if sink in ("stderr", "stdout", "-"):
            sink = str(cfg.log_path)
        click.echo(f"feed-me serving at {'  '.join(urls)}  (log: {sink})")
        sys.stdout.flush()
        _daemonize(cfg)
        setup_logging(obj.level, sink)
    from werkzeug.serving import make_server

    from .api import create_app

    app = create_app(cfg, obj.store)
    ssl_ctx = (cfg.tls_cert, cfg.tls_key) if cfg.tls_cert and cfg.tls_key else None
    servers = [make_server(h, p, app, threaded=True, ssl_context=ssl_ctx) for h, p in addrs]
    pidfile.write_text(str(os.getpid()))
    worker = jobs.Worker(obj.store, cfg)
    worker.start()
    info = app.pwa.info()
    log.info("serving PWA v%s build %s (%s) at %s  db=%s", info["version"], info["build"], info["built"],
             ", ".join(urls), cfg.db_path)
    if cfg.proxy_hops or cfg.base_path:
        log.info("behind a proxy: trusting %d hop(s) of X-Forwarded-*, base path %r", cfg.proxy_hops, cfg.base_path or "/")
    log.info("queue auto-processing: %s", "on" if jobs.auto_enabled(obj.store, cfg.queue_auto) else "off")

    def stop(signum, _frame):
        log.info("signal %d: shutting down", signum)
        for srv in servers:
            threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    # the first listener runs here; the others each get a thread, all sharing the one app
    others = [threading.Thread(target=srv.serve_forever, daemon=True) for srv in servers[1:]]
    for t in others:
        t.start()
    try:
        servers[0].serve_forever()
    finally:
        for srv in servers[1:]:
            srv.shutdown()
        worker.stop()
        pidfile.unlink(missing_ok=True)
        log.info("server stopped")


# -- queue -------------------------------------------------------------------------------
@main.group()
def queue():
    """Manage the recipe-import conversion queue."""


@queue.command("show")
@click.option("-a", "--all", "show_all", is_flag=True, help="Include finished items.")
@click.option("-u", "--user", default=None)
@click.pass_obj
def queue_show(obj, show_all, user):
    """List queued requests."""
    auto = jobs.auto_enabled(obj.store, obj.cfg.queue_auto)
    click.echo(f"auto-processing: {'on' if auto else 'off'}")
    items = obj.store.queue_items(user=user)
    if not show_all:
        items = [i for i in items if i["status"] in ("pending", "running", "failed")]
    if not items:
        click.echo("(queue is empty)")
    for i in reversed(items):
        what = i["payload"].get("url") or i["payload"].get("sha") or (i["payload"].get("text") or "")[:70]
        line = f"#{i['id']:<4} {i['status']:<8} {i['kind']:<6} {i['user']:<10} {i['created'][:19]}  {what}"
        if i["error"]:
            line += f"\n      error: {i['error']}"
        if i["result"]:
            line += f"\n      -> {i['result'].get('name')} ({i['result'].get('via')})"
            if i["result"].get("summary"):
                line += f"\n      {i['result']['summary'][:300]}"
        click.echo(line)


@queue.command("run")
@click.option("-n", "--count", type=int, default=None, help="Process at most this many items.")
@click.pass_obj
def queue_run(obj, count):
    """Process pending items now, until the queue is drained."""
    done = jobs.run_pending(obj.store, obj.cfg.llm_model, limit=count, cfg=obj.cfg)
    ok = sum(1 for d in done if d["status"] == "done")
    click.echo(f"processed {len(done)} item(s): {ok} ok, {len(done) - ok} failed")


@queue.command("start")
@click.pass_obj
def queue_start(obj):
    """Turn on automatic processing in a running server."""
    obj.store.set_setting("queue_auto", True)
    click.echo("auto-processing on")


@queue.command("stop")
@click.pass_obj
def queue_stop(obj):
    """Turn off automatic processing in a running server."""
    obj.store.set_setting("queue_auto", False)
    click.echo("auto-processing off")


@queue.command("add")
@click.argument("user")
@click.argument("kind", type=click.Choice(["url", "text", "directive"]))
@click.argument("value")
@click.pass_obj
def queue_add(obj, user, kind, value):
    """Push a request on behalf of USER (mostly for testing)."""
    if not obj.store.user_exists(user):
        raise click.ClickException(f"no such user: {user}")
    qid = obj.store.enqueue(user, kind, {"text" if kind == "directive" else kind: value})
    log.info("queue push #%d %s from %s", qid, kind, user)
    click.echo(f"queued #{qid}")


@queue.command("retry")
@click.argument("qid", type=int, required=False)
@click.pass_obj
def queue_retry(obj, qid):
    """Put failed (or stuck running) items back to pending."""
    click.echo(f"{obj.store.retry(qid)} item(s) requeued")


@queue.command("clear")
@click.pass_obj
def queue_clear(obj):
    """Delete finished and failed items."""
    click.echo(f"{obj.store.clear_queue()} item(s) removed")


# -- users ---------------------------------------------------------------------------------
@main.group()
def user():
    """Manage users and their devices."""


@user.command("add")
@click.argument("name")
@click.option("--admin", is_flag=True)
@click.pass_obj
def user_add(obj, name, admin):
    """Create a user and print an invite code for their first device."""
    try:
        obj.store.add_user(name.lower(), admin)
        code = obj.store.make_invite(name.lower(), obj.cfg.invite_ttl_hours)
    except StoreError as exc:
        raise click.ClickException(str(exc))
    click.echo(f"created {name.lower()}\ninvite code: {code}")


@user.command("invite")
@click.argument("name")
@click.pass_obj
def user_invite(obj, name):
    """Print a fresh invite code (eg for an additional device)."""
    try:
        click.echo(f"invite code: {obj.store.make_invite(name.lower(), obj.cfg.invite_ttl_hours)}")
    except StoreError as exc:
        raise click.ClickException(str(exc))


@user.command("list")
@click.pass_obj
def user_list(obj):
    """List users with entity counts."""
    for u in obj.store.users():
        n = sum(obj.store.counts(u["name"]).values())
        click.echo(f"{u['name']:<20} {n:>5} entities  {len(obj.store.devices(u['name']))} device(s)")


@user.command("devices")
@click.argument("name", required=False)
@click.pass_obj
def user_devices(obj, name):
    """List devices."""
    for d in obj.store.devices(name):
        flag = " REVOKED" if d["revoked"] else ""
        click.echo(f"#{d['id']:<4} {d['user']:<14} {d['label'] or '-':<24} last seen {d['last_seen']}{flag}")


@user.command("revoke")
@click.argument("device_id", type=int)
@click.pass_obj
def user_revoke(obj, device_id):
    """Revoke a device token."""
    if not obj.store.revoke_device(device_id):
        raise click.ClickException("no such device")
    click.echo("revoked")


@user.command("rm")
@click.argument("name")
@click.confirmation_option(prompt="Remove the user and their devices, grants and queue items (entities stay)?")
@click.pass_obj
def user_rm(obj, name):
    """Remove a user account."""
    obj.store.remove_user(name.lower())
    click.echo("removed")


# -- export / import -------------------------------------------------------------------------
@main.command("export")
@click.argument("name")
@click.option("-o", "--output", type=click.Path(dir_okay=False), default="-", help="Output file (default stdout).")
@click.option("-t", "--type", "types", multiple=True, help="Only these entity types (repeatable).")
@click.option("--deleted", is_flag=True, help="Include deleted entities.")
@click.pass_obj
def export_(obj, name, output, types, deleted):
    """Dump (a portion of) a user's entities to JSON."""
    if not obj.store.user_exists(name):
        raise click.ClickException(f"no such user: {name}")
    ents = [sync._public(e) for e in obj.store.entities_of(name, types or None) if deleted or not e.get("deleted")]
    doc = json.dumps({"user": name, "exported": now_iso(), "entities": ents}, indent=1)
    if output == "-":
        click.echo(doc)
    else:
        Path(output).write_text(doc)
        click.echo(f"wrote {len(ents)} entities to {output}", err=True)


@main.command("import")
@click.argument("name")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
@click.pass_obj
def import_(obj, name, file):
    """Load entities from JSON (an export, or a list of entities) into a user's data.

    Entities without an id get one.  Existing ids owned by the user are updated.
    """
    if not obj.store.user_exists(name):
        raise click.ClickException(f"no such user: {name}")
    doc = json.loads(Path(file).read_text())
    ents = doc["entities"] if isinstance(doc, dict) else doc
    ok, bad = 0, 0
    for e in ents:
        e.setdefault("id", str(uuid.uuid4()))
        e.setdefault("updated", now_iso())
        have = obj.store.get_entity(e["id"])
        try:
            sync.push_entity(obj.store, name, dict(e, base=have["rev"] if have else 0))
            ok += 1
        except sync.Rejected as exc:
            bad += 1
            click.echo(f"skipped {e.get('id')}: {exc}", err=True)
    click.echo(f"imported {ok} entities, skipped {bad}")


# -- misc -----------------------------------------------------------------------------------------
@main.group("catalog")
def catalog_():
    """Inspect the built-in recipe catalog and review user suggestions for it."""


@catalog_.command("check")
def catalog_check():
    """Validate the catalog and print its contents."""
    try:
        cat = catalog.load()
    except (ValueError, KeyError, OSError) as exc:
        raise click.ClickException(f"catalog is invalid: {exc}")
    idx = catalog.index(cat)
    click.echo(f"catalog revision {idx['revision']}: " + ", ".join(f"{n} {k}s" for k, n in idx["counts"].items()))


@catalog_.command("list")
def catalog_list():
    """List catalog recipes."""
    for r in catalog.index(catalog.load())["items"]:
        if r["type"] == "recipe":
            click.echo(f"{r['id']:<44} {r['diet']:<12} {','.join(r['ethnicity'] or []):<22} {r['course']}")


DIR_OPT = click.option("-d", "--catalog-dir", type=click.Path(file_okay=False, path_type=Path), default=None,
                       help="Catalog source directory (default: the one inside the feed-me package).")


@catalog_.command("suggestions")
@click.option("-a", "--all", "show_all", is_flag=True, help="Include accepted and dropped ones.")
@click.pass_obj
def catalog_suggestions(obj, show_all):
    """List items users have suggested for the catalog."""
    rows = obj.store.suggestions(None if show_all else "pending")
    if not rows:
        click.echo("(no suggestions)")
    for r in rows:
        click.echo(f"{r['status']:<9} {r['type']:<7} {r['slug']:<34} {r['user']:<12} {r['via']:<5} {suggest.age(r['created']):<8} {r['name']}")


@catalog_.command("review")
@DIR_OPT
@click.option("-u", "--user", default=None, help="Only suggestions from this user.")
@click.pass_obj
def catalog_review(obj, catalog_dir, user):
    """Go through the pending suggestions: accept, edit, drop or leave each one for later.

    Accepting writes the item into the catalog directory.  Recipes come first, so a suggested meal can be
    accepted once the recipes it uses are in.  Editing opens a plain-text form in $VISUAL / $EDITOR.
    """
    rows = [r for r in obj.store.suggestions("pending") if not user or r["user"] == user]
    rows.sort(key=lambda r: (r["type"] != "recipe", r["created"]))
    if not rows:
        click.echo("no suggestions are waiting")
        return
    tally: dict[str, int] = {}
    for n, row in enumerate(rows, 1):
        outcome = _review_one(obj.store, row, catalog_dir, f"{n}/{len(rows)}")
        if outcome == "quit":
            break
        tally[outcome] = tally.get(outcome, 0) + 1
    click.echo("done: " + (", ".join(f"{v} {k}" for k, v in tally.items()) or "nothing decided"))


def _review_one(store, row, root, where) -> str:
    doc, slug = None, row["slug"]
    while True:
        cat = catalog.load(root)
        problem = None
        try:
            doc = doc or suggest.entity_to_doc(store, row, root)
            suggest.check_doc(row["type"], slug, doc, root)
            problem = suggest.slug_conflict(store, row["type"], slug, root, row["entity"])
        except suggest.SuggestError as exc:
            problem = str(exc)
        click.secho(f"\n=== {where}: {row['type']} suggested by {row['user']} ({row['via']}), {suggest.age(row['created'])} ===", bold=True)
        if doc is not None:
            click.echo(catalog_text.to_text(row["type"], slug, doc, cat))
        if problem:
            click.secho(f"cannot be accepted yet: {problem}", fg="red")
        choice = click.prompt("[a]ccept  [e]dit  [d]rop  [l]ater  [q]uit", type=click.Choice(list("aedlq")), default="l", show_choices=False)
        if choice == "l":
            return "left"
        if choice == "q":
            return "quit"
        if choice == "d":
            if click.confirm("Drop this suggestion for good (the user keeps their copy)?"):
                suggest.drop(store, row)
                return "dropped"
        elif choice == "a" and doc is not None:
            try:
                path = suggest.accept(store, row, root, doc, slug)
            except suggest.SuggestError as exc:
                click.secho(f"not accepted: {exc}", fg="red")
                continue
            click.echo(f"accepted: wrote {path}")
            return "accepted"
        elif choice == "e" and doc is not None:
            text = catalog_text.to_text(row["type"], slug, doc, cat, "Edit, save and quit. Lines starting with # are ignored.\n"
                                        f"Suggested by {row['user']} ({row['via']}).")
            while True:
                edited = click.edit(text, extension=".txt")
                if edited is None:
                    break  # unchanged
                try:
                    slug, doc = catalog_text.from_text(row["type"], edited, doc, cat)
                    break
                except suggest.SuggestError as exc:
                    click.secho(f"could not read that: {exc}", fg="red")
                    text = edited
                    if not click.confirm("Edit again?", default=True):
                        break


@catalog_.command("dump")
@DIR_OPT
@click.option("--overwrite", is_flag=True, help="Replace files that already exist.")
@click.pass_obj
def catalog_dump(obj, catalog_dir, overwrite):
    """Write the JSON file of every accepted suggestion (they are also written when accepted)."""
    written, skipped = suggest.dump_all(obj.store, catalog_dir, overwrite)
    for p in written:
        click.echo(f"wrote {p}")
    click.echo(f"{len(written)} written, {len(skipped)} already there" + ("" if overwrite or not skipped else " (use --overwrite to replace)"))


# -- doctor ----------------------------------------------------------------------------------------
def _finding_arg(store, ident):
    """The finding a number or check name refers to."""
    f = store.finding(int(ident) if str(ident).isdigit() else str(ident))
    if not f:
        raise click.ClickException(f"no such finding: {ident} (see `feed-me doctor list`)")
    return f


def _pending(store, ident):
    return [_finding_arg(store, ident)] if ident else store.findings("pending")


def _tally_text(t: dict) -> str:
    return ", ".join(f"{v} {k}" for k, v in t.items() if v) or "nothing"


@main.group("doctor", invoke_without_command=True)
@click.option("--check", "only", default=None, help="Run only this check: " + ", ".join(doctor.CHECKS) + ".")
@DIR_OPT
@click.pass_context
def doctor_(ctx, only, catalog_dir):
    """Look for problems in the database and work through fixing them.

    On its own this runs the checks and files what they find in the review queue (one finding per check; running it
    again refreshes the findings and keeps earlier decisions).  Then `doctor review` goes through the queue,
    `doctor list` shows it, `doctor llm` has the LLM answer the items you delegated, `doctor prompt` writes a prompt
    for an agent of your own and `doctor apply` applies the form it returns.

    A line whose ingredient the catalog lacks is answered `+slug` and the form describes the new ingredient in a block;
    it is added to the catalog's ingredients.json (commit that file) and the line is linked to it.  The LLM may propose
    such ingredients too; they wait in the form for you to confirm.

    The `item-art` check finds catalog ingredients and equipment that are drawn by a default picture.  Give one a drawing
    by answering `svg` with an <svg> drawing under the line, or the path of an .svg file; the LLM draws them too (a few at a
    time), and its drawings wait for your confirmation like proposed ingredients: `doctor preview` writes a page that shows
    them, and `doctor accept` (or `a` in the review) accepts them all.
    """
    ctx.obj.catalog_dir = catalog_dir
    if ctx.invoked_subcommand:
        return
    try:
        results = doctor.run_checks(ctx.obj.store, only, catalog_dir)
    except doctor.DoctorError as exc:
        raise click.ClickException(str(exc))
    for r in results:
        click.echo(f"{r['check']:<16} {r['queued']} to look at ({r['new']} new), finding #{r['finding']}")
    if any(r["queued"] for r in results):
        click.echo("run `feed-me doctor review` to go through them")
    else:
        click.echo("nothing to fix")


@doctor_.command("list")
@click.option("-a", "--all", "show_all", is_flag=True, help="Include findings with nothing left to do.")
@click.pass_obj
def doctor_list(obj, show_all):
    """List the review queue."""
    rows = obj.store.findings(None if show_all else "pending")
    if not rows:
        click.echo("(nothing queued; run `feed-me doctor` to check)")
    for f in rows:
        c = doctor.counts(f)
        click.echo(f"#{f['id']:<3} {f['check_name']:<16} {f['status']:<8} {c['open']} open"
                   + (f" ({c['proposed']} proposed)" if c["proposed"] else "") + f", {c['delegated']} with the LLM, {c['kept']} kept   "
                   f"checked {suggest.age(f['checked'])}")


@doctor_.command("review")
@click.argument("finding", required=False)
@click.pass_obj
def doctor_review(obj, finding):
    """Go through the queued findings: edit the form, delegate to the LLM, or get a prompt for your own agent.

    Editing opens the form in $VISUAL / $EDITOR.  Answer the lines you can and close it: those are applied, the rest stay
    in the queue.  Mark a line `llm` to leave it to the LLM.
    """
    rows = _pending(obj.store, finding)
    if not rows:
        click.echo("nothing is waiting (run `feed-me doctor` to check)")
        return
    for f in rows:
        if _review_finding(obj, f) == "quit":
            break


def _review_finding(obj, f) -> str:
    store = obj.store
    while True:
        f = store.finding(f["id"])
        c = doctor.counts(f)
        if not (c["open"] or c["delegated"]):
            click.echo(f"#{f['id']} {f['check_name']}: nothing left to do")
            return "done"
        check = doctor.CHECKS[f["check_name"]]
        click.secho(f"\n=== #{f['id']} {check.title}: {c['open']} open" + (f" ({c['proposed']} proposed)" if c["proposed"] else "")
                    + f", {c['delegated']} with the LLM, {c['kept']} kept ===", bold=True)
        for i in [i for i in f["items"] if i["state"] != doctor.KEPT][:12]:
            click.echo(f"  {i['n']:>3}  {check.describe(i)[:60]:<46} in {i['where']} ({i['owner']})" + ("   [llm]" if i["state"] == doctor.DELEGATED else "")
                       + ("   [proposed]" if i.get("draft") else "") + (f"   {i['why']}" if i.get("why") and (not i.get("draft") or i["why"].startswith("could not")) else ""))
        if c["open"] + c["delegated"] > 12:
            click.echo(f"  ... and {c['open'] + c['delegated'] - 12} more")
        menu = {"e": "edit the form", "d": "delegate all to the LLM", "p": "prompt for your own agent", "l": "later", "q": "quit"}
        if c["delegated"]:
            menu = {"r": f"run the LLM on the {c['delegated']} delegated", **menu}
        if c["proposed"]:
            menu = {"a": f"accept the {c['proposed']} proposed", **({"v": "view them"} if hasattr(check, "preview") else {}), **menu}
        choice = click.prompt("  " + "  ".join(f"[{k}] {v}" for k, v in menu.items()), type=click.Choice(list(menu)), default="l",
                              show_choices=False)
        if choice == "l":
            return "later"
        if choice == "q":
            return "quit"
        if choice == "e":
            _edit_finding(obj, f)
        elif choice == "d":
            click.echo(f"delegated {doctor.delegate_all(store, f, obj.catalog_dir)} item(s)")
            if click.confirm("Ask the LLM to answer them now?", default=True):
                _run_llm(obj, store.finding(f["id"]))
        elif choice == "r":
            _run_llm(obj, f)
        elif choice == "p":
            _write_prompt(obj, f)
        elif choice == "a":
            click.echo("applied: " + _tally_text(doctor.accept_proposed(store, f, obj.catalog_dir)))
        elif choice == "v":
            _write_preview(obj, f, None)


def _edit_finding(obj, f) -> None:
    store, text = obj.store, doctor.to_text(obj.store, f, root=obj.catalog_dir)
    while True:
        edited = click.edit(text, extension=".txt")
        if edited is None:
            click.echo("no changes")
            return
        decisions, problems = doctor.from_text(store, f, edited, root=obj.catalog_dir, files=True)
        for p in problems:
            click.secho(f"  could not use: {p}", fg="red")
        if problems and click.confirm("Edit again?", default=True):
            text = edited  # what was fine stays in the text
            continue
        break
    click.echo("applied: " + _tally_text(doctor.apply(store, f, decisions, root=obj.catalog_dir)) + (f"; {len(problems)} line(s) left as they were" if problems else ""))
    f = store.finding(f["id"])
    n = doctor.counts(f)["delegated"]
    if n and click.confirm(f"Ask the LLM to answer the {n} delegated item(s) now?", default=True):
        _run_llm(obj, f)


def _run_llm(obj, f) -> None:
    try:
        r = doctor.run_llm(obj.store, f, doctor.default_llm(obj.cfg), obj.catalog_dir)
    except Exception as exc:  # the LLM backends raise all sorts; the items stay delegated
        click.secho(f"the LLM could not be used: {exc}", fg="red")
        return
    click.echo(f"asked the LLM about {r['asked']}: {r['fixed']} fixed, "
               + (f"{r['proposed']} proposed to confirm (a accepts them all, e is the form), " if r["proposed"] else "")
               + f"{r['unplaced']} it could not place (back in the queue with a note)")


def _write_prompt(obj, f) -> None:
    store = obj.store
    text = doctor.agent_prompt(store, f, root=obj.catalog_dir)
    path = click.prompt("File to write the prompt to (empty: print it here)", default="", show_default=False)
    if path:
        Path(path).expanduser().write_text(text)
        click.echo(f"wrote {path}")
    else:
        click.echo("\n" + text)
    click.echo(f"Give that to your agent.  Save its reply (the filled-in lines) to a file and run:  feed-me doctor apply {f['id']} FILE")


@doctor_.command("prompt")
@click.argument("finding")
@click.option("-o", "--output", type=click.Path(dir_okay=False), default="-", help="Output file (default stdout).")
@click.pass_obj
def doctor_prompt(obj, finding, output):
    """Write a prompt for an agent of your own, that asks it to fill in the form of a finding.

    Apply its reply with `feed-me doctor apply`.
    """
    text = doctor.agent_prompt(obj.store, _finding_arg(obj.store, finding), root=obj.catalog_dir)
    if output == "-":
        click.echo(text, nl=False)
    else:
        Path(output).write_text(text)
        click.echo(f"wrote {output}", err=True)


@doctor_.command("apply")
@click.argument("finding")
@click.argument("file", type=click.File("r"), default="-")
@click.pass_obj
def doctor_apply(obj, finding, file):
    """Apply a filled-in form (an agent's reply, or an edited copy) read from FILE or stdin.

    Lines with a usable answer are applied; everything else is left in the queue.
    """
    f = _finding_arg(obj.store, finding)
    decisions, problems = doctor.from_text(obj.store, f, file.read(), root=obj.catalog_dir, files=True)
    for p in problems:
        click.secho(f"could not use: {p}", fg="red", err=True)
    click.echo("applied: " + _tally_text(doctor.apply(obj.store, f, decisions, root=obj.catalog_dir)))


@doctor_.command("accept")
@click.argument("finding", required=False)
@click.pass_obj
def doctor_accept(obj, finding):
    """Accept every proposal the LLM left in the queue (all findings, or just FINDING).

    The same as deleting the ? before each proposed answer in the form.  Look at them first with `doctor preview`
    (drawings) or `doctor review` (the form shows each proposal).
    """
    todo = [f for f in _pending(obj.store, finding) if doctor.counts(f)["proposed"]]
    if not todo:
        click.echo("nothing has been proposed")
    for f in todo:
        click.echo(f"#{f['id']} {f['check_name']}: applied: " + _tally_text(doctor.accept_proposed(obj.store, f, obj.catalog_dir)))


def _write_preview(obj, f, output) -> None:
    page = doctor.preview_html(f)
    if page is None:
        raise click.ClickException(f"#{f['id']} {f['check_name']} has no proposed drawings to view")
    path = Path(output).expanduser() if output else obj.cfg.state_dir / "doctor-preview.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page)
    click.echo(f"wrote {path} (open it in a browser: file://{path.resolve()})")


@doctor_.command("preview")
@click.argument("finding")
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None, help="Where to write the page (default: the state directory).")
@click.pass_obj
def doctor_preview(obj, finding, output):
    """Write a web page that shows the drawings proposed for a finding, to look at before accepting them."""
    _write_preview(obj, _finding_arg(obj.store, finding), output)


@doctor_.command("llm")
@click.argument("finding", required=False)
@click.pass_obj
def doctor_llm(obj, finding):
    """Have the LLM answer the items marked `llm` (all findings, or just FINDING)."""
    todo = [f for f in _pending(obj.store, finding) if doctor.counts(f)["delegated"]]
    if not todo:
        click.echo("nothing is delegated to the LLM")
    for f in todo:
        _run_llm(obj, f)


@main.command("config")
@click.pass_obj
def show_config(obj):
    """Show the effective configuration."""
    c = obj.cfg
    click.echo(f"config file : {c.source or '(none; defaults)'}")
    click.echo(f"listen      : {', '.join(f'{h}:{p}' for h, p in c.binds)}  tls={'yes' if c.tls_cert else 'no'}")
    click.echo(f"proxy       : {c.proxy_hops} hop(s) trusted, base path {c.base_path or '/'}")
    click.echo(f"database    : {c.db_path}")
    click.echo(f"pid / log   : {c.pid_path}  {c.log_path}")
    click.echo(f"PWA dir     : {c.pwa_dir or pwa.PACKAGED}")
    click.echo(f"registration: {c.registration}")
    click.echo(f"llm model   : {c.llm_model or '(llm default)'}")
