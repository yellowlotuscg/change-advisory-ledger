"""Legal moves are a fixed table. Everything else is rejected and not logged."""

from datetime import UTC, datetime

import pytest

from change_advisory_ledger.errors import InvalidTransition
from change_advisory_ledger.models import ChangeState, ChangeType, Decision
from change_advisory_ledger.transitions import next_states, require_transition
from tests.conftest import cab_approve, open_change

WHEN = datetime(2026, 11, 11, 9, 0, tzinfo=UTC)


def test_each_state_has_an_explicit_next_set():
    assert next_states(ChangeState.DRAFT) == frozenset({ChangeState.SUBMITTED})
    assert next_states(ChangeState.SUBMITTED) == frozenset({ChangeState.CAB_REVIEW})
    assert next_states(ChangeState.CAB_REVIEW) == frozenset(
        {ChangeState.APPROVED, ChangeState.REJECTED}
    )
    assert next_states(ChangeState.APPROVED) == frozenset({ChangeState.SCHEDULED})
    assert next_states(ChangeState.REJECTED) == frozenset({ChangeState.CLOSED})
    assert next_states(ChangeState.SCHEDULED) == frozenset({ChangeState.IMPLEMENTED})
    assert next_states(ChangeState.IMPLEMENTED) == frozenset({ChangeState.CLOSED})
    assert next_states(ChangeState.CLOSED) == frozenset()


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (ChangeState.DRAFT, ChangeState.APPROVED),
        (ChangeState.DRAFT, ChangeState.SCHEDULED),
        (ChangeState.DRAFT, ChangeState.CLOSED),
        (ChangeState.SUBMITTED, ChangeState.APPROVED),
        (ChangeState.CAB_REVIEW, ChangeState.SCHEDULED),
        (ChangeState.CAB_REVIEW, ChangeState.IMPLEMENTED),
        (ChangeState.APPROVED, ChangeState.IMPLEMENTED),
        (ChangeState.APPROVED, ChangeState.CLOSED),
        (ChangeState.REJECTED, ChangeState.SCHEDULED),
        (ChangeState.REJECTED, ChangeState.APPROVED),
        (ChangeState.SCHEDULED, ChangeState.CLOSED),
        (ChangeState.SCHEDULED, ChangeState.APPROVED),
        (ChangeState.IMPLEMENTED, ChangeState.SCHEDULED),
        (ChangeState.CLOSED, ChangeState.DRAFT),
        (ChangeState.CLOSED, ChangeState.SUBMITTED),
    ],
)
def test_illegal_transition_is_rejected(current, target):
    with pytest.raises(InvalidTransition, match=f"{current.value} -> {target.value}"):
        require_transition(current, target)


def test_methods_refuse_to_skip_ahead(ledger):
    open_change(ledger)
    before = len(ledger.audit.events)

    with pytest.raises(InvalidTransition):
        ledger.approve("CHG-1", actor="m.cho", at=WHEN)
    with pytest.raises(InvalidTransition):
        ledger.schedule("CHG-1", actor="m.cho", at=WHEN)
    with pytest.raises(InvalidTransition):
        ledger.implement(
            "CHG-1",
            actor="r.patel",
            success=True,
            summary="done",
            at=WHEN,
        )
    with pytest.raises(InvalidTransition):
        ledger.close("CHG-1", actor="m.cho", at=WHEN)

    assert ledger.get("CHG-1").state is ChangeState.DRAFT
    assert len(ledger.audit.events) == before


def test_rejected_change_can_close_and_cannot_be_scheduled(ledger):
    open_change(ledger, change_type=ChangeType.NORMAL)
    ledger.submit("CHG-1", actor="r.patel", at=WHEN)
    ledger.start_review("CHG-1", actor="m.cho", at=WHEN)
    ledger.record_decision(
        "CHG-1",
        actor="l.nguyen",
        decision=Decision.REJECT,
        comment="No backout.",
        at=WHEN,
    )
    ledger.reject("CHG-1", actor="m.cho", reason="Bring a backout.", at=WHEN)
    assert ledger.get("CHG-1").state is ChangeState.REJECTED

    with pytest.raises(InvalidTransition):
        ledger.schedule("CHG-1", actor="m.cho", at=WHEN)

    ledger.close("CHG-1", actor="m.cho", at=WHEN)
    assert ledger.get("CHG-1").state is ChangeState.CLOSED


def test_happy_path_reaches_closed(ledger):
    open_change(ledger, change_type=ChangeType.STANDARD, ci_ids=("ci-mail",))
    cab_approve(ledger, change_type=ChangeType.STANDARD)
    ledger.schedule("CHG-1", actor="m.cho", at=WHEN)
    ledger.implement(
        "CHG-1",
        actor="d.okoye",
        success=True,
        summary="Certificate installed. Mail flow checked.",
        at=WHEN,
    )
    ledger.close("CHG-1", actor="m.cho", at=WHEN)
    change = ledger.get("CHG-1")
    assert change.state is ChangeState.CLOSED
    assert change.implementation is not None
    assert change.implementation.success is True
    assert ledger.audit.verify() == ()
