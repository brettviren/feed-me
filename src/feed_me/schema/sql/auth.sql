-- Backend-only state for accounts, devices, invites, approvals and notices (docs/design/id-auth.md 6.1, 11.3).
--
-- None of this is exported, bundled or replicated to a device.  It does not take part in generations or layout migrations: the
-- script is idempotent, runs every time a store opens, and later changes to these tables are made here with guarded ALTERs.
-- (`contact` is the user's own data and is an ordinary class P record, not a table here.)

CREATE TABLE IF NOT EXISTS account (
  uid           TEXT PRIMARY KEY,                -- the primary uid
  handle        TEXT NOT NULL,
  registered    TEXT NOT NULL,
  capabilities  TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(capabilities)),
  quota         TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(quota)),
  recovery_hash TEXT,
  deleted       INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1))
) WITHOUT ROWID;
CREATE UNIQUE INDEX IF NOT EXISTS account_by_handle ON account (handle) WHERE deleted = 0;

-- Every uid an account owns, the primary included (id-auth 6.3).
CREATE TABLE IF NOT EXISTS account_uid (
  uid     TEXT PRIMARY KEY,
  account TEXT NOT NULL REFERENCES account (uid),
  added   TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS device (
  id         TEXT PRIMARY KEY,                   -- minted by the device
  account    TEXT NOT NULL REFERENCES account (uid),
  label      TEXT NOT NULL,
  scope      TEXT NOT NULL CHECK (scope IN ('full', 'cook', 'view')),
  kitchen    TEXT,                               -- a cook device is bound to one kitchen
  cred_hash  TEXT NOT NULL UNIQUE,               -- sha256 of the device's token
  key        TEXT,                               -- the device's public key, for a later key-based scheme
  created    TEXT NOT NULL,
  last_seen  TEXT NOT NULL,
  expires    TEXT,                               -- slides forward with use
  state      TEXT NOT NULL CHECK (state IN ('pending', 'active', 'revoked')),
  claim_uid  TEXT,                               -- a uid this device brings that the account does not own yet
  invite     TEXT
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS device_by_account ON device (account, state);

CREATE TABLE IF NOT EXISTS invite (
  id        TEXT PRIMARY KEY,
  purpose   TEXT NOT NULL CHECK (purpose IN ('device', 'introduction', 'kitchen', 'register')),
  issuer    TEXT,                                -- the account that issued it; NULL for the admin
  account   TEXT,                                -- the account a device invite adds a device to
  code_hash TEXT NOT NULL UNIQUE,                -- HMAC of the code under a secret kept outside the database
  kind      TEXT NOT NULL CHECK (kind IN ('typed', 'long')),
  scope     TEXT,
  kitchen   TEXT,
  role      TEXT,
  until     TEXT,
  selector  TEXT CHECK (selector IS NULL OR json_valid(selector)),
  handle    TEXT,                                -- the issuer's handle (typed codes are redeemed with it) or the one proposed for a new account
  created   TEXT NOT NULL,
  expires   TEXT NOT NULL,
  state     TEXT NOT NULL CHECK (state IN ('open', 'used', 'cancelled'))
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS approval (
  id        TEXT PRIMARY KEY,
  subject   TEXT NOT NULL CHECK (subject IN ('device', 'contact', 'kitchen', 'step_up')),
  requester TEXT NOT NULL,                       -- a device ID (device, step_up) or a uid (contact, kitchen)
  issuer    TEXT NOT NULL,                       -- the account that decides; '' is the admin
  check_text TEXT NOT NULL,
  state     TEXT NOT NULL CHECK (state IN ('pending', 'approved', 'denied', 'used')),
  data      TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(data)),
  created   TEXT NOT NULL,
  decided   TEXT
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS approval_by_issuer ON approval (issuer, state);

CREATE TABLE IF NOT EXISTS notice (
  n       INTEGER PRIMARY KEY AUTOINCREMENT,     -- the cursor devices poll with
  account TEXT NOT NULL,
  kind    TEXT NOT NULL,
  subject TEXT,
  data    TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(data)),
  at      TEXT NOT NULL,
  read    TEXT
);
CREATE INDEX IF NOT EXISTS notice_by_account ON notice (account, n);

-- Failed code redemptions, for rate limits that survive a restart (id-auth 8.2).
CREATE TABLE IF NOT EXISTS auth_failure (
  target  TEXT NOT NULL,                         -- the account a code was tried against
  address TEXT NOT NULL,
  at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS auth_failure_by_target ON auth_failure (target, at);
CREATE INDEX IF NOT EXISTS auth_failure_by_address ON auth_failure (address, at);

-- One side of an in-person contact exchange, waiting for the other (id-auth 7.4).
CREATE TABLE IF NOT EXISTS scan (
  a           TEXT NOT NULL,                     -- the account that scanned
  b           TEXT NOT NULL,                     -- the account it scanned
  fingerprint TEXT,
  at          TEXT NOT NULL,
  PRIMARY KEY (a, b)
) WITHOUT ROWID;

-- Per-day counters for quotas on costly requests (LLM, blobs, imports).
CREATE TABLE IF NOT EXISTS usage (
  account TEXT NOT NULL,
  name    TEXT NOT NULL,
  day     TEXT NOT NULL,
  n       INTEGER NOT NULL,
  PRIMARY KEY (account, name, day)
) WITHOUT ROWID;

-- The change log the protocol's feeds are made from (docs/design/protocol.md 7.3).  Triggers append one row per write to a replicated
-- table, so nothing in the store has to know about it.  A subscription reads the rows after its cursor and decides, for each, whether
-- the account may see the thing now.  The log may be trimmed behind the oldest cursor anyone still holds; a cursor older than the
-- trim answers `410 cursor-expired` and the device resyncs from null.
CREATE TABLE IF NOT EXISTS change (
  seq  INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,                            -- version | blob | draft | record | equiv | slug | publication | advisory
  key  TEXT NOT NULL                             -- the vid, bid, lid, record id, or `a/b` of the relation's key
);
CREATE INDEX IF NOT EXISTS change_by_kind ON change (kind, seq);

CREATE TRIGGER IF NOT EXISTS change_version_i AFTER INSERT ON version BEGIN INSERT INTO change (kind, key) VALUES ('version', NEW.vid); END;
CREATE TRIGGER IF NOT EXISTS change_blob_i AFTER INSERT ON blob BEGIN INSERT INTO change (kind, key) VALUES ('blob', NEW.bid); END;
CREATE TRIGGER IF NOT EXISTS change_draft_i AFTER INSERT ON draft BEGIN INSERT INTO change (kind, key) VALUES ('draft', NEW.lid); END;
CREATE TRIGGER IF NOT EXISTS change_draft_u AFTER UPDATE ON draft BEGIN INSERT INTO change (kind, key) VALUES ('draft', NEW.lid); END;
CREATE TRIGGER IF NOT EXISTS change_record_i AFTER INSERT ON record BEGIN INSERT INTO change (kind, key) VALUES ('record', NEW.id); END;
CREATE TRIGGER IF NOT EXISTS change_record_u AFTER UPDATE ON record BEGIN INSERT INTO change (kind, key) VALUES ('record', NEW.id); END;
CREATE TRIGGER IF NOT EXISTS change_equiv_i AFTER INSERT ON equiv BEGIN INSERT INTO change (kind, key) VALUES ('equiv', NEW.scope || '/' || NEW.member); END;
CREATE TRIGGER IF NOT EXISTS change_slug_i AFTER INSERT ON slug BEGIN INSERT INTO change (kind, key) VALUES ('slug', NEW.namespace || '/' || NEW.name); END;
CREATE TRIGGER IF NOT EXISTS change_publication_i AFTER INSERT ON publication BEGIN INSERT INTO change (kind, key) VALUES ('publication', NEW.owner || '/' || NEW.vid); END;
CREATE TRIGGER IF NOT EXISTS change_advisory_i AFTER INSERT ON advisory BEGIN INSERT INTO change (kind, key) VALUES ('advisory', NEW.id); END;

-- What a repeated `FM-Request` must answer with (protocol 4.2): the stored response of a state-changing message.
CREATE TABLE IF NOT EXISTS request_log (
  account  TEXT NOT NULL,                        -- the account, or '-' before there is one
  request  TEXT NOT NULL,                        -- the client's idempotency key
  message  TEXT NOT NULL,
  digest   TEXT NOT NULL,                        -- of the request body: the same key with another body is a conflict
  status   INTEGER NOT NULL,
  response TEXT NOT NULL,
  at       TEXT NOT NULL,
  PRIMARY KEY (account, request)
) WITHOUT ROWID;

-- Who uploaded a blob, so the uploader can read it before any version they push refers to it (protocol 4.9).
CREATE TABLE IF NOT EXISTS blob_owner (
  bid     TEXT NOT NULL,
  account TEXT NOT NULL,
  at      TEXT NOT NULL,
  PRIMARY KEY (bid, account)
) WITHOUT ROWID;
