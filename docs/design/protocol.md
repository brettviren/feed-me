# The feed-me protocol, version 1

Status: **RATIFIED with the changes of review 1** (the protocol as drafted was accepted; the four open questions were answered and are folded in: one `base_path` for API and shell, a shared catalog carries the grantor's structure, *available* is loaded lazily with an explicit *Load all*, and the 7-day idempotency window stands: 6.5, 7.1, N16 to N18).  Written in the style of the ZeroMQ RFCs (https://rfc.zeromq.org/spec/7/): a specification meant to be enough to reimplement either end.
The key words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY are used as in RFC 2119.

Inputs: `initial-design.org` (Protocol: documented as message types and conversation flow; a newer frontend accepts an older backend and the reverse; the version negotiation
sub-protocol is immutable), `id-auth.md` (sections 5 to 11 fixed who may ask what and listed the messages), `kitchens.md` (11: one subscription per kitchen), `evolution.md` (12: the
hello and generations), `pwa.md` (5, 15.2, 19: what the app needs), `search-and-views.md` (the query language is the contract), and the backend as built (`auth.py`, `sharing.py`,
`kitchens.py`), whose operations this protocol exposes.

Decisions that go beyond those documents are marked *new* and listed in section 13 with a recommendation (**R**).

## 1. Scope and goals

**This document specifies** the conversation between a **backend** (the shared hub: accounts, devices, shared content, kitchens, the available catalog) and a **frontend** (a device: the
PWA, and by the same rules any other client such as a command line tool or a test harness).  It specifies messages, their fields, their order, their errors and what each side may
assume.  It does not specify the user interface, the local storage of a frontend, or the backend's database.

**Goals.**

1. **Offline-first.**  A frontend is complete without a backend.  Everything here is an optional, resumable exchange that can be abandoned at any point and repeated safely.
2. **Reimplementable.**  A third party can write a backend or a frontend from this text and the schema documents.
3. **Evolvable.**  An old frontend works against a new backend and the reverse.  Discovery is immutable (3).  Data schema generations are separate from protocol versions and never refuse a device (3.4).
4. **Safe by construction.**  The backend decides every access question; the frontend is not trusted.  A credential goes only to the backend it was issued by (10).
5. **Frugal.**  No polling timers, no push channel needed, pages of bounded size, content-addressed objects fetched once.

**Non-goals.**  Real-time collaboration (changes are seen at the next exchange), peer-to-peer transfer between devices (`id-auth.md` 6.4 and the QR bundle idea are outside), a public anonymous
API (a read-only capability link was deferred in `id-auth.md` 7.8), and multiplexing several backends in one connection (a frontend simply holds several links).

## 2. Architecture

### 2.1 Roles and vocabulary

| Term | Meaning |
|---|---|
| **backend** | one feed-me hub, identified by a `backend_id` it mints on first use, reachable at one or more base URLs |
| **frontend**, **device** | a client with a device ID, a credential and a scope, enrolled to an account |
| **account** | a person on a backend, with a primary `uid`, a handle and possibly more `uid`s (`id-auth.md` 6.3) |
| **line** | one replicated object in the JSONL form of `schema.md` 8: `version`, `blob`, `draft` or `record` |
| **subscription** | a stream of lines a device keeps up to date, with its own cursor: `own`, `kitchen:<id>`, `shared` (7.2) |
| **cursor** | an opaque string the backend hands out and the device hands back to continue a subscription |
| **scope** | what a device may do: `view` (read), `cook` (read, write inside one kitchen, annotate), `full` (everything the account may) |

### 2.2 Transport

- **HTTPS**, HTTP/1.1 or later.  Plain `http:` is allowed only for loopback (`127.0.0.1`, `::1`, `localhost`) and for tests.  A credential MUST NOT be sent over any other plain `http:` URL.
- **Request/response.**  There is no persistent connection, no server push and no streaming requirement.  Each message is one HTTP exchange.  (Web Push is an optional delivery of a *notice*,
  never a channel of this protocol: 6.9.)
- **Bodies are UTF-8 JSON** (`Content-Type: application/json`), except blobs (4.9).  A body MAY be gzip-compressed (`Content-Encoding: gzip`); a client SHOULD send `Accept-Encoding: gzip`.
  A backend MUST accept an uncompressed body.
- **A message is `POST <base>/v1/<name>`** with a JSON object as body and a JSON object as the response.  `GET <base>/ping` is the only other JSON endpoint (3.1).  Blobs have their own
  paths (4.9).  The name is lower case with hyphens.  Nothing is carried in the query string or in cookies.
- `<base>` is the backend's base URL, any path prefix included (`https://host/`, `https://host/feed-me/`).  Every URL in this protocol is relative to it, so a backend behind a path-rewriting
  proxy needs one setting (`base_path`) and the shell (`<base>/app/`, `pwa.md` 15.4) needs none.

### 2.3 What travels

Three kinds of thing travel and they are kept apart:

1. **Messages and their results**: small JSON objects (this document).
2. **Lines**: the replicated data, exactly the objects of `schema.md`; the protocol carries them, never interprets their fields except to route them (7).  A line from a newer schema
   generation is carried opaque (3.4).
3. **Blobs**: image bytes, content-addressed, fetched and stored separately (4.9).

## 3. Versioning and negotiation

### 3.1 `ping`: the immutable part

`GET <base>/ping` needs no credential and **never changes shape**.  It is how any frontend, of any age, learns whether and how it can talk to a backend.  The fields below are frozen; new
fields MAY be added, and a reader MUST ignore fields it does not know.

```
{
  "protocol":   { "versions": [1], "preferred": 1 },     // integers, the protocol versions this backend speaks (frozen)
  "name":       "feed-me",
  "backend_id": "6f1c...",                                // minted once, never changes (id-auth 5.3)
  "software":   "feed-me 0.4.2",
  "generation": 1,                                        // highest data schema generation it writes and reads (evolution 12)
  "reads":      [1],
  "layout":     "sqlite-3",                               // informational
  "time":       "2026-12-01T09:00:00Z",
  "registration": "invite",                               // "invite" | "open"
  "schemes":    ["Bearer"], "scopes": ["view","cook","full"], "purposes": ["device","introduction","kitchen","register"],
  "ttl":        { "typed": 900, "long": 86400, "admin": 604800 },
  "capabilities": { "search": true, "catalogs": true, "push": false, "llm": false, "request": ["import-text","import-url"] },
  "limits":     { "max_body": 4194304, "page_lines": 200, "page_bytes": 1048576, "inline_blob": 65536, "max_blob": 8388608,
                  "search_page": 50, "request_retention_days": 7, "blob_sizes": [320, 1024] },
  "urls":       ["https://host/", "https://host.tailnet.ts.net/"]  // optional: other base URLs of this same backend
}
```

### 3.2 Choosing a version

1. The frontend reads `protocol.versions`.  Let *F* be the versions it implements.  If *F* ∩ *versions* is not empty it uses the **greatest common version** *v* and sends every message to
   `<base>/v<v>/...`.  Nothing else is negotiated.
2. If the intersection is empty the frontend MUST NOT send a credential.  It MAY continue **mixed** (try the backend's preferred version when it is *newer*, accepting that unknown
   things are ignored, 9) but it MUST tell the person (*Cannot talk to this server: it speaks protocol 3, this app 1*), and local use continues.  A backend that receives a request for a version
   it does not list answers `426 protocol-unsupported` with its `ping` body.
3. A newer backend lists the older versions it still serves; it MAY drop a version only by a release note and a deprecation window, never silently.
4. A frontend MUST re-read `ping` at the start of each exchange session (app open, return to foreground after a long time) and whenever a response carries a different `FM-Backend` value.

### 3.3 What a protocol version fixes

Within one version: the paths, the message names and fields marked required, the meaning of every field, the error codes, and the lifecycle rules of section 6.  Changes that break any of those
are a new protocol version.  Changes that do not (9) are not, and need no negotiation.

### 3.4 Data schema generations are not protocol versions

The protocol carries lines.  Whether a line can be *used* depends on its schema generation, which is the business of each side's software (`evolution.md`).

- `ping` and every response carry `generation` and `reads`; every request carries `FM-Generation` (4.1).  The backend records the last generation each device reported (`evolution.md` 12).
- Both sides agree that the usable generation is `min(a, b)`.  A line above the receiver's generation is **stored and forwarded unchanged, opaque**; it is never refused for being new or old.
- A device is never refused because its generation or the backend's is old or new.  Refusal is only for an incompatible *protocol* version.
- A frontend that sees `generation` above its own shows *Server has newer data. Update the app* (`evolution.md` 13.7); a backend that sees a device below its own simply sends everything.

## 4. Common rules

### 4.1 Headers

Request:

| Header | Required | Meaning |
|---|---|---|
| `Authorization: Bearer <token>` | every message but `ping`, `enroll`, `register`, `recover` | the device credential: 256 random bits made by the device (`id-auth.md` 5.2).  The scheme word selects the scheme; `ping.schemes` lists what is accepted |
| `FM-Request: <uuid>` | every message that changes state (the catalog marks them *idem*) | the idempotency key (4.2) |
| `FM-Client: <product>/<version>` | SHOULD | e.g. `feed-me-pwa/0.1.0+a1b2c3d4e5f6`; logged for support, never for access decisions |
| `FM-Generation: <int>` | SHOULD | the client's highest data generation (3.4) |
| `Content-Type`, `Accept-Encoding` | as in 2.2 | |

Response:

| Header | Meaning |
|---|---|
| `FM-Backend: <backend_id>` | on every response; a frontend MUST discard a response whose value is not the one it enrolled with (10.2) |
| `FM-Time: <ts>` | the server's time, for skew (4.7) |
| `FM-Replayed: true` | the response is a stored answer to a repeated `FM-Request` |
| `Retry-After: <seconds>` | with `429` and `503` |
| `Access-Control-*` | 10.4 |

### 4.2 Idempotency

A frontend sends changes from an **outbox** that is retried until acknowledged, so every state-changing message MUST be safe to repeat.

- The client generates one `FM-Request` UUID per *logical* change and sends the same one on every retry of it.
- The backend remembers `(account, FM-Request) -> (status, body)` for at least `limits.request_retention_days` (default 7: a phone may be offline that long) and answers a repeat with the stored
  answer and `FM-Replayed: true`.  A repeat with a different body for the same key is `409 conflict` (`reason: request-reused`).
- `sync` pushes and blob uploads are *naturally* idempotent (lines are content-addressed or stamped) and need no key; the key is still honored if sent.

### 4.3 Errors

Every non-2xx response has a JSON body:

```
{ "error": { "code": "forbidden", "reason": "scope", "message": "this device may not publish", "retry_after": null, "problems": null } }
```

`code` is the class and `reason` the machine-readable cause; `message` is for people and is never parsed.

| HTTP | `code` | `reason` values | Frontend behavior |
|---|---|---|---|
| 400 | `bad-request` | `malformed`, `missing-field`, `unknown-message` | a bug: report, do not retry |
| 401 | `unauthorized` | (none) | the credential is bad, expired or revoked: **keep all local data**, show *link lost, relink* (`id-auth.md` 5.5), stop sending it |
| 403 | `forbidden` | `scope`, `kitchen`, `capability`, `pending-approval`, `step-up-required`, `no-grant`, `not-author`, `bad-code`, `verification` | not allowed; `step-up-required` and `pending-approval` have flows (6.1, 6.8) |
| 404 | `not-found` | | also used where existence must not be revealed (`id-auth.md` 4.4) |
| 409 | `conflict` | `request-reused`, `handle-taken`, `state` | |
| 410 | `gone` | `cursor-expired`, `subscription-ended`, `invite-used` | `cursor-expired`: restart that subscription with a null cursor |
| 413 | `too-large` | `body`, `blob`, `page` | |
| 415 | `unsupported` | `content-type`, `encoding` | |
| 422 | `invalid` | `schema`, `id-mismatch` | the whole message is invalid; `problems` lists JSON pointers |
| 426 | `protocol-unsupported` | | the body is the backend's `ping` |
| 429 | `rate-limited` | `quota`, `attempts` | wait `retry_after`; failures of enrollment and redemption do not say whether the account or the code was wrong (`id-auth.md` 11.2.4) |
| 500, 503 | `server`, `unavailable` | | retry later with backoff; the outbox is unchanged |

A request fails *as a whole* only for the reasons above.  Problems with **individual lines** of a `sync` push are reported per item in a 200 response (6.3): one refused recipe must not stop the
others.

### 4.4 Identifiers, stamps and text

- IDs are as in `schema.md`: lineage and record IDs are UUIDs (lower case, v4 or v5), version IDs `sha256:<64 hex>` of the canonical body, blob IDs `sha256:<64 hex>` of the bytes.
  A receiver of a line MUST verify that a version's ID is the hash of its body and a blob's ID the hash of its bytes before storing it (`identity.md` 5.3), and refuse a line that fails.
- A **stamp** is an opaque, totally ordered string (`2026-11-28T12:00:00Z-0001-1e2feb89`).  Later sorts later.  Stamps are made by the device that makes the change (4.7).
- Text is NFC.  A frontend MUST treat every string in a response as text, never markup.

### 4.5 Pagination and limits

A list-returning message takes `offset` and `limit` (bounded by `limits.search_page` or `limits.page_lines`) and returns `total` where it is cheap, or a `next` offset.  A subscription page
is bounded by `limits.page_lines` lines **and** `limits.page_bytes`, whichever is reached first; `more: true` says to continue.  A body larger than `limits.max_body` is `413 too-large`.

### 4.6 Rate and quota

`429` with `Retry-After`.  The backend rate-limits per account, per device and per network address (`id-auth.md` 10.4); quotas (blob storage, the `request` queue, publication) are named in `me`.
A frontend MUST back off and MUST NOT retry a `429` earlier than `Retry-After`.

### 4.7 Time

The protocol uses **no wall-clock comparison for security except expiry, which the backend decides** (`id-auth.md` 11.2.8).  Stamps order *changes* and a skewed clock would make one device's edits
lose to or beat another's unfairly, so a frontend SHOULD measure its offset from `FM-Time` and apply it when making stamps and timestamps (`created`, event `at`).  If the offset exceeds five
minutes the frontend shows a warning.

### 4.8 Capabilities and scopes

`ping.capabilities` says what the backend offers; `me.account.capabilities` says what this account may use.  A message whose capability is off answers `403 capability`.  A device's `scope` limits
it further.  The least scope for each message is in the catalog (5).

### 4.9 Blobs

`GET <base>/v1/blob/<bid>?size=<n>` returns the bytes (`Content-Type` the stored media type, `Cache-Control: public, max-age=31536000, immutable`).  `size` is one of `limits.blob_sizes`
(a longest-side limit in pixels) or absent for the original; the backend serves stored sizes and MAY make one on demand.  `PUT <base>/v1/blob/<bid>` stores bytes the device made (scope `full`,
`Content-Type` the media type, body the bytes, at most `limits.max_blob`); the backend verifies the hash and answers `201` or `200` if it already had it.  Both need `Authorization` and allow
only what the account may read or own, so **a blob cannot be put in an `<img src>`**: a frontend fetches it with the header and shows the bytes from an object URL.  Small blobs (at most
`limits.inline_blob`) also travel inside `sync` as `blob` lines.

## 5. The message catalog

Every message is `POST <base>/v1/<name>` unless stated.  *Auth* is the credential and least scope.  *idem* marks a message that needs `FM-Request`.  *Backend* names the operation that exists today
in `auth.py`, `sharing.py` or `kitchens.py`; **new** marks backend work this protocol adds (section 11).

### 5.1 Discovery and identity

| Message | Auth | idem | Request fields | Response | Backend |
|---|---|---|---|---|---|
| `ping` (GET) | none | | | the object of 3.1 | `Auth.ping` |
| `enroll` | invite code | yes | `code`, `uid`, `device_id`, `label`, `cred_hash`, `handle?`, `device_key?` | `{backend_id, state: active\|pending, account, handle, scope, kitchen, uids, approval?, check?}`; no secret returns | `Auth.enroll` |
| `register` | none, when `registration: open` | yes | `uid`, `handle`, `device_id`, `label`, `cred_hash`, `device_key?` | as `enroll` | `Auth.register_open` |
| `enroll-status` | the pending credential | | `device_id` | as `enroll` | `Auth.enroll_status` |
| `recover` | recovery code | yes | `handle`, `code` | `{code, id, expires}` a device invite (`id-auth.md` 5.7) | `Auth.recover` |
| `me` | any | | | `{account, device, backend, subscriptions[], unread, quota}` (5.2) | `Auth.account` and others |

### 5.2 `me`

```
{ "account": {"uid", "handle", "uids": [...], "primary", "capabilities": {"publish":true,"llm":false,...}, "quota": {...}},
  "device":  {"id", "label", "scope", "kitchen", "created", "last_seen", "expires"},
  "subscriptions": [ {"id":"own"}, {"id":"kitchen:<id>", "name":"Home", "role":"owner", "until":null}, {"id":"shared"} ],
  "unread": 3, "notices": 41 }                       // unread count and the latest notice number
```

### 5.3 Devices, invites, approvals, contacts

| Message | Auth | idem | Request fields | Response | Backend |
|---|---|---|---|---|---|
| `device-list` | full | | | `{devices[]}` with scope, state, `last_seen`, `last_generation` | `Auth.devices` |
| `device-rename` | full | yes | `device_id`, `label` | `{}` | `Auth.rename_device` |
| `device-revoke` | full, step-up | yes | `device_id`, `confirmation?` | `{}` (takes effect on the next request) | `Auth.revoke_device` |
| `step-up` | full | yes | `action` | `{method, challenge?}`: how to confirm a dangerous action (`id-auth.md` 10.3) | `Auth.request_step_up` |
| `invite-create` | full, step-up where required | yes | `purpose` (`device`, `introduction`, `kitchen`, `register`), `kind` (`typed`, `long`), `ttl?`, `kitchen?`, `role?`, `until?`, `scope?` | `{code, id, purpose, kind, expires}`; the code is shown once | `Auth.create_invite` |
| `invite-redeem` | any authenticated | yes | `code`, `handle?` | `{purpose, state, approval?}`: asks an owner, or forms the link (`id-auth.md` 7) | `Auth.redeem` |
| `invite-list`, `invite-cancel` | full | `cancel`: yes | `{}`, `{id}` | `{invites[]}`, `{}` | `Auth.invites`, `Auth.cancel_invite` |
| `approval-list` | full | | | `{approvals[]}`: pending devices, contacts, grants offered | `Auth.approvals` |
| `approval-decide` | full | yes | `id`, `approve` | the decided approval | `Auth.decide` |
| `contact-list`, `contact-remove`, `contact-set-petname`, `contact-scan` | full | the changes: yes | `{}`; `{uid}`; `{uid, petname}`; `{uid, fingerprint?}` | contacts; `{}`; `{}`; `{verified}` | `contacts.py`, `Auth.scan_contact` |
| `account-delete` | full, step-up | yes | `confirmation` | `{}` | `Auth.delete_account` |

### 5.4 Data

| Message | Auth | idem | Request fields | Response | Backend |
|---|---|---|---|---|---|
| `sync` | `view` to pull, `cook`/`full` to push | no | `subscription`, `cursor`, `push[]`, `limit` (6.3) | `{cursor, more, pull[], refused[], report, wanted, notices}` | `Hub.replicate`, `restore`, `kitchen_lines`, `merge_records` + **new** feed |
| `get` | view | | `vids[]`, `closure?`, `have?[]` | `{lines[], blobs[], missing[], denied[]}` | `Hub.bundle`, `visible` |
| `blob` (GET/PUT, 4.9) | view / full | | | bytes | `Store.get_blob`, `put_blob` |
| `search` | view | | `q`, `scope[]`, `offset`, `limit` (6.4) | `{query, warnings[], total, hits[], next?}` | **new**: hub-level search |
| `catalogs` | view | | `scope`, `offset`, `limit` | `{catalogs[], total}` | **new** |
| `catalog` | view | | `id`, `path[]`, `offset`, `limit` | `{catalog, path, nodes[], total, below}`: one level (6.5) | **new** (tree of `Library.tree` over a public or granted catalog) |
| `catalog-entries` | view | | `id`, `path[]`, `offset`, `limit` | `{entries[{type, lid, vid}], total, size}`: every entry at or below `path`, flat and paged (6.5) | **new** |

### 5.5 Sharing

| Message | Auth | idem | Request fields | Response | Backend |
|---|---|---|---|---|---|
| `publish`, `withdraw` | full | yes | `vids[]` / `vid` | `{published[]}` / `{}` | `Hub.publish`, `withdraw` |
| `grant-offer` | full | yes | `grantee` (a `uid` or `*`), `selector`, `follow_new?` | the grant | `Hub.grant` |
| `grant-list` | full | | `{direction: made\|offered\|active}` | `{grants[]}`, each with `owner_handle`, `grantee_handle` and `covers: {kind, name}` so a person can read an offer | `Hub.grants`, `offers` |
| `grant-accept`, `grant-decline`, `grant-revoke` | full | yes | `{id}` | the grant | `Hub.accept_grant`, `decline_grant`, `revoke` |
| `advise` | full | yes | `vid`, `advice`, `reason`, `by?` | the advisory | `Hub.advise` |

### 5.6 Kitchens

| Message | Auth | idem | Request fields | Response | Backend |
|---|---|---|---|---|---|
| `kitchen-list` | cook (own kitchen) or full | | | `{kitchens[]}` with role and `until` | `Hub.kitchens` |
| `kitchen-create` | full | yes | `name`, `cooks?` | the kitchen record | `Hub.create_kitchen` |
| `kitchen-member-set`, `kitchen-member-remove` | full, owner | yes | `kitchen`, `uid`, `role?`, `until?` | the member | `Hub.set_member`, `remove_member` |
| `kitchen-leave` | full | yes | `kitchen` | `{}` | `Hub.remove_member` |
| `kitchen-reconcile`, `kitchen-equate` | cook/full | yes | `kitchen`, `vids?` / `a`, `b` | rows | `Hub.kitchen_reconcile`, `kitchen_equate` |

A kitchen's contents travel in the `kitchen:<id>` subscription of `sync`; there is no separate `kitchen-get`.  Writes to a kitchen's lists, sessions and supply are pushed as records and
merged item by item under the per-collection rules of `kitchens.md` 7 (a refused item is reported per item).

### 5.7 Requests to the backend, notices, push

| Message | Auth | idem | Request fields | Response | Backend |
|---|---|---|---|---|---|
| `request` | full, capability | yes | `kind` (`import-text`, `import-url`, `llm`), `payload` | `202 {id, state: queued}` | **new** (the queue of `initial-design.org`) |
| `request-status` | full | | `id` | `{id, state: queued\|running\|done\|failed, result?, error?}`; a `result` names drafts that arrive through `own` | **new** |
| `notices` | view | | `since`, `limit` | `{notices[{n, kind, subject, data, at, read}]}`; a uid in `data.by` or `data.member` also comes as `data.by_handle`/`data.member_handle` | `Auth.notices` |
| `notices-read` | view | yes | `up_to` | `{}` | `Auth.mark_read` |
| `push-subscribe`, `push-unsubscribe` | full, capability | yes | the Web Push `endpoint` and `keys`; `endpoint` | `{}` | **new**; the endpoint is a per-device secret, never listed to others |
| `push-timer`, `push-cancel` | full, capability | yes | `at`, `tag`, `title`, `body` / `tag` | `{}` | **new**: a Web Push at a time (cook timers, `pwa.md` 13.3) |
| `barcode-lookup` | view | | `code` | `{proposals[]}` | **new**, optional: the backend asks a public database (`pwa.md` 14.4) |
| `export` | full | | | the whole account as JSONL (`application/x-ndjson`) | `Library`/`Hub.restore` |

### 5.8 Scopes

| Scope | May |
|---|---|
| `view` | `ping`, `me`, `get`, `blob` GET, `search`, `catalogs`, `catalog`, `catalog-entries`, `notices`, and `sync` **pull** of `own` and `shared` |
| `cook` | everything of `view`, plus `sync` push and pull of **its one kitchen's** subscription, annotations (`attribute` records) and `kitchen-reconcile` in it |
| `full` | everything the account may |

## 6. Conversations

Each conversation says who speaks, in what order, and what either side MUST do on failure.  All of them are safe to abandon at any step and to repeat from the beginning.

### 6.1 Linking a device

```
frontend                                           backend
   |-- GET /ping ---------------------------------->|   protocol, backend_id, registration, schemes
   |<-- 200 ping ----------------------------------|
   |   [shows the backend's name and host and asks the person: enrollment uploads their private data to that machine]
   |-- POST /v1/enroll {code, uid, device_id,       |   cred_hash = sha256(token); the token never leaves the device
   |        label, cred_hash, device_key?} -------->|   checks code (single use, TTL, rate), binds uid, makes the device
   |<-- 200 {state: active, ...} -----------------|     or {state: pending, approval, check:"4821"}
   |   pending: shows `check`; the owner approves on another device
   |-- POST /v1/enroll-status {device_id} --------->|   with Authorization: Bearer <token>; the only message a pending device may send
   |<-- 200 {state: active} -----------------------|
   |-- POST /v1/me ------------------------------->|
```

- The frontend MUST store the `backend_id` with the base URL(s) and MUST send the credential only to a URL whose `ping` returns that `backend_id` (10.2).
- `enroll` is **idempotent** for the same `(code, device_id, cred_hash)`: a lost response is repaired by sending it again (`id-auth.md` 5.1).
- Admin-issued first-device codes live up to `ttl.admin`; self-serve typed codes up to `ttl.typed`.  Failures do not say whether the account or the code was wrong.
- A first-time `uid` is *bound* to the account; a person who used the app stand-alone keeps their lineages and authorship (`id-auth.md` 6.3).

### 6.2 First sync (bootstrap)

For each subscription the device wants (`me.subscriptions`), starting with `own`:

```
cursor = null
repeat:
    r = sync {subscription, cursor, push: [], limit}
    apply r.pull in order; cursor = r.cursor        # verifying every ID (4.4); storing opaque lines unchanged
until not r.more
```

A null cursor means *the whole subscription*: the backend streams its snapshot in dependency order across as many pages as needed (blobs inline when small, `blob` stubs otherwise; then versions with
dependencies before dependents; then drafts; then records) and ends with the cursor to continue from.  A device that stops half way keeps the last cursor it applied and resumes there.

### 6.3 Steady sync

```
frontend                                                     backend
   |-- sync {subscription: "own", cursor: C, push: [P1..Pn], limit: 200}
   |         every Pi = {line, base?}; applied in order, each on its own merits
   |<-- 200 { cursor: C2, more: false,
   |          pull:    [ {line}, {line}, {drop}, ... ],      changes after C, to apply in order
   |          refused: [ {kind, id, reason, detail} ],       per item, not per request
   |          report:  { versions, blobs, drafts, records, conflicts: [{lid, copy, kept}], published },
   |          wanted:  { blobs: [bid, ...] },                 blobs the backend lacks for pushed versions: send with PUT blob
   |          notices: 41 }                                   the latest notice number: fetch `notices` if above the stored cursor
```

Rules:

1. **Order.**  Lines in `push` and `pull` are applied in the order given; a sender SHOULD send blobs, then versions with dependencies first, then drafts, then records.  A receiver MUST tolerate
   a version that arrives before a dependency or a blob (it is complete when they arrive): content addressing makes that safe.
2. **Per item.**  Each pushed line is checked alone.  The response's `refused` lists those not applied, with a `reason` from section 8 and a `detail` for people.  Applying the rest is never
   undone by a refusal.  A frontend keeps a refused line locally and shows why (`pwa.md` 15.2); it MUST NOT resend it unchanged.
3. **Drafts and conflicts.**  A draft is pushed as `{line, base}` where `base` is the stamp of the backend's copy this device last saw (null if never).  If the backend's copy moved and differs,
   the later stamp wins and the loser is kept as a new lineage, a *conflict copy*, reported in `report.conflicts` (`identity.md` 5.7).  A draft of an older schema generation never replaces a
   newer one.  The pull then carries whichever the backend kept, so both devices converge.
4. **Records** replace the backend's copy unless the backend's stamp is newer, except the collaborative types (kitchen, shopping list, session, kitchen equivalences), which merge **item by item**
   under the access rules of `kitchens.md` 7, and `contact`, of which a device may edit only its own notes.  `share_grant`, `publication` and `advisory` are made only through their messages (5.5) and
   are refused here.  A record whose `owner` is not one of the account's `uid`s is refused, except into a kitchen the device may write.
5. **Acknowledgement is the next cursor.**  A cursor says *I applied everything up to here*.  The backend keeps no per-device acknowledgement state beyond `last_seen`.
6. **Idempotent and resumable.**  A page may be fetched again; every item is safe to apply twice (a line already held changes nothing).  A cursor the backend can no longer honor is
   `410 gone, cursor-expired`: the frontend restarts that subscription with a null cursor, which is merely slow.
7. **Pull only, push only.**  `push` may be empty and `limit` may be 0 (a pure push).  A `view` device's `push` is refused as a whole with `403 scope`.

### 6.4 Search

```
frontend: search { q: "apple pie tag:dessert time<1h", scope: ["shared","available"], offset: 0, limit: 10 }
backend:  { query: "apple pie tag:dessert time<=59m59s", warnings: [...], total: 1342,
            hits: [ { source: "available", owner: {uid, handle}, type: "recipe", lid, vid, name,
                      why: ["name has it", "uses ingredient Butter"],
                      facts: {time: 4500, diet: "vegetarian", dietKnown: false, declared: 1, total: 4},
                      snippet: [ {text: "...", mark: false}, {text: "apple", mark: true} ] } ],
            next: 10 }
```

- `q` is the one-line query language of `search-and-views.md` 2, parsed by the backend; the response's `query` is the backend's reading of it (`understood as`).  The frontend does not
  need to agree on how the *local* engine would read a line, only to display both honestly.
- **`scope`** is `shared` (what other people granted this account and it accepted), `available` (public, `*` grants: potentially thousands of recipes), or both.  The account's own library
  is searched **locally** and never sent.  Results from the two are labelled by `source`.  The backend MUST NOT return what the account may not read, and a request for a `scope` the account may
  not use is `403 no-grant`.
- Meaning: as if the account's library were the union of that scope's visible set, using **the account's own** equivalence table (`search-and-views.md` Q5 read one library; this widens it).
  Ranking is the backend's; clients MUST NOT assume it matches the local engine's (`pwa.md` 11.2).
- A frontend shows the count first and pages with `offset` (`pwa.md` 11.2: the first 10, then pages of 20).  It never requests the whole set.  The backend caps `limit` at `limits.search_page`.
- `search` reveals nothing about the account to others and nothing the account could not browse.

### 6.5 Browse, fetch, keep and load

```
catalogs {scope:"available"}  ->  catalogs[ {id, name, owner, count, published} ]
catalog  {id, path:["desserts","pies"], offset:0, limit:20}
         ->  nodes[ folders first, then entries {type, lid, vid, name, follow?} ],  total,
             below: {entries: 412, folders: 9, bytes: 41200000}                     what is at or below THIS level
get      {vids:[...], closure:true, have:[...up to 500 known vids]}  ->  lines (blobs, then versions, dependencies first), blobs[] stubs
catalog-entries {id, path:["desserts"], offset:0, limit:200}  ->  entries[{type, lid, vid}], total, size
```

**Nothing is mirrored by default.**  A frontend loads *available* content only as the person asks for it:

1. **On descent.**  Opening a catalog or folder is one `catalog` request for that level (a page of nodes with their names and types: *not* the recipes' bodies).  Opening an entry is a `get` of that
   one version and its closure, stored as **viewed**.
2. **From a search.**  A `search` hit is opened the same way; the hit already carries what the result row shows.
3. **Load all.**  At any catalog or folder level the person may choose **Load all**: every entry **at or below the current level** is fetched and held.  The sequence is: `catalog` for the level, whose
   `below` says how much that is (the frontend shows *412 recipes, 41 MB* and asks); `catalog-entries` pages through the entries at or below `path`; `get` fetches them in batches (`closure: true`, `have` set to
   what the device already holds) and blobs follow lazily or, if the person asks for photos, by `blob`.  The batches are applied like any pull: IDs verified, dependencies first, resumable if interrupted.
4. **How it is held.**  What *Load all* fetches is held with the reason **`mirrored:<catalog id>`**, not `viewed`: it is **not evicted** by the cache limit and is removed only when the person *unloads* that
   catalog or folder.  It is a one-off fetch, **not a subscription**: nothing arrives by itself afterwards; the person presses *Load all* again to bring in what was added.  (Following changes to a
   catalog is *keeping* with `follow`, a different and explicit act.)
5. **Keep** is separate and local: it writes pins in the person's own catalog (and, for a followed item, an entry) and is then pushed in the ordinary way; the protocol has no adopt message because
   adoption copies immutable bytes.  The person may reorganize what they keep as they like (6.5.1).

`get` returns `denied[]` for versions the account may not read and `missing[]` for versions the backend does not have, and never fails the whole request for one of them.  `closure: true` adds everything
the versions depend on that the account may read; a dependency it may not read is reported in `denied`, so a frontend can show *this recipe needs an ingredient you cannot see*.  Blob stubs are
`{bid, size, mime}`; fetch them lazily with 4.9.  `catalog` and `catalog-entries` never reveal an entry the account may not read.

#### 6.5.1 A shared catalog keeps the grantor's structure

What *other people shared with me* (the `shared` subscription, 7.2) arrives **with the structure the grantor gave it**: the catalogs, folders (their names and order) and entries, as a tree in the `share`
item (7.1).  The frontend shows *Shared with me* exactly as the grantor filed it, read-only, and keeps it current as the feed delivers changes.  The receiver is free to **reorganize**: *Keep* (at
any level) copies the bytes and the dependency closure into the receiver's own library and files them in the receiver's own catalogs and folders, where they can be moved, renamed and tagged; the
shared view is unaffected.  Revoking the grant removes the shared view and its un-adopted versions, never what was kept (6.8).

### 6.6 Joining and leaving a kitchen

```
owner:    invite-create {purpose:"kitchen", kitchen, role:"guest", until:"2026-12-04T00:00:00Z", kind:"long"}   -> code (QR or typed)
guest:    invite-redeem {code}                -> {state:"pending", approval}      the owner is asked (id-auth 7.7)
owner:    approval-decide {id, approve:true}  -> the membership exists
guest:    me                                   -> subscriptions now include "kitchen:<id>"
guest:    sync {subscription:"kitchen:<id>", cursor:null} ...
```

When membership ends (`until` passes, removal, or leaving) the backend ends the subscription: the next `sync` of it returns `410 gone, subscription-ended` and the frontend MUST drop what it held only for
that kitchen, keep the guest's own sessions and lists (`kitchens.md` 7.4), and remove the subscription from the device.  Items the person added to the kitchen's records that the backend refuses
after the end are reported as `refused`, `access-ended`, and kept locally until the person decides.

### 6.7 Requests

```
request {kind:"import-url", payload:{url}}  -> 202 {id, state:"queued"}      (idem)
   ... later, in the ordinary `sync` of `own`:  a draft line (the import), and a notice {kind:"request-done", subject:id}
request-status {id}  -> {state:"done", result:{drafts:[lid,...]}}
```

The outbox holds the request while offline.  The result is *data* (drafts) arriving through `own` and a *notice*; the request message does not wait for it.  An `llm` request needs the `llm`
capability and is the only message the backend may take minutes to satisfy, which is why it is asynchronous.

### 6.8 Losing access

| Event | What the frontend sees | What it MUST do |
|---|---|---|
| credential revoked or expired | `401` | keep all local data; mark the link *lost*; offer *relink* (a device invite); do not retry |
| device pending approval | `403 pending-approval` | poll `enroll-status`, no other message |
| a dangerous action needs confirmation | `403 step-up-required` | run `step-up`, then repeat the message with `confirmation` |
| a grant is revoked | the next `shared` pull carries `drop` items | remove what was held only because of that grant; keep what was *adopted* (`library.md` 4) |
| a kitchen membership ends | `410 subscription-ended` | 6.6 |
| backend newer or older | `generation` differs | 3.4 |
| a different backend answers | `FM-Backend` differs | discard the response, send nothing more (10.2) |

### 6.9 Notices and push

`notices {since}` returns the account's log after the cursor; each notice has an increasing number `n`, a `kind`, a `subject`, `data` and `at`.  Every state change of `id-auth.md` 5 to 7 produces
a notice for the accounts affected (device added, approved, revoked; invite minted, redeemed, cancelled; contact formed; grant offered, accepted, revoked; request done).  The frontend reads the
number in each `sync` response and fetches only when it is higher, so no timer polls.

Web Push is optional: when the capability is on, `push-subscribe` registers the browser's endpoint and the backend MAY deliver a notice, or a `push-timer` fire, through it.  A push carries a
tag and short text only, never data to apply; the device learns the substance by `sync`.

## 7. Data on the wire

### 7.1 Lines and pull items

A **line** is an object of `schema.md` 8 (`kind`: `version`, `blob`, `draft`, `record`).  A pull is a list of **items**, applied in order:

| Item | Meaning |
|---|---|
| `{"line": {...}}` | store (or, for a record or draft, replace by the receiver's rule) this line |
| `{"blob": {"bid", "size", "mime"}}` | a blob exists; fetch it lazily (4.9) |
| `{"drop": {"kind", "id", "reason"}}` | this thing is no longer visible through this subscription; `kind` `version`, `blob`, `record`, `draft`; `reason` `access-ended`, `withdrawn`, `deleted` |
| `{"share": {...}}` | (`shared` only) a grant in effect: `{id, owner, handle, selector, accepted, follow_new, tree}` where `tree` is the shared selection **as the grantor structured it**: nested nodes `{kind: folder, name, slug, children}` and `{kind: entry, lid, vids, name, type}` in the grantor's order (a grant of one recipe is a tree of one entry).  Replaced as a whole when it changes |
| `{"ended": {"subscription", "reason"}}` | this subscription is over (6.6) |

A receiver MUST ignore an item whose key it does not know and still advance the cursor (9).  A `drop` removes only what was held **for this subscription's reason**: the frontend's `held` labels
(`pwa.md` 6) say why a version is on the device; a version held for another reason (adopted, own, pinned by a draft) stays.

### 7.2 Subscriptions

| Subscription | Who | Carries |
|---|---|---|
| `own` | any device of the account | the account's versions and what it holds (its catalog pins and their dependency closure), blobs, drafts, its own records (catalogs, stores, shopping lists, `slug`, `equiv`, contacts, attributes, sessions it owns) |
| `kitchen:<id>` | a member, or a `cook` device bound to it | the kitchen record, the lists and sessions bound to it that the account may see, its `equiv` rows, and the closure of what these pin and cite (`kitchens.md` 11) |
| `shared` | any device | the versions (with dependencies and blobs) that accepted grants make visible, with `share` items; `drop`s when a grant is revoked or a publication withdrawn |

The account's own grants, publications and advisories are made through their messages (5.5) and listed by `grant-list` and `published`; `Hub.restore` does not return them and the feed need not either.

`Hub.restore(uid)` is the snapshot of `own` plus every kitchen; `Hub.kitchen_lines` the snapshot of one kitchen; `Hub.visible` and `listing` define `shared`.

### 7.3 The feed

A subscription is a **feed**: an ordered, resumable sequence of items.  A backend MAY implement it any way (a change log, a materialized view diffed per request); it MUST present these properties:

1. **Completeness.**  Following the cursors from null to the end yields every item currently visible through the subscription, and every later change, drop included.
2. **At least once, any order of repeats.**  An item may be delivered more than once; applying it again is harmless.
3. **Dependency order within a snapshot**, best effort in a delta (6.3 rule 1).
4. **Visibility is decided at delivery.**  A line is delivered only if the account may read it *now*; an item that stopped being visible produces a `drop`.
5. **Bounded.**  A page respects `limits.page_lines` and `limits.page_bytes`, whatever the backlog.
6. **Opaque cursors.**  A cursor is a string of at most 256 characters with no meaning to the client; the backend may change its encoding.  Only the backend that issued it can honor it.

## 8. Refusal reasons for pushed lines

`refused[].reason` is one of: `invalid` (fails the schema; `detail` has pointers), `id-mismatch` (the ID is not the hash), `not-author` (the version's author is not one of the account's uids),
`not-yours` (a record owned by someone else), `not-allowed` (the device's scope, the role in a kitchen, or the collaborative-item rule), `access-ended` (a kitchen or grant that no longer allows the
write), `made-through-hub` (a grant, publication or advisory), `handle-taken` (a `user` record), `generation-older` (a draft older than the backend's copy), `too-large`, `quota`, `unknown-kind`.  New
reasons MAY be added (9); a frontend shows an unknown reason's `detail`.

## 9. Extensibility

Within a protocol version:

- **Adding** a request field with a default, a response field, a message, an error `reason`, a refusal reason, a pull item kind, a capability, or a `limits` key is **not** a breaking change.  A
  reader MUST ignore anything it does not know (fields, items, reasons) and MUST NOT fail because of it.  A sender MUST NOT rely on a newer feature without checking `ping`.
- **Changing** the meaning of a field, removing one, making an optional field required, or changing a path or a status is a **new protocol version** and appears in `protocol.versions` with the old
  one still served.
- A backend's `limits` and `capabilities` are what a frontend uses to adapt; a frontend MUST NOT hard-code them.
- Experimental messages and fields start with `x-`.  They are never required of a conforming peer.

## 10. Security considerations

1. **Transport.**  TLS everywhere except loopback; credentials never in a URL, header other than `Authorization`, log or error message (`id-auth.md` 11.2.2).
2. **Is this my backend?**  A frontend stores `backend_id` at enrollment and sends the credential only to a base URL whose `ping` returns it, and discards a response whose `FM-Backend` differs.  This
   stops a wrong server, a reassigned address and two instances on one network; it does not stop an active relay, which TLS does (`id-auth.md` 5.3).  `ping` never needs the credential, so probing
   the URL list leaks nothing.  Before the first sync the frontend shows the backend's name and host and asks.
3. **Credential.**  `Bearer`, 256 random bits made by the device, shown to the backend only as `cred_hash`; sliding expiry (default 90 days idle); revocation effective on the next request;
   constant-time comparison.  A later scheme (a device key and a challenge, `id-auth.md` 5.2) joins `ping.schemes` without a protocol version.
4. **CORS.**  The backend answers preflight `OPTIONS` and sends `Access-Control-Allow-Origin: *`, `Access-Control-Allow-Headers: Authorization, Content-Type, FM-Request, FM-Client, FM-Generation`,
   `Access-Control-Expose-Headers: FM-Backend, FM-Time, FM-Replayed, Retry-After`, `Access-Control-Max-Age: 86400`.  `*` is safe **only because credentials never travel in cookies**.
5. **Where the page may connect.**  A page's own policy limits what it can reach (`pwa.md` 15.4).  The shell a backend serves carries `connect-src 'self'` plus the origins in that backend's
   configured `urls` (the ones `ping` lists), so URL-list failover works from the backend-served shell.  A **static copy** (GitHub Pages) has `connect-src 'self'` and so runs stand-alone;
   linking a static copy to a backend is out of scope until a policy that names user-chosen backends is decided (N12).
6. **Untrusted text.**  Everything in a response, `search` snippets and `share` items included, is text; a frontend renders it through text bindings only (`pwa.md` 16).  A line from another
   account is validated before use like any import.
7. **Information.**  Error bodies do not distinguish a missing account from a wrong code; `404` stands for "not visible to you" where existence is private; `search` and `catalog` return only
   what the account may read; request IDs are scoped to the account.
8. **Resource limits.**  Bodies, pages, blobs, request rates and queue depth are bounded (`limits`); a backend MUST enforce them whatever a client sends.
9. **Replay.**  A replayed `FM-Request` returns the stored answer and does nothing twice (4.2); a replayed credential after revocation is `401`.
10. **Privacy of availability.**  Browsing *available* content asks the backend, which learns what the account looks at; the frontend says so on the *Available* control and never sends the local
    library's search to the backend.

## 11. What this asks of the backend

Existing, to be wrapped by the protocol layer (a Flask blueprint at `<base>/v1`, the authenticator calling `Auth.authenticate` and passing the `Principal`'s `uids` to `Hub`):
the accounts, devices, invites, approvals, contacts, notices, grants, publication, kitchens and replication of `auth.py`, `contacts.py`, `kitchens.py` and `sharing.py`.

New:

1. **The protocol layer** itself: routing, JSON, headers, CORS, gzip, error mapping (`AuthError` already carries status and reason), `base_path`, `urls`, limits, the request log.
2. **Idempotency store**: `(account, request id) -> (status, body, at)` with retention.
3. **The feed** (7.3): per-subscription ordered changes with opaque cursors, drops and `share` items, over `Hub.restore`, `kitchen_lines` and `visible`.
4. **Hub-level search** over a scope (`shared`, `available`): the existing engine, run over the union of a visible set with the account's equivalence table; `catalogs`, `catalog` (one level, with the `below` totals) and `catalog-entries` (flat, paged, with the size of what is below); and the `tree` of each `share` item from the grantor's catalogs (`Hub.roots` already walks them).
5. **`get` with closure and `denied`**, and the blob endpoints with stored sizes.
6. **The request queue** and its workers (importers, the LLM), and `request-status`.
7. **Web Push** delivery and `push-timer` (optional).
8. The policy of the shell's `Content-Security-Policy` for `urls` (10.5).

## 12. What this asks of the PWA

Nothing of it exists in the PWA yet; its store and engine are the other half.  The client is a module `net/` with no dependency on `ui/` (`pwa.md` 4.3):

- `net/client.js`: `ping`, version selection, the headers, `FM-Request` generation, error mapping, backoff, the `backend_id` check.
- `net/sync.js`: the conversations of 6.2 and 6.3 over the store's `outbox`, `sync` and `held` stores (`pwa.md` 6), applying items and recording refusals.
- `net/search.js`, `net/blobs.js`, `net/enroll.js`.  The UI shows the status chip, the *Available* control and the inbox (`pwa.md` 15.2).

The first client slice is `ping`, `enroll`, `me` and a pull-only `sync` of `own`, against the fake backend of section 14, which is also how the existing local data gets its first replica.

## 13. Decisions to ratify

**N1.** **HTTPS and JSON, one `POST <base>/v1/<message>` per message, `GET /ping` and the blob paths the only others** (2.2).  R: yes.  Alternatives: a REST resource model (more
paths, no gain for message-shaped operations), WebSocket (a persistent channel the design avoids: no push, no polling), gRPC (not available to a plain PWA).

**N2.** **Discovery is `GET <base>/ping`, immutable in its version fields; versions are integers in the path** (3).  R: yes.

**N3.** **Data generations and protocol versions are separate; neither refuses a device for generation** (3.4).  R: yes, as `evolution.md` 12.

**N4.** **Every state-changing message carries an `FM-Request` idempotency key remembered for 7 days** (4.2).  R: yes.  Alternative: rely on natural idempotence only, which fails for invites, grants
and requests.

**N5.** **One `sync` message for pull and push of a subscription, with opaque cursors, per-item refusals and `drop` items** (6.3, 7).  R: yes.  Alternative: separate `push` and `pull`
messages; rejected because a pull often answers a push (conflict copies, merged kitchen items) and one round trip is kinder to a phone.

**N6.** **Subscriptions are `own`, `kitchen:<id>` and `shared`** (7.2).  R: yes.

**N7.** **Search of shared and available content is a backend message returning labelled hits; the account's own library is searched only locally** (6.4).  R: yes.

**N8.** **A pending device may send only `enroll-status`** (6.1).  R: yes.

**N9.** **Blobs have their own paths, are fetched with the header and shown from object URLs, and travel inline only when small** (4.9).  R: yes.  Alternative: signed short-lived blob URLs (usable as
`<img src>`), deferred: it adds a signing scheme for little.

**N10.** **`request` is asynchronous: the result is data in `own` and a notice** (6.7).  R: yes.

**N11.** **Notices are polled by the number carried in `sync`, with optional Web Push of a tag only** (6.9).  R: yes.

**N12.** **A backend-served shell may connect to its own `urls`; a static copy is stand-alone** (10.5).  R: yes for now.  This is the one place the protocol meets the hosting decision P20: linking a
Pages-hosted app to a backend would need a policy naming user-chosen backends, which a static `<meta>` cannot carry; the alternative is `connect-src https:` with the `backend_id` check as the guard.

**N13.** **A frontend corrects its stamps by the measured skew from `FM-Time`** (4.7).  R: yes.

**N14.** **The query language is the search wire format** (6.4), not a structured query object.  R: yes (`search-and-views.md` decision 4): one parser per side, the *understood as* line returned.

**N15.** **Extensibility by ignoring the unknown, with `x-` experiments** (9).  R: yes.

**N16.** *from review 1* **A shared catalog arrives with the grantor's structure in the `share` item; the receiver may reorganize by keeping** (6.5.1, 7.1).  Ratified.

**N17.** *from review 1* **Available content is loaded lazily: on descent, from a search, or by an explicit *Load all* at or below the current level, which is held as `mirrored:<catalog>`, never evicted by the cache and
removed only by *unload*; it is a one-off fetch, not a subscription** (6.5).  Ratified.  Added: the `below` totals of `catalog` and the message `catalog-entries`.

**N18.** *from review 1* **One `base_path` serves the API and the shell; the 7-day idempotency window stands** (2.2, 4.2).  Ratified.

## 14. Conformance and testing

1. **Message schemas.**  Each request and response has a JSON Schema in `schema/protocol/v1/` (a roadmap item); both implementations validate against it in tests.
2. **Transcripts.**  Golden conversations (`tests/vectors/protocol/*.json`, each an ordered list of `{request, response}`) cover: `ping`; linking (active and pending; a repeated `enroll`); first sync
   of the fodder; steady sync with a refusal, a conflict copy and a merged kitchen item; a `410 cursor-expired` restart; search of `shared` and `available`; a `get` with a denied dependency;
   `401` and `403` handling; a revoked grant with its `drop`s; a kitchen joined and left; a request round trip; an idempotent repeat (`FM-Replayed`); an old protocol (`426`) and a newer generation
   (opaque lines).  The Python backend serves them and a **fake PWA** (the roadmap item that follows) replays them; the PWA's `net/` replays the same files against a fake backend.
3. **The two halves share vectors**, as the canonical form and the search engine already do (`pwa.md` 5): a transcript is the contract.
4. **Interoperability.**  A conforming frontend works against any conforming backend and the reverse; the transcripts are the only thing either needs to agree on.

## 15. Questions answered in review 1

- **Base.**  One `base_path` for the API (`<base>/v1/...`) and the shell (`<base>/app/`): yes (N18).
- **`shared` browsing.**  The grantor's structure is carried and the receiver may reorganize by keeping (N16).
- **Mirroring *available*.**  Not wholesale by default; loaded on descent or from a search; *Load all* at or below the current level mirrors that subtree, held as `mirrored:<catalog>` (N17).  A subscription to a
  public catalog is **not** wanted; following changes is *keep with follow*.
- **Idempotency window.**  Seven days is right (N18).

## 16. Implementation status and what implementing it settled

The backend side is implemented in `src/feed_me/api/` (`feed-me hub --db FILE` serves it, the PWA shell at `/app/`).  Tests speak it through a fake PWA (`tests/pwa_client.py`,
`tests/protocol_world.py`): `test_protocol_identity.py`, `test_protocol_sync.py`, `test_protocol_sharing.py`, `test_protocol_discover.py`, and the golden transcripts of
`tests/vectors/protocol/` (`test_protocol_vectors.py`).  What implementing it fixed, beyond what sections 1 to 15 said:

- **`step-up`** answers `{method: "present"}` for a person with one device (send `confirmation: true`) or `{method: "approval", confirmation: <approval id>, check: "4821"}` when another device
  of the account must approve; the message needing it then carries `confirmation`.
- **A typed code is redeemed with the issuer's handle** (`enroll`, `invite-redeem`: the `handle` field), as `id-auth.md` 8 requires.
- **Versions and authorship.**  A version of a lineage the hub has not seen is taken only from its **author**, so nobody can make a lineage that looks like someone else's (what holdings count as a
  person's own); a version of a lineage the hub already knows is taken from anyone, because it is content-addressed.  The reason is `not-author`.  Consequence, to decide later: a version adopted from
  an out-of-band bundle whose author the hub has never heard of stays on the device until the author's lineage reaches the hub.
- **Unchanged is not a change.**  Pushing a record, draft or relation the hub already has (same or older stamp) writes nothing, so a device may push its whole library each time without waking the
  other devices' feeds.
- **The change log** is a table filled by triggers on the replicated tables (`change`, in `auth.sql`); a cursor is `fm1.` and base64 of a small JSON object (`s` a snapshot position, `d` a delta
  position).  Trimming of the log (`change_floor`) is not scheduled yet; a cursor older than the floor is `cursor-expired`.
- **`shared` is accepted grants only; public (`*`) grants are *available*** and reached by `search`, `catalogs`, `catalog`, `catalog-entries` and `get`, never delivered by themselves.
- **`catalogs`** lists whole catalogs granted (a grant whose selector is a catalog); a granted folder or lineage is found through `search` and, if accepted, through `shared`.
- **Limits.**  `ping.limits` gained `push_lines` (500).  `blob_sizes` is empty: the backend serves originals, and `size` is ignored, until it makes smaller ones.
- **Requests are served one at a time.**  The hub holds one SQLite connection; two threads on it interleaved rows (a `500` on `grant-list` while a sync ran).  The app takes a lock around every `/v1/` message
  and blob; a test hammers it from eight threads.  A server with a connection per thread could lift this.
- **A discarded working copy is not told to the backend.**  The editor can throw a draft away on a device (`Library.discard`), but `sync` has no message that deletes one, so the backend
  keeps its last copy and a device linked afterwards receives it again.  Decide before the editor is used across devices: a `{drop: draft}` push, or a tombstone line for a draft.
- **Not offered yet** (their capability is off in `ping` and each answers `403 capability`): `request`, `request-status`, the Web Push messages, `barcode-lookup`.
- **Not yet built**: JSON Schemas for each message (the transcripts are the contract for now), a general per-address rate limiter (enrollment and redemption are limited, as before), purging
  of the idempotency log after its retention, and the configuration file for the policy (flags `--registration` and `--url` stand in).

