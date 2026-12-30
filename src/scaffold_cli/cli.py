#!/usr/bin/env python3
"""Discoverable command groups over Scaffold's existing flat CLI contract."""

import importlib
import sys

from ticket_pipeline.tasks import TASK_ACTIONS

# Each member maps its public name to the existing action and a help description.
_GROUPS: dict[str, tuple[str, dict[str, tuple[str, str]]]] = {
    "feature": (
        "List, initialize, inspect, or close features",
        {
            "list": ("features", "List open feature instances"),
            "init": ("init", "Initialize a feature and its root issue"),
            "summary": ("summary", "Show feature phase, status, and coverage"),
            "close": ("clean", "Close features with confirmation; keep their ledgers"),
        },
    ),
    "design": (
        "Select, define, and finish issue designs",
        {
            "select": ("design-select", "Select the next issue to design"),
            "add": ("add", "Add issues during design"),
            "decompose": ("decompose", "Add an issue's immediate children"),
            "record": ("design-record", "Record an issue design"),
            "finish": ("design-finish", "Finish design and enter implementation"),
            "reopen": ("design-reopen", "Return work to design"),
            "revise": ("design-revise", "Revise the feature design before direction approval"),
        },
    ),
    "issue": (
        "Inspect and manage implementation issues",
        {
            "show": ("issue", "Show scoped context for an issue"),
            "select": ("select", "Select the next implementable issue"),
            "start": ("start", "Start an eligible issue"),
            "complete": ("complete", "Complete an issue with verification evidence"),
            "block": ("block", "Mark an issue blocked"),
            "fail": ("fail", "Mark an issue failed"),
            "retry": ("retry", "Return a blocked or failed issue to pending"),
        },
    ),
    "internal": (
        "Delivery bookkeeping and diagnostics",
        {
            "snapshot": ("list", "Show full feature state for diagnostics"),
            "direction-approve": ("direction-approve", "Record feature direction authority"),
            "issue-resume": ("issue-resume", "Record an issue resume handoff"),
            "checkpoint-record": ("checkpoint-record", "Record a Git checkpoint"),
            "delivery-record": ("delivery-record", "Append a delivery journal event"),
            "attempt-record": ("attempt-record", "Record an execution attempt"),
            "evidence-record": ("evidence-record", "Record requirement evidence"),
            "evidence-equivalence": ("evidence-equivalence", "Rebind requirement evidence"),
            "history-foreign": ("history-foreign", "Record commits made outside delivery"),
            "history-rewrite": ("history-rewrite", "Record a feature history rewrite"),
            "validation-start": ("validation-start", "Start feature validation bookkeeping"),
            "validation-record": ("validation-record", "Record a feature validation result"),
            "validation-invalidate": ("validation-invalidate", "Invalidate current validation"),
            "validation-accept": ("validation-accept", "Record user sign-off"),
            "failure-record": ("failure-record", "Append a delivery failure"),
            "review-record": ("review-record", "Index an independent feature assessment"),
            "artifact-put": ("artifact-put", "Store a content-addressed artifact"),
            "artifact-get": ("artifact-get", "Read a content-addressed artifact"),
            "condition-preview": ("condition-preview", "Preview supplied condition history"),
        },
    ),
}
_FLAT_ACTIONS = frozenset((*TASK_ACTIONS, "features", "clean"))
_HELP = {"-h", "--help"}


def _print_top_level_help() -> None:
    print("usage: scaffold <command> [options]\n")
    print("Persistent feature and issue lifecycle.\n")
    for name, (description, _) in _GROUPS.items():
        print(f"  {name:<14} {description}")
    print("  requirements   Show requirement coverage and evidence")
    print("\nRun 'scaffold <command> --help' to explore a group or command.")


def _print_group_help(group: str) -> None:
    description, commands = _GROUPS[group]
    print(f"usage: scaffold {group} <subcommand> [options]\n")
    print(f"{description}.\n")
    for name, (_, help_text) in commands.items():
        print(f"  {name:<23} {help_text}")
    print(f"\nRun 'scaffold {group} <subcommand> --help' for options.")


def _dispatch(action: str, args: list[str], *, prog: str | None = None) -> None:
    if action == "clean":
        module = importlib.import_module("ticket_pipeline.clean")
        argv = ["scaffold clean", *args]
    else:
        module = importlib.import_module("ticket_pipeline.tasks")
        argv = ["scaffold", action, *args]

    # Keep the operation parser and its JSON contract the same for both routes.
    original_argv, sys.argv = sys.argv, argv
    try:
        if prog is None:
            module.main()
        else:
            module.main(prog=prog)
    finally:
        sys.argv = original_argv


def main() -> None:
    argv = sys.argv[1:]
    if not argv or argv[0] in _HELP:
        _print_top_level_help()
        sys.exit(0)

    name, rest = argv[0], argv[1:]
    if name in _GROUPS:
        if (not rest and name != "issue") or (len(rest) == 1 and rest[0] in _HELP):
            _print_group_help(name)
            sys.exit(0)
        # 'issue' is also the flat detail query. Keep its legacy parser for
        # bare invocations (missing arguments) and option-first use.
        if name == "issue" and (not rest or rest[0].startswith("-")):
            _dispatch(name, rest)
            return
        _, commands = _GROUPS[name]
        subcommand, args = rest[0], rest[1:]
        if subcommand not in commands:
            print(f"scaffold {name}: unknown subcommand '{subcommand}'", file=sys.stderr)
            _print_group_help(name)
            sys.exit(2)
        action, _ = commands[subcommand]
        _dispatch(action, args, prog=f"scaffold {name} {subcommand}")
    elif name in _FLAT_ACTIONS:
        _dispatch(name, rest)
    else:
        print(f"scaffold: unknown command '{name}'\n", file=sys.stderr)
        _print_top_level_help()
        sys.exit(2)


if __name__ == "__main__":
    main()
