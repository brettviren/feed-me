# feed-me text format (generation 1)

The human-oriented form for authoring and editing drafts, and for LLM output.  It is a **lossless view of a draft body**
(docs/design/schema.md section 9): `text -> JSON -> text` reaches a fixed point after one pass, and `JSON -> text -> JSON`
returns the same body (with `keys=True` exactly, with `keys=False` up to the choice of part keys).  Parser and renderer are
`feed_me.text`.

Supported entities: `ingredient`, `equipment`, `recipe`, `menu`.  Dishes and meals are made from cook sessions and are
not authored as text.

## Lexical rules

- UTF-8, `\n` line ends, indentation of **two spaces** per level, no tabs.  Levels used: 0 (header, section/block heads),
  1 (block fields and section items), and deeper only inside text blocks.
- A line whose first non-blank character is `#` followed by a space (or nothing) is a **comment** and is dropped.  Comments
  are not preserved.  Inside a text block `#` lines are text.
- A blank line separates nothing, except that it is kept inside a text block.
- `key: value` is a **field**.  The value is whatever follows the colon and **one** space.  A key is `[a-z][a-z0-9_]*`.
- A value that is exactly `|` introduces a **text block**: the following lines, indented two more spaces than the key, with that
  indentation removed and trailing blank lines dropped.  Single-line values never need it.  A text containing a newline is
  always rendered as a block.
- A trailing ` ^xxxxxxxx` (8 characters of `a-z2-7`) on a block head, an ingredient line, a name in an `out:` list or an
  allocation is a **key marker**: the stable key of that part.  It is written only when the text is a draft being edited
  (`keys=True`).  A part with no marker gets a fresh random key.

## Grammar (EBNF)

```
document   = entity-line , { header-field } , { section } ;
entity-line= type , ":" , " " , name ;                  (* type = ingredient | equipment | recipe | menu *)
header-field = field ;                                   (* indent 0 *)
section    = ingredients | block ;

ingredients= "ingredients:" , NL , { INDENT , ingredient-line , NL } ;
ingredient-line = food-ref , " = " , qty , [ " as " , handle ] , [ marker ] ;

block      = food-block | step-block | member-block ;
food-block = "food:" , " " , handle , [ marker ] , NL , { INDENT , field , NL } ;
step-block = "step:" , [ " " , [ name ] ] , [ marker ] , NL , { INDENT , field , NL } ;
member-block = "member:" , " " , label , [ marker ] , NL , { INDENT , field , NL } ;

field      = key , ":" , [ " " , value ] ;
marker     = " ^" , key8 ;
handle     = name | quoted | anon ;                     (* how steps refer to a food *)
anon       = "_" , { word-char } ;                      (* an unnamed food: no name is stored *)
food-ref   = [ "@" | "?" | "+" ] , ( word-slug | quoted | raw-id ) ;
qty        = decimal , " " , unit ;
duration   = [ N "h" ] , [ N "m" ] , [ N "s" ] ;        (* at least one part; 0 is written 0s *)
```

## Entity header

The first line is `type: name` (`recipe: Aloo gobi`).  Then, at indent 0, any of the fields below.  Fields are
written in this order by the renderer.

Common to every entity: `slug` (the suggested slug name, without the type), `lid`, `author`, `from` (version IDs, space
separated), `title`, `description`, `tags` (words), `media` (repeatable), `link` (repeatable).

| Key | Value |
|-----|-------|
| `slug` | `aloo-gobi`.  The envelope's suggested slug, not part of the body |
| `lid`, `author` | UUIDs.  Optional when the caller supplies them (a new document) |
| `media` | `<bid> <mime> [ \| <alt> [ \| <caption> ] ]` |
| `link` | `[<kind>] <url> [ \| <title> ]` with kind in `source wikipedia video other` |
| `credit` | `<role> <name> [ \| <url> ]` with role in `person source llm adapted_from` |

Ingredient: `aisle`, `animal`, `allergens` (words), `staple: yes`, `density` (decimal), `grams_per` (`each=110 clove=3`),
`nutrition` (`kcal=40 protein=1.1`).

Equipment: `capacity` (integer), `state` (repeatable: `temp_c C tolerance=10`), `volume` (a quantity), `aisle`.

Recipe and menu: `notes`, `course` (words), `culture` (words), `region`, `difficulty` (integer 1..5), `credit`.

## Foods

An **initial** food bound to an ingredient is one line in the `ingredients:` section:

```
ingredients:
  potato = 3 each
  +neutral-oil = 3 tbsp
  ?"all-purpose flour" = 2 cup
  salt = 1 tsp as salt-for-pan
```

A **food reference** is a slug (`potato`), `+slug` (a new ingredient that does not exist yet, kept as an unresolved
reference with a hint), `?text` or `?"text"` (an unresolved reference), or `@<id>` (a raw lineage or version ID).  The
**handle** by which steps refer to the food is the slug or text without its prefix, or the `as` name.

Any other food is written as a block when it needs more than a name, and otherwise exists implicitly by being named in a
step's `out:` list:

```
food: hot oven
  virtual: yes
  holds: o1
food: Aloo gobi
  qty: 4 portion
```

Food block fields: `ingredient`, `qty`, `virtual: yes`, `holds` (allocation labels), `max_hold` (duration), `nutrition`, `seq`,
`title`, `description`, `tags`, `media`, `link`.  A handle that starts with `_` is **anonymous**: the food has no `name`.

## Steps

```
step: Cube the potatoes
  time: 10m active 6m
  in: potato
  out: cubed potatoes
  with: cutting-board, chef-knife
  text: Cut the potatoes into 2 cm cubes.
```

`in` and `out` are comma-separated food handles (quote a handle that contains a comma: `"sauce, thick"`).  A food named in
a step's `out:` is created if no block or ingredient line declared it.  The handle `_1` is an unnamed food.

| Field | Value |
|-------|-------|
| `time` | `<duration> [active <duration>]` |
| `cooks` | integer |
| `with` | comma-separated allocations: `<equipment-ref> [@200C] [count=2] [load=0] [key=value ...] [#label] [^akey]`.  `@200C` means `temp_c=200` |
| `loads` | `label=n ...`: capacity this step puts on held allocations |
| `scaling` | `active=0.4 passive=0 load=1` |
| `auto: yes` | a structural step made by tooling |
| `text` | the instructions |
| `seq`, `title`, `description`, `tags`, `media`, `link` | as for foods |

A food that is consumed by **more than one** step is a partition.  The parser inserts the partition step (`auto: yes`,
`time: 0s`) just before the first consumer, and the renderer folds it back when it can (only without keys, and only when
re-parsing restores exactly the same document).  Otherwise it is written as an explicit step.

## Ordering

Nodes appear in the text in `seq` order.  When a node has no explicit `seq:` field the parser gives it its **rank**: the position
among steps (`1..n`), or among initial foods; produced foods get none.  A document whose `seq` values are not those ranks
renders explicit `seq: N` (or `seq: -` for none) on the nodes that differ, which forces them out of the compact
`ingredients:` form.

## Menus

```
menu: Pie night
member: m1
  recipe: apple-pie
  scale: 2
step: Serve
  in: m1.abcdefgh, side-salad
```

`member:` blocks name a menu member by a label.  A step consumes a member's final food as `label.pkey` (the part key of that
food in the member recipe).  Labels are not stored: members get keys.

## What the text format cannot say

- two foods of one graph with the same name (handles must be unique),
- a hint on an unresolved reference other than `type:text` (`+slug` form),
- anything in a dish or meal.

The renderer raises `TextError` for these rather than writing text that would parse to something else.
