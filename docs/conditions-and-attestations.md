# Conditions, attestations and evidence

BOT-179 · Version 1 ledger integration (BOT-180).
[Executable examples](../tests/test_condition_contract.py) exercise the proposed
read model against real Scaffold artifacts.

## Who owns each decision?

A **condition** names something that must hold for a subject. A consumer supplies
the required set and defines each condition's meaning. Scaffold binds that set
to the graph under its existing write lock. An agent reporting a result cannot
edit the set or choose the current revision.

**Evidence** is immutable supporting data. Scaffold stores the bytes in the
feature instance and verifies their digest. The consumer interprets them.
For example, delivery-pipeline checks command identity, exit status, required
output and workspace binding before it issues an **attestation**, a claim
about one condition on one revision.

Scaffold checks references and projects recorded outcomes. Delivery-pipeline
authenticates the issuer and evidence at admission and rechecks trust before
a protected action. An issuer string, hash or local ledger alone proves no
authority. If local writers can bypass admission, the consumer must verify a
signature or consult its own trusted receipt store for the exact claim.
An unauthenticated pass cannot authorize a checkpoint.

## Records

Use a versioned JSON envelope with schema `scaffold.conditions/v1`.
Reject unknown versions, missing or extra fields, empty identifiers and
unknown outcomes. The following types describe its payload.

| Record | Fields |
| --- | --- |
| Subject | feature_id and instance_id strings, task_id string or null for the feature |
| Condition | subject, id string unique within the subject, revision SHA-256 reference |
| Attestation | condition (full Condition), issuer string, outcome (passed, failed or withdrawn), evidence (nonempty array of distinct SHA-256 references) |

Revision references an immutable manifest stored as an artifact. Use the
ledger's canonical JSON encoding over the subject, task_revision, direction
scope, condition definition, required set version and consumer input bindings.
Include a monotonically increasing generation on invalidation to prevent
reuse after a revert. For delivery, bind design, requirements, plan digest,
baseline, branch, head, tree and relevant environment inputs. The consumer
must refresh external bindings before relying on a result. Scaffold compares
the active manifest reference and graph identity under lock on append.

## Try the read-only preview

Run `scaffold internal condition-preview --feature F1 --input request.json`.
The [CLI integration test](../tests/test_cli_ledger.py) builds a complete
request using real artifacts. Supply exactly three fields.

- `schema` is `scaffold.conditions/v1`.
- `condition` is one Condition as defined above.
- `history` is an array of Attestations in oldest-first order.

Retrieve the feature with `scaffold list --feature F1`. Copy its
`workflow.instance_id`, `task_revision` and `direction_scope` into the
appropriate fields. Store the manifest with `scaffold internal artifact-put`
using recursively sorted keys. Its returned reference becomes the condition's
revision. The manifest contains exactly these fields.

| Fields | Values |
| --- | --- |
| subject, id | Same values as the condition |
| task_revision, generation | Nonnegative integers |
| direction_scope | Current feature definition digest |
| definition, required_set_version | Nonempty strings |
| bindings | Object containing consumer-specific inputs |

The response contains `schema_version` and `preview`. The preview checks
the live graph, manifest and each issuer's latest matching evidence. It
ignores unrelated revisions and superseded evidence. Callers supply the
history and generation, so the result cannot establish completeness,
monotonicity, external input freshness or issuer authority. It writes no
claims, grants no approval and has no effect on delivery.

## Projection and safety

1. Resolve the active condition by subject and id. Reject submissions for
   another instance, task, condition or revision. Keep prior revisions in history.
2. Resolve every reference through the instance's artifact store. Reject missing
   or corrupt bytes. On read, surface an integrity error and block use. Never
   fall back to a previous pass.
3. For each issuer, use its last matching entry in ledger order. Withdrawal
   removes that issuer's claim and cites the reason. No claims means pending.
   Any current failure means failed. Otherwise at least one pass means satisfied.
   Require distinct conditions for independent roles. An old failure from the
   same issuer no longer blocks after a successful retry.
4. Require every declared condition. A missing policy or accidentally empty
   required set cannot authorize delivery. Keep graph readiness, task completion,
   checkpoints and explicit human acceptance as separate prerequisites.

## Ledger integration and upgrade

The existing commands persist claims in the same locked transaction as each
attempt or finished validation. A new attempt allocates a revision bound to
the current graph, task design, base, tree and attempt number. Its outcome
is passed only for a successful attempt. Failed and blocked attempts supersede
prior successes. Replaying the same attempt appends nothing. Read the complete
history with `list` or the latest recorded claim with `issue show` under
`latest_attestation`. This field describes a historical observation. Completion
rechecks freshness and the artifact bytes. Once completed, a task keeps its
original revision as other tasks proceed. Rewrites still require the existing
history and requirement equivalence checks.

Supply the following additional field in a validation-start request.

```json
{"policy":{"issuer":"example","schema":"example.result/v1","checks":["compile","suite"],"review":true}}
```

The issuer chooses the plan before checks run. The validation result must
match its schema and ordered checks. A reviewed pass requires an approval
bound to the same baseline and head. The finished event carries an aggregate
attestation whose manifest includes the intent and policy. Acceptance checks
that attestation again and still requires a separate user approval artifact.

Upgrade Scaffold first. Old attempts omit issuer and keep their recorded
completion source. Already persisted attempts without claims are checked
against the latest passing receipt without fabricating provenance. Old
validation intents retain the two historical schemas and review rules in
`validation_policy.legacy` and its compatibility checks. No existing ledger
entry is rewritten. Consumers must still verify the retained receipts before
acting. Direct ledger writes and self-declared issuer names do not establish
trust.
