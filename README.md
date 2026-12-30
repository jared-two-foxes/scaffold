# Scaffold

Scaffold is a deterministic task-management CLI for:

- Persisting recursive, dependency-aware feature tasks and supplied verification records

[Conditions, attestations and evidence](docs/conditions-and-attestations.md) (BOT-179)

## Installation

```bash
pip install -e .
```

## Usage

```bash
scaffold --help
scaffold feature --help
scaffold feature list
scaffold feature summary --feature SA-123
scaffold issue show --feature SA-123 --task SA-123
scaffold design select --feature SA-123
scaffold issue select --feature SA-123
scaffold requirements --feature SA-123 [--requirement REQ-1 ...] [--unmapped]
```

Use `scaffold feature init --feature SA-123 --input -` with the JSON contract
below to create a feature. Use `scaffold <group> --help` to explore `feature`,
`design`, or `issue`. Delivery bookkeeping and full-state diagnostics are under
`scaffold internal --help`.

Existing flat commands still work with the same options and JSON responses.
For example, `summary` is also `feature summary`, `design-select` is also
`design select`, and `issue --feature F --task T` is also
`issue show --feature F --task T`. Use `issue show --help` for the detail query;
`issue --help` now shows the whole group.

The old `next` and `design-next` commands still work but are no longer listed in
help. Removal is deferred until after a compatibility release has shipped and
remaining consumers have been checked. Migrate to `issue select` and
`design select`, respectively. When migrating a script, update its
JSON handling: the old selectors return `feature` and `task`; the scoped
selectors return `summary` and `context`.

The retired `stack` and `status` CLI commands
are not supported. Historic `.scaffold/.criteria-stack.json` and
`.scaffold/.criteria-stack.lock` files are left untouched, not imported or
deleted; current task operations use the ledger under `.scaffold/features/` and
`.scaffold/.tasks.lock` (see Ledger storage).

## Feature requirements

A feature's acceptance criteria are structured **requirements**, the single source of truth for
what the feature must deliver. `scaffold init` takes `requirements` (not `acceptance_criteria`,
which it rejects) as a nonempty array of records such as
`{"id": "REQ-1", "text": "Valid input is accepted", "source": "SA-123"}`:

- `id` is chosen by the author and matches `[A-Za-z0-9][A-Za-z0-9._-]*`. It is the identity of
  the requirement: unique within the feature instance (case-sensitive), never derived from list
  position, and never trimmed or normalized.
- `text` is a nonempty string. `source` is optional and, when present, a nonempty string.
- Unknown fields are rejected. Every requirement is mandatory; there is no waiver, optional or
  status field.
- A malformed collection (bad or duplicate ids, empty text, unknown fields) is rejected before
  anything is written to the ledger.

Scaffold stores the requirements in canonical form, sorted by `id`, so the order supplied never
changes identity or any digest. The `direction_scope` digest covers the canonical requirements
and the feature instance, so an approval binds exactly that set; changing the text or
membership of any requirement makes an earlier approval fail with "does not match".

The root issue's `acceptance_criteria` are *derived* from the requirements (their texts in
canonical order). They are not a second copy: nothing edits them separately, and `design-revise`
re-derives them. Child issues keep their own task-local `acceptance_criteria`, `objective` and
`constraints`, which are distinct from the feature requirements. The delivery journal contract
uses the same derived projection.

Approved requirements are frozen: once the direction is approved, `design-revise` is refused
and no other action changes requirements. A material change after approval needs an explicit
authorised scope transition, which is not yet supported.

### Schema cutover

Features are created with workflow kind `recursive-issues/v2` and store `requirements`. This is
the only supported workflow. Features created before the requirements schema
(`recursive-issues/v1`, with a feature-level `acceptance_criteria` list) are **not supported**:
every operation on one is refused with a "no longer supported" error, nothing is read as v2,
converted, rewritten or reinterpreted, and feature listings mark them `unsupported` instead of
failing. Their ledgers stay on disk untouched; a human can reset one with `scaffold clean` and
re-initialize it (an agent never does). The CLI response `schema_version` remains 3; changing it
needs a coordinated delivery-pipeline release and is not part of this cutover. Run a checked-out
or reinstalled `scaffold` that includes this change: an older installed copy does not understand
`requirements`.

### What downstream tickets can rely on

- `feature["requirements"]` is the only canonical feature-level criteria list for v2 features.
  Ids are stable for the life of the instance and, once removed by a pre-approval revision, are
  never reissued.
- Canonical form and validation live in `ticket_pipeline.lib.requirements` (`validate`,
  `canonical`, `derived_criteria`).
- Issue-to-requirement mapping and design-coverage enforcement are described under Requirement
  coverage in the task graph. The scope-transition mechanism remains out of scope.

## Requirement coverage in the task graph

Every non-root issue says which requirements it serves, so a missing implementation or
verification is found when the design is finished, not during execution. `add` and `decompose`
accept, per issue, either:

- `requirements`: `[{"id": "REQ-1", "roles": ["contribute", "verify"]}]`. Roles are `contribute`
  and/or `verify` (both are allowed); ids must exist and may not repeat. Stored sorted.
- `requirements_rationale`: a nonempty string, for a *supporting* issue with no links. Links and a
  rationale are mutually exclusive, and one of them is required. The root takes neither.

Rules, checked in `add`, `decompose`, `design-record`, `design-reopen` and `design-finish`:

- **Roll-up.** A child's ids must be within its parent's ids when the parent has links; the
  children of a supporting parent cannot claim requirements. Children of the root may claim any.
- **Executable coverage.** Only leaves *contribute*. A parent's `contribute` link is roll-up
  documentation and never substitutes for leaf coverage. Any issue, parent included, may
  *verify*, which is how explicit parent integration verification counts. A root with no children
  is itself an executable issue and owns every requirement, in addition to (never instead of) the
  explicit links of other top-level issues, whose verification must still be ordered. Once it has
  children it owns none, so root-only coverage cannot hide a missing leaf.
- **Ordering.** A verifier verifies the contributors it is the same as, or dependency-ordered
  after (transitive prerequisites, including a parent's descendants and inherited ancestor
  dependencies). Every contributor needs such a verifier, and every verifier must follow at least
  one contributor.

`design-finish` is refused with every problem listed (for example
`REQ-2: missing contributor ...`, `REQ-1: invalid verification order, contributor impl ...`) and
otherwise records `workflow.plan` (per-requirement `contributors` and `verifiers`, and a digest of
the graph and links). `start` is refused if no plan is recorded or its digest no longer matches the
graph, and `design-reopen` discards the plan, so coverage is recomputed every time the design is
finished. `summary` reports live `coverage` (completeness, problems and whether the recorded plan is `current`, `stale` or `unrecorded`) and compact `requirements` counts (`total`, `mapped`, `unmapped`, `unmapped_ids`); a requirement is mapped when it has a contributor and a verifier. `scaffold requirements` is a read-only, versioned (`scaffold.requirements/v1`) per-requirement view with contributor/verifier task ids, status and completion-evidence references, missing roles and problems, optionally filtered by `--requirement` or `--unmapped`. Issue scope (`issue`, `select`, `design-select`) adds the issue's own `requirements` (the full set for the root), `inherited_constraints` from ancestors and a `binding` (phase, task revision, direction scope and plan digests); issue contracts include their links. Each approved
design record snapshots the issue's links, and completed issues are never edited. Features whose
design was finished before this change have no recorded plan, and their issues carry no links
(which is tolerated when designing or reopening, but gives them no coverage). Reopen the design
and finish it again if the root is childless; otherwise there is no way to attach links to
existing issues, so reset the feature with `scaffold clean` and re-initialize it. Generalized dependency editing and task cancellation are not part of this.

## Requirement evidence

Coverage in the graph says who must implement and verify each requirement; **evidence** records
that they did, bound to the attempt that actually passed. `scaffold evidence-record --task T --input -`
takes `{feature_id, instance_id, requirement, role, result, basis, receipt, tree, binding, design,
reference}` and appends one association to the ledger (`feature["evidence"]`, append-only, never
edited or removed). It reuses retained artifacts and the attempt/checkpoint records; there is no
second evidence store. It is a *structural* claim: Scaffold checks it against the ledger and cannot
authenticate the execution behind the receipt (Pi does that before recording).

- `role` is `contribute` or `verify` and must be one the plan assigns to that task (a parent's
  roll-up `contribute` link or a sibling's role is refused). `result` is `PASSED`; `basis` is
  `checks` or `independent-review`, and checks alone are never reported as independent verification.
- `receipt` and `tree` must be those of the task's **latest** attempt, which must be `PASSED`
  (an older superseded pass is rejected); once the task is complete they must be the completing
  attempt. `receipt` and `reference` must be stored artifacts. `design` is the task's approved design
  record and `binding` the digest of the requirement's contributors and verifiers
  (`ticket_pipeline.lib.evidence.binding`). The feature instance and ids must match.
- Replaying an identical association changes nothing; one that differs for the same
  requirement, task, role, receipt, binding and design is refused. After a design change alters the
  binding, the *same* completing receipt is reassessed by recording a new association under the new
  binding with its own retained `reference` (reusing an earlier reference is refused); earlier
  associations stay as history. This is how corrective work restores coverage without reopening
  completed tasks.
- `complete` is refused until the completing attempt has an association for every requirement role
  the task holds, and `checkpoint-record` requires the checkpoint's `tree` to be the completing
  attempt's tree. Supporting issues with no links need no evidence.

Whether a record still applies is derived, never stored. It is `satisfied` while the task is
completed with that receipt, its checkpoint tree is the recorded tree and the design and binding
are unchanged; `pending` before completion; otherwise `stale`. A requirement is `satisfied` only
when every required contribution and verification is; otherwise it reports the worst of `stale`,
`missing` (work completed, nothing recorded) and `unresolved` (work not finished), with separate
`implementation` and `verification` coverage. A task being complete, or a reviewer saying not
applicable, never satisfies anything. `scaffold requirements` and `summary` expose this as an
additive `evidence` field/count. `validation-start`, `validation-record` and `validation-accept`
require complete design coverage **and** every requirement satisfied, so the checked / verified /
accepted distinction and the build/test and independent-review rules are unchanged.

A design change that alters a requirement's contributors or verifiers, or a task's design record,
leaves old records in the ledger but makes them stale; the work must be re-verified. A history
rewrite changes checkpoint trees, which also makes affected evidence stale until
`scaffold evidence-equivalence --task T --input -` records `{requirement, role, receipt, tree,
reference}`: the caller authenticates that the rewritten tree is equivalent, retains that as the
stored `reference`, and Scaffold annotates the association with it (the current checkpoint tree is
required). Nothing is ever silently reused.

## Revising the design before approval

`scaffold design-revise --feature F --input -` takes `{"context", "design_ref"}` (the full
revised design and its `sha256:` digest) and replaces the feature and root-issue design. The
payload may also carry revised `title`, `objective` and `constraints`, replaced together with
the context. It may also carry `requirements`: a full replacement of
the collection (see Feature requirements). Ids that are supplied again keep their identity
(re-supplying one with new text is an explicit edit), ids left out are removed and new ids are
added. The root issue's criteria are re-derived in the same step. A removed id is recorded in
`removed_ids` on the `design-revised` history event (which also records the resulting
`requirement_ids`) and can never be added again;
duplicate or malformed requirements are rejected without any change, and `acceptance_criteria`
is refused. Revision is refused
once the direction is approved (the design and requirements are frozen, whatever the
payload) or any issue design
work exists, and a previous approval never applies to a revised design (the approval scope
digest covers the design and the requirements).

## Ledger storage

Feature state is an append-only, hash-chained **ledger** per feature *instance*, stored
under `.scaffold/features/<feature-id>.<instance-id>/`:

```
ledger.jsonl         one JSON entry per line; each names the hash of the previous entry
artifacts/<sha256>   content-addressed blobs (receipts, approvals, suspensions) cited by entries
```

Each entry records the action, its validated payload and the exact state change (a patch)
plus the digest of the state it produces. State is the fold of the ledger and every read
verifies the whole chain, so an edited, reordered or removed-from-the-middle entry is
detected and blocks every operation without being repaired. The chain does **not** detect
removal of the newest whole entries, cannot stop a process with write access from appending a
forged entry, and cannot judge whether supplied evidence is true. Appends happen under the
`.scaffold/.tasks.lock` file lock; a failed append leaves the ledger as it was and a torn
final line is ignored. `.scaffold/` must stay ignored and untracked. Nothing is written to `.git`.

The response and state schema version is 3 (a feature's own workflow schema is its
`workflow.kind`; see Schema cutover). A legacy `.scaffold/tasks.json` (schema 2) is never read, migrated or
modified; re-initialize features instead. `scaffold init` creates a new instance directory
with a fresh `workflow.instance_id`, so an approval or receipt of an earlier instance can
never apply to it.

Evidence is referenced as `sha256:<64 hex>` naming an artifact in the same ledger. Store one
with `scaffold artifact-put --feature F --input -` (returns `{reference}`) and read it back
with `artifact-get`. Actions that cite a reference (`attempt-record`, `history-foreign`,
`history-rewrite`, `issue-resume`, `validation-record`, `failure-record`, a suspension
reference in `design-reopen`) reject one that is not stored.

Independent assessments are separate from validation. After storing the assessment
artifact, the pipeline calls `scaffold internal review-record --feature F --input -`
with its reference. Scaffold checks the feature instance, current passing validation,
binding, evidence and previous review reference before appending to `reviews`.
The original checks and completion status stay intact. Earlier assessments remain
available after the feature changes.

Rules Scaffold enforces on the ledger:

- `direction-approve --input -` takes `{scope_digest, capabilities?}`. Scaffold computes the
  digest of the feature definition and its instance (returned as `direction_scope`) and rejects
  a mismatch. `start` is refused until the approval matches.
- `attempt-record --task T --input -` takes `{attempt, status, receipt, base, tree, issuer?}` for the
  active task. Attempts are sequential and idempotent. `complete` must cite the latest
  recorded attempt of that task. It must have passed and match the active revision, base,
  and declared issuer. The task's `attestations` retain prior attempts.
- `checkpoint-record --task T --input -` takes `{commit, parent, tree, reference}`. `parent`
  must equal the ledger's recorded history `head`; checkpoints therefore form one chain from the
  original baseline.
- `history-foreign` records a user-approved range of commits that are **not** checkpoints
  (`{from, to, source, commits, approval}`), between tasks only. They are recorded, never
  verified, and remain in review scope.
- `history-rewrite` replaces the recorded history after a rebase
  (`{old_head, new_head, new_base, history, verification}`), keeping the previous history (and its
  base) in `epochs`. `original_baseline` never changes; `base` is where the *current* history starts
  (the fork point until a rewrite moves it onto the commit that was rebased onto).
- `failure-record --input -` (and optionally `--task T`) takes `{code, message, tool, owner}` plus
  optional `stage`, `cause`, `evidence` (a stored artifact reference) and `next` (up to five short
  steps). `owner` is `agent` (fix and retry), `user` (a decision is needed) or `bug` (the pipeline
  failed unexpectedly). It is a log entry: accepted in any phase for an open feature, it never
  changes the work. The full record is the ledger entry (every one is appended, even a repeat);
  `list` shows the last 20 as `failures` and the total as `failure_count`.
- `validation-start` requires the validated `head` to equal the ledger's recorded head, so the
  ledger accounts for every commit, and the validated `baseline` to equal the ledger's `base`.
  Supply `policy` with an issuer, result schema, ordered check names and a boolean review flag.
  An identical retry must preserve this policy.
- `validation-record` checks the recorded policy. Passing all meaningful checks yields
  `checked` for checks alone or `verified` when the required independent review also approved
  the exact range. A checks-only result cannot carry a review. The finished event retains
  the result and its attestation. Legacy starts without policy retain the schema 3 rules.
  Graph or history changes invalidate the result.
- `validation-accept` records the user's sign-off on the **current** `checked` or `verified` result,
  and the feature's `validation_status` becomes `accepted`. The payload is `{attempt_id, binding,
  approval, note?}`: `binding` must equal exactly what was validated (head, tree and graph revision),
  and `approval` is a stored artifact reference to the retained approval, as for `history-foreign`.
  Scaffold cannot authenticate a person; the caller confirms the user and retains the approval, and
  Scaffold records that reference. `accepted` is not a new kind of result: it ends exactly when the
  result it signs off does. Any later graph or history change, `validation-invalidate`, or new
  validation attempt supersedes it, and the history keeps the acceptance event. Replaying the same
  acceptance changes nothing, and a different approval or note for it is refused. The binding is the
  feature branch's validated head, not a merge commit: Scaffold's ledger only knows the commits it has
  accounted for, so a squash-merge commit is never part of it.

Scaffold cannot see Git. Pi confirms every commit, tree and ancestry before appending.
`scaffold feature list` lists open feature instances (`id`, `instance_id`, `phase`, `validation_status`,
`tasks`) for callers that do not know feature ids.

## Closing a feature

`scaffold feature close` (also available as `scaffold clean`) does not delete
anything. It appends a `feature-close` entry to the
ledger of each selected open feature instance. A closed instance accepts no more work and is
reported as unknown; `init` of the same feature id then starts a fresh instance, and the closed
ledger stays on disk for audit. It does not undo implementation, Git commits, branches or
worktrees, and it does not authorize continuing any Pi workflow.

```sh
scaffold feature close --feature SA-123 --dry-run  # preview selected feature and task counts
scaffold feature close --feature SA-123            # interactive: type "yes" to confirm
scaffold feature close --feature SA-123 --yes      # explicit unattended authorization
scaffold feature close --all --dry-run             # preview every open feature
scaffold feature close --all                       # interactive: close every open feature
scaffold feature close --all --yes                 # explicit unattended close
```

Exactly one target (`--feature ID` or `--all`) is required. Dry-run never changes anything.
Closing without `--yes` requires a terminal and the exact response `yes`. If a ledger changes
after the preview, the command aborts and requires a new preview. Each close is its own append,
so an interruption during `--all` leaves some instances closed; run it again to close the rest.
Older `.criteria-stack.*` files and `.scaffold/tasks.json` are not touched.

## Recursive issue design and implementation

`scaffold init` always creates the root issue using the feature ID from the agreed
ticket. Supply `baseline` (full original Git SHA) and `branch` (feature branch),
alongside the objective, the original `requirements` (see Feature requirements) and the
immutable design reference. There is no workflow selector or alternate task lifecycle. All
responses use schema version 3; legacy `tasks.json` state is ignored without modification, and
v1 ledgers are refused (see Schema cutover).
Definitions may include `origin: {kind: "ticket"|"design"|"review"|"discovery",
reference: "<issue or retained evidence>"}`.

Design proceeds downward. `scaffold design select --feature F` selects an undesigned
issue below an approved parent/prerequisite contract. Use `design decompose` for immediate
children, then `design record --feature F --task ID --input -` with
`{summary, verification, approval, disposition: "leaf"|"decomposed"}`. The record
binds its children and is content addressed. Callers must obtain actual user
confirmation: Scaffold validates structure, not consent. `design finish` refuses
unapproved nodes and transitions the entire graph to implementation. No `start`
or `complete` is accepted in the design phase.

Implementation uses `issue select`, `issue start`, evidence-bound `issue complete`,
and native Pi Git checkpoints. `internal checkpoint-record --task ID --input -` records
`{commit, parent, tree, reference}` after Pi authenticates the actual checkpoint. It is
bookkeeping that keeps the history chain consistent, not Git or proof of verification. Selection/start pauses until every completed issue has a recorded
checkpoint. Parents become eligible after children and require their own evidence
and commit, including verification-only parents. Final feature validation remains
mandatory. Scaffold does not execute source, run Git, invoke review or retry work.

Discoveries return the affected scope to design. Native Pi `suspend_issue` first
parks active source/staging/untracked files and authenticates its latest attempt;
it then calls `design-reopen` with `{reason, reference: "sha256:<stored suspension>"}`.
An approved issue can also be reopened by ID during Design; its previous design
and affected unfinished designs are archived immediately. Failed, blocked or
retried issues with execution history still need suspension evidence before
reopening or decomposition. Without unfinished implementation a caller can reopen with just `{reason}` and
optional `--task`. Reopening preserves old designs and invalidates unfinished
descendant designs. Add and approve new issues, finish design, then implement new
leaves. Native Pi `resume_issue` authenticates prerequisite checkpoints and restores
saved source, then calls `issue-resume` with `{reference, handoff}`. The original
issue resumes using its retained attempt chain; design/retry/decomposition never
reset Conductor budgets. Completed nodes remain immutable; final-review corrections
are added as new dependent issues. All mutations invalidate current final-validation
applicability; historical results remain retained.

## Validation

Run `pip install -e . pytest` and `python -m pytest`. Scaffold owns deterministic
state transitions; Pi authenticates external Conductor receipts and Git checkpoints.

### Scoped queries for small model contexts

`scaffold feature summary --feature F` returns identity, phase, status counts, revision and a
SHA-256 state digest. `scaffold issue show --feature F --task ID` returns the issue's current
contract/design, ancestors, direct and inherited prerequisites, immediate children
and completion references. It excludes full histories, sibling bodies and previous
design transcripts. `scaffold issue select` and `scaffold design select` return that scoped
context or null, plus summary. All four are read-only and preserve state bytes; null never
means verified completion. Scope size follows the relevant contracts, not an arbitrary text
cutoff. `scaffold internal snapshot` (flat `list`) returns full state for explicit diagnostics
and native integrity checks.

Pi persists its issue handoffs in local Git metadata, binding these query results
to current graph/Git/receipt state. Scaffold neither authenticates those receipts nor
stores a second mutable execution state. Stale handoffs must be refreshed by Pi.

### Versioned delivery journal

The Pi boundary uses `scaffold delivery-record --feature F --task T --input -` for
internal compare-and-swap bookkeeping. Supply `expected_revision` and one event:
initialized, context, begun, finished, handoff or paused. Records retain the immutable
original feature contract, versioned context, every invocation sequence, current
receipt head and in-flight reservation. Context updates are additive; originals and
obligations cannot disappear. Material amendments retain the explicit approval
reference and replacement obligation. Bookkeeping never completes an issue or proves
an independent review. Native Pi code authenticates receipts and its Git audit anchor.

Journal initialization can import a receipt head and consumed sequence, including five or
more attempts; initialization never replaces an existing journal. Stale revisions, duplicate in-flight
reservations and mismatched terminal associations fail under the existing file lock.
No finite issue-attempt allowance is imposed by this storage protocol.

On the first-ever `start`, Scaffold marks an issue as using the versioned delivery
policy. A legacy pending issue can acquire this marker only if its history has never
entered implementation. Retrying a previously started legacy issue does not mark it
pristine; Pi requires its retained latest receipt rather than assuming zero attempts.
