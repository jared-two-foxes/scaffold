import json
import sys
from io import StringIO

import pytest

from scaffold_cli import cli
from ticket_pipeline import tasks
from ticket_pipeline.tasks import TASK_ACTIONS

# Public expectations, intentionally independent of the implementation registry.
GROUPED_ROUTES = [
    ("feature", "list", "features"),
    ("feature", "init", "init"),
    ("feature", "summary", "summary"),
    ("feature", "close", "clean"),
    ("design", "select", "design-select"),
    ("design", "add", "add"),
    ("design", "decompose", "decompose"),
    ("design", "record", "design-record"),
    ("design", "finish", "design-finish"),
    ("design", "reopen", "design-reopen"),
    ("design", "revise", "design-revise"),
    ("issue", "show", "issue"),
    ("issue", "select", "select"),
    ("issue", "start", "start"),
    ("issue", "complete", "complete"),
    ("issue", "block", "block"),
    ("issue", "fail", "fail"),
    ("issue", "retry", "retry"),
    ("internal", "snapshot", "list"),
    ("internal", "direction-approve", "direction-approve"),
    ("internal", "issue-resume", "issue-resume"),
    ("internal", "checkpoint-record", "checkpoint-record"),
    ("internal", "delivery-record", "delivery-record"),
    ("internal", "attempt-record", "attempt-record"),
    ("internal", "evidence-record", "evidence-record"),
    ("internal", "evidence-equivalence", "evidence-equivalence"),
    ("internal", "history-foreign", "history-foreign"),
    ("internal", "history-rewrite", "history-rewrite"),
    ("internal", "validation-start", "validation-start"),
    ("internal", "validation-record", "validation-record"),
    ("internal", "validation-invalidate", "validation-invalidate"),
    ("internal", "validation-accept", "validation-accept"),
    ("internal", "failure-record", "failure-record"),
    ("internal", "review-record", "review-record"),
    ("internal", "artifact-put", "artifact-put"),
    ("internal", "artifact-get", "artifact-get"),
    ("internal", "condition-preview", "condition-preview"),
]


@pytest.mark.parametrize("args", [[], ["--help"]])
def test_top_level_help_lists_only_groups_and_requirements(monkeypatch, capsys, args):
    monkeypatch.setattr(sys, "argv", ["scaffold", *args])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    out = capsys.readouterr().out
    commands = [line.split()[0] for line in out.splitlines() if line.startswith("  ")]
    assert commands == ["feature", "design", "issue", "internal", "requirements"]
    assert "checkpoint-record" not in out
    assert "design-next" not in out


@pytest.mark.parametrize("command", ["tasks", "fetch-ticket", "status", "stack"])
def test_removed_commands_are_rejected(monkeypatch, capsys, command):
    monkeypatch.setattr(sys, "argv", ["scaffold", command])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    assert f"unknown command '{command}'" in capsys.readouterr().err


@pytest.mark.parametrize("command", [*TASK_ACTIONS, "features", "clean"])
def test_cli_dispatches_to_supported_subcommands(monkeypatch, capsys, command):
    called = {}

    class DummyModule:
        @staticmethod
        def main():
            called["argv"] = sys.argv[:]
            print("dispatched")

    def fake_import_module(name):
        called["module"] = name
        return DummyModule

    monkeypatch.setattr(cli.importlib, "import_module", fake_import_module)
    # Bare issue help belongs to the group, but option-first use still routes flat.
    options = ["--feature", "F", "--task", "T"] if command == "issue" else ["--help"]
    monkeypatch.setattr(sys, "argv", ["scaffold", command, *options])

    cli.main()

    assert called["module"] == (
        "ticket_pipeline.clean" if command == "clean" else "ticket_pipeline.tasks"
    )
    expected = ["scaffold clean", *options] if command == "clean" else [
        "scaffold", command, *options
    ]
    assert called["argv"] == expected
    assert capsys.readouterr().out.strip() == "dispatched"


def test_top_level_task_help_uses_action_schema(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["scaffold", "summary", "--help"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "--feature" in out
    assert "summary" in out


def test_bare_issue_preserves_flat_missing_arguments_failure(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["scaffold", "issue"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    assert "the following arguments are required: --feature, --task" in capsys.readouterr().err


def test_grouped_routes_cover_all_supported_actions_except_documented_exceptions():
    actual = {
        (group, member)
        for group, (_, commands) in cli._GROUPS.items()
        for member in commands
    }
    assert actual == {(group, member) for group, member, _ in GROUPED_ROUTES}
    aliases = [action for _, _, action in GROUPED_ROUTES]
    assert len(aliases) == len(set(aliases))
    assert set(aliases) == (set(TASK_ACTIONS) - {"requirements", "next", "design-next"}) | {
        "features", "clean"
    }


@pytest.mark.parametrize(
    ("group", "representative"),
    [
        ("feature", "close"),
        ("design", "select"),
        ("issue", "show"),
        ("internal", "checkpoint-record"),
    ],
)
def test_group_help_lists_only_its_members(monkeypatch, capsys, group, representative):
    monkeypatch.setattr(sys, "argv", ["scaffold", group, "--help"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert f"usage: scaffold {group} <subcommand>" in out
    commands = [line.split()[0] for line in out.splitlines() if line.startswith("  ")]
    assert representative in commands
    assert not {"next", "design-next", "requirements"} & set(commands)
    assert ("checkpoint-record" in commands) == (group == "internal")


def test_unknown_group_member_does_not_dispatch(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["scaffold", "design", "close"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    assert "scaffold design: unknown subcommand 'close'" in capsys.readouterr().err


@pytest.mark.parametrize(("group", "member", "action"), GROUPED_ROUTES)
def test_grouped_routes_forward_expected_action_and_options(monkeypatch, group, member, action):
    calls = []

    class DummyModule:
        @staticmethod
        def main(*, prog):
            calls.append((sys.argv[:], prog))

    def load_module(name):
        assert name == ("ticket_pipeline.clean" if action == "clean" else "ticket_pipeline.tasks")
        return DummyModule

    options = ["--feature", "F", "--input", "-"]
    monkeypatch.setattr(cli.importlib, "import_module", load_module)
    monkeypatch.setattr(sys, "argv", ["scaffold", group, member, *options])
    cli.main()
    expected = ["scaffold clean"] if action == "clean" else ["scaffold", action]
    assert calls == [([*expected, *options], f"scaffold {group} {member}")]


@pytest.mark.parametrize("group, member", [(group, member) for group, member, _ in GROUPED_ROUTES])
def test_grouped_leaf_help_uses_grouped_path(monkeypatch, capsys, group, member):
    monkeypatch.setattr(sys, "argv", ["scaffold", group, member, "--help"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    assert f"usage: scaffold {group} {member} " in capsys.readouterr().out


@pytest.mark.parametrize(
    ("flat", "grouped", "options", "payload", "task_id"),
    [
        ("summary", ["feature", "summary"], [], None, None),
        ("issue", ["issue", "show"], ["--task", "T"], None, "T"),
        ("design-select", ["design", "select"], [], None, None),
        ("select", ["issue", "select"], [], None, None),
        ("artifact-get", ["internal", "artifact-get"], ["--input", "-"], {"reference": "R"}, None),
        ("list", ["internal", "snapshot"], [], None, None),
        ("next", None, [], None, None),
        ("design-next", None, [], None, None),
    ],
)
def test_routes_preserve_action_and_json(
    monkeypatch, capsys, flat, grouped, options, payload, task_id
):
    def operate(action, feature, input_payload, task):
        assert (action, feature, input_payload, task) == (flat, "F", payload, task_id)
        return {"schema_version": 3, "unchanged": True}

    monkeypatch.setattr(tasks, "operate", operate)
    for path in [[flat], grouped] if grouped is not None else [[flat]]:
        monkeypatch.setattr(sys, "argv", ["scaffold", *path, "--feature", "F", *options])
        monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(payload)))
        cli.main()
        captured = capsys.readouterr()
        assert json.loads(captured.out) == {"schema_version": 3, "unchanged": True}
        assert captured.err == ""
