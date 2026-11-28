"""The one shape a validation failure takes, whichever level found it."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Problem:
    """A validation failure.

    ``level`` follows docs/design/schema.md section 10: 1 shape, 2 structure and canonical form,
    3 finalize, 4 publish.  ``path`` is a JSON-pointer-like location, ``/`` for the whole document.
    """

    level: int
    path: str
    message: str

    def __str__(self) -> str:
        return f"L{self.level} {self.path or '/'}: {self.message}"


def pointer(parts) -> str:
    """JSON pointer text for a sequence of keys and indices."""
    return "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in parts)
