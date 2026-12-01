"""How many votes a change needs, and the reasons it doesn't have them yet.

The requester's own approve vote never counts. A reject vote blocks approval
even when the quorum is otherwise met. Emergency changes still need a recorded
vote; they don't get a free pass for being urgent.
"""

from typing import assert_never

from change_advisory_ledger.models import ChangeRequest, ChangeType, Decision


def required_approvals(change_type: ChangeType) -> int:
    match change_type:
        case ChangeType.STANDARD:
            return 1
        case ChangeType.NORMAL:
            return 2
        case ChangeType.EMERGENCY:
            return 1
        case _ as unreachable:
            assert_never(unreachable)


def approval_blockers(change: ChangeRequest) -> tuple[str, ...]:
    """Empty means the recorded votes are enough to approve or implement."""
    reasons: list[str] = []
    if any(vote.decision is Decision.REJECT for vote in change.approvals):
        reasons.append("a reject vote is on the record")

    approvers = {vote.approver for vote in change.approvals if vote.decision is Decision.APPROVE}
    if change.requester in approvers:
        reasons.append("requester voted to approve")

    counted = approvers - {change.requester}
    needed = required_approvals(change.change_type)
    if len(counted) < needed:
        reasons.append(f"need {needed} approval(s) from other people, have {len(counted)}")
    return tuple(reasons)
