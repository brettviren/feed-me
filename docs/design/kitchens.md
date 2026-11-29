# feed-me kitchens: context, membership and shared work

Status: **DRAFT for ratification** (decisions in section 14), **implemented in the backend** (section 15).  This document is part
of the id/auth design: it amends `id-auth.md` 7.7, 10.1, 10.2 and 11.3 (those sections now say what is written here) and
`schema.md` section 7.

Inputs: your note on kitchens as contexts (a friend's house, a restaurant, home while away), `schema.md` 7 (`kitchen`,
`shopping_list`, `session`), `identity.md` (Q4 reconciliation scope, Q7 shared ownership), `id-auth.md`.

## 1. The question

A person has several kitchens and moves between them.  A recipe's timeline and a shopping list only mean something against one
kitchen: its equipment, its supply, its cooks.  There is no "current kitchen" mode.  On a visit the same person may cook at a
friend's, plan a menu for their own kitchen, and look at the restaurant's.

## 2. Scenarios

| | Situation | What it needs |
|---|-----------|----------------|
| S1 | **Home.**  A household of two.  Both cook, both shop | two `owner` members, one pantry, a shared list |
| S2 | **A friend's house.**  I visit for a week, cook there, work on lists for home and for the friend's kitchen | a `guest` membership that ends; my recipes stay mine; the friend's supply and list are readable and (in part) writable; my home kitchen stays reachable |
| S3 | **A restaurant.**  An owner, several cooks, some part-timers | members approved by the owner without meeting each in person; roles; many people writing the same list and supply |
| S4 | **Away from home.**  Planning a dinner for home from a hotel | a timeline against a kitchen I am not in, and no change to the friend's kitchen |
| S5 | **A kitchen tablet.**  Mounted in the home kitchen | a device allowed to cook and shop in this kitchen only |

## 3. What the data model already says

`schema.md` 7 already makes a kitchen a class P principal with `members` (each `{uid, role}`, role `owner`, `cook` or `guest`),
`equipment`, and `supply`, and a cook session already names its `kitchen` and holds the solved `plan`.  Nothing here changes
that structure.  The gaps are:

1. A `shopping_list` does not say which kitchen it is for, so "the list minus the kitchen's supply" has nothing to subtract.
2. A plan can be stored only on a session, and a session cannot exist before cooking starts (`active`, `finished`, `abandoned`).
3. A membership cannot end by itself.
4. A session has one owner and no way to name the other people cooking in it.
5. Reconciliation (`identity.md` 8) is per user.  Your "white flour" and the friend's are different versions.  Whether your
   recipe's "oven" fits the friend's oven is a question only a table that spans both of you can answer.
6. The access rules (`id-auth.md` 7.7, 10) assume one kitchen: a member of anything may touch everything, and the `cook` device
   scope reaches every kitchen of the account.

## 4. Principles

1. **A kitchen is a context bound to the thing that needs it, not a setting.**  Whatever depends on a kitchen names it.
2. **Membership gives access to the kitchen's records and nothing else.**  Never to the owner's library, drafts, annotations
   or other kitchens.
3. **Everything a member may read must be readable.**  A kitchen pins equipment and ingredient versions.  Members can read those
   pinned versions (their dependency closure), exactly as a share carries its closure.
4. **Records belong to their creators and are visible by kitchen.**  A list I make for your kitchen is mine and your kitchen's
   members can use it.  When my membership ends I keep my own records and lose the kitchen's.
5. **No authority by bare code.**  Membership needs approval by an owner of that kitchen (`id-auth.md` M5).
6. **Resolution through a kitchen scope first.**  When a computation is bound to a kitchen, equivalences recorded for that
   kitchen win over the viewer's own.

## 5. What is bound to a kitchen

| Thing | Bound to a kitchen? | How |
|-------|--------------------|-----|
| recipe, menu, dish, meal, ingredient, equipment (class C) | no | they are content; a recipe is not "of" a kitchen |
| catalog, annotations (ratings, notes, tags), the user's own equivalence table | no | personal |
| kitchen equipment and supply | yes, they **are** the kitchen | items inside the kitchen record |
| shopping list | optionally | `kitchen`: absent means "not tied to a kitchen": no supply is subtracted and only its owner sees it |
| cook session | yes, required | `kitchen`, already in the schema |
| timeline plan | yes | `session.plan`; a plan made before cooking is a session in state `planned` |
| equivalence for kitchen computations | yes | `equiv` rows whose `scope` is the kitchen's ID |
| device | optionally | a `cook` device is bound to one kitchen |
| "current kitchen" in the UI | no | a per-device default stored locally.  It is a UI convenience and never data |

A visitor therefore holds, at once: a home kitchen, a friend's kitchen (as guest), a restaurant (as cook).  A plan for home from a
hotel is a `planned` session naming the home kitchen.

## 6. Schema changes (all additive and optional; generation 1 is amended, as for catalog slugs)

```
kitchen.members[]   gains   until?: ts          the membership ends at this time (checked when access is decided)
shopping_list       gains   kitchen?: id        the kitchen it is for
session             gains   participants?: [uid]   others cooking in it (not the owner)
session.state       gains   planned             a plan made before cooking (planned -> active -> finished|abandoned)
share_grant         gains   accepted?: ts       the grantee accepted (id-auth 7.5)
contact (new record type)                       id-auth 7.2; schema.md 7
```

Optional fields keep every existing record valid and every version ID unchanged.  Generation 1 has no users yet, so this
amends it, as the catalog slugs did; `evolution.md` Q1 says changes to what is valid bump the generation, and your ratification of that earlier
amendment is the precedent.

## 7. Roles and authority

### 7.1 Roles

| Role | Who | Typical |
|------|-----|---------|
| `owner` | manages the kitchen and its members; may be several | the household's adults; the restaurant owner |
| `cook` | cooks and keeps the kitchen's data | a household member who is not an administrator; restaurant staff |
| `guest` | visits | a friend staying a week; a visiting chef |

A kitchen is created by one user (the record's `owner`), who is its first `owner` member.  Others may be made `owner` members.
A kitchen always has at least one active `owner`; the last cannot leave or be removed (delete the kitchen instead).

### 7.2 Who may do what

"Active" means not tombstoned and `until` absent or in the future.

| | owner | cook | guest |
|---|:-----:|:----:|:-----:|
| read the kitchen record (members, equipment, supply) and what it pins | yes | yes | yes |
| change the name and `cooks` | yes | | |
| add, change or remove members; change roles | yes | | |
| leave | yes (not the last) | yes | yes |
| write equipment and supply | yes | yes | |
| read lists bound to the kitchen | yes | yes | yes |
| add, edit and tick list items | yes | yes | yes |
| change the list's own fields and sources | the list's creator, owners, cooks | | the list's creator |
| create a list or a session bound to the kitchen | yes | yes | yes |
| write the kitchen's equivalence table | yes | yes | |

Guests cannot change supply directly.  A guest's use of the host's supply is what the session's events record, and a cook applies
it.  This is a decision, not a law of nature (K4).

### 7.3 Records bound to a kitchen

- A **list** is visible to its creator and to every active member of its kitchen.  Its fields and sources are written by its creator and by
  kitchen owners and cooks.  Its items are written by every active member (a guest adds and ticks items).  The creator keeps
  read access after their membership ends, and writes only while active.
- A **session** is visible to its creator and its `participants` who are active members of its kitchen.  The creator names the
  participants and may name only active members.  A participant's events and notes carry `by` equal to one of their account's `uid`s.
- Participation implies **reading the session's recipe** (`of`) and its dependency closure while the session is `planned` or
  `active`.  The creator consents by adding the participant.  This is a time-bounded grant that needs no `share_grant` and leaves
  nothing behind except what the participant adopts.
- **Merging.**  Items in these collections merge by `eid` with the later `stamp` winning and a tombstone beating an older write
  (`identity.md` 6).  The backend applies a writer's items one at a time, checks the writer's right to write that collection,
  and refuses the others, so one rejected item never blocks the rest.

### 7.4 Time-limited membership

`until` is how a visit ends without anyone remembering to remove the guest.  It is evaluated when access is decided, never by a
background job.  An owner extends it by writing a later `until`.  When access ends, the backend writes a notice to the member's
account and stops serving the kitchen's records.  A device is told to purge its local copy of them.  That is a request: the backend
cannot reach into a device, which is the same property as for adopted copies and unshared recipes (`identity.md` 10.4) and is
consistent with a trusted-household model (`id-auth.md` 3.3).

## 8. Reading across kitchens: kinds and equivalence

### 8.1 Pinned kinds

A kitchen's equipment items and supply items pin equipment and ingredient versions.  Active members may read those versions and their
dependencies (the **kitchen closure**).  This is the only way a visitor's device can show "your friend has a 2-sheet oven" and
compare it with the recipe's `oven`.

### 8.2 Kitchen-scope equivalence

`equiv` rows already have `scope`.  For kitchen computations (supply subtraction, equipment claims in a timeline) resolution tries
the **kitchen's scope first, then the viewer's**: `resolve_through(vid, [kitchen, user])` returns the first row found.  Kitchen
rows are written by owners and cooks, automatically by equal equivalence key and manually by decision.  They are shared state of
the kitchen: two members see the same match between "all-purpose flour" in the recipe and the "white flour" in the pantry.
Reconciliation never changes a version, so none of this touches a recipe.

## 9. Joining and leaving

Joining is the introduction flow of `id-auth.md` 7.3 with purpose `kitchen`:

```
an owner of K:   POST /invites { purpose: "kitchen", kitchen: K, role: guest, until: <date> }   -> code (typed + long)
the joiner (authenticated):  redeems it
backend:         pending approval to the issuer: "Ben wants to join Home as guest until 3 Dec (check string 2937)"
an owner of K:   approve | deny
backend:         a contact between issuer and joiner if they had none; the member item is written; notices to both
```

Role `owner` also requires the joiner's contact to be **verified** (`id-auth.md` 7.4); `cook` and `guest` do not, because an owner
reads the approval, sees the check string and has the person in front of them or on the phone.  This relaxes `id-auth.md` Q8 as ratified (see K2).

Removal is by an owner; leaving by the member; both are tombstoned items, so history of who was a member stays.  Removing the
last owner is refused.

## 10. Devices

A device scope is `full`, `cook` or `view`.  A `cook` device carries a **kitchen**: it may read the account's library (recipes
to cook from), and write only records bound to that kitchen (lists, sessions, supply if the account's role allows) and annotations.
It cannot publish, grant, invite, manage devices or the account, or call the LLM.  The home kitchen tablet is `cook` bound to the
home kitchen, so it cannot be turned against the friend's kitchen the owner is also a guest of.  A `cook` device with no kitchen is
refused at enrollment.

## 11. Synchronization

A device replicates, in addition to the account's own data, **one subscription per kitchen** the account is an active member of: the
kitchen record, the lists and sessions bound to it that the account may see, the kitchen's `equiv` rows, and the closure of what these pin and
cite.  Subscriptions are independent (a visitor drops the friend's kitchen after the visit without touching home).  The sync cursor
is per subscription.  Membership ending ends the subscription (7.4).

`Hub.restore(uid, kitchens=None)` (everything) and `Hub.kitchen_lines(uid, kitchen)` (one) are the backend side.

## 12. Walkthrough: S2, a visit

1. Ann owns **Home**.  Ben owns **Ben's kitchen** and is a `guest` in Ann's **Home** until Friday (approved by Ann on Sunday).
2. Ben's phone replicates three subscriptions: his own account, Ben's kitchen, and Home.  He sees Home's equipment and supply and the
   shopping list Ann made for Home.  He cannot see Ann's recipes unless she shares or he joins a session of hers.
3. Ben plans his menu for Home: a `planned` session of his menu, kitchen Home.  The timeline uses Home's equipment, matched to his recipes'
   equipment through Home's equivalence table.  Ann does not see it.
4. Ben starts cooking with Ann: he starts the session (`active`) and adds Ann as a participant.  Ann reads his recipe while it runs and
   ticks steps; her events carry her `uid`.
5. Ben adds "capers" to the Home list.  Ann, a cook, buys them and applies the list to supply.
6. Ben also makes a list for **Ben's kitchen** for the trip back; only he sees it.
7. Friday: his membership ends.  Home's records stop being served, his device is told to purge them, his own session and list stay readable to him as their
   creator.

S3 differs in step 1 (the owner approves staff roles as `cook`, no scanning) and in having many writers, which the per-item merge and per-role
rules already cover.

## 13. Backend consequences

| Where | What |
|-------|------|
| `schema/g1/json/record.json`, `schema.md` 7 | the additive fields of section 6, `contact` |
| `kitchens.py` | roles, active membership, `may_read` / `may_write` per collection, create, `add_member`, `set_member`, `remove_member`, per-item `merge` |
| `sharing.py` `Hub` | `replicate` merges collaborative records through `kitchens`; `visible` includes the kitchen closure and a session's recipe; `restore(uid, kitchen_ids)`, `kitchen_lines`, `kitchen_members`, `kitchen_reconcile`, `kitchen_equate`, `resolve_in`, `end_expired` |
| `reconcile.py` | `resolve_through`, `reconcile_scope`, `merge_scope` |
| `auth.py` | a cook device is bound to a kitchen; the `kitchen` invite purpose and the owners' approval |

## 14. Decisions to ratify

Recommendation is marked **R**.  These follow from your direction to make kitchens first-class; the ones that go beyond what I described
are marked *new*.

**K1. Kitchen as a context bound per object, never a mode** (4, 5).  R: yes.

**K2. Roles `owner`, `cook`, `guest`; several owners; approval by an owner; verified contact only for `owner`.**  R: yes.  This relaxes Q8 of
`id-auth.md` (verified in person for any write authority), which cannot fit S3 (staff).

**K3. Time-limited membership (`until`) evaluated at access time.**  R: yes.

**K4.** *new* **Guests read supply and write lists but not supply.**  R: yes.  Alternative: let a guest decrement supply through a session they
participate in.  It is more convenient and gives guests a write path to the host's pantry.

**K5. Shopping list gains an optional `kitchen`; absent means private and unsubtracted.**  R: yes.  Alternative: required, which would
invalidate the frozen corpus.

**K6. `planned` session state for plans made before cooking.**  R: yes.  Alternative: store no plan until cooking starts and always
recompute.

**K7. Session `participants`, with implied time-limited read of the session's recipe.**  R: yes.  Alternative: an explicit `share_grant`
to each participant, which is heavier and outlives the session.

**K8. Kitchen-scope equivalence first, then the user's.**  R: yes.  Closes `identity.md` Q4's "leave the scope general so a kitchen scope can
be added".

**K9. Per-kitchen replication subscriptions and purge-on-end (a request, not a guarantee).**  R: yes.

**K10.** *new* **Visibility of kitchen-bound records follows membership, and creators keep read access to their own after leaving.**  R: yes.

**K11.** *new* **Accounts and devices under the generation-1 amendment, backend-only tables in an idempotent SQL script rather than a layout
migration** (see `id-auth.md` 16).  R: yes.

## 15. Resolved during implementation

1. **Members are added only by an approved invitation** (`Auth.decide`, which calls `kitchens.add_member`).  A writer's copy that tries to add a member item is
   refused ("members are added through an invitation the person redeems"), because membership needs the joiner's own act as well as an owner's.
2. **Leaving** is a member tombstoning their own item, by `remove_member` or by merge; the last-owner rule is checked after the merge and reverts the members
   collection if it would break.  The owner role needs a verified contact both when joining and when an owner promotes a member.
3. **Creating a kitchen from a device**: a new kitchen's copy must have its creator as the only member, as owner.  Others arrive by invitation.
4. **Record fields merge as a group by the record's stamp; items merge by their own.**  A record's `owner` and a list or session's `kitchen` never change.
5. **Roles are evaluated for the whole account** (the best role among its uids), so a person with two uids is one member.
6. **`planned` sessions** and participants are in; solving timelines and deriving lists from supply are not (their own roadmap items).

## 16. Not decided here

- Kitchen as `author` of house recipes (`identity.md` Q7): still deferred; the restaurant owner authors and others fork.
- Deriving shopping lists and solving timelines (their own roadmap items); this document says only what they bind to.
- Time windows and cook availability (`schema.md` Q9).
- Money, inventory counts per member, or per-member permissions beyond roles.
