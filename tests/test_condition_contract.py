"""Contract tests for the projection of already admitted condition records."""

from dataclasses import replace

import pytest

from ticket_pipeline.lib import ledger, refs
from ticket_pipeline.lib.conditions import Attestation, Condition, Subject, project


@pytest.fixture
def example(tmp_path):
    store = ledger.Ledger(tmp_path)
    revision = "sha256:" + store.put_artifact(b'{"generation":1}')
    condition = Condition(Subject("F", "instance", "T"), "checks", revision)
    evidence = "sha256:" + store.put_artifact(b"check output")
    return store, condition, Attestation(condition, "a", "passed", (evidence,))


def test_retry_and_withdrawal_are_per_issuer(example):
    store, active, passed = example
    failed = replace(passed, outcome="failed")
    other = replace(passed, issuer="b")
    withdrawn = replace(passed, outcome="withdrawn")
    assert project(store, active, []) == "pending"
    assert project(store, active, [failed, passed]) == "satisfied"
    assert project(store, active, [passed, failed, other]) == "failed"
    assert project(store, active, [failed, other, withdrawn]) == "satisfied"
    assert project(store, active, [passed, withdrawn]) == "pending"


def test_identity_and_revision_isolate_history(example):
    store, active, passed = example
    revision = "sha256:" + store.put_artifact(b'{"generation":2}')
    for changed in (
        replace(active, revision=revision),
        replace(active, id="review"),
        replace(active, subject=replace(active.subject, instance_id="new")),
        replace(active, subject=replace(active.subject, task_id=None)),
        replace(active, subject=replace(active.subject, task_id="other")),
    ):
        assert project(store, changed, [passed]) == "pending"


def test_invalid_evidence_never_restores_an_earlier_pass(example):
    store, active, passed = example
    for evidence in ((), passed.evidence * 2, ("invalid",), ("sha256:" + "0" * 64,)):
        with pytest.raises((ValueError, ledger.LedgerError)):
            project(store, active, [passed, replace(passed, evidence=evidence)])
    artifact = store.directory / ledger.ARTIFACTS / refs.artifact_name(passed.evidence[0])
    artifact.write_bytes(b"changed")
    with pytest.raises(ledger.LedgerError):
        project(store, active, [passed])
