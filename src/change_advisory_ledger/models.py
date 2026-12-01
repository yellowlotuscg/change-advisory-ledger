"""Change, CMDB, and incident records.

Records are replaced when something happens. Nothing here mutates a field
in place, and nothing here decides whether a move is legal.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from change_advisory_ledger.errors import NotFound, ValidationError


class ChangeType(Enum):
    STANDARD = "standard"
    NORMAL = "normal"
    EMERGENCY = "emergency"


class ChangeState(Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    CAB_REVIEW = "cab_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    SCHEDULED = "scheduled"
    IMPLEMENTED = "implemented"
    CLOSED = "closed"


class Decision(Enum):
    APPROVE = "approve"
    REJECT = "reject"


class IncidentLinkKind(Enum):
    FAILED_CHANGE = "failed_change"
    POST_IMPLEMENTATION_REVIEW = "post_implementation_review"
    PROMPTED_BY = "prompted_by"


class ConflictKind(Enum):
    SAME_CI = "same_ci"
    DEPENDENCY = "dependency"
    FREEZE = "freeze"


SEVERITIES = frozenset({"sev1", "sev2", "sev3", "sev4"})


def check_severity(severity: str) -> str:
    if severity not in SEVERITIES:
        raise ValidationError("severity must be sev1, sev2, sev3, or sev4")
    return severity


@dataclass(frozen=True, slots=True)
class Approval:
    approver: str
    decision: Decision
    at: datetime
    comment: str


@dataclass(frozen=True, slots=True)
class Implementation:
    success: bool
    summary: str
    at: datetime
    actor: str


@dataclass(frozen=True, slots=True)
class ChangeRequest:
    id: str
    title: str
    change_type: ChangeType
    state: ChangeState
    requester: str
    summary: str
    ci_ids: tuple[str, ...]
    window_start: datetime
    window_end: datetime
    approvals: tuple[Approval, ...] = ()
    implementation: Implementation | None = None
    conflict_exception: str | None = None
    rejection_reason: str | None = None


@dataclass(frozen=True, slots=True)
class ConfigurationItem:
    id: str
    name: str
    ci_type: str
    environment: str
    owner: str


@dataclass(frozen=True, slots=True)
class Dependency:
    """`downstream_id` depends on `upstream_id`. The only relationship is depends_on."""

    upstream_id: str
    downstream_id: str


@dataclass(frozen=True, slots=True)
class Cmdb:
    items: tuple[ConfigurationItem, ...]
    dependencies: tuple[Dependency, ...]

    def require(self, ci_id: str) -> ConfigurationItem:
        for item in self.items:
            if item.id == ci_id:
                return item
        raise NotFound(f"unknown configuration item {ci_id}")


@dataclass(frozen=True, slots=True)
class FreezeWindow:
    id: str
    name: str
    start: datetime
    end: datetime
    # Empty means the freeze applies to every environment, or every CI.
    environments: frozenset[str]
    ci_ids: frozenset[str]


@dataclass(frozen=True, slots=True)
class Incident:
    id: str
    title: str
    severity: str
    opened_at: datetime


@dataclass(frozen=True, slots=True)
class IncidentLink:
    incident_id: str
    change_id: str
    kind: IncidentLinkKind
    note: str
    at: datetime
    actor: str


@dataclass(frozen=True, slots=True)
class Conflict:
    kind: ConflictKind
    change_ids: tuple[str, ...]
    ci_ids: tuple[str, ...]
    blocking: bool
    freeze_id: str | None = None
    note: str = ""
