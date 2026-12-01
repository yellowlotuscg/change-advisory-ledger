"""The change ledger. Every successful move and every control refusal is audited.

Illegal transitions (skipping CAB, closing from draft) raise and write nothing.
A move that the state machine allows, but a control does not, writes a
`*_refused` event and leaves the state alone. Implementation checks the votes
again even though approval already did: if the stored votes disappear, it
fails closed.
"""

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime

from change_advisory_ledger.approvals import approval_blockers
from change_advisory_ledger.audit import AuditLog
from change_advisory_ledger.conflicts import describe_conflict, find_conflicts
from change_advisory_ledger.errors import (
    ApprovalRequired,
    ChangeConflictError,
    CloseBlocked,
    NotFound,
    ValidationError,
)
from change_advisory_ledger.models import (
    Approval,
    ChangeRequest,
    ChangeState,
    ChangeType,
    Cmdb,
    Conflict,
    Decision,
    FreezeWindow,
    Implementation,
    Incident,
    IncidentLink,
    IncidentLinkKind,
    check_severity,
)
from change_advisory_ledger.times import ensure_utc, stamp
from change_advisory_ledger.transitions import require_transition


class Ledger:
    def __init__(
        self,
        cmdb: Cmdb,
        freezes: Sequence[FreezeWindow] = (),
        *,
        emergency_overrides_freeze: bool = True,
    ) -> None:
        self.cmdb = cmdb
        self.freezes = tuple(_checked_freeze(cmdb, freeze) for freeze in freezes)
        self.emergency_overrides_freeze = emergency_overrides_freeze
        self.audit = AuditLog()
        self._changes: dict[str, ChangeRequest] = {}
        self._incidents: dict[str, Incident] = {}
        self._links: list[IncidentLink] = []

    def get(self, change_id: str) -> ChangeRequest:
        try:
            return self._changes[change_id]
        except KeyError:
            raise NotFound(f"unknown change {change_id}") from None

    def changes(self) -> tuple[ChangeRequest, ...]:
        return tuple(self._changes.values())

    def incidents(self) -> tuple[Incident, ...]:
        return tuple(self._incidents.values())

    def links(self) -> tuple[IncidentLink, ...]:
        return tuple(self._links)

    def conflicts(self) -> tuple[Conflict, ...]:
        return find_conflicts(
            self.changes(),
            self.cmdb,
            self.freezes,
            emergency_overrides_freeze=self.emergency_overrides_freeze,
        )

    def open_change(
        self,
        *,
        change_id: str,
        title: str,
        change_type: ChangeType,
        requester: str,
        summary: str,
        ci_ids: Sequence[str],
        window_start: datetime,
        window_end: datetime,
        actor: str,
        at: datetime,
    ) -> ChangeRequest:
        actor = _actor(actor)
        change_id = _token(change_id, "change id")
        if change_id in self._changes:
            raise ValidationError(f"change {change_id} already exists")
        if not isinstance(change_type, ChangeType):
            raise ValidationError("type must be standard, normal, or emergency")
        title = _text(title, "title")
        requester = _token(requester, "requester")
        summary = _text(summary, "summary")
        cleaned_cis = self._ci_ids(ci_ids)
        start = ensure_utc(window_start, "window_start")
        end = ensure_utc(window_end, "window_end")
        if end <= start:
            raise ValidationError("window end must be after window start")

        change = ChangeRequest(
            id=change_id,
            title=title,
            change_type=change_type,
            state=ChangeState.DRAFT,
            requester=requester,
            summary=summary,
            ci_ids=cleaned_cis,
            window_start=start,
            window_end=end,
        )
        self._changes[change.id] = change
        self._audit(
            actor=actor,
            action="open",
            subject=change.id,
            at=at,
            detail={
                "title": title,
                "type": change_type.value,
                "requester": requester,
                "summary": summary,
                "cis": list(cleaned_cis),
                "window_start": stamp(start),
                "window_end": stamp(end),
            },
        )
        return change

    def submit(self, change_id: str, *, actor: str, at: datetime) -> ChangeRequest:
        return self._move(change_id, ChangeState.SUBMITTED, actor=actor, action="submit", at=at)

    def start_review(self, change_id: str, *, actor: str, at: datetime) -> ChangeRequest:
        return self._move(change_id, ChangeState.CAB_REVIEW, actor=actor, action="review", at=at)

    def record_decision(
        self,
        change_id: str,
        *,
        actor: str,
        decision: Decision,
        at: datetime,
        comment: str = "",
    ) -> ChangeRequest:
        actor = _actor(actor)
        if not isinstance(decision, Decision):
            raise ValidationError("decision must be approve or reject")
        if not isinstance(comment, str):
            raise ValidationError("comment must be a string")
        change = self.get(change_id)
        if change.state is not ChangeState.CAB_REVIEW:
            raise ValidationError("votes are recorded during cab review")
        if actor == change.requester:
            raise ValidationError("requester cannot vote on their own change")
        if any(vote.approver == actor for vote in change.approvals):
            raise ValidationError(f"{actor} already voted")

        vote = Approval(approver=actor, decision=decision, at=ensure_utc(at, "at"), comment=comment)
        updated = replace(change, approvals=(*change.approvals, vote))
        self._changes[change.id] = updated
        self._audit(
            actor=actor,
            action="vote",
            subject=change.id,
            at=at,
            detail={"decision": decision.value, "comment": comment},
        )
        return updated

    def approve(self, change_id: str, *, actor: str, at: datetime) -> ChangeRequest:
        actor = _actor(actor)
        change = self.get(change_id)
        require_transition(change.state, ChangeState.APPROVED)
        reasons = approval_blockers(change)
        if reasons:
            self._audit(
                actor=actor,
                action="approve_refused",
                subject=change.id,
                at=at,
                detail={"reasons": list(reasons)},
            )
            raise ApprovalRequired("; ".join(reasons))
        return self._store(
            change,
            ChangeState.APPROVED,
            actor=actor,
            action="approve",
            at=at,
            detail={"approvers": [vote.approver for vote in change.approvals]},
        )

    def reject(self, change_id: str, *, actor: str, reason: str, at: datetime) -> ChangeRequest:
        actor = _actor(actor)
        reason = _text(reason, "reason")
        change = self.get(change_id)
        require_transition(change.state, ChangeState.REJECTED)
        if not any(vote.decision is Decision.REJECT for vote in change.approvals):
            self._audit(
                actor=actor,
                action="reject_refused",
                subject=change.id,
                at=at,
                detail={"reasons": ["a reject vote is required"]},
            )
            raise ApprovalRequired("a reject vote is required")
        return self._store(
            change,
            ChangeState.REJECTED,
            actor=actor,
            action="reject",
            at=at,
            detail={"reason": reason},
            rejection_reason=reason,
        )

    def schedule(
        self,
        change_id: str,
        *,
        actor: str,
        at: datetime,
        conflict_exception: str | None = None,
    ) -> ChangeRequest:
        actor = _actor(actor)
        change = self.get(change_id)
        require_transition(change.state, ChangeState.SCHEDULED)
        reasons = approval_blockers(change)
        if reasons:
            self._audit(
                actor=actor,
                action="schedule_refused",
                subject=change.id,
                at=at,
                detail={"reasons": list(reasons)},
            )
            raise ApprovalRequired("; ".join(reasons))

        waiver = _waiver(conflict_exception)
        blocking = _blocking_for(change.id, self.conflicts())
        if blocking and waiver is None:
            described = [describe_conflict(item) for item in blocking]
            self._audit(
                actor=actor,
                action="schedule_refused",
                subject=change.id,
                at=at,
                detail={"conflicts": described},
            )
            raise ChangeConflictError("; ".join(described))
        if waiver is not None and not blocking:
            raise ValidationError("nothing to waive")

        detail: dict[str, object] = {
            "window_start": stamp(change.window_start),
            "window_end": stamp(change.window_end),
        }
        if waiver is not None:
            detail["conflict_exception"] = waiver
        return self._store(
            change,
            ChangeState.SCHEDULED,
            actor=actor,
            action="schedule",
            at=at,
            detail=detail,
            conflict_exception=waiver,
        )

    def implement(
        self,
        change_id: str,
        *,
        actor: str,
        success: bool,
        summary: str,
        at: datetime,
    ) -> ChangeRequest:
        actor = _actor(actor)
        summary = _text(summary, "summary")
        if not isinstance(success, bool):
            raise ValidationError("success must be true or false")
        change = self.get(change_id)
        require_transition(change.state, ChangeState.IMPLEMENTED)
        # Second check. Approval and schedule already required these votes.
        # This is what fails closed if the stored record was edited later.
        reasons = approval_blockers(change)
        if reasons:
            self._audit(
                actor=actor,
                action="implementation_refused",
                subject=change.id,
                at=at,
                detail={"reasons": list(reasons)},
            )
            raise ApprovalRequired("; ".join(reasons))

        done = Implementation(
            success=success,
            summary=summary,
            at=ensure_utc(at, "at"),
            actor=actor,
        )
        return self._store(
            change,
            ChangeState.IMPLEMENTED,
            actor=actor,
            action="implement",
            at=at,
            detail={"success": success, "summary": summary},
            implementation=done,
        )

    def close(self, change_id: str, *, actor: str, at: datetime) -> ChangeRequest:
        actor = _actor(actor)
        change = self.get(change_id)
        require_transition(change.state, ChangeState.CLOSED)
        if change.state is ChangeState.IMPLEMENTED and not _succeeded(change):
            linked = any(
                link.change_id == change.id and link.kind is IncidentLinkKind.FAILED_CHANGE
                for link in self._links
            )
            if not linked:
                self._audit(
                    actor=actor,
                    action="close_refused",
                    subject=change.id,
                    at=at,
                    detail={"reasons": ["failed change has no failed_change incident"]},
                )
                raise CloseBlocked("failed change has no failed_change incident")
        return self._store(
            change,
            ChangeState.CLOSED,
            actor=actor,
            action="close",
            at=at,
            detail={},
        )

    def open_incident(
        self,
        *,
        incident_id: str,
        title: str,
        severity: str,
        actor: str,
        at: datetime,
    ) -> Incident:
        actor = _actor(actor)
        incident_id = _token(incident_id, "incident id")
        if incident_id in self._incidents:
            raise ValidationError(f"incident {incident_id} already exists")
        title = _text(title, "title")
        severity = check_severity(severity)
        incident = Incident(
            id=incident_id,
            title=title,
            severity=severity,
            opened_at=ensure_utc(at, "at"),
        )
        self._incidents[incident.id] = incident
        self._audit(
            actor=actor,
            action="incident",
            subject=incident.id,
            at=at,
            detail={"title": title, "severity": severity},
        )
        return incident

    def link_incident(
        self,
        *,
        change_id: str,
        incident_id: str,
        kind: IncidentLinkKind,
        note: str,
        actor: str,
        at: datetime,
    ) -> IncidentLink:
        actor = _actor(actor)
        if not isinstance(kind, IncidentLinkKind):
            raise ValidationError("kind must be a known incident link")
        if not isinstance(note, str):
            raise ValidationError("note must be a string")
        self.get(change_id)
        if incident_id not in self._incidents:
            raise NotFound(f"unknown incident {incident_id}")
        if any(
            link.change_id == change_id and link.incident_id == incident_id and link.kind is kind
            for link in self._links
        ):
            raise ValidationError(f"{incident_id} is already linked to {change_id} as {kind.value}")
        link = IncidentLink(
            incident_id=incident_id,
            change_id=change_id,
            kind=kind,
            note=note,
            at=ensure_utc(at, "at"),
            actor=actor,
        )
        self._links.append(link)
        self._audit(
            actor=actor,
            action="link",
            subject=change_id,
            at=at,
            detail={"incident": incident_id, "kind": kind.value, "note": note},
        )
        return link

    def _move(
        self,
        change_id: str,
        target: ChangeState,
        *,
        actor: str,
        action: str,
        at: datetime,
    ) -> ChangeRequest:
        actor = _actor(actor)
        change = self.get(change_id)
        require_transition(change.state, target)
        return self._store(change, target, actor=actor, action=action, at=at, detail={})

    def _store(
        self,
        change: ChangeRequest,
        target: ChangeState,
        *,
        actor: str,
        action: str,
        at: datetime,
        detail: dict[str, object],
        **fields: object,
    ) -> ChangeRequest:
        updated = replace(change, state=target, **fields)
        self._changes[change.id] = updated
        self._audit(actor=actor, action=action, subject=change.id, detail=detail, at=at)
        return updated

    def _audit(
        self,
        *,
        actor: str,
        action: str,
        subject: str,
        detail: dict[str, object],
        at: datetime,
    ) -> None:
        self.audit.append(actor=actor, action=action, subject=subject, detail=detail, at=at)

    def _ci_ids(self, ci_ids: Sequence[str]) -> tuple[str, ...]:
        if isinstance(ci_ids, str) or not ci_ids:
            raise ValidationError("a change needs at least one configuration item")
        cleaned = tuple(ci_ids)
        if any(not isinstance(ci_id, str) for ci_id in cleaned):
            raise ValidationError("configuration item ids must be strings")
        if len(set(cleaned)) != len(cleaned):
            raise ValidationError("duplicate configuration item on the change")
        for ci_id in cleaned:
            self.cmdb.require(ci_id)
        return cleaned


def _checked_freeze(cmdb: Cmdb, freeze: FreezeWindow) -> FreezeWindow:
    if not freeze.id or not freeze.name:
        raise ValidationError("a freeze window needs an id and a name")
    start = ensure_utc(freeze.start, f"{freeze.id} start")
    end = ensure_utc(freeze.end, f"{freeze.id} end")
    if end <= start:
        raise ValidationError(f"{freeze.id} end must be after its start")
    for ci_id in freeze.ci_ids:
        cmdb.require(ci_id)
    return replace(freeze, start=start, end=end)


def _blocking_for(change_id: str, conflicts: Sequence[Conflict]) -> tuple[Conflict, ...]:
    return tuple(item for item in conflicts if item.blocking and change_id in item.change_ids)


def _succeeded(change: ChangeRequest) -> bool:
    return change.implementation is not None and change.implementation.success


def _actor(actor: str) -> str:
    if not isinstance(actor, str) or not actor.strip():
        raise ValidationError("actor is required")
    return actor.strip()


def _token(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or any(char.isspace() for char in value):
        raise ValidationError(f"{field} must be a non-empty id")
    return value


def _text(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field} is required")
    return value.strip()


def _waiver(conflict_exception: str | None) -> str | None:
    if conflict_exception is None:
        return None
    if not isinstance(conflict_exception, str) or not conflict_exception.strip():
        raise ValidationError("conflict exception cannot be blank")
    return conflict_exception.strip()
