"""What the importers know about food words: ingredient names, shopping aisles and equipment.

These are small, deliberate tables, not a food ontology.  A guess that is wrong costs a person one edit, and every guess is
marked ``imported`` so a review can find them.  Where the tables know nothing, the answer is ``other`` (aisle) or no equipment.
"""

import re

from ..reconcile import normalize_name
from .amounts import singular

# ---- ingredient names -----------------------------------------------------------------------------------------------

PREPARATION = {  # words that describe what was done to an ingredient, not which ingredient it is
    "chopped", "minced", "sliced", "diced", "grated", "shredded", "melted", "beaten", "crushed", "sifted", "peeled", "cooked",
    "boiled", "toasted", "blanched", "mashed", "softened", "cubed", "cut", "pared", "washed", "drained", "rinsed", "trimmed",
    "halved", "quartered", "pitted", "seeded", "cored", "roasted", "scalded", "whipped", "stewed", "cleaned", "skinned",
    "shelled", "shaved", "pounded", "bruised", "broken", "torn", "packed", "divided", "separated", "thawed", "frozen",
}
SIZES = {"small", "medium", "large", "big", "little", "tiny", "huge", "heaping", "scant", "good", "nice", "fine", "finely",
         "coarsely", "thinly", "thickly", "roughly", "freshly", "well", "very", "hard", "tart"}
TRAILING_NOTE = re.compile(r"\s*[,;(]?\s*\b(to taste|as needed|if desired|for garnish|for serving|optional|divided|or more|plus more"
                           r"|at room temperature|room temperature)\b\)?\s*$", re.I)


def clean(text: str) -> str:
    """One line of text in canonical form: NFC, single spaces, no trailing whitespace or control characters."""
    import unicodedata

    text = "".join(c for c in text if c == "\n" or c == "\t" or c >= " ")
    return unicodedata.normalize("NFC", text.replace("\t", " ")).strip()


def split_name(text: str) -> tuple[str, list[str]]:
    """``"chopped almonds, blanched"`` to ``("almonds", ["chopped", "blanched"])``: the ingredient and what is said about it."""
    notes: list[str] = []
    text = clean(text)
    for m in re.finditer(r"\(([^)]*)\)", text):
        notes.append(m.group(1).strip())
    text = re.sub(r"\([^)]*\)", " ", text)
    while (m := TRAILING_NOTE.search(text)) and m.start() > 0:
        notes.insert(0, m.group(1).lower())
        text = text[: m.start()]
    head, sep, tail = text.partition(";")
    if not sep:
        head, sep, tail = text.partition(" -- ")
    if not sep:
        head, sep, tail = text.partition(",")
    if sep and head.strip():
        text = head
        notes += [n.strip() for n in re.split(r"[;,]", tail) if n.strip()]
    words = text.split()
    lead: list[str] = []
    while len(words) > 1 and (words[0].lower().strip(",") in PREPARATION or words[0].lower() in SIZES):
        lead.append(words.pop(0).strip(","))
    if lead:
        notes = [w.lower() for w in lead if w.lower() not in SIZES or w.lower() in ("small", "medium", "large", "big")] + notes
    if words and words[0].lower() == "of":
        words.pop(0)
    name = " ".join(words).strip(" .,;:-*=~#_").lower()
    return (name or clean(text).lower()), [n for n in notes if n]


def ingredient_key(name: str) -> str:
    """What makes two ingredient names the same ingredient: case, accents, punctuation and a plural s do not."""
    return normalize_name(name)


STAPLES = {"water", "salt"}

# ---- aisles ---------------------------------------------------------------------------------------------------------

_AISLES: list[tuple[str, str]] = [  # first match wins, so specific phrases come before the words they contain
    ("produce", "bell pepper|green pepper|red pepper|sweet pepper|hot pepper|chile pepper|chili pepper"),
    ("baking", "baking powder|baking soda|bicarbonate|cream of tartar|cornstarch|corn starch|cornflour|yeast|vanilla|gelatin|"
               "gelatine|shortening|food coloring|chocolate chip|cocoa|extract|arrowroot|tapioca|kudzu"),
    ("condiments", "peanut butter|apple butter|soy sauce|fish sauce|hot sauce|worcestershire|ketchup|catsup|mustard|mayonnaise|"
                   "vinegar|relish|pickle|dressing|honey|molasses|syrup|jam|jelly|jelli|sauce|olive|caper|oil|lard|miso|mirin|sake"),
    ("spices", "salt|pepper|cinnamon|nutmeg|clove|ginger|paprika|cumin|curry|turmeric|tumeric|oregano|thyme|basil|parsley|sage|"
               "rosemary|bay leaf|allspice|mace|cardamom|coriander|cilantro|dill|mint|tarragon|saffron|cayenne|chili powder|"
               "garlic powder|garlic salt|seasoning|spice|poppy|sesame|goma|mustard seed|caraway|fennel|anise|wasabi|marjoram|peppercorn"),
    ("dairy", "milk|cream|butter|margarine|cheese|parmesan|yogurt|yoghurt|buttermilk|custard|curd|whey|kefir|half and half"),
    ("refrigerated", "egg|tofu|bean curd"),
    ("seafood", "fish|shrimp|prawn|crab|lobster|oyster|clam|mussel|scallop|salmon|tuna|cod|haddock|herring|sardine|anchov|squid|"
                "eel|trout|bass|halibut|mackerel|shellfish|roe|bonito|katsuobushi|seaweed|nori|kombu|dashi"),
    ("meat", "beef|pork|lamb|mutton|veal|chicken|turkey|duck|goose|ham|bacon|sausage|steak|chop|roast|liver|kidney|tongue|"
             "suet|venison|rabbit|hare|game|brisket|rib|thigh|breast|wing|meatball|bologna|hot dog|frankfurter|ground meat"),
    ("grains", "rice|flour|bread|crumb|cracker|noodle|pasta|macaroni|spaghetti|oat|barley|wheat|cornmeal|meal|rye|millet|"
               "cereal|biscuit|roll|bun|tortilla|semolina|vermicelli|udon|soba|couscous|bran|grits|dough|oatmeal"),
    ("produce", "onion|garlic|potato|tomato|carrot|cabbage|lettuce|celery|spinach|cucumber|pepper|squash|pumpkin|bean|pea|corn|"
                "beet|turnip|radish|leek|shallot|shalot|mushroom|eggplant|cauliflower|broccoli|apple|pear|peach|plum|cherry|"
                "berry|grape|lemon|lime|orange|banana|melon|fruit|raisin|currant|date|fig|prune|apricot|cranberr|pineapple|"
                "lettuce|herb|greens|kale|parsnip|yam|radish|cress|chive|scallion|cabbage|daikon|lotus|bamboo|burdock|yuzu|"
                "persimmon|rhubarb|quince|mango|coconut|avocado|jalapeno|chile|chili|tomatillo|ginger root|peel|zest|zucchini|strawberr|asparagus|artichoke|eggplant|okra|sprout"),
    ("baking", "sugar|almond|walnut|pecan|nut|chestnut|raisin|baking|icing|frosting|marzipan|confectioner"),
    ("beverages", "wine|beer|brandy|rum|whisky|whiskey|liquor|sherry|cider|juice|tea|coffee|water|soda|cordial|gin|ale"),
    ("canned", "canned|tinned|can of|stock|broth|bouillon|consomme|applesauce|puree|paste"),
]
_AISLE_RES = [(a, re.compile(r"(?<![a-z])(?:" + p + r")(?:e?s)?(?![a-z])")) for a, p in _AISLES]
# water and juice are in beverages but a recipe's "water" is a staple: the aisle stays beverages-free
_OVERRIDE = {"water": "other", "ice": "frozen", "ice water": "other"}


def aisle_of(name: str) -> str:
    """A guess at the shopping aisle of an ingredient from its name; ``other`` when nothing matches."""
    n = name.lower()
    if n in _OVERRIDE:
        return _OVERRIDE[n]
    words = " ".join(singular(w) for w in re.split(r"[^a-z]+", n) if w)
    for aisle, rx in _AISLE_RES:
        if rx.search(words):
            return aisle
    return "other"


# ---- equipment ------------------------------------------------------------------------------------------------------

EQUIPMENT: list[tuple[str, str]] = [  # (name, regex over lowercased directions); a text that says two names gets both
    ("dutch oven", r"dutch oven"),
    ("oven", r"\boven\b|\bbake\b|\bbaked\b|\bbaking\b|\broast(?:ed)?\b"),
    ("slow cooker", r"slow[- ]cooker|crock[- ]?pot|crockery cooker|crock pot"),
    ("microwave", r"microwave"),
    ("grill", r"\bgrill(?:ed)?\b|barbecue"),
    ("broiler", r"\bbroil(?:er|ed)?\b"),
    ("skillet", r"skillet|frying[- ]pan|fry[- ]pan|frypan|\bspider\b"),
    ("wok", r"\bwok\b"),
    ("saucepan", r"sauce[- ]?pan"),
    ("stockpot", r"stock[- ]?pot|soup[- ]?pot|\bkettle\b|\bpot\b|\bcasserole\b"),
    ("double boiler", r"double[- ]boiler"),
    ("steamer", r"\bsteamer\b|\bsteam(?:ed)?\b"),
    ("baking sheet", r"baking sheet|cookie sheet|sheet pan|jelly[- ]roll pan|baking tray"),
    ("loaf pan", r"loaf pan|bread pan"),
    ("cake pan", r"cake pan|cake tin|springform|bundt|layer pan"),
    ("pie plate", r"pie plate|pie pan|pie dish|pie tin"),
    ("muffin tin", r"muffin (?:tin|pan|cup)|gem pan"),
    ("baking dish", r"baking dish|baking pan|roasting pan|casserole dish|baking tin"),
    ("blender", r"blender|liquidi[sz]er"),
    ("food processor", r"food processor"),
    ("mixer", r"\bmixer\b|electric beater|egg beater"),
    ("colander", r"colander|strainer|\bsieve\b"),
    ("rolling pin", r"rolling[- ]pin"),
    ("mixing bowl", r"\bbowl\b"),
    ("refrigerator", r"refrigerat|\bchill(?:ed)?\b|\bicebox\b"),
    ("pan", r"\bpan\b"),
]
_EQUIPMENT_RES = [(n, re.compile(p)) for n, p in EQUIPMENT]
_SPECIFIC_PAN = {"skillet", "saucepan", "stockpot", "baking sheet", "loaf pan", "cake pan", "pie plate", "muffin tin",
                 "baking dish", "double boiler", "wok"}


def equipment_in(directions: str) -> list[str]:
    """Names of the equipment the directions use, in the order of the table (so the result is stable)."""
    text = directions.lower()
    found = [n for n, rx in _EQUIPMENT_RES if rx.search(text)]
    if "dutch oven" in found and "oven" in found and not re.search(r"(?<!dutch )\boven\b", text):
        found.remove("oven")  # "dutch oven" is not an oven
    if "pan" in found and _SPECIFIC_PAN & set(found):
        found.remove("pan")  # a bare "pan" after a named one is the same pan
    return found
