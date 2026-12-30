"""Deterministic feature state. Evidence is supplied by callers, never executed here."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime

from ticket_pipeline.lib import (
    attempts,
    conditions,
    coverage,
    delivery,
    direction,
    evidence,
    failures,
    feature_validation,
    history,
    issue_workflow,
    ledger,
    refs,
    requirements,
    scoped_queries,
    state_store,
)

VERSION = 3
ARTIFACT_ACTIONS = {"artifact-put", "artifact-get", "review-record"}


def _artifact_references(action: str, payload: object) -> list[object]:
    """References an action cites that must name blobs already stored in this ledger."""
    if not isinstance(payload, dict):
        return []
    fields = {
        "attempt-record": ("receipt",),
        "evidence-record": ("receipt", "reference"),
        "evidence-equivalence": ("reference",),
        "history-foreign": ("approval",),
        "history-rewrite": ("verification",),
        "design-reopen": ("reference",),
        "issue-resume": ("reference", "handoff"),
        "validation-record": ("reference",),
        "validation-accept": ("approval",),
        "failure-record": ("evidence",),
    }.get(action, ())
    return [payload[f] for f in fields if f in payload]


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _strings(value: object, nonempty: bool = False) -> bool:
    return (
        isinstance(value, list) and (bool(value) or not nonempty) and all(_text(x) for x in value)
    )


def _fields(value: object, allowed: set[str]) -> None:
    if not isinstance(value, dict) or value.keys() - allowed:
        raise ValueError(f"Expected object with fields: {', '.join(sorted(allowed))}")


def _definition(value: dict, feature: bool = False) -> None:
    for field in ("id", "title", "objective"):
        if not _text(value.get(field)):
            raise ValueError(f"{field} must be a nonempty string")
    if feature:
        requirements.validate(value.get("requirements"))
    elif not _strings(value.get("acceptance_criteria"), nonempty=True):
        raise ValueError("acceptance_criteria must be a nonempty string array")
    if not isinstance(value.get("context", ""), str):
        raise ValueError("context must be a string")
    if not _strings(value.get("constraints", [])):
        raise ValueError("constraints must be a string array")
    if feature and not _text(value.get("design_ref")):
        raise ValueError("design_ref must reference the approved design")


def _task(value: dict, feature_id: str, parent: str | None) -> dict:
    _fields(
        value,
        {
            "id",
            "title",
            "objective",
            "acceptance_criteria",
            "context",
            "constraints",
            "dependencies",
            "origin",
            *coverage.TASK_FIELDS,
        },
    )
    _definition(value)
    value = {**value, **coverage.normalize(value)}
    if "origin" in value:
        origin = value["origin"]
        _fields(origin, {"kind", "reference"})
        if (
            not isinstance(origin.get("kind"), str)
            or origin.get("kind") not in {"ticket", "design", "review", "discovery"}
            or not _text(origin.get("reference"))
        ):
            raise ValueError("Issue origin requires kind and reference")
    dependencies = value.get("dependencies", [])
    if not _strings(dependencies) or len(set(dependencies)) != len(dependencies):
        raise ValueError("dependencies must be unique task identifiers")
    return {
        **value,
        "feature_id": feature_id,
        "parent_id": parent,
        "context": value.get("context", ""),
        "constraints": value.get("constraints", []),
        "dependencies": dependencies,
        "status": "pending",
        "history": [],
    }


_prerequisites = coverage.prerequisites


def _validate_graph(tasks: dict[str, dict]) -> None:
    for task in tasks.values():
        if any(dep not in tasks for dep in task["dependencies"]):
            raise ValueError(f"Unknown dependency for {task['id']}")
    visiting, visited = set(), set()

    def visit(identifier: str) -> None:
        if identifier in visiting:
            raise ValueError("Circular dependency (including parent/child ordering)")
        if identifier in visited:
            return
        visiting.add(identifier)
        for dep in _prerequisites(tasks[identifier], tasks):
            visit(dep)
        visiting.remove(identifier)
        visited.add(identifier)

    for identifier in tasks:
        visit(identifier)


def _ready(task: dict, tasks: dict[str, dict]) -> bool:
    parent = task["parent_id"]
    while parent is not None:
        if tasks[parent]["status"] in {"blocked", "failed"}:
            return False
        parent = tasks[parent]["parent_id"]
    return all(tasks[dep]["status"] == "completed" for dep in _prerequisites(task, tasks))


def _event(task: dict, status: str, **details: object) -> None:
    task["history"].append(
        {
            "from": task["status"],
            "to": status,
            "recorded_at": datetime.now(UTC).isoformat(),
            **details,
        }
    )
    task["status"] = status


def _evidence(value: object, feature_id: str, task_id: str) -> None:
    _fields(value, {"feature_id", "task_id", "result", "source", "reference", "summary"})
    if (
        value.get("feature_id") != feature_id
        or value.get("task_id") != task_id
        or value.get("result") != "PASSED"
        or not all(_text(value.get(key)) for key in ("source", "reference", "summary"))
    ):
        raise ValueError(
            "Completion requires task-bound PASSED evidence with source, reference, summary"
        )


def operate(
    action: str, feature_id: str, payload: object = None, task_id: str | None = None
) -> dict:
    """One locked read/validate/mutate/write transaction; reads never select or claim work."""
    if (
        action
        not in feature_validation.ACTIONS
        | delivery.ACTIONS
        | direction.ACTIONS
        | attempts.ACTIONS
        | evidence.ACTIONS
        | history.ACTIONS
        | failures.ACTIONS
        | ARTIFACT_ACTIONS
        | issue_workflow.ACTIONS
        | scoped_queries.ACTIONS
        | {
            "condition-preview",
            "init",
            "add",
            "list",
            "next",
            "start",
            "complete",
            "block",
            "fail",
            "decompose",
            "retry",
        }
    ):
        raise ValueError(f"Unknown action: {action}")
    ledger.require_feature_id(feature_id)
    if action != "init" and not state_store.SCAFFOLD_DIR.exists():
        # Nothing has ever been initialized here. Report that without creating state files.
        raise ValueError(f"Unknown feature: {feature_id}")
    with state_store.state_lock():
        led = ledger.open_current(feature_id)
        features = {feature_id: copy.deepcopy(led.state)} if led else {}
        state = {"schema_version": VERSION, "features": features}
        before = copy.deepcopy(features.get(feature_id))

        def commit() -> None:
            """Append what this action changed to the feature's ledger (nothing if unchanged)."""
            nonlocal led, before
            feature = features[feature_id]
            if led is not None and ledger.canonical(before) == ledger.canonical(feature):
                return
            if led is None:
                led = ledger.create(feature_id, feature["workflow"]["instance_id"])
            led.append(action, {"task": task_id, "payload": payload}, feature)
            before = copy.deepcopy(feature)

        if action == "init":
            if isinstance(payload, dict) and "acceptance_criteria" in payload:
                raise ValueError(
                    "Feature acceptance_criteria are replaced by requirements: "
                    "supply [{id, text, source?}] as requirements"
                )
            _fields(
                payload,
                {
                    "id",
                    "title",
                    "objective",
                    "design_ref",
                    "baseline",
                    "branch",
                    "requirements",
                    "context",
                    "constraints",
                },
            )
            _definition(payload, feature=True)
            if payload["id"] != feature_id or feature_id in features:
                raise ValueError("Feature id mismatch or feature already exists")
            features[feature_id] = {
                **payload,
                "requirements": requirements.canonical(payload["requirements"]),
                "context": payload.get("context", ""),
                "constraints": payload.get("constraints", []),
                "tasks": {},
            }
        elif feature_id not in features:
            legacy = (state_store.SCAFFOLD_DIR / "tasks.json").exists()
            raise ValueError(
                f"Unknown feature: {feature_id}"
                + (
                    " (a legacy .scaffold/tasks.json exists but is no longer read; "
                    "re-initialize the feature)"
                    if legacy
                    else ""
                )
            )
        feature = features[feature_id]
        tasks = feature["tasks"]
        if action == "init":
            feature["workflow"] = issue_workflow.KIND
            issue_workflow.initialize(feature, _task)
        if (
            not isinstance(feature.get("workflow"), dict)
            or feature["workflow"].get("kind") != issue_workflow.KIND
        ):
            raise ValueError(
                f"Unsupported feature state: recursive issue graph required ({issue_workflow.KIND}). "
                "Features created before the requirements schema are no longer supported; "
                "a human can reset one with `scaffold clean` and re-initialize it"
            )
        if action in scoped_queries.ACTIONS:
            if action == "summary":
                return {"schema_version": VERSION, "summary": scoped_queries.summary(feature)}
            if action == "requirements":
                return {
                    "schema_version": VERSION,
                    **scoped_queries.requirements_view(feature, payload),
                }
            if action == "design-select":
                selected = issue_workflow.transition(feature, "design-next", None, None, _event)
            elif action == "select":
                selected = _select(feature)
            else:
                selected = tasks.get(task_id)
                if selected is None:
                    raise ValueError("Unknown issue")
            return {
                "schema_version": VERSION,
                "summary": scoped_queries.summary(feature),
                "context": scoped_queries.issue(feature, selected["id"]) if selected else None,
            }
        if action == "condition-preview":
            return {"schema_version": VERSION, "preview": conditions.preview(led, feature, payload)}
        if action in ARTIFACT_ACTIONS:
            if action == "artifact-put":
                # Keep the writer's key order: clients that re-serialize a retained object to
                # recompute a digest must get the same bytes back.
                blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
                reference = "sha256:" + led.put_artifact(blob)
                return {"schema_version": VERSION, "reference": reference}
            refs.require(
                isinstance(payload, dict) and set(payload) == {"reference"}, "reference required"
            )
            blob = led.get_artifact(refs.artifact_name(payload["reference"]))
            if action == "review-record":
                record = json.loads(blob)
                refs.require(isinstance(record, dict), "Expected review artifact")
                binding = record.get("binding")
                validation = feature.get("validation", {})
                finished = next(
                    (
                        event
                        for event in reversed(validation.get("history", []))
                        if event["event"] == "finished"
                        and event["attempt_id"] == validation.get("current")
                    ),
                    None,
                )
                reviews = feature.setdefault("reviews", [])
                refs.require(
                    record.get("schema") == "pi.feature-attempt/v1"
                    and record.get("kind") == "independent-review"
                    and record.get("instanceId") == feature["workflow"]["instance_id"]
                    and finished is not None
                    and validation["status"] in {"checked", "verified"}
                    and record.get("validation") == validation["current"]
                    and finished["result"]["reference"] == record.get("evidence")
                    and isinstance(binding, dict)
                    and binding == finished["result"]["binding"]
                    and binding.get("branch") == feature["branch"]
                    and binding.get("feature_id") == feature_id
                    and binding.get("head") == feature["head"]
                    and binding.get("baseline") == feature["base"]
                    and binding.get("design_ref") == feature["design_ref"]
                    and binding.get("task_revision") == feature["task_revision"]
                    and record.get("previous") == (reviews[-1] if reviews else None),
                    "Independent review no longer matches the feature",
                )
                reviews.append(payload["reference"])
                commit()
                return {"schema_version": VERSION, "reference": payload["reference"]}
            return {"schema_version": VERSION, "artifact": json.loads(blob)}
        for reference in _artifact_references(action, payload):
            if refs.is_reference(reference):
                led.get_artifact(refs.artifact_name(reference))
        if action in direction.ACTIONS | attempts.ACTIONS | evidence.ACTIONS | history.ACTIONS:
            if action == "design-revise":
                direction.revise(feature, payload)
            elif action in direction.ACTIONS:
                direction.approve(feature, payload)
            elif action in attempts.ACTIONS:
                if attempts.record(feature, task_id, payload):
                    conditions.record_attempt(led, feature, tasks[task_id], payload)
            elif action == "evidence-record":
                evidence.record(feature, task_id, payload)
            elif action == "evidence-equivalence":
                evidence.equivalence(feature, task_id, payload)
            else:
                bound = (feature["head"], feature["base"])
                history.transition(feature, action, payload)
                if (feature["head"], feature["base"]) != bound and "validation" in feature:
                    # Validation is bound to the old head/base; an identical replay changes nothing.
                    feature["validation"].update(current=None, status="awaiting_validation")
            commit()
            return {"schema_version": VERSION, "feature": feature_validation.view(feature)}
        if action in failures.ACTIONS:
            failures.record(feature, task_id, payload)
            commit()
            return {"schema_version": VERSION, "feature": feature_validation.view(feature)}
        if action in delivery.ACTIONS:
            delivery.record(feature, task_id, payload)
            commit()
            return {"schema_version": VERSION, "feature": feature_validation.view(feature)}
        if action in issue_workflow.ACTIONS:
            if action == "checkpoint-record" and tasks.get(task_id, {}).get("status") == "completed":
                task = tasks[task_id]
                conditions.require_completion(
                    led, feature, task, task["history"][-1]["evidence"], historical=True
                )
            previous_feature = copy.deepcopy(feature)
            selected = issue_workflow.transition(feature, action, payload, task_id, _event)
            if action != "design-next" and feature != previous_feature:
                feature["task_revision"] = feature.get("task_revision", 0) + 1
                if "validation" in feature:
                    feature["validation"].update(current=None)
                commit()
            result = {
                "schema_version": state["schema_version"],
                "feature": feature_validation.view(feature),
            }
            if action == "design-next":
                result["task"] = selected
            return result
        issue_workflow.guard(feature, action, task_id)
        if action in feature_validation.ACTIONS:
            feature_validation.transition(feature, action, payload, led)
            commit()
            return {
                "schema_version": state["schema_version"],
                "feature": feature_validation.view(feature),
            }
        if action in {"add", "decompose"}:
            if not isinstance(payload, list) or not payload:
                raise ValueError("Input must be a nonempty array of tasks")
            parent = None
            if action == "decompose":
                if task_id not in tasks:
                    raise ValueError(f"Unknown task: {task_id}")
                parent = tasks[task_id]
                if parent["status"] not in {
                    "pending",
                    "in_progress",
                    "failed",
                    "blocked",
                    "decomposed",
                }:
                    raise ValueError("Cannot decompose a completed task")
            for value in payload:
                task = _task(value, feature_id, task_id if parent is not None else None)
                if task["id"] in tasks:
                    raise ValueError(f"Duplicate task id: {task['id']}")
                tasks[task["id"]] = task
            _validate_graph(tasks)
            coverage.check_links(feature, {value["id"] for value in payload})
            if parent is not None:
                issue_workflow.invalidate(parent, tasks)
                _event(parent, "decomposed", children=[t["id"] for t in payload])
        elif action in {"start", "complete", "block", "fail", "retry"}:
            if task_id not in tasks:
                raise ValueError(f"Unknown task: {task_id}")
            task = tasks[task_id]
            status = task["status"]
            if action == "complete":
                _evidence(payload, feature_id, task_id)
                if status == "completed":
                    if task["history"][-1]["evidence"] != payload:
                        raise ValueError("Task already completed with different evidence")
                    return {"schema_version": state["schema_version"], "task": copy.deepcopy(task)}
                conditions.require_completion(led, feature, task, payload)
                if status != "in_progress" or not _ready(task, tasks):
                    raise ValueError("Completion requires in_progress and completed prerequisites")
                evidence.require_for_completion(feature, task_id, payload["reference"])
                _event(task, "completed", evidence=payload)
            elif action == "start":
                if any(t["status"] == "in_progress" for t in tasks.values()):
                    raise ValueError("Another issue is already active")
                if any(
                    t["status"] == "completed" and not t.get("checkpoint") for t in tasks.values()
                ):
                    raise ValueError("Record verified checkpoints before starting another issue")
                if status not in {"pending", "decomposed"} or not _ready(task, tasks):
                    raise ValueError("Task is not ready to start")
                if not any(h.get("to") == "in_progress" for h in task["history"]):
                    task["delivery_policy"] = "versioned-context/v1"
                _event(task, "in_progress")
            elif action == "retry":
                if status not in {"in_progress", "blocked", "failed"}:
                    raise ValueError("Only interrupted, blocked or failed work can be retried")
                if not _text(payload):
                    raise ValueError("A reason is required")
                target = (
                    "decomposed"
                    if any(t["parent_id"] == task_id for t in tasks.values())
                    else "pending"
                )
                _event(task, target, reason=payload)
            else:
                allowed = (
                    {"pending", "in_progress", "decomposed"}
                    if action == "block"
                    else {"in_progress"}
                )
                if status not in allowed or not _text(payload):
                    raise ValueError("Invalid transition or missing reason")
                _event(task, "blocked" if action == "block" else "failed", reason=payload)
        if action in {"init", "add", "decompose", "start", "complete", "block", "fail", "retry"}:
            feature["task_revision"] = feature.get("task_revision", 0) + 1
            if "validation" in feature:
                feature["validation"].update(current=None)
            commit()
        if action in {"start", "complete", "block", "fail", "retry"}:
            return {
                "schema_version": state["schema_version"],
                "task": copy.deepcopy(tasks[task_id]),
            }
        if action == "next":
            task = _select(feature)
            return {
                "schema_version": state["schema_version"],
                "feature": feature_validation.view(feature),
                "task": copy.deepcopy(task),
            }
        return {
            "schema_version": state["schema_version"],
            "feature": feature_validation.view(feature),
        }


def list_features() -> dict:
    """Summaries of every open feature instance, for callers that do not know feature ids.

    Read-only: a repository that has never used Scaffold is left untouched (no directory or
    lock file is created), so listing cannot dirty an unprotected working tree.
    """
    if not state_store.SCAFFOLD_DIR.exists():
        return {"schema_version": VERSION, "features": []}
    with state_store.state_lock():
        summaries = []
        for led in ledger.all_open():
            workflow = led.state.get("workflow") or {}
            if workflow.get("kind") != issue_workflow.KIND:
                # Refused, never converted: one old ledger must not make listing fail.
                summaries.append(
                    {
                        "id": led.state.get("id"),
                        "instance_id": workflow.get("instance_id"),
                        "phase": "unsupported",
                        "validation_status": "unsupported",
                        "tasks": len(led.state.get("tasks") or {}),
                    }
                )
                continue
            view = feature_validation.view(led.state)
            summaries.append(
                {
                    "id": view["id"],
                    "instance_id": view["workflow"]["instance_id"],
                    "phase": view["workflow"]["phase"],
                    "validation_status": view["validation"]["status"],
                    "tasks": len(view["tasks"]),
                }
            )
        return {"schema_version": VERSION, "features": summaries}


def _select(feature):
    tasks = feature["tasks"]
    if feature["workflow"]["phase"] != "implement" or any(
        t["status"] == "in_progress" or (t["status"] == "completed" and not t.get("checkpoint"))
        for t in tasks.values()
    ):
        return None
    return next(
        (
            t
            for t in sorted(tasks.values(), key=lambda t: -issue_workflow.depth(t, tasks))
            if t["status"] in {"pending", "decomposed"}
            and _ready(t, tasks)
            and issue_workflow.design(t)
            and (not t.get("suspension") or t["suspension"].get("handoff"))
        ),
        None,
    )
