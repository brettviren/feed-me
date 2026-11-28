"""Unit vocabulary (schema.md 1.3) read from ``schema/units.json``."""

from decimal import Decimal

from . import schema


class Units:
    def __init__(self, doc: dict):
        self.mass = {u: Decimal(f) for u, f in doc["mass"].items()}
        self.volume = {u: Decimal(f) for u, f in doc["volume"].items()}
        self.reserved = set(doc["reserved"])
        self.dimension = {**{u: "mass" for u in self.mass}, **{u: "volume" for u in self.volume}}

    def kind(self, unit: str) -> str:
        """``mass``, ``volume`` or ``count`` (every other word, including reserved ones)."""
        return self.dimension.get(unit, "count")


UNITS = Units(schema.units_document())
