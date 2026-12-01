"""Overlap on a CI, on a dependency, and inside a freeze window."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from change_advisory_ledger.conflicts import find_conflicts
from change_advisory_ledger.errors import ChangeConflictError, NotFound, ValidationError
from change_advisory_ledger.ledger import Ledger
from change_advisory_ledger.models import (
    ChangeRequest,
    ChangeState,
    ChangeType,
    ConflictKind,
)
from tests.conftest import cab_approve, open_change

START = datetime(2026, 11, 18, 1, 0, tzinfo=UTC)
END = datetime(2026, 11, 18, 3, 0, tzinfo=UTC)
WHEN = datetime(2026, 11, 12, 9, 0, tzinfo=UTC)
FREEZE_AT = datetime(2026, 12, 20, 4, 0, tzinfo=UTC)


def _change(
    change_id: str,
    ci_ids: tuple[str, ...],
    start: datetime,
    end: datetime,
    *,
    state: ChangeState = ChangeState.SCHEDULED,
    change_type: ChangeType = ChangeType.NORMAL,
    conflict_exception: str | None = None,
) -> ChangeRequest:
    return ChangeRequest(
        id=change_id,
        title=change_id,
        change_type=change_type,
        state=state,
        requester="r.patel",
        summary="",
        ci_ids=ci_ids,
        window_start=start,
        window_end=end,
        conflict_exception=conflict_exception,
    )


def test_same_ci_overlap(cmdb):
    changes = (
        _change("CHG-1", ("ci-db",), START, END),
        _change("CHG-2", ("ci-db",), START + timedelta(hours=1), END + timedelta(hours=1)),
    )
    found = find_conflicts(changes, cmdb, ())
    assert len(found) == 1
    assert found[0].kind is ConflictKind.SAME_CI
    assert found[0].change_ids == ("CHG-1", "CHG-2")
    assert found[0].ci_ids == ("ci-db",)
    assert found[0].blocking is True


def test_abutting_windows_do_not_overlap(cmdb):
    changes = (
        _change("CHG-1", ("ci-db",), START, END),
        _change("CHG-2", ("ci-db",), END, END + timedelta(hours=1)),
    )
    assert find_conflicts(changes, cmdb, ()) == ()


def test_direct_dependency_overlap(cmdb):
    changes = (
        _change("CHG-1", ("ci-db",), START, END),
        _change("CHG-2", ("ci-app",), START, END),
    )
    found = find_conflicts(changes, cmdb, ())
    assert len(found) == 1
    assert found[0].kind is ConflictKind.DEPENDENCY
    assert "ci-app" in found[0].note
    assert "ci-db" in found[0].note


def test_transitive_dependency_overlap(cmdb):
    # ci-pay -> ci-mid -> ci-db
    changes = (
        _change("CHG-1", ("ci-db",), START, END),
        _change("CHG-2", ("ci-pay",), START, END),
    )
    found = find_conflicts(changes, cmdb, ())
    assert len(found) == 1
    assert found[0].kind is ConflictKind.DEPENDENCY
    assert "ci-mid" in found[0].note


def test_siblings_that_only_share_a_database_do_not_conflict(cmdb):
    changes = (
        _change("CHG-1", ("ci-app",), START, END),
        _change("CHG-2", ("ci-mid",), START, END),
    )
    assert find_conflicts(changes, cmdb, ()) == ()


def test_same_ci_is_not_also_reported_as_a_dependency(cmdb):
    changes = (
        _change("CHG-1", ("ci-db",), START, END),
        _change("CHG-2", ("ci-db", "ci-app"), START, END),
    )
    found = find_conflicts(changes, cmdb, ())
    assert [item.kind for item in found] == [ConflictKind.SAME_CI]


def test_closed_work_still_counts_and_a_closed_rejection_does_not(cmdb):
    ran = (
        _change("CHG-1", ("ci-db",), START, END, state=ChangeState.CLOSED),
        _change("CHG-2", ("ci-db",), START, END, state=ChangeState.CLOSED),
    )
    assert len(find_conflicts(ran, cmdb, ())) == 1

    rejected = replace(ran[0], rejection_reason="No backup.")
    assert find_conflicts((rejected, ran[1]), cmdb, ()) == ()


def test_draft_and_rejected_are_ignored(cmdb):
    changes = (
        _change("CHG-1", ("ci-db",), START, END, state=ChangeState.DRAFT),
        _change("CHG-2", ("ci-db",), START, END, state=ChangeState.REJECTED),
        _change("CHG-3", ("ci-db",), START, END, state=ChangeState.CLOSED),
    )
    assert find_conflicts(changes, cmdb, ()) == ()


def test_freeze_blocks_a_normal_prod_change(cmdb, year_end_freeze):
    change = _change(
        "CHG-9",
        ("ci-app",),
        FREEZE_AT,
        FREEZE_AT + timedelta(hours=2),
    )
    found = find_conflicts((change,), cmdb, (year_end_freeze,))
    assert len(found) == 1
    assert found[0].kind is ConflictKind.FREEZE
    assert found[0].blocking is True
    assert found[0].freeze_id == "freeze-year-end"


def test_freeze_does_not_block_emergency_or_staging(cmdb, year_end_freeze):
    emergency = _change(
        "CHG-9",
        ("ci-fw",),
        FREEZE_AT,
        FREEZE_AT + timedelta(minutes=30),
        change_type=ChangeType.EMERGENCY,
    )
    staging = _change(
        "CHG-8",
        ("ci-stg",),
        FREEZE_AT,
        FREEZE_AT + timedelta(hours=1),
    )
    found = find_conflicts((emergency, staging), cmdb, (year_end_freeze,))
    assert len(found) == 1
    assert found[0].change_ids == ("CHG-9",)
    assert found[0].blocking is False


def test_emergency_freeze_blocks_when_the_override_is_off(cmdb, year_end_freeze):
    emergency = _change(
        "CHG-9",
        ("ci-fw",),
        FREEZE_AT,
        FREEZE_AT + timedelta(minutes=30),
        change_type=ChangeType.EMERGENCY,
    )
    found = find_conflicts(
        (emergency,),
        cmdb,
        (year_end_freeze,),
        emergency_overrides_freeze=False,
    )
    assert len(found) == 1
    assert found[0].blocking is True


def test_unknown_ci_is_rejected(ledger):
    with pytest.raises(NotFound, match="ci-missing"):
        open_change(ledger, ci_ids=("ci-missing",))


def test_schedule_refuses_overlap_until_an_exception_is_recorded(ledger):
    open_change(ledger, "CHG-1", ci_ids=("ci-db",))
    cab_approve(ledger, "CHG-1")
    ledger.schedule("CHG-1", actor="m.cho", at=WHEN)

    open_change(ledger, "CHG-2", ci_ids=("ci-db",), title="Rebuild indexes")
    cab_approve(ledger, "CHG-2")

    with pytest.raises(ChangeConflictError, match="CHG-1"):
        ledger.schedule("CHG-2", actor="m.cho", at=WHEN)
    assert ledger.get("CHG-2").state is ChangeState.APPROVED
    assert ledger.audit.events[-1].action == "schedule_refused"

    ledger.schedule(
        "CHG-2",
        actor="m.cho",
        at=WHEN,
        conflict_exception="Same DBA. CHG-2 starts after CHG-1 confirms the backup.",
    )
    assert ledger.get("CHG-2").state is ChangeState.SCHEDULED
    scheduled = [event for event in ledger.audit.events if event.action == "schedule"]
    assert "backup" in scheduled[-1].detail["conflict_exception"]


def test_emergency_still_cannot_share_a_ci(ledger):
    open_change(ledger, "CHG-1", ci_ids=("ci-fw",))
    cab_approve(ledger, "CHG-1")
    ledger.schedule("CHG-1", actor="m.cho", at=WHEN)

    open_change(
        ledger,
        "CHG-2",
        change_type=ChangeType.EMERGENCY,
        requester="d.okoye",
        ci_ids=("ci-fw",),
        title="Block a subnet",
    )
    cab_approve(ledger, "CHG-2", change_type=ChangeType.EMERGENCY, requester="d.okoye")
    with pytest.raises(ChangeConflictError):
        ledger.schedule("CHG-2", actor="m.cho", at=WHEN)


def test_exception_is_rejected_when_the_window_is_clear(ledger):
    open_change(
        ledger,
        change_type=ChangeType.STANDARD,
        requester="d.okoye",
        ci_ids=("ci-mail",),
        title="Rotate the mail certificate",
    )
    cab_approve(ledger, change_type=ChangeType.STANDARD, requester="d.okoye")
    with pytest.raises(ValidationError, match="nothing to waive"):
        ledger.schedule(
            "CHG-1",
            actor="m.cho",
            at=WHEN,
            conflict_exception="does not apply",
        )
    assert ledger.get("CHG-1").state is ChangeState.APPROVED


def test_normal_change_cannot_be_scheduled_into_a_freeze(cmdb, year_end_freeze):
    ledger = Ledger(cmdb, (year_end_freeze,))
    open_change(
        ledger,
        ci_ids=("ci-app",),
        start=FREEZE_AT,
        end=FREEZE_AT + timedelta(hours=2),
        title="Deploy 4.8.2",
    )
    cab_approve(ledger)
    with pytest.raises(ChangeConflictError, match="freeze-year-end"):
        ledger.schedule("CHG-1", actor="m.cho", at=WHEN)
    assert ledger.get("CHG-1").state is ChangeState.APPROVED


def test_naive_window_is_rejected(ledger):
    with pytest.raises(ValidationError, match="timezone"):
        ledger.open_change(
            change_id="CHG-9",
            title="Bad clock",
            change_type=ChangeType.STANDARD,
            requester="d.okoye",
            summary="No zone.",
            ci_ids=("ci-mail",),
            window_start=datetime(2026, 11, 20, 5, 0),
            window_end=datetime(2026, 11, 20, 6, 0),
            actor="d.okoye",
            at=WHEN,
        )
