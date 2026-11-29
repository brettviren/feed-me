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


@cli.command(context_settings=CONTEXT)
@_library_options
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", type=int, default=5000, show_default=True)
@click.option("--debug", is_flag=True, help="Flask debug mode (reloads on change).")
def web(db, jsonl, user, host, port, debug):
    """Serve plain HTML views of a library: catalogs, folders, recipes, menus, dishes, ingredients, equipment and search.

    The pages show the data and what search can do, and let you make menus, record what you cooked, and add your own tags,
    ratings, notes and links.  With --db the changes are kept in the file."""
    from .web import create_app

    lib = _open(db, jsonl, user)
    if db is None:
        click.echo("note: this library is in memory, so what you change is gone when the server stops (use --db FILE to keep it)", err=True)
    create_app(lib).run(host=host, port=port, debug=debug)


def main() -> None:
    cli()
