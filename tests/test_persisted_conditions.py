"""The same locked transitions support multiple verification providers."""

import pytest
from flow import record_attempt, record_checkpoint, sha
from test_feature_validation import binding, result
from test_tasks import approve_all, evidence, state, task  # noqa: F401

from ticket_pipeline.lib import conditions, ledger, refs
from ticket_pipeline.lib.task_store import operate

pytestmark = pytest.mark.usefixtures("state")


def active():
    operate("add", "F1", [task("a")])
    approve_all()
    operate("start", "F1", task_id="a")


@pytest.mark.parametrize("issuer", ["local", "remote"])
def test_provider_independent_end_to_end(issuer):
    state_path = ledger.open_current("F1").path
    active()
    feature = operate("list", "F1")["feature"]
    receipt = operate("artifact-put", "F1", {"issued": issuer})["reference"]
    attempt = dict(
        issuer=issuer,
        receipt=receipt,
        attempt=1,
        status="PASSED",
        base=feature["head"],
        tree=sha("tree-a"),
    )
    operate("attempt-record", "F1", attempt, "a")
    before = state_path.read_bytes()
    operate("attempt-record", "F1", attempt, "a")
    completion = dict(evidence("a"), reference=receipt, source=issuer)
    with pytest.raises(ValueError, match="issuer"):
        operate("complete", "F1", dict(completion, source="other"), "a")
    assert state_path.read_bytes() == before
    completed = operate("complete", "F1", completion, "a")["task"]
    (claim,) = completed["attestations"]
    assert claim["issuer"] == issuer and claim["evidence"] == [receipt]
    assert claim["condition"]["subject"]["instance_id"] == feature["workflow"]["instance_id"]
    record_checkpoint("F1", "a", receipt)
    scope = binding()
    policy = dict(schema=issuer + "/v1", issuer=issuer, checks=["compile", "suite"], review=True)
    intent = dict(attempt_id="attempt", binding=scope, policy=policy)
    operate("validation-start", "F1", intent)
    with pytest.raises(ValueError, match="conflict"):
        operate("validation-start", "F1", dict(intent, policy=dict(policy, review=False)))
    final = dict(result(scope), schema=policy["schema"])
    with pytest.raises(ValueError, match="approved validation plan"):
        operate("validation-record", "F1", final)
    for check, name in zip(final["checks"], policy["checks"], strict=True):
        check["name"] = name
    with pytest.raises(ValueError, match="independent"):
        operate("validation-record", "F1", dict(final, review=None))
    validation = operate("validation-record", "F1", final)["feature"]["validation"]
    assert validation["status"] == "verified"
    assert validation["history"][-1]["attestation"]["issuer"] == issuer


def test_historical_completion_survives_upgrade_without_backfilling(monkeypatch):
    active()
    with monkeypatch.context() as legacy:
        legacy.setattr(conditions, "record_attempt", lambda *args: None)
        record_attempt("F1", "a")
    operate("complete", "F1", evidence("a"), "a")
    record_checkpoint("F1", "a")
    feature = operate("validation-start", "F1", dict(attempt_id="old", binding=binding()))[
        "feature"
    ]
    assert "attestations" not in feature["tasks"]["a"]


def test_superseded_receipt_without_requirement_links_and_damaged_artifact():
    active()
    record_attempt("F1", "a")
    latest = record_attempt("F1", "a")
    with pytest.raises(ValueError, match="latest"):
        operate("complete", "F1", evidence("a"), "a")
    store = ledger.open_current("F1")
    (store.directory / ledger.ARTIFACTS / refs.artifact_name(latest)).write_bytes(b"edited")
    with pytest.raises(ledger.LedgerError):
        operate("complete", "F1", dict(evidence("a"), reference=latest), "a")


def test_changed_graph_rejects_a_previously_current_attempt():
    active()
    record_attempt("F1", "a")
    store = ledger.open_current("F1")
    feature = store.state
    feature["task_revision"] += 1
    with pytest.raises(ValueError, match="Stale"):
        conditions.require_completion(store, feature, feature["tasks"]["a"], evidence("a"))
