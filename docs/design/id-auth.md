# feed-me user identity, authentication and authorization (id/auth)

Status: **ratified** (kitchens added later, `kitchens.md`, awaiting ratification of K1 to K11) and **implemented in the backend**:
section 16 says what was built and where the code settled a detail.  Section 13 lists the decisions.  Section 12 lists what this changes
in other documents.  Section 11 is the input to the protocol specification.

Kitchens (a user may belong to several, each a different context for sharing) are first-class here and have their own
document, `docs/design/kitchens.md`.  Sections 7.7, 10.1, 10.2 and 11.3 below say what it decides.

Inputs: `docs/design/identity.md` (what an identifier is), `docs/design/library.md` and `sharing.py` (what the backend does
today), `docs/initial-design.org` (Sharing, Deployment), and the prototype in `../feed-me-proto` (`api.py`, `store.py`,
`sync.js`, `more.js`; its README and `docs/design.md`).

## 1. Scope

`identity.md` decides what names *data* (`vid`, `lid`, `uid`).  This document decides how a party **proves it is a
principal** (identification and authentication) and **what that principal may do** (authorization), for every exchange
the PWA and the backend will have.  It covers:

- backend to user: first enrollment, per-request authentication, knowing you reached the right backend,
- one user on several devices: adding, limiting and removing devices, recovery,
- user to user: forming a relationship, granting access, shared collections,
- out-of-band channels (typed code, QR code, link, file) and what each may safely carry,
- the security implications of the prototype's invite-code mechanism and whether it extends to user-to-user trust.

Out of scope: the wire format of messages (the protocol document), federation between backends, end-to-end encryption
of stored data, content moderation, legal takedown.

## 2. Summary of the answers

1. **Keep the invite code, harden it, and split it into purposes.**  The prototype's one-time code for enrolling a device was a
   good design.  Its weak points are a long lifetime (168 hours), a short typed secret that is also the only protection
   against interception, no confirmation by the issuer, and a bearer token that is sent to every URL on a list.  Sections 5
   and 8 fix each.
2. **The same mechanism can form user-to-user trust, but not with the same meaning.**  A device invite hands over the power
   to *be me*.  A user-to-user invite only *introduces* two accounts and, optionally, grants read access.  It must be redeemed
   by an *authenticated* user, create the relationship only after the issuer confirms, and never create write authority
   without in-person verification.  Section 7.
3. **QR codes carry short-lived, single-purpose secrets and public identifiers, never long-lived credentials.**  The secret
   goes in the URL fragment so servers and proxies never see it.  Section 9.
4. **Authentication is a negotiated scheme.**  v1 uses a per-device bearer token like the prototype.  The enrollment message
   already carries a device public key so that a later scheme (a non-extractable device key, signed sessions) needs no
   re-enrollment.  Section 5.4.
5. **Authorization is ownership plus grants plus per-device scopes.**  A kitchen tablet can be allowed to cook and shop but
   not to mint invites or revoke devices.  Section 10.
6. **Kitchens are contexts, and sharing one is a role-based membership.**  A person belongs to several kitchens (home, a friend's
   for a week, a restaurant).  Each is a different set of people allowed to read and write its records, with owner, cook
   and guest roles, an optional end date, and approval by an owner.  A kitchen tablet is bound to one kitchen.  Sections 7.7, 10.2 and
   `kitchens.md`.
7. **An account may own more than one `uid`.**  Without this, a user who ran two standalone PWAs and then links both to a
   backend cannot keep their immutable authorship.  This is a gap in `identity.md` and is the one place this design
   changes the identity model.  Section 6.3.

## 3. Principals, assets and trust assumptions

### 3.1 Principals

| Principal | Identified by | Notes |
|-----------|---------------|-------|
| user | `uid` (UUIDv4, minted by the client, `identity.md` section 3) | a person.  Account = the record of a user on one backend |
| device | device ID (UUIDv4, minted by the device) | one PWA install or one CLI.  Acts for exactly one account |
| backend | backend ID (UUIDv4, minted at `init`), optionally a public key | one deployment.  Serves many URLs |
| admin | the OS user that can open the database file | not a network principal in v1 |
| kitchen | principal ID | a context for shared work: equipment, supply and the lists and sessions bound to it.  Members are users with roles; a user is in several.  `kitchens.md` |
| anyone | nothing | unauthenticated requests |

Handles (`ann`), display names and device labels are mutable text.  They are shown to people and never used to decide access.

### 3.2 Assets, from most to least sensitive

1. The ability to act as a user (a device credential).  It reads everything the user owns and holds, publishes in their name,
   spends the LLM budget, mints more credentials and revokes the owner's devices.
2. A user's private data: drafts, kitchens, supply, shopping lists, annotations (ratings, notes, tags), cook sessions.
3. Published versions and what has been granted: confidential to the grantees, immutable once adopted.
4. Backend resources: LLM queue, storage, CPU.
5. Public metadata: backend name, protocol version.

### 3.3 Assumptions (to ratify, section 13 Q1)

- **The backend operator is trusted.**  Data is not end-to-end encrypted.  The operator can read everything on the backend,
  and a grant is enforced by the backend, not by cryptography.  This fits a household or friend group where "the backend" is
  a machine one of them runs.  It does not fit a public service, and nothing here pretends otherwise.
- **The backend is the trust anchor for authorship** until signatures exist (`identity.md` Q6).  A published version says
  `author: X` because the backend authenticated X when it was published.
- **Transport is TLS** for anything outside loopback.  A service worker needs HTTPS on a phone anyway
  (`initial-design.org`, Deployment), so the PWA's only credential-bearing traffic is already TLS.  The CLI and the backend's
  own HTML views run on loopback.
- **People talk to each other out of band** (in person, chat, email).  The system supplies secrets for that conversation
  and does not replace it.
- **Standalone first.**  A PWA works with no backend.  Identity therefore exists before any account does, which is why `uid`
  is minted by the client.
- **Shared content is untrusted input.**  A recipe from a contact is not code, but its text, SVG and URLs go through the same
  sanitizing as any user input, because a stolen or malicious account is the shortest route to an XSS in everyone's PWA, and
  an XSS in the PWA is a stolen device credential (section 5.5).

### 3.4 Threats considered

| Threat | Examples | Where handled |
|--------|----------|---------------|
| Interception of an out-of-band secret | code in a chat log, photographed QR, shoulder surfing | 4.2, 8 |
| Online guessing | a loop on `/claim` | 8.2 |
| Offline guessing after a database leak | stolen hashes of invites or tokens | 8.3 |
| Stolen or lost device | unlocked phone, discarded tablet | 5.6, 10 |
| Rogue backend | a QR that points at the attacker's server, a stale URL | 5.3, 9.3 |
| Script injection in the PWA | hostile recipe text, a dependency | 5.5 |
| Cross-site request forgery | a web page that posts to `127.0.0.1` or to a backend with cookies | 11.4, 14 |
| Misdirected or unsolicited share | similar handles, spam | 7.5 |
| Insider (a member of the household) | revoking others, reading others' drafts | 10 |
| Operator | reads everything | accepted (3.3) |

## 4. What requires id/auth

The tables name the exchange, the parties, what must be established, and the mechanisms (section 4.1) that can establish it.
**R** marks the recommended mechanism.  A row with no identity is still listed so the protocol document can say "none" on
purpose.

### 4.1 Mechanisms

| # | Mechanism | One line |
|---|-----------|----------|
| M0 | none | public, read-only, reveals nothing private |
| M1 | host trust | whoever can run `feed-me` as the OS user that owns the database |
| M2 | invite code to device token | one-time code, redeemed by a new device, which receives a long-lived credential (prototype) |
| M3 | device bearer token | the credential M2 produces, sent in `Authorization` |
| M4 | device key and challenge session | a non-extractable key on the device signs a challenge and receives a short session token |
| M5 | issuer approval | the issuer sees the redemption (label, time, a short check string) and confirms it |
| M6 | passkey (WebAuthn) | user-presence step-up or sign-in, only where a stable hostname exists |
| M7 | recovery code | a long secret written down at enrollment that can mint a device invite |
| M8 | backend pin | the client records the backend ID (and key) at enrollment and checks it on every URL |
| M9 | introduction code | an M2-style code redeemed by an authenticated user to form a contact |
| M10 | in-person contact exchange | two people scan each other's QR codes; both sides record the other's `uid` and key fingerprint |
| M11 | capability link | an unguessable URL that confers read access to anyone holding it |
| M12 | signed content | author signatures over versions (reserved, `identity.md` Q6) |
| M13 | cookie session | for the backend's own HTML views if they are ever served beyond loopback |
| M14 | bundle file | no identity; integrity by hash, authorship unverified |

### 4.2 Backend and user

| # | Exchange or action | Parties | Needs established | Mechanisms |
|---|--------------------|---------|-------------------|------------|
| E1 | discover, negotiate protocol version, learn registration mode and backend ID | anyone to backend | nothing; must not leak private facts | M0 |
| E2 | fetch the PWA shell and public starter catalog | anyone to backend | nothing | M0 |
| E3 | first enrollment of a new account's first device | new user to backend | the admin (or an existing user, if the policy allows) authorized this account | **R** M2 issued by M1; M5 optional; open registration is the alternative and is off by default |
| E4 | add another device to my account (self-serve) | my device A to my device B via backend | the same person controls both | **R** M2 issued by an existing device (M3) with M5 |
| E5 | every API call | device to backend | which account and device, not revoked, scope allows the call | **R** M3 (v1); M4 (option) |
| E6 | is this URL my backend | device to backend | the server is the one enrolled with (matters because a device keeps several URLs) | **R** M8 plus TLS |
| E7 | list, label, revoke devices; change handle and display name | my device to backend | device scope `full` | M3, step-up M5 or M6 for revoke |
| E8 | mint invites (device, introduction, kitchen) | my device to backend | scope `full` and, for a device invite, step-up | M3, M5 |
| E9 | recover access after losing every device | me to backend | I am the account holder; no device can vouch | **R** M7, fall back to M1 (admin issues a new invite), optional M6 |
| E10 | export or delete my account | my device to backend | scope `full` and step-up | M3, M5 or M6 |
| E11 | backend tells a device something (advisory, share arrived, new device added) | backend to device | the device asked, and nobody else can read it | polling over M3 (**R**); Web Push subscription as a capability (optional) |

### 4.3 One user's data

| # | Exchange or action | Parties | Needs established | Mechanisms |
|---|--------------------|---------|-------------------|------------|
| E12 | replicate drafts and class P records (`identity.md` 5.7) | device to backend | account owns the records | M3 |
| E13 | back up and fetch my own finalized versions | device to backend | account is the author or holds them | M3 |
| E14 | publish a version | device to backend | account is the lineage's `author` (or one of its `uid`s, 6.3) | M3 |
| E15 | upload or download a media blob | device to backend | account owns it, or can read a version that references the `bid` | M3 (blobs are authorized by reference, never by knowing the hash) |
| E16 | LLM or import request | device to backend | scope allows it and the account's quota is not exhausted | M3 plus per-account capability flag and quota |
| E17 | search and read on the backend | device to backend | account can see the results | M3 |

### 4.4 User to user

| # | Exchange or action | Parties | Needs established | Mechanisms |
|---|--------------------|---------|-------------------|------------|
| E18 | form a contact | A and B, both with accounts on one backend | each knows which account the other is | **R** M9 with M5; M10 when they are in the same room |
| E19 | invite a person who has no account | A to a newcomer | A is allowed to vouch for a newcomer | M2 variant, policy-controlled (off by default) |
| E20 | grant read access, revoke it | A to B | A authors the selection, B is the intended person, B agreed to receive | M3 for A; contact (E18) for B; acceptance by B (7.6) |
| E21 | list what is shared with me, read it, adopt it | B to backend | a live grant covers it | M3 |
| E22 | follow updates, receive advisories | backend to B | B holds or follows the version | M3 |
| E23 | public or link share | A to anyone | A chose to make it public | M3 for `*` (every account); M11 for anonymous readers (optional, v1.1) |
| E24 | join a kitchen; read it; write its supply and the lists and sessions bound to it | members, kitchens | the writer is an active member with a role that allows that collection; an owner of the kitchen approved the membership | M9 variant (purpose `kitchen`) with M5 by an owner; M10 for the `owner` role; per-collection rules in 7.7 |
| E25 | send a bundle by file, link or messaging | A to B, no backend | integrity of the bytes; authorship cannot be proved | M14 now; M12 later |
| E26 | pair two devices of one user without any backend | my device A to my device B | the same person controls both | M2-style code over QR or file.  Not in v1, but the design must not rule it out (6.4) |

### 4.5 Administration

| # | Exchange or action | Parties | Needs established | Mechanisms |
|---|--------------------|---------|-------------------|------------|
| E27 | `feed-me` CLI on the backend host: users, invites, revoke, LLM queue approval, catalog review | admin to database | file access | M1 |
| E28 | `feed-me web` HTML views | browser to the HTML server | today nothing | loopback only plus a request-origin check now (14); M13 if it is ever served further |

## 5. Backend to user

### 5.1 Enrollment (E3)

The prototype: admin runs `feed-me user add alice` and gets a 12-hex-digit code (48 bits), valid 168 hours.  The person types
user name, code and a device label.  The backend checks the hash of the code, marks it used, makes a 256-bit random token,
stores its SHA-256, and returns the token once.  The PWA keeps it in IndexedDB and sends `Authorization: Bearer`.

Changes needed because of standalone-first identity:

- The new device already has a `uid` and perhaps authored data.  Enrollment therefore carries the device's `uid`, and the
  backend **binds** it to the account.  The account is identified by `uid`; the handle is a mutable label
  (`identity.md` section 6), so the admin's `user add ann` only proposes a handle.
- The device's own ID and key material are generated on the device and sent in the request (section 5.4).  The secret
  therefore need not come back in the response, which makes enrollment **idempotent**: the prototype burns the code before
  the response reaches the client, so a dropped response strands the user.  A retry of the same enrollment (same code, same
  device ID, same credential hash) succeeds again.

Flow (v1):

```
admin:   feed-me user add ann                      -> code, plus a link/QR (section 9)
device:  POST /enroll { code, uid, device_id, label, cred_hash, device_key? }
backend: checks code (single use, not expired, rate limit), checks uid is free or already this account's
         creates account (uid, handle) or adds the device; records backend-side device principal
         -> { backend_id, account, scopes, devices[] }  (no secret)
```

Admin-issued first-device codes keep a long TTL (default 7 days): the admin may be handing it over by post.  They are
single use and, with `require_approval` (M5), the admin confirms the pending device at the CLI (`feed-me user approve`).

### 5.2 Per-request authentication (E5)

v1: `Authorization: Bearer <token>`.  The token is 256 random bits made by the device, shown to the backend once at
enrollment, stored there as SHA-256 (fast hashing is fine for a 256-bit random secret).  The backend looks up
`device -> account -> uids -> scope` and passes the account to library functions as `actor`.  Today `Hub` trusts the `actor`
argument; **the protocol layer is the authenticator** and `Hub` stays free of it.

Properties and costs:

| | |
|---|---|
| good | trivially simple, stateless server side, works from the CLI and from `curl`, works across several URLs, no cookies so no CSRF |
| bad | anyone who reads the token is the user until revoked.  It lives in IndexedDB, which any script of the PWA's origin can read (5.5).  It is sent to whatever URL is in the list (5.3).  It is not tied to the device |
| required hardening | sliding expiry (default 90 days since last use, so a discarded tablet dies by itself), `last_seen` shown to the owner, TLS only, never in a URL or log, constant-time comparison, revocation takes effect on the next request |

Option M4, device key and challenge session, as the later scheme.  The device makes an ECDSA P-256 key with WebCrypto as
**non-extractable** and keeps the key object in IndexedDB; the backend stores the public key.  To open a session the device
signs a server nonce and receives a short-lived session token (an hour, memory only).  What changes: a script injected in the
PWA can use a session while the page is open but cannot copy the long-lived credential away; a leaked session token expires;
one token may be sent to the wrong server at worst, never the credential.  What it costs: a handshake, clock and retry
handling, and the CLI needs a key file.  WebCrypto's ECDSA with P-256 is supported by current mainstream browsers; I would check other curves
before relying on them.

Recommendation: v1 ships M3.  The protocol negotiates the scheme (11.2) and enrollment already carries `device_key`, so M4 is
an addition and not a migration.  See Q4.

### 5.3 Is this my backend (E6)

A device holds an ordered URL list for one backend (LAN, tailnet, proxy).  The prototype probes every URL **with the token
attached** while failing over.  Anyone who can get a URL onto the list, or who answers a stale LAN address, receives a
working credential.  Two things reach the same hole: a QR code that carries a hostile URL (9.3) and an address that was
reassigned.

- At enrollment the backend returns its `backend_id` and the device stores it with the URL list (M8).
- A credential is sent only to a URL that answers `/ping` with that `backend_id`.  This catches wrong server, reassigned
  address and two instances on one LAN.  It does **not** stop an attacker who forwards requests to the real backend.  TLS does.
- Each URL in the list must be `https:` (or loopback).  Mixed schemes cannot work anyway (a page loaded over `https:` cannot
  call `http:`).
- Optionally the backend ID is a public key and `/ping` returns a signature over a client nonce.  This removes the "anyone
  can repeat the ID" weakness against a passive impostor.  It still needs TLS against an active relay.  Deferred with M4.
- Before the first replicate, the PWA shows the backend's name and host and asks.  Enrollment is consent to upload one's
  private data to that machine (section 9.3).

### 5.4 Negotiating the scheme

`/ping` lists the schemes the backend accepts, the enrollment message can carry a public key, and the `Authorization` header's
scheme word selects the scheme (`Bearer`, later `FM-Session`).  The version negotiation of the protocol document must stay
immutable (`initial-design.org`, Protocol), so the scheme list rides inside it.

### 5.5 Where the credential lives and what attacks it

The PWA must keep a credential in script-reachable storage; that is the nature of a PWA.  The defenses are therefore against
script injection:

- A strict `Content-Security-Policy` for the PWA shell (no inline script, no remote script, `connect-src` limited to the
  configured backends), served by the backend with the shell.
- Shared and imported content is rendered through the sanitizers; hostile SVG and URL schemes are rejected (the prototype had
  `safeSvg`).
- Request `navigator.storage.persist()` so the browser does not evict the credential and the local data silently.
- Treat a 401 as "this device lost its link": keep all local data, stop syncing, tell the user, offer to relink (the prototype
  had this state).

### 5.6 Lost, stolen and extra devices (E7, E8)

Self-serve adding is **delegation of full power**: whoever holds an unlocked enrolled device can add another device and keep
access after the first is recovered.  Defenses, each cheap:

- Every enrollment writes a notice that all the account's other devices see ("Pixel 7 was added from 192.168.1.20").
- A new device is `full` scope only after the issuer approved it (M5); the issuer sees the device's label and the time of
  redemption and a short check string that both screens show.
- A device cannot revoke a device that is older than itself without step-up (M5 or M6).  A thief cannot lock the owner out with
  a brand-new device.
- The admin can always revoke at the CLI (M1).
- Optional re-authentication on the device before the PWA offers to mint an invite: the device's own lock screen is the
  strongest factor a phone has, and WebAuthn user verification is the way to ask for it (M6).

### 5.7 Recovery (E9)

The prototype's answer is the admin: `feed-me user invite NAME`.  That stays the baseline and fits a household.  Two additions:

- **Recovery code (M7).**  At enrollment the first device may offer a 128-bit recovery code to be written down.  Only its hash is
  stored.  Redeeming it mints a device invite and invalidates the code, so a new one is offered.  This lets someone recover
  when the admin is not around, and costs the same risk as a password written on paper.
- **Passkey (M6)** can serve as sign-in or step-up **only** when the backend has a stable domain name.  A passkey is bound to a
  domain; browsers do not accept an IP address for it, and the prototype's deployment, a LAN address plus a tailnet name plus a
  proxy name, means three origins, so a passkey registered on one would not work on the others.  Treat passkeys as optional
  and per-deployment.  The invite and token path must work without them.

Standalone data lost when browser storage is cleared has no recovery; the export file is the only answer and the PWA should
say so when a user is not linked.  With a backend, a new device that enrolls pulls everything back (`Library.restore_from`,
`Hub.restore`).

## 6. One user, several devices

### 6.1 Model

Backend side: `account(uid, handle, ...)`, `device(id, account, label, created, last_seen, scope, key?, revoked)`,
`invite(code_hash, purpose, issuer, ...)`.  `identity.md` left "device, invite token" unclassified.  Here: a **device is a
principal ID minted by the device**, stored only on the backend and not replicated to other devices as data (devices ask the
backend for the list).  An **invite is a backend-only record**, never exported, never in a bundle, and only its hash is
stored.

Every writer in a collaborative collection is `(uid, device ID)`, as `identity.md` section 6 says.  The device ID in `Env.device` that stamps
changes today is that same ID.

### 6.2 The self-serve flow (E4)

```
device A (enrolled, scope full):   POST /invites { purpose: "device", ttl, scope }       -> code (typed form and long form)
A shows the code as text and QR   (section 9)
device B:                          POST /enroll { code, device_id, label, cred_hash, device_key?, uid? }
backend:                           pending device, notice to A: "Pixel 7 wants to join (check string 4821)"
A:                                 approve | deny                                         (M5)
B:                                 polls /enroll/<device_id> -> approved: account info; B pulls everything (restore)
```

The typed code is short and rate limited; the long code (in a QR or link) is 128 bits.  Both redeem the same record.
Approval turns the code's weakness (anyone who sees it can redeem it) into "anyone who sees it can *ask*".

### 6.3 Accounts own several `uid`s

`uid` is minted by the client and hashed into every version's `author` (`identity.md` 3, 5.2).  A person who used the PWA
standalone on a phone and a tablet has two `uid`s with different authored versions.  Linking both to one backend account is a
common case, and immutability forbids rewriting `author`.

Decision (Q5): an **account owns a set of `uid`s**, one primary.  The author check of `identity.md` 5.4 becomes "the
authenticated account owns `author`".  Everything that shows an author resolves any of the account's `uid`s to the account's
handle and display name.  New versions use the primary `uid`.  Enrollment of a device that carries a `uid` the account
does not own **adds** it, after approval (M5), because adding a `uid` lets the account claim lineages authored under it.

Claim hazard: a `uid` becomes public when a version authored under it is shared (it is in the body).  On an
**open-registration** backend anyone could enroll with someone else's `uid` and publish "as" that author on this backend
only.  Defenses: invite-only registration is the default; a `uid` with published versions on this backend belongs to the
account that published them and cannot be bound by another; and signatures (M12), when they arrive, make it provable.  On an open
backend a `uid` is accepted only if the backend has never seen it.

### 6.4 Pairing with no backend (E26)

The same flow can run with no backend, device to device, over QR or a file, for two standalone PWAs that want to exchange
data.  v1 does not build it.  The design keeps it possible: invites are self-describing (purpose, issuer uid, expiry,
secret), and enrollment carries a public key.

## 7. User to user

### 7.1 Can the invite mechanism be reused?

Yes for *introduction* and for *granting read access*.  It has to change shape in four ways, because the two codes confer
different things:

| | Device invite | Introduction / share invite |
|---|---|---|
| issuer | me (or the admin) | me |
| redeemer | an unauthenticated device that has nothing yet | a person who already has an account (authenticated) |
| what redemption confers | **the power to act as me** | knowledge of who each of us is, plus at most read access to a selection |
| harm if a stranger redeems it | total takeover | a stranger sees recipes (read) or is in my contact list |
| who must confirm | me, preferably (M5) | me (M5), and the grant is mine to decide until I confirm |
| typical channel | my own other device | chat, email, in person |
| typical TTL | minutes (self-serve), days (admin) | days |

The redeemer being **authenticated** is the largest difference.  The backend learns *which account* redeemed.  The prototype's
device code is a bearer secret and nothing else; an introduction code is a bearer secret **plus** an accountable
identity.  On an invite-only backend that identity was vetted by the admin.

### 7.2 Contacts

A **contact** is a record on each side: the other's `uid`, handle, display name, a local petname the owner chose, and when
and how it was formed (`code`, `scan`).  It conveys no access by itself.  Sharing goes to contacts: the "grantee" field of
`Hub.grant` stays a `uid`, and the PWA only offers `uid`s it has a contact for.

Why contacts rather than "type a handle": a handle is mutable and unvetted, `ann` and `ann_` look alike, a typo shares private
recipes with a stranger, and the prototype's `GET /api/users/<name>` lets any authenticated account test whether a name
exists.  **There is no user directory in v1.**  A contact exists only because someone issued a code to someone.

The petname matters: the PWA shows "Ann (your petname: Mum)" and warns when two contacts claim similar display names, so
impersonating by display name needs more than being similar.

### 7.3 Forming a contact (E18)

```
A (full scope):  POST /invites { purpose: "introduction", selector?, ttl }   -> code (typed + long)
A sends the code or QR to B by any channel
B (authenticated): POST /invites/redeem { code }
backend:         records pending contact A<->B, optional pending grant A->B (selector), notice to A:
                 "Ben (handle ben, check string 2937) used your invitation" + what he would see
A:               confirm | deny
backend:         contact on both sides; grant becomes active; notice to B
```

Both parties confirm in effect: B by redeeming (a deliberate act with the secret), A by confirming (a deliberate act on
seeing who redeemed).  If A and B are in the same room the check string is read aloud, and A can mark the contact `verified`.

If B has no account yet (E19), A's code can be a **registration invite**: the same record, purpose `introduction+register`,
and the policy (`invites_per_user = 0` by default) must allow it.  The contact is created at enrollment, so the newcomer's
first act is already part of A's circle.  This is useful for families and is off unless the admin chooses.

### 7.4 In-person exchange (E18, M10)

If both people are in the same room, mutual QR scanning is better than a code: each QR carries `{backend_id, uid, handle,
fingerprint}` (no secret).  A scans B's, B scans A's.  Each side records the other's contact as `verified` and each
confirmation is the scan.  The backend sees two authenticated requests naming each other and creates the contact without a
code.  This is also the moment to record a public key fingerprint, which is what lets signatures (M12) bind to a person
later.  It needs a device with a camera on both sides, and a typed code remains the fallback.

### 7.5 Unsolicited sharing and the share inbox (E20)

The prototype applied a grant at once.  A hostile or careless account could therefore push content at anyone.  Decision
(Q7): a grant to B is **offered** and takes effect for B's views only when B accepts, except from a contact B marked `trusted`.
Public grants (`*`) are never pushed; users browse them, by choice.  This stops spam, protects against the display-name
impersonation of 7.2, and makes "I did not agree to receive this" a state in the product.

### 7.6 Grants (E20, E21) and what stays true

- A grant is by the lineage's **author** only (library decision).  With 6.3, "the author" is the account.
- Selectors are as in `Hub.grant`: a lineage, folder, catalog, or just ingredients and equipment.
- Revoking stops new visibility and does not take back adopted copies (`identity.md` 10.4).  The UI says so when the grant is
  created, not only when it is revoked.
- A user's annotations never travel with a grant.
- Advisories reach every holder, contact or not.

### 7.7 Kitchens and shared writing (E24)

A person belongs to several kitchens and each is a different circle of trust (`kitchens.md` 1, 2).  A kitchen is the only place
where another user can **change** data you can see, so its authority is a separate relationship from a read grant:

| Relationship | Authority | Assurance required |
|--------------|-----------|--------------------|
| contact | none | an invite or scan |
| read grant | view published versions | issuer confirms, grantee accepts (7.5) |
| kitchen `guest` | read the kitchen and what it pins; add and tick items on lists bound to it; take part in sessions they are named in | an owner of that kitchen approves (M5); optional end date |
| kitchen `cook` | as guest, plus write equipment, supply, list fields, the kitchen's equivalences | an owner approves |
| kitchen `owner` | as cook, plus manage members and roles, rename, delete | an owner approves **and** the joiner is a verified contact (M10) |

Rules:

- Access is **per kitchen**.  A member of one kitchen has no access to another because they share a person.  A user in
  several kitchens has a role in each.
- Membership gives access to the kitchen's records and **never** to the owner's library, drafts, annotations or other kitchens
  (`kitchens.md` principle 2).  A member reads the equipment and ingredient versions the kitchen pins, and a participant in a
  session reads that session's recipe while it runs.
- A role may carry an end date (`until`), evaluated when access is decided.
- Records bound to a kitchen (lists, sessions) are visible by membership.  Their creators keep read access to them after
  leaving and lose write.
- Approval is by an owner of that kitchen, never by the inviter alone unless the inviter is an owner, and never by a bare bearer code.
- A member's writes carry `(uid, device)` for audit.  A removed member's past writes stay, and tombstoned items stay tombstoned.
- A device may be bound to one kitchen (10.2).

The rules and their reasons are in `kitchens.md` 4 to 9.

### 7.8 Out-of-band sharing (E25, M14) and `*`

A bundle file or a pasted bundle needs no account.  It proves nothing about the author, so the PWA shows "claims to be by X,
unverified" and runs the adopt path (dependency closure, validation).  Hashes verify that the bytes are the bytes.  A
public grant `*` is "every account on this backend".  A capability link (M11) would give anonymous read: an unguessable URL
for one published selection, revocable by deleting its secret.  I recommend leaving it to v1.1; it is the right tool for
"send a recipe to my mother who has no account" and it shows why the bundle-and-adopt route exists.

### 7.9 Different backends

A live grant needs both users on one backend.  Between backends the route is a bundle (E25).  Federation is out of scope.

## 8. The invite code, analyzed

### 8.1 What the prototype did

48-bit code from `secrets.token_hex(6)`, shown `xxxx-xxxx-xxxx`, case and punctuation ignored, valid 168 hours, one use,
stored as unsalted SHA-256, tied to a user name.  A token is `fm_` plus 256 random bits.  Claim failures are limited to 8 per
15 minutes per `(client address, name)`, held in memory; behind a proxy the client address needs `proxy_hops`.

### 8.2 Guessing online

The limit makes online guessing impractical.  With 8 failures per window per name and 35 040 windows a year, an attacker
makes about 2.8 x 10^5 guesses a year against 2.8 x 10^14 possibilities, about one in a billion.  Rotating client
addresses defeats the per-address part, so also limit **per target**, regardless of address: that bound is
what actually carries the argument.  The counter must survive restarts (a table, not memory) and the response must not
distinguish "no such user" from "wrong code" (the prototype already does this).  The cost of a per-target limit is that an
attacker can lock the real user out of redeeming by burning attempts; the response is that the owner can mint a new code and
that is cheaper than the alternative.

### 8.3 Guessing offline

Only hashes are stored.  A 256-bit token hash is safe.  An unsalted SHA-256 of a **48-bit** code is not: an attacker with a
copy of the database can enumerate all 2^48 codes in the order of a day on one GPU (my estimate, not measured).  What that
buys is limited to codes unused and unexpired at the moment of the leak, and an attacker who has the database already has the
data.  Still, short TTLs (below) make that window small, and a keyed hash (HMAC with a server secret held outside the
database) removes it.  Cheap, so recommended.

### 8.4 The real risk is interception

Typed codes get pasted into chats, read aloud in rooms, photographed.  The entropy does not matter once someone has seen the code.
What contains the damage:

1. **Short TTL for self-serve codes** (default 15 minutes) and long TTL only for admin-issued ones.
2. **Single use**, kept.
3. **Issuer approval (M5).**  The redeemer produces a pending device, not an active one.
4. **Purpose binding.**  A code made for a device cannot be used as an introduction and vice versa, and the issuer's `uid`
   and the backend ID travel with it so a redemption at the wrong backend fails.
5. **Scope on issue.**  A device invite can be issued for `cook` scope only (a kitchen tablet).
6. **Notices** for mint and redeem to every device of the account.

### 8.5 Typed code vs long code

| | Typed | Long (QR, link) |
|---|---|---|
| entropy | 48 bits or more, in an alphabet that avoids look-alikes (base32, no `0/O`, `1/I/L`) | 128 bits |
| TTL | 15 minutes | up to 24 hours |
| rate limit | per target and per address | not guessable; per-address only |
| use | when there is no camera | the default when there is one |
| redeems | the same record | the same record |

### 8.6 What else was weak in the prototype

- A 168-hour default for a code that gives full power.
- No visible record of what was redeemed, when, from where.
- The same token sent to all URLs (5.3).
- No token expiry.
- Any device can revoke any device, including a thief revoking the owner.
- Open registration plus the LLM queue would be an open door for spend.  `registration = "invite"` stays the default and
  the LLM queue is a per-account capability with a quota (10.2).
- The prototype's "promote to catalog" used possession of an invite as authorization.  Backend catalog changes need an
  explicit admin step (E27), which the prototype also had.

## 9. QR codes, links and other channels

### 9.1 What each channel may carry

| Channel | Carries | Must not carry | Why |
|---------|---------|----------------|-----|
| typed or read aloud | a short code | anything long-lived | people repeat it, log it |
| QR shown on a screen | a long code, backend ID, URL hints, issuer `uid`, purpose, expiry | a device token, a recovery code, a private key | cameras and screenshots copy it.  Space is also limited, about 3 KB at the most, and a few hundred bytes scan reliably on a phone |
| link in a message | the same payload as a QR, in the fragment | the same | links get logged, previewed and forwarded |
| QR scanned both ways | `uid`, handle, fingerprint, no secret | secrets | nothing to steal, so safe to show anywhere |
| file | bundles, exports | credentials | files get copied |
| NFC or Bluetooth | not designed | | more surface than a camera, same results |

### 9.2 Shape of the payload

An `https` URL of the PWA with the payload in the **fragment**: `https://pwa.example/#/join?p=<base64url JSON>`.  A fragment is
not sent to any server, so the backend, proxies and `Referer` headers never see the secret.  The PWA reads it, then
immediately replaces the location so the secret does not stay in history or the address bar.  The payload is
`{v, purpose, backend_id, urls[], code, issuer, expires, scope?, selector?}` and nothing else.  `selector` is only a hint for
display.  The grant is decided on the backend.

### 9.3 Hostile QR codes and links

A hostile QR code names an attacker's backend and offers "family recipes".  The PWA is therefore the one that decides:

- Show the backend's name and host and the issuer's name from the payload, and ask before doing anything.  Distinguish
  "this is a backend you already use" (matching `backend_id`) from "this is a new one".
- Enrolling at a **new** backend never uploads anything until the user says which data, and with the default "nothing yet".
- Never auto-redeem from a link.  A person taps *Join*.
- Check the purpose.  A device code scanned in the contact screen is refused, and the reverse.
- URLs in the payload are hints.  After enrollment, the URL list is edited only by the user.

### 9.4 Camera support

`BarcodeDetector` exists in Chromium and not in Firefox (the prototype found this).  The PWA ships a small decoder library as
a fallback, or relies on the platform camera opening the link.  The typed code stays available.  All QR features are
optional conveniences and nothing may require them.

## 10. Authorization

### 10.1 Rules

1. **Ownership.**  An account may read and write its own records, drafts and class P data.  No endpoint takes an owner from the
   request: the owner is the authenticated account.  This is what makes the `Hub` functions that take an `actor` safe.
2. **Authorship.**  Publishing a lineage requires the account to own the lineage's `author` (6.3).
3. **Grants.**  Reading someone else's published version requires a live, accepted grant that covers it, or `*`, or the
   account's own holdings (as `Hub.visible`).  **Blobs follow the versions that reference them**; knowing a `bid` grants
   nothing.
4. **Membership.**  Reading or writing a kitchen's records requires an active membership whose role allows that collection (7.7,
   `kitchens.md` 7.2).  Creators keep read access to their own records after leaving.
5. **Scope** of the *device*, intersected with the above, and, for a `cook` device, intersected with its kitchen.  A device
   never has more than the account.
6. **Capabilities** of the *account* set by the admin, orthogonal to the device scope: `publish`, `llm`, `invite_user`,
   `public_share`, `storage_quota`.

### 10.2 Device scopes

| Scope | Allows |
|-------|--------|
| `full` | everything the account may do, including invites, revoke, export, delete |
| `cook` | **bound to one kitchen.**  Read the account's library; write only records bound to that kitchen (lists, sessions, supply where the account's role allows), and add ratings and notes.  No publish, grants, invites, device or account changes, no LLM.  A `cook` device with no kitchen is refused at enrollment |
| `view` | read only |

A kitchen tablet is `cook` bound to its kitchen, so it cannot be used against another kitchen the account belongs to.  A scope is fixed at enrollment and changes only by re-issuing.  The administrator can change
it at the CLI.  Scopes are small on purpose; a permission matrix per endpoint is rejected as more detail than a household
will ever configure.

### 10.3 Step-up

Some actions require recent proof of presence even for `full`: mint a device invite, approve a device, revoke a device older
than the actor, delete or export the account.  v1 implements step-up as **approval from another device** (M5) or, for
a single-device account, a confirmation prompt (the user is present; this is a speed bump and nothing stronger).  A passkey (M6) is the
stronger option where available.

### 10.4 Rate and quota

Authentication failures are limited per target (8.2).  Requests with a cost (LLM, blob upload, import) have per-account limits
and an admin-visible counter.  Rate limit answers use `429` and `Retry-After`.

## 11. Input to the protocol specification

The protocol document should state the following.

### 11.1 Messages (names are illustrative; `protocol.md` fixes them)

| Message | Auth | Purpose |
|---------|------|---------|
| `ping` | none | protocol versions, backend ID, name, registration mode, auth schemes, time |
| `enroll` | invite code | first or additional device; carries `uid`, device ID, credential hash, public key (optional), label |
| `enroll-status` | device ID plus the credential | poll for approval |
| `me` | device | account, devices, scopes, notices, capabilities |
| `invite-create` | device, scope `full`, step-up where required | purposes: `device`, `introduction`, `kitchen` (names the kitchen, role and `until`; the issuer is an owner of it), `register` |
| `invite-redeem` | authenticated account | introduction and kitchen codes |
| `invite-list`, `invite-cancel` | device, `full` | the issuer sees and cancels |
| `device-list`, `device-revoke`, `device-rename` | device, `full` | |
| `approval-list`, `approval-decide` | device, `full` | pending devices, contacts, grants offered |
| `contact-list`, `contact-remove`, `contact-set-petname` | device, `full` | |
| `kitchen-list`, `kitchen-get`, `kitchen-merge` | device (`cook` bound to that kitchen, or `full`) | one subscription per kitchen (`kitchens.md` 11); `kitchen-merge` writes items with per-collection authorization |
| `kitchen-member-set`, `kitchen-member-remove`, `kitchen-leave` | device, `full` | roles and end dates; owners only except leaving |
| `grant-offer`, `grant-accept`, `grant-revoke`, `grant-list` | as stated in 7.5 | |
| `recover` | recovery code | mints a device invite |
| everything else | device | as the owning rules of 10.1 |

### 11.2 Requirements

1. The scheme is named in the `Authorization` header (`Bearer`, later `FM-Session`).  `ping` lists accepted schemes.
2. Credentials are sent only over TLS or loopback, never in a URL, and never to a URL whose `ping` returns another
   `backend_id`.
3. Enrollment is idempotent for the same `(code, device ID, credential hash)`.
4. Errors: `401` bad, expired or revoked credential (client keeps its local data and shows "relink"); `403` authenticated but not
   allowed, with a machine-readable reason (`scope`, `not-author`, `no-grant`, `pending-approval`); `429` with `Retry-After`.  Failure
   responses for enrollment and redemption do not distinguish "no such account" from "bad code".
5. CORS: `Access-Control-Allow-Origin: *` with `Authorization` and `Content-Type` allowed, valid because credentials never
   travel in cookies.  If cookies are ever added (M13) this rule changes: that is the reason M13 is limited to the HTML
   views and not the API.
6. Notices are a log the device polls (`since` cursor), so the first version needs no push channel.  A Web Push subscription
   can be added as another notice delivery.  A push subscription endpoint is a capability, stored per device, never listed
   to other users.
7. Every state change in sections 5 to 7 produces a notice for the accounts affected: device added, approved, revoked;
   invite minted, redeemed, cancelled; contact formed; grant offered, accepted, revoked.
8. Clock: the protocol uses no wall-clock comparison for security except expiry, which the backend decides.
9. The registration mode, invite TTL ceilings, scope names and capability names are in `ping` or `me`, so a client can show
   what is possible before asking.

### 11.3 Data the backend adds

`account(uid, handle, primary, extra uids[], capabilities, quota)`, `device` (gains `kitchen`), `invite` (gains `role`, `until` for
kitchen invites), `contact`, `approval`, `notice`.  A `share_grant` gains `accepted` (a time); *offered* is a grant with no `accepted`, *active*
has `accepted` and no `revoked`.  `kitchen.members[]` gains `until`; `shopping_list` gains `kitchen`; `session` gains `participants` and the
state `planned` (`kitchens.md` 6).  `contact` is the user's own data and replicates with them; the others are backend-only and are
excluded from `export` and from bundles.

### 11.4 What the HTML views do

`feed-me web` (E28) is the implementation's demonstration view, not the protocol.  It currently has no authentication and
writes.  Loopback is not a boundary against the user's own browser: any page the user visits can submit a cross-site form to
`http://127.0.0.1:<port>`.  See section 14.

## 12. Changes to other documents and to code

1. `identity.md` section 4: device and invite classified as in 6.1.  Section 5.4: "the authenticated user is the author"
   becomes "the authenticated account owns the author `uid`" (6.3).  Section 6: a device ID is minted by the device and
   **registered** (approved) at redemption.  Section 10: grants are offered then accepted (7.5).  Q6: add the key
   fingerprint recorded at contact exchange and device enrollment as the future signature anchor.
2. `initial-design.org`, Deployment: replace "per-device invite-code tokens" by the purposes and hardening of sections 5 and 8;
   Sharing: grants form between contacts, and are accepted by the recipient.
3. `schema.md`: record types for `account`, `device` (backend-only), `invite` (backend-only), `contact`, `approval`, `notice`, `grant.accepted`, and
   the kitchen fields of `kitchens.md` 6.
4. `sharing.py`: `Hub.grant` takes `actor` and a grantee that is a contact; add the `offered` and `accepted` states, per-account
   multiple `uid`s in `_author` and the author check, and tests of each rule in 10.1.  The `Hub` stays free of
   authentication (the protocol layer supplies `actor`).  **Done** (section 16).
5. A new `auth.py` (accounts, devices, invites, approvals, rate limits), a `feed-me user` command group (`add`, `invite`, `approve`,
   `devices`, `revoke`, `rm`) that is thin over it, and tests with an injectable clock (`Env`) for expiry and rate limit.  **Done.**
6. `web/`: the request-origin check of 14 now, and sessions only if the HTML views are ever served beyond loopback.  **Done** (`web/guard.py`).
7. `roadmap.org`: the "Deployment" PWA item should refer here for tokens.

## 13. Decisions to ratify

Recommendation is marked **R**.

**Q1. Trust assumptions** (3.3).  R: trusted operator, no end-to-end encryption, TLS outside loopback.  The alternative of
encrypting private data to the owner's devices is a large design of its own (key distribution for sharing, search on the
backend) and would change everything in `sharing.py`.  Later is possible; it is not free.

**Q2. Keep the invite code and split it by purpose** (device, introduction, kitchen, register) with issuer approval (M5),
short TTL for self-serve, a keyed hash, and per-target rate limits.  R: yes.

**Q3. No user directory.**  Sharing is only to contacts formed by code or scan (7.2).  R: yes.  Alternative: look up by
handle with enumeration limits.

**Q4. v1 credential is a bearer token, with a device public key carried at enrollment for a later key-based session (M4).**
R: yes.  Alternative: build M4 now.  It is stronger against script injection and a wrong server, and costs a handshake, key
handling in the CLI and the first PWA.

**Q5. An account owns several `uid`s** (6.3).  R: yes.  Alternative: refuse to link a device whose `uid` differs, and make the
user export and re-author.  Authorship cannot be re-authored, so that would lose history.

**Q6. Self-serve device approval by the issuing device** (M5) on by default, and a `cook` scope for kitchen tablets.  R: yes.
Admin-issued first codes may skip approval via `require_approval = false`, because nobody is holding an issuing device.

**Q7. Grants are offered and accepted**, except from contacts marked trusted (7.5).  R: yes.  Cost: one more step in every first
share.  The prototype had none.

**Q8. Write authority only through kitchen membership** (7.7).  R: yes.  *Revised after you ratified it in the original form
("only for verified contacts"): the kitchen design (`kitchens.md` K2) keeps verification for the `owner` role and uses an owner's
approval for `cook` and `guest`, because a restaurant's staff cannot all be verified in person.*

**Q14. Kitchens are first-class** (`kitchens.md`): a context bound per object and not a mode, owner/cook/guest roles with approval by an
owner, end dates, per-kitchen sync, kitchen-scope equivalence, and `cook` devices bound to one kitchen.  R: yes; the decisions
K1 to K11 are in `kitchens.md` section 14.

**Q9. Recovery** by admin CLI plus an optional recovery code (M7).  Passkeys optional and per-deployment (M6).  R: yes.

**Q10. Token sliding expiry of 90 days, self-serve code TTL of 15 minutes, admin code TTL of 7 days, long code TTL of 24 hours.**
R: yes, all in config.

**Q11. Capability link** (M11, anonymous read of a selection).  R: not in v1.

**Q12. Open registration stays available but off**, with `register` invites an admin policy.  R: yes.

**Q13. The HTML views** get a same-origin check now (section 14), and no login.  R: yes.  They stay a development and
inspection tool.

## 14. Finding in current code: the HTML views and cross-site requests

The menus-and-editing slice shipped the HTML views with no authentication and no CSRF protection, on the grounds that
the server listens on `127.0.0.1` only.  Loopback does not protect against the user's own browser: any page the user has
open can submit a cross-site form to `http://127.0.0.1:<port>/...` and the server acts on it.

Checked, not assumed: with the fodder library, a `POST /catalog/new` carrying `Origin: https://evil.example`,
`Sec-Fetch-Site: cross-site` and `Host: attacker.example` returned `302` and created the catalog.  Several write routes have
guessable paths (`/catalog/new`, `/menus/new`, catalog and folder slugs).  A browser may block some cross-site requests to
private addresses, but plain form submissions are the ordinary case and I would not rely on that.  The damage is bounded (one
local store; deletion only unfiles), but it is the kind of thing this document exists to prevent.

A cheap fix needs no login: reject any `POST` whose `Origin` (or, when absent, `Sec-Fetch-Site`) is not the server's own, and
reject requests whose `Host` is not one the server was started for, which also stops DNS rebinding reads.  I recommend doing
it as part of this work (Q13).  It is small and does not touch the protocol.  Done: `web/guard.py` (section 16).

## 15. Not decided here

- The cryptographic design of signed content (M12): which key signs, how a user's key set is published, how a lost key is replaced.
  Only the anchors are collected.
- End-to-end encryption.
- Federation and cross-backend contacts.
- Web Push details.
- Per-member permissions finer than the three kitchen roles, money, and what `kitchens.md` 15 lists.
- Whether `cook` should also allow publishing nothing and sharing nothing but reading a kitchen's list: the scope names are
  provisional.
- Terms of use and abuse handling for a backend with public registration.

## 16. Resolved during implementation

What was built (`auth.py`, `contacts.py`, `kitchens.py`, changes to `sharing.py`, `reconcile.py`, `store.py`, `web/guard.py`, `feed-me user`) follows sections 4 to 11.
Where the code had to settle something the design left open, or differs from it:

1. **Backend-only tables are an idempotent script, not a layout migration** (`schema/sql/auth.sql`, applied every time a store opens).  A layout 2
   would have renumbered the contrived evolution tests and left no way to open a database made before it existed; these tables are never
   exported and need no generation.  Later changes to them are guarded `ALTER`s in the same script.
2. **The code secret** is a file `<database>.secret` (mode 0600, made on first use); codes are stored as HMAC-SHA256 under it.  A database in memory uses a
   secret that lives as long as the process.  Backing up the database without the file makes outstanding codes unusable, which is acceptable.
3. **Typed codes** are ten characters from a 32-letter alphabet with no `I`, `O`, `0` or `1` (50 bits, shown `XXXXX-XXXXX`), redeemed together with the issuer's
   handle, which is the rate-limit target.  Long codes are `fmi_` plus 128 bits and need no handle.  Ceilings: typed self-serve 15 minutes, long 24 hours,
   admin 7 days, and a new `share_ttl` of 7 days for introduction, kitchen and newcomer invitations (the issuer approves each use, so a longer life is safe).
4. **Credentials are minted by the device** (`credential()` gives a token and its hash); the backend sees the token only as a hash at enrollment, and enrollment
   is idempotent for the same code, device ID and credential hash.  A device with no `uid` adopts the account's primary; one with another uid claims it, and the
   account owns it after approval.
5. **A grant's state is derived from `accepted` and `revoked`** (no `state` field).  An introduction invitation that names a selector makes an accepted grant when the
   issuer approves (redeeming was the consent).
6. **Approval subjects** are `device`, `contact`, `kitchen` and `step_up`.  A kitchen join may be decided by any owner of that kitchen.  The admin decides
   enrollments made with the admin's own codes (`feed-me user approve`) when `admin_approval` is on.
7. **Step-up** is a bare confirmation when the account has one device (a speed bump, as 10.3 says) and an approval another device gave otherwise.  It guards device
   invites, revoking an older device, recovery codes and deleting the account.  Equal creation seconds count as "older".
8. **Replication is stricter than before.**  A library's `share_grant`, `publication` and `advisory` records are refused (they are made by hub operations);
   contacts take only `petname` and `trusted` from a device and cannot be created or revived by one; `equiv` rows for a scope that is not the account's are
   refused; a `user` record cannot take another account's handle.  Kitchens, lists and sessions merge item by item (`kitchens.md` 7.3).
9. **`Hub` methods take any `uid` of the acting account** and normalize through the account's uid set; a uid with no account is just itself, so libraries that
   never enrolled (tests, the fodder, `feed-me web`) behave as before.  Capabilities apply only to uids that have an account.
10. **Time-based ends are lazy.**  `until` is checked whenever access is asked for.  The "you lost access" notice is written by `Hub.end_expired()`, which the
    protocol layer calls when it serves a request or on a timer.
11. **The HTML views** (`web/guard.py`) answer only to the `Host` values they were started for (loopback names by default, `--allow-host` for more) and act on a
    change only when `Origin` (or `Sec-Fetch-Site`) says it came from their own pages; clients that send neither are let through.  They still have no login.
12. **Configuration.**  `Policy` is a dataclass holding the ratified defaults.  Reading it from `config.toml` belongs to the deployment item.

Known limitations, none new but now stated where the code is:

- **A copied version's author is unverified** (`library.md` 5): signatures (M12) are what close it.
- **Kitchen-scope equivalence has no drift review**; a renamed version joins the class its new key names.
- **A guest cannot write supply** (`kitchens.md` K4); a cook applies a guest's use.
- **No protocol layer yet**: nothing sets `Authorization` headers or maps errors to HTTP statuses.  `AuthError.status` and `.reason` are what it will use.

