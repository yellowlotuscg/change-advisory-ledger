"""The sample files replay, and `cal` reports conflicts plus the audit chain."""

import json
from pathlib import Path

import pytest

from change_advisory_ledger.cli import main
from change_advisory_ledger.errors import ValidationError
from change_advisory_ledger.load import load_dataset
from change_advisory_ledger.models import ChangeState, ConflictKind, IncidentLinkKind

ROOT = Path(__file__).resolve().parents[1]
NORTHWIND = ROOT / "examples" / "northwind.yaml"
MINIMAL = ROOT / "examples" / "minimal.json"


def test_northwind_sample_matches_the_story():
    dataset = load_dataset(NORTHWIND)
    ledger = dataset.ledger
    assert dataset.name.startswith("Northwind")
    assert ledger.audit.verify() == ()

    by_id = {change.id: change for change in ledger.changes()}
    assert by_id["CHG-2411"].state is ChangeState.CLOSED
    assert by_id["CHG-2418"].state is ChangeState.SCHEDULED
    assert by_id["CHG-2418"].conflict_exception
    assert by_id["CHG-2430"].state is ChangeState.CLOSED
    assert by_id["CHG-2444"].state is ChangeState.APPROVED
    assert by_id["CHG-2450"].state is ChangeState.CLOSED
    assert by_id["CHG-2450"].change_type.value == "emergency"
    assert by_id["CHG-2466"].state is ChangeState.APPROVED
    assert by_id["CHG-2470"].implementation is not None
    assert by_id["CHG-2470"].implementation.success is False
    assert by_id["CHG-2470"].state is ChangeState.CLOSED
    assert by_id["CHG-2480"].state is ChangeState.CLOSED
    assert by_id["CHG-2480"].rejection_reason
    assert by_id["CHG-2490"].state is ChangeState.DRAFT

    pairs = {(item.kind, item.change_ids, item.blocking) for item in ledger.conflicts()}
    # Draft CHG-2490 overlaps the patch window and rejected CHG-2480 would too.
    # Neither belongs in the report.
    assert pairs == {
        (ConflictKind.SAME_CI, ("CHG-2411", "CHG-2418"), True),
        (ConflictKind.DEPENDENCY, ("CHG-2411", "CHG-2444"), True),
        (ConflictKind.FREEZE, ("CHG-2450",), False),
        (ConflictKind.FREEZE, ("CHG-2466",), True),
    }

    failed = [
        link
        for link in ledger.links()
        if link.kind is IncidentLinkKind.FAILED_CHANGE and link.change_id == "CHG-2470"
    ]
    assert len(failed) == 1
    assert failed[0].incident_id == "INC-914"


def test_minimal_json_has_no_blocking_conflicts():
    dataset = load_dataset(MINIMAL)
    assert dataset.ledger.audit.verify() == ()
    assert dataset.ledger.conflicts() == ()
    assert dataset.ledger.get("CHG-3001").state is ChangeState.CLOSED


def test_unknown_action_names_the_step(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text(
        """
name: bad
configuration_items:
  - {id: ci-mail, name: mail, ci_type: application, environment: prod, owner: d.okoye}
dependencies: []
freeze_windows: []
actions:
  - {op: frobnicate, id: CHG-1}
""",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match="action 1"):
        load_dataset(path)


def test_out_of_order_action_names_the_step(tmp_path):
    body = {
        "name": "bad",
        "configuration_items": [
            {
                "id": "ci-mail",
                "name": "mail",
                "ci_type": "application",
                "environment": "prod",
                "owner": "d.okoye",
            }
        ],
        "dependencies": [],
        "freeze_windows": [],
        "actions": [
            {
                "op": "open",
                "id": "CHG-1",
                "title": "Rotate",
                "type": "standard",
                "requester": "d.okoye",
                "summary": "Rotate.",
                "cis": ["ci-mail"],
                "window_start": "2026-11-20T05:00:00Z",
                "window_end": "2026-11-20T06:00:00Z",
                "actor": "d.okoye",
                "at": "2026-11-01T12:00:00Z",
            },
            {
                "op": "approve",
                "id": "CHG-1",
                "actor": "m.cho",
                "at": "2026-11-01T13:00:00Z",
            },
        ],
    }
    path = tmp_path / "skip.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(ValidationError, match="action 2"):
        load_dataset(path)


def test_cli_northwind_exits_1_and_prints_the_unwaived_conflict(capsys):
    code = main([str(NORTHWIND)])
    out = capsys.readouterr().out
    assert code == 1
    assert "CHG-2444" in out
    assert "CHG-2466" in out
    assert "chain ok" in out
    assert "waived" in out
    assert "INC-914" in out or "failed" in out


def test_cli_minimal_exits_0(capsys):
    code = main([str(MINIMAL)])
    out = capsys.readouterr().out
    assert code == 0
    assert "chain ok" in out
    assert "conflicts" in out
    assert "none" in out


def test_cli_missing_file(capsys):
    code = main(["examples/does-not-exist.yaml"])
    err = capsys.readouterr().err
    assert code == 2
    assert "error:" in err
