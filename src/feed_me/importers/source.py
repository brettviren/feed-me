"""What the parsers hand to the interpreter: a recipe as its source wrote it, with no feed-me ideas in it yet."""

from dataclasses import dataclass, field

from .amounts import Qty


@dataclass
class SourceIngredient:
    raw: str  # the line as written (whitespace normalized)
    text: str  # the line without its amount: the words that name the ingredient
    qty: Qty | None = None  # None: the source gave no amount
    group: str | None = None  # the ingredient section it sat in ("Filling")


@dataclass
class SourceRecipe:
    origin: str  # which source family: "open-recipe-archive" or "anymeal"
    key: str  # stable identity within that family; the same key is the same recipe on every import
    title: str
    ingredients: list[SourceIngredient] = field(default_factory=list)
    directions: str = ""  # instructions as paragraphs and numbered lines, newline separated
    yield_qty: Qty | None = None
    collection: str = ""  # a human name for where it came from, used to name the catalog it is filed in
    categories: list[str] = field(default_factory=list)  # the source's own labels
    cultures: list[str] = field(default_factory=list)
    people: list[str] = field(default_factory=list)  # who the source credits
    source_name: str | None = None  # the book or collection credited
    source_url: str | None = None
    notes: list[str] = field(default_factory=list)  # provenance sentences kept in the recipe's notes
    slug: str | None = None  # the source's own short name, when it has one
