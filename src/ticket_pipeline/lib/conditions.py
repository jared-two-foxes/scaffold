"""Provider-independent assessment of supplied history. Never grants authority."""

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass

from ticket_pipeline.lib import direction, ledger, refs

SCHEMA = "scaffold.conditions/v1"


def _record(value, *keys):
    if not isinstance(value, dict) or value.keys() != set(keys):
        raise ValueError(f"Expected exactly {', '.join(keys)}")
    return value


def _identifier(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a nonempty identifier")
    return value


@dataclass(frozen=True)
class Subject:
    feature_id: str
    instance_id: str
    task_id: str | None

    def __post_init__(self):
        _identifier(self.feature_id)
        _identifier(self.instance_id)
        if self.task_id is not None:
            _identifier(self.task_id)


@dataclass(frozen=True)
class Condition:
    subject: Subject
    id: str
    revision: str

    def __post_init__(self):
        if not isinstance(self.subject, Subject):
            raise ValueError("Expected a subject")
        _identifier(self.id)
        refs.artifact_name(self.revision)

    @classmethod
    def parse(cls, value):
        row = _record(value, "subject", "id", "revision")
        subject = Subject(**_record(row["subject"], "feature_id", "instance_id", "task_id"))
        return cls(subject, row["id"], row["revision"])


@dataclass(frozen=True)
class Attestation:
    condition: Condition
    issuer: str
    outcome: str
    evidence: tuple[str, ...]

    def __post_init__(self):
        if not isinstance(self.condition, Condition):
            raise ValueError("Expected a condition")
        _identifier(self.issuer)
        if self.outcome not in ("passed", "failed", "withdrawn"):
            raise ValueError("Unknown outcome")
        if not isinstance(self.evidence, tuple) or not self.evidence:
            raise ValueError("Expected evidence references")
        for ref in self.evidence:
            refs.artifact_name(ref)
        if len(set(self.evidence)) != len(self.evidence):
            raise ValueError("Expected distinct evidence references")

    @classmethod
    def parse(cls, value):
        row = _record(value, "condition", "issuer", "outcome", "evidence")
        if not isinstance(row["evidence"], list):
            raise ValueError("Expected an evidence array")
        return cls(
            Condition.parse(row["condition"]), row["issuer"], row["outcome"], tuple(row["evidence"])
        )


def project(store: ledger.Ledger, active: Condition, history: Iterable[Attestation]) -> str:
    """Resolve the last claim per issuer for a previously selected revision."""
    current = {}
    for claim in history:
        if claim.condition == active:
            current[claim.issuer] = claim
    for claim in current.values():
        for ref in claim.evidence:
            store.get_artifact(refs.artifact_name(ref))
    outcomes = {claim.outcome for claim in current.values()}
    if "failed" in outcomes:
        return "failed"
    return "satisfied" if "passed" in outcomes else "pending"


def preview(store: ledger.Ledger, feature: dict, payload: object) -> str:
    """Check the proposed revision against the locked graph before projecting."""
    row = _record(payload, "schema", "condition", "history")
    if row["schema"] != SCHEMA or not isinstance(row["history"], list):
        raise ValueError("Expected scaffold.conditions/v1 with a history array")
    active = Condition.parse(row["condition"])
    subject = active.subject
    if (
        subject.feature_id != feature["id"]
        or subject.instance_id != feature["workflow"]["instance_id"]
        or (subject.task_id is not None and subject.task_id not in feature["tasks"])
    ):
        raise ValueError("Unknown condition subject")
    blob = store.get_artifact(refs.artifact_name(active.revision))
    manifest = _record(
        json.loads(blob),
        "subject",
        "id",
        "task_revision",
        "direction_scope",
        "generation",
        "definition",
        "required_set_version",
        "bindings",
    )
    if ledger.canonical(manifest) != blob:
        raise ValueError("Expected canonical revision manifest")
    for key in ("generation", "task_revision"):
        if type(manifest[key]) is not int or manifest[key] < 0:
            raise ValueError(f"Invalid {key}")
    _identifier(manifest["required_set_version"])
    _identifier(manifest["definition"])
    if not isinstance(manifest["bindings"], dict):
        raise ValueError("Expected input bindings")
    if (
        manifest["subject"] != asdict(subject)
        or manifest["id"] != active.id
        or manifest["task_revision"] != feature.get("task_revision", 0)
        or manifest["direction_scope"] != direction.definition_digest(feature)
    ):
        raise ValueError("Stale or mismatched revision manifest")
    return project(store, active, map(Attestation.parse, row["history"]))


def attest(store, feature, task_id, name, generation, bindings, issuer, outcome, reference):
    """Freeze the graph and consumer bindings at admission under the ledger lock."""
    subject = Subject(feature["id"], feature["workflow"]["instance_id"], task_id)
    manifest = {
        "subject": asdict(subject),
        "id": name,
        "task_revision": feature.get("task_revision", 0),
        "direction_scope": direction.definition_digest(feature),
        "generation": generation,
        "definition": name,
        "required_set_version": SCHEMA,
        "bindings": bindings,
    }
    revision = "sha256:" + store.put_artifact(ledger.canonical(manifest))
    condition = Condition(subject, name, revision)
    claim = Attestation(condition, issuer, outcome, (reference,))
    return {**asdict(claim), "evidence": list(claim.evidence)}


def record_attempt(store, feature, task, attempt):
    claim = attest(
        store,
        feature,
        task["id"],
        "task-verification",
        attempt["attempt"],
        {"base": attempt["base"], "tree": attempt["tree"], "design": task.get("designs", [])},
        attempt.get("issuer", "attempt-record"),
        "passed" if attempt["status"] == "PASSED" else "failed",
        attempt["receipt"],
    )
    task.setdefault("attestations", []).append(claim)


def require_completion(store, feature, task, evidence, *, historical=False):
    """Completed tasks retain their original graph revision as later tasks advance."""
    reference = evidence["reference"]
    attempts = task.get("attempts", [])
    if not attempts or attempts[-1]["status"] != "PASSED" or attempts[-1]["receipt"] != reference:
        raise ValueError("Completion must cite the latest recorded PASSED attempt of this task")
    attempt = attempts[-1]
    if not historical and attempt["base"] != feature["head"]:
        raise ValueError("Attempt base no longer matches the ledger head")
    if "issuer" in attempt and attempt["issuer"] != evidence["source"]:
        raise ValueError("Completion issuer mismatch")
    if "attestations" not in task and "issuer" not in attempt:
        # Pre-v1 attempts retain their structural receipt checks without inventing claims.
        store.get_artifact(refs.artifact_name(reference))
        return
    if not task.get("attestations"):
        raise ValueError("Missing task verification attestation")
    claim = Attestation.parse(task["attestations"][-1])
    active = claim.condition
    manifest = json.loads(store.get_artifact(refs.artifact_name(active.revision)))
    if (
        active.subject != Subject(feature["id"], feature["workflow"]["instance_id"], task["id"])
        or active.id != "task-verification"
        or claim.evidence != (reference,)
        or claim.issuer != attempt.get("issuer", "attempt-record")
        or manifest["subject"] != asdict(active.subject)
        or manifest["id"] != active.id
        or manifest["direction_scope"] != direction.definition_digest(feature)
        or manifest["generation"] != attempt["attempt"]
        or manifest["bindings"]
        != {"base": attempt["base"], "tree": attempt["tree"], "design": task.get("designs", [])}
        or (not historical and manifest["task_revision"] != feature.get("task_revision", 0))
        or project(store, active, [claim]) != "satisfied"
    ):
        raise ValueError("Stale or mismatched task verification attestation")
