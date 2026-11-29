-- feed-me sqlite schema, layout 1 (the baseline; later layouts are in migrations/).  See docs/design/schema.md section 9 and docs/design/identity.md.
--
-- Authority:  `version.body` (the canonical bytes of a hashed body) is the only authoritative copy of class C content.
-- Every table named version_* or ingredient_use/equipment_use and the FTS table are *derived indexes* that
-- store.rebuild_indexes() can drop and recompute from the bytes.  Class P records are ordinary rows: principals as
-- `record` + `item` (one row per collection item, so two writers merge by eid), relation rows in their own tables.

PRAGMA foreign_keys = ON;

CREATE TABLE meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
) WITHOUT ROWID;
-- layout: the table layout (evolution.md 10).  indexed_generation: the highest data generation the derived indexes cover.
INSERT INTO meta VALUES ('layout', '1');
INSERT INTO meta VALUES ('indexed_generation', '0');

-- ---------------------------------------------------------------------------------------------------------------
-- Class C: lineages, versions, drafts, blobs
-- ---------------------------------------------------------------------------------------------------------------

-- A lineage exists from its first draft.  Type and owner never change.
CREATE TABLE lineage (
  lid    TEXT PRIMARY KEY CHECK (length(lid) = 36),
  type   TEXT NOT NULL CHECK (type IN ('ingredient', 'equipment', 'recipe', 'menu', 'dish', 'meal')),
  author TEXT NOT NULL CHECK (length(author) = 36)
) WITHOUT ROWID;

CREATE TRIGGER lineage_immutable BEFORE UPDATE ON lineage
BEGIN SELECT RAISE(ABORT, 'a lineage never changes its type or author'); END;

CREATE TABLE version (
  vid        TEXT PRIMARY KEY CHECK (vid GLOB 'sha256:*' AND length(vid) = 71),
  lid        TEXT NOT NULL REFERENCES lineage (lid),
  type       TEXT NOT NULL,
  author     TEXT NOT NULL,
  schema_gen INTEGER NOT NULL CHECK (schema_gen >= 1),
  body       BLOB NOT NULL,                              -- canonical UTF-8 bytes; vid is their SHA-256
  env        TEXT CHECK (env IS NULL OR json_valid(env)) -- unhashed envelope metadata
) WITHOUT ROWID;
CREATE INDEX version_by_lineage ON version (lid);
CREATE INDEX version_by_type ON version (type, author);

-- Only the owner appends to a lineage, and type is fixed (identity 5.4).
CREATE TRIGGER version_matches_lineage BEFORE INSERT ON version
WHEN NOT EXISTS (SELECT 1 FROM lineage l WHERE l.lid = NEW.lid AND l.author = NEW.author AND l.type = NEW.type)
BEGIN SELECT RAISE(ABORT, 'version does not match its lineage (author or type): lineage claim conflict'); END;

-- Nothing edits a version (identity rule 1).
CREATE TRIGGER version_immutable BEFORE UPDATE ON version
BEGIN SELECT RAISE(ABORT, 'versions are immutable'); END;

-- The working copy of a lineage.  `body` is canonical JSON text of the draft body.
CREATE TABLE draft (
  lid   TEXT PRIMARY KEY REFERENCES lineage (lid),
  base  TEXT REFERENCES version (vid),
  body  TEXT NOT NULL CHECK (json_valid(body)),
  stamp TEXT NOT NULL DEFAULT ''
) WITHOUT ROWID;

CREATE TABLE blob (
  bid  TEXT PRIMARY KEY CHECK (bid GLOB 'sha256:*' AND length(bid) = 71),
  mime TEXT NOT NULL,
  data BLOB NOT NULL
) WITHOUT ROWID;

-- ---------------------------------------------------------------------------------------------------------------
-- Derived indexes of versions (rebuilt from version.body)
-- ---------------------------------------------------------------------------------------------------------------

-- Citations may dangle, so no foreign key on the cited ID.
CREATE TABLE version_prev (
  vid  TEXT NOT NULL REFERENCES version (vid) ON DELETE CASCADE,
  prev TEXT NOT NULL,
  PRIMARY KEY (vid, prev)
) WITHOUT ROWID;
CREATE INDEX version_prev_by_prev ON version_prev (prev);

CREATE TABLE version_from (
  vid  TEXT NOT NULL REFERENCES version (vid) ON DELETE CASCADE,
  cite TEXT NOT NULL,
  PRIMARY KEY (vid, cite)
) WITHOUT ROWID;
CREATE INDEX version_from_by_cite ON version_from (cite);

-- Dependencies: what a share must carry.  `role` is the entity type the reference must name.
CREATE TABLE version_dep (
  vid  TEXT NOT NULL REFERENCES version (vid) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('ingredient', 'equipment', 'recipe', 'graph')),
  dep  TEXT NOT NULL,
  PRIMARY KEY (vid, role, dep)
) WITHOUT ROWID;
CREATE INDEX version_dep_by_dep ON version_dep (dep);

CREATE TABLE version_blob (
  vid TEXT NOT NULL REFERENCES version (vid) ON DELETE CASCADE,
  bid TEXT NOT NULL,
  PRIMARY KEY (vid, bid)
) WITHOUT ROWID;

CREATE TABLE version_tag (
  vid TEXT NOT NULL REFERENCES version (vid) ON DELETE CASCADE,
  tag TEXT NOT NULL,
  PRIMARY KEY (vid, tag)
) WITHOUT ROWID;
CREATE INDEX version_tag_by_tag ON version_tag (tag);

-- Edges of a graph, for queries across graphs.  A graph is otherwise always read whole from version.body.
CREATE TABLE version_edge (
  vid  TEXT NOT NULL REFERENCES version (vid) ON DELETE CASCADE,
  step TEXT NOT NULL,
  food TEXT NOT NULL,                      -- pkey, or mkey.pkey of a menu member's food
  dir  TEXT NOT NULL CHECK (dir IN ('in', 'out')),
  PRIMARY KEY (vid, step, food, dir)
) WITHOUT ROWID;

CREATE TABLE ingredient_use (
  vid        TEXT NOT NULL REFERENCES version (vid) ON DELETE CASCADE,
  food       TEXT NOT NULL,
  ingredient TEXT NOT NULL,
  qty_v      TEXT,
  qty_u      TEXT,
  PRIMARY KEY (vid, food)
) WITHOUT ROWID;
CREATE INDEX ingredient_use_by_ingredient ON ingredient_use (ingredient);

CREATE TABLE equipment_use (
  vid       TEXT NOT NULL REFERENCES version (vid) ON DELETE CASCADE,
  step      TEXT NOT NULL,
  akey      TEXT NOT NULL,
  equipment TEXT NOT NULL,
  PRIMARY KEY (vid, step, akey)
) WITHOUT ROWID;
CREATE INDEX equipment_use_by_equipment ON equipment_use (equipment);

-- Keyword search (SQLite FTS5).
CREATE VIRTUAL TABLE version_fts USING fts5 (vid UNINDEXED, name, title, description, text);

-- The versions of a lineage that no other version lists in `prev`: normally one, more than one means divergence.
CREATE VIEW lineage_head AS
SELECT v.lid, v.vid
FROM version v
WHERE NOT EXISTS (SELECT 1 FROM version_prev p JOIN version c ON c.vid = p.vid WHERE p.prev = v.vid AND c.lid = v.lid);

-- ---------------------------------------------------------------------------------------------------------------
-- Class P: principals and collaborative collections
-- ---------------------------------------------------------------------------------------------------------------

-- user, kitchen, catalog, store, shopping_list, session, share_grant, attribute, contact.
-- `doc` holds every field except the common ones and the item collections.
CREATE TABLE record (
  id      TEXT PRIMARY KEY CHECK (length(id) = 36),
  type    TEXT NOT NULL,                       -- not constrained: a newer generation may add record types
  owner   TEXT NOT NULL,
  created TEXT NOT NULL,
  stamp   TEXT NOT NULL,
  deleted INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1)),
  doc     TEXT NOT NULL CHECK (json_valid(doc))
) WITHOUT ROWID;
CREATE INDEX record_by_owner ON record (owner, type);

-- One row per collection item, so writers merge by (record, coll, eid).  `pos` keeps the document's order.
CREATE TABLE item (
  record_id TEXT NOT NULL REFERENCES record (id) ON DELETE CASCADE,
  coll      TEXT NOT NULL,
  eid       TEXT NOT NULL,
  pos       INTEGER NOT NULL,
  stamp     TEXT NOT NULL,
  deleted   INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1)),
  doc       TEXT NOT NULL CHECK (json_valid(doc)),
  PRIMARY KEY (record_id, coll, eid)
) WITHOUT ROWID;

-- Which content an external attribute is about (derived from record.doc for type 'attribute').
CREATE TABLE attribute_target (
  attribute_id TEXT NOT NULL REFERENCES record (id) ON DELETE CASCADE,
  lid   TEXT,
  vid   TEXT,
  pkey  TEXT,
  tag   TEXT
);
CREATE INDEX attribute_target_by_lid ON attribute_target (lid);
CREATE INDEX attribute_target_by_vid ON attribute_target (vid);
CREATE INDEX attribute_target_by_tag ON attribute_target (tag);

CREATE TABLE advisory (
  id      TEXT PRIMARY KEY CHECK (length(id) = 36),
  owner   TEXT NOT NULL,
  created TEXT NOT NULL,
  stamp   TEXT NOT NULL,
  deleted INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1)),
  target  TEXT NOT NULL,
  advice  TEXT NOT NULL CHECK (advice IN ('superseded', 'retracted', 'unsafe')),
  by      TEXT,
  reason  TEXT NOT NULL
) WITHOUT ROWID;
CREATE INDEX advisory_by_target ON advisory (target);

-- Relation rows, keyed by their natural key.
CREATE TABLE publication (
  owner     TEXT NOT NULL,
  vid       TEXT NOT NULL,
  lid       TEXT NOT NULL,
  at        TEXT NOT NULL,
  withdrawn TEXT,
  stamp     TEXT NOT NULL,
  deleted   INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1)),
  PRIMARY KEY (owner, vid)
) WITHOUT ROWID;
CREATE INDEX publication_by_lid ON publication (lid);

CREATE TABLE equiv (
  owner     TEXT NOT NULL,
  scope     TEXT NOT NULL,
  member    TEXT NOT NULL,
  canonical TEXT NOT NULL,
  method    TEXT NOT NULL CHECK (method IN ('self', 'ekey', 'manual')),
  profile   TEXT NOT NULL,
  decided   TEXT NOT NULL,
  stamp     TEXT NOT NULL,
  deleted   INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1)),
  PRIMARY KEY (scope, member)
) WITHOUT ROWID;
CREATE INDEX equiv_by_canonical ON equiv (scope, canonical);

CREATE TABLE slug (
  owner     TEXT NOT NULL,
  namespace TEXT NOT NULL,
  name      TEXT NOT NULL,
  lid       TEXT NOT NULL,
  stamp     TEXT NOT NULL,
  deleted   INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1)),
  PRIMARY KEY (namespace, name)
) WITHOUT ROWID;
CREATE INDEX slug_by_lid ON slug (lid);
