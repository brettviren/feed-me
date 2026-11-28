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


def main() -> None:
    cli()
