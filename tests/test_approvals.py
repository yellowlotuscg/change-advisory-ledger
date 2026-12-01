"""CAB votes. Implementation refuses to run if the votes are not still there."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from change_advisory_ledger.approvals import approval_blockers, required_approvals
from change_advisory_ledger.errors import ApprovalRequired, InvalidTransition, ValidationError
from change_advisory_ledger.models import (
    Approval,
    ChangeRequest,
    ChangeState,
    ChangeType,
    Decision,
)
from tests.conftest import WINDOW_END, WINDOW_START, cab_approve, open_change

WHEN = datetime(2026, 11, 12, 9, 0, tzinfo=UTC)


def _bare_change(
    change_type: ChangeType,
    approvals: tuple[Approval, ...],
    requester: str = "r.patel",
):
    return ChangeRequest(
        id="CHG-1",
        title="Patch",
        change_type=change_type,
        state=ChangeState.CAB_REVIEW,
        requester=requester,
        summary="Patch.",
        ci_ids=("ci-db",),
        window_start=WINDOW_START,
        window_end=WINDOW_END,
        approvals=approvals,
    )


def _vote(approver: str, decision: Decision = Decision.APPROVE) -> Approval:
    return Approval(approver=approver, decision=decision, at=WHEN, comment="")


def test_quorum_depends_on_change_type():
    assert required_approvals(ChangeType.STANDARD) == 1
    assert required_approvals(ChangeType.NORMAL) == 2
    assert required_approvals(ChangeType.EMERGENCY) == 1


def test_normal_change_needs_two_people_who_are_not_the_requester():
    one = _bare_change(ChangeType.NORMAL, (_vote("m.cho"),))
    assert approval_blockers(one)

    two = _bare_change(ChangeType.NORMAL, (_vote("m.cho"), _vote("l.nguyen")))
    assert approval_blockers(two) == ()

    doubled = _bare_change(ChangeType.NORMAL, (_vote("m.cho"), _vote("m.cho")))
    assert any("need 2" in reason for reason in approval_blockers(doubled))


def test_requester_vote_does_not_count_and_is_named():
    change = _bare_change(
        ChangeType.STANDARD,
        (_vote("r.patel"),),
        requester="r.patel",
    )
    reasons = approval_blockers(change)
    assert any("requester" in reason for reason in reasons)
    assert any("need 1" in reason for reason in reasons)


def test_reject_vote_blocks_approval():
    change = _bare_change(
        ChangeType.NORMAL,
        (_vote("m.cho"), _vote("l.nguyen"), _vote("s.ibrahim", Decision.REJECT)),
    )
    assert any("reject" in reason for reason in approval_blockers(change))


def test_ledger_rejects_self_approval_and_a_second_vote(ledger):
    open_change(ledger)
    ledger.submit("CHG-1", actor="r.patel", at=WHEN)
    ledger.start_review("CHG-1", actor="m.cho", at=WHEN)

    with pytest.raises(ValidationError, match="requester"):
        ledger.record_decision("CHG-1", actor="r.patel", decision=Decision.APPROVE, at=WHEN)

    ledger.record_decision("CHG-1", actor="m.cho", decision=Decision.APPROVE, at=WHEN)
    with pytest.raises(ValidationError, match="already voted"):
        ledger.record_decision("CHG-1", actor="m.cho", decision=Decision.APPROVE, at=WHEN)

    assert len(ledger.get("CHG-1").approvals) == 1


def test_votes_only_during_review(ledger):
    open_change(ledger)
    with pytest.raises(ValidationError):
        ledger.record_decision("CHG-1", actor="m.cho", decision=Decision.APPROVE, at=WHEN)


def test_approve_refuses_a_short_quorum_and_stays_in_review(ledger):
    open_change(ledger)
    ledger.submit("CHG-1", actor="r.patel", at=WHEN)
    ledger.start_review("CHG-1", actor="m.cho", at=WHEN)
    ledger.record_decision("CHG-1", actor="m.cho", decision=Decision.APPROVE, at=WHEN)

    with pytest.raises(ApprovalRequired, match="need 2"):
        ledger.approve("CHG-1", actor="m.cho", at=WHEN)

    assert ledger.get("CHG-1").state is ChangeState.CAB_REVIEW
    assert ledger.audit.events[-1].action == "approve_refused"


def test_reject_needs_a_reject_vote(ledger):
    open_change(ledger)
    ledger.submit("CHG-1", actor="r.patel", at=WHEN)
    ledger.start_review("CHG-1", actor="m.cho", at=WHEN)
    ledger.record_decision("CHG-1", actor="m.cho", decision=Decision.APPROVE, at=WHEN)

    with pytest.raises(ApprovalRequired, match="reject vote"):
        ledger.reject("CHG-1", actor="m.cho", reason="No.", at=WHEN)
    assert ledger.get("CHG-1").state is ChangeState.CAB_REVIEW


def test_cannot_approve_from_the_wrong_state(ledger):
    open_change(ledger)
    with pytest.raises(InvalidTransition):
        ledger.approve("CHG-1", actor="m.cho", at=WHEN)


def test_implement_fails_closed_when_approvals_are_stripped(ledger):
    """Scheduled already required votes. Implement checks again anyway.

    The public API cannot reach `scheduled` without those votes, so this
    test edits the stored record the way a bad write would.
    """
    open_change(ledger, change_type=ChangeType.EMERGENCY, requester="d.okoye", ci_ids=("ci-fw",))
    cab_approve(ledger, change_type=ChangeType.EMERGENCY, requester="d.okoye")
    ledger.schedule("CHG-1", actor="m.cho", at=WHEN)
    assert ledger.get("CHG-1").state is ChangeState.SCHEDULED

    from dataclasses import replace

    stored = ledger.get("CHG-1")
    ledger._changes[stored.id] = replace(stored, approvals=())

    with pytest.raises(ApprovalRequired):
        ledger.implement(
            "CHG-1",
            actor="d.okoye",
            success=True,
            summary="Rule installed.",
            at=WHEN,
        )

    assert ledger.get("CHG-1").state is ChangeState.SCHEDULED
    assert ledger.get("CHG-1").implementation is None
    refusal = ledger.audit.events[-1]
    assert refusal.action == "implementation_refused"
    assert refusal.subject == "CHG-1"
    assert ledger.audit.verify() == ()


def test_schedule_also_rechecks_votes(ledger):
    open_change(ledger, change_type=ChangeType.STANDARD, ci_ids=("ci-mail",))
    cab_approve(ledger, change_type=ChangeType.STANDARD)
    stored = ledger.get("CHG-1")
    ledger._changes[stored.id] = replace(stored, approvals=())

    with pytest.raises(ApprovalRequired):
        ledger.schedule("CHG-1", actor="m.cho", at=WHEN)
    assert ledger.get("CHG-1").state is ChangeState.APPROVED
    assert ledger.audit.events[-1].action == "schedule_refused"
