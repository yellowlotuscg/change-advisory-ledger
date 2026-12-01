"""Which state may follow which. The table is the whole policy."""

from typing import assert_never

from change_advisory_ledger.errors import InvalidTransition
from change_advisory_ledger.models import ChangeState


def next_states(state: ChangeState) -> frozenset[ChangeState]:
    match state:
        case ChangeState.DRAFT:
            return frozenset({ChangeState.SUBMITTED})
        case ChangeState.SUBMITTED:
            return frozenset({ChangeState.CAB_REVIEW})
        case ChangeState.CAB_REVIEW:
            return frozenset({ChangeState.APPROVED, ChangeState.REJECTED})
        case ChangeState.APPROVED:
            return frozenset({ChangeState.SCHEDULED})
        case ChangeState.REJECTED:
            return frozenset({ChangeState.CLOSED})
        case ChangeState.SCHEDULED:
            return frozenset({ChangeState.IMPLEMENTED})
        case ChangeState.IMPLEMENTED:
            return frozenset({ChangeState.CLOSED})
        case ChangeState.CLOSED:
            return frozenset()
        case _ as unreachable:
            assert_never(unreachable)


def require_transition(current: ChangeState, target: ChangeState) -> None:
    if target not in next_states(current):
        raise InvalidTransition(f"cannot move {current.value} -> {target.value}")
