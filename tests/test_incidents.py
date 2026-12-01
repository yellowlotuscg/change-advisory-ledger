"""Failed changes need an incident before they can close. Reviews are a different link."""

from datetime import UTC, datetime

import pytest

from change_advisory_ledger.errors import CloseBlocked, NotFound, ValidationError
from change_advisory_ledger.models import ChangeState, ChangeType, IncidentLinkKind
from tests.conftest import cab_approve, open_change

WHEN = datetime(2026, 11, 18, 2, 40, tzinfo=UTC)
LATER = datetime(2026, 11, 18, 3, 10, tzinfo=UTC)


def _scheduled(ledger, change_id="CHG-1", **kwargs) -> None:
    open_change(ledger, change_id, **kwargs)
    cab_approve(
        ledger,
        change_id,
        change_type=kwargs.get("change_type", ChangeType.NORMAL),
        requester=kwargs.get("requester", "r.patel"),
    )
    ledger.schedule(change_id, actor="m.cho", at=WHEN)


def test_failed_change_cannot_close_without_a_failed_change_link(ledger):
    _scheduled(ledger, ci_ids=("ci-stg",), title="Migrate staging")
    ledger.implement(
        "CHG-1",
        actor="r.patel",
        success=False,
        summary="Migration 018 failed the checksum. Schema rolled back.",
        at=WHEN,
    )
    assert ledger.get("CHG-1").state is ChangeState.IMPLEMENTED

    with pytest.raises(CloseBlocked, match="failed_change"):
        ledger.close("CHG-1", actor="m.cho", at=LATER)
    assert ledger.get("CHG-1").state is ChangeState.IMPLEMENTED
    assert ledger.audit.events[-1].action == "close_refused"

    ledger.open_incident(
        incident_id="INC-914",
        title="Staging migration 018 rolled back",
        severity="sev3",
        actor="r.patel",
        at=LATER,
    )
    ledger.link_incident(
        change_id="CHG-1",
        incident_id="INC-914",
        kind=IncidentLinkKind.POST_IMPLEMENTATION_REVIEW,
        note="Review notes are not the failure record.",
        actor="m.cho",
        at=LATER,
    )
    with pytest.raises(CloseBlocked):
        ledger.close("CHG-1", actor="m.cho", at=LATER)

    ledger.link_incident(
        change_id="CHG-1",
        incident_id="INC-914",
        kind=IncidentLinkKind.FAILED_CHANGE,
        note="Checksum failed. No prod impact; staging only.",
        actor="r.patel",
        at=LATER,
    )
    ledger.close("CHG-1", actor="m.cho", at=LATER)
    assert ledger.get("CHG-1").state is ChangeState.CLOSED


def test_successful_change_closes_without_an_incident(ledger):
    _scheduled(ledger, change_type=ChangeType.STANDARD, ci_ids=("ci-mail",), requester="d.okoye")
    ledger.implement(
        "CHG-1",
        actor="d.okoye",
        success=True,
        summary="Certificate installed.",
        at=WHEN,
    )
    ledger.close("CHG-1", actor="m.cho", at=LATER)
    assert ledger.get("CHG-1").state is ChangeState.CLOSED
    assert ledger.links() == ()


def test_review_and_prompted_by_links(ledger):
    ledger.open_incident(
        incident_id="INC-901",
        title="Scan against the edge firewall",
        severity="sev2",
        actor="d.okoye",
        at=WHEN,
    )
    _scheduled(
        ledger,
        change_type=ChangeType.EMERGENCY,
        requester="d.okoye",
        ci_ids=("ci-fw",),
        title="Block scanning subnet",
    )
    ledger.link_incident(
        change_id="CHG-1",
        incident_id="INC-901",
        kind=IncidentLinkKind.PROMPTED_BY,
        note="Opened from the scanning incident.",
        actor="d.okoye",
        at=WHEN,
    )
    ledger.implement(
        "CHG-1",
        actor="d.okoye",
        success=True,
        summary="203.0.113.0/24 dropped.",
        at=LATER,
    )
    ledger.open_incident(
        incident_id="INC-902",
        title="Review of the firewall block",
        severity="sev4",
        actor="m.cho",
        at=LATER,
    )
    ledger.link_incident(
        change_id="CHG-1",
        incident_id="INC-902",
        kind=IncidentLinkKind.POST_IMPLEMENTATION_REVIEW,
        note="Rule still in place. No collateral blocks.",
        actor="m.cho",
        at=LATER,
    )
    kinds = {link.kind for link in ledger.links()}
    assert kinds == {
        IncidentLinkKind.PROMPTED_BY,
        IncidentLinkKind.POST_IMPLEMENTATION_REVIEW,
    }


def test_duplicate_link_and_unknown_ids(ledger):
    _scheduled(ledger)
    ledger.open_incident(
        incident_id="INC-1",
        title="Review",
        severity="sev4",
        actor="m.cho",
        at=WHEN,
    )
    ledger.link_incident(
        change_id="CHG-1",
        incident_id="INC-1",
        kind=IncidentLinkKind.POST_IMPLEMENTATION_REVIEW,
        note="ok",
        actor="m.cho",
        at=WHEN,
    )
    with pytest.raises(ValidationError, match="already linked"):
        ledger.link_incident(
            change_id="CHG-1",
            incident_id="INC-1",
            kind=IncidentLinkKind.POST_IMPLEMENTATION_REVIEW,
            note="again",
            actor="m.cho",
            at=WHEN,
        )
    with pytest.raises(NotFound):
        ledger.link_incident(
            change_id="CHG-missing",
            incident_id="INC-1",
            kind=IncidentLinkKind.FAILED_CHANGE,
            note="nope",
            actor="m.cho",
            at=WHEN,
        )


def test_severity_must_be_a_known_value(ledger):
    with pytest.raises(ValidationError, match="severity"):
        ledger.open_incident(
            incident_id="INC-1",
            title="Review",
            severity="high",
            actor="m.cho",
            at=WHEN,
        )
