"""feed-me: recipes, meal prep and sharing."""


def main() -> None:
    from .cli import main as cli_main

    cli_main()
