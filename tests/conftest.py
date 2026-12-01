"""Shared fixtures. Times are fixed so the audit hashes stay repeatable."""

from datetime import UTC, datetime

import pytest

from change_advisory_ledger.cmdb import build_cmdb
from change_advisory_ledger.ledger import Ledger
from change_advisory_ledger.models import (
    ChangeType,
    ConfigurationItem,
    Decision,
    Dependency,
    FreezeWindow,
)

T0 = datetime(2026, 11, 10, 15, 0, tzinfo=UTC)
WINDOW_START = datetime(2026, 11, 18, 1, 0, tzinfo=UTC)
WINDOW_END = datetime(2026, 11, 18, 3, 0, tzinfo=UTC)


def ts(day: int, hour: int, minute: int = 0, month: int = 11) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


@pytest.fixture
def cmdb():
    items = (
        ConfigurationItem("ci-db", "core-db-01", "database", "prod", "l.nguyen"),
        ConfigurationItem("ci-app", "core-banking", "application", "prod", "l.nguyen"),
        ConfigurationItem("ci-mid", "payments-middleware", "application", "prod", "a.berg"),
        ConfigurationItem("ci-pay", "payments-switch", "application", "prod", "a.berg"),
        ConfigurationItem("ci-mail", "mail-gateway", "application", "prod", "d.okoye"),
        ConfigurationItem("ci-fw", "edge-fw-01", "network", "prod", "d.okoye"),
        ConfigurationItem("ci-stg", "core-banking-staging", "application", "staging", "l.nguyen"),
    )
    dependencies = (
        Dependency("ci-db", "ci-app"),
        Dependency("ci-db", "ci-mid"),
        Dependency("ci-mid", "ci-pay"),
    )
    return build_cmdb(items, dependencies)


@pytest.fixture
def year_end_freeze():
    return FreezeWindow(
        id="freeze-year-end",
        name="year-end change freeze",
        start=datetime(2026, 12, 15, tzinfo=UTC),
        end=datetime(2027, 1, 4, tzinfo=UTC),
        environments=frozenset({"prod"}),
        ci_ids=frozenset(),
    )


@pytest.fixture
def ledger(cmdb):
    return Ledger(cmdb)


def open_change(
    ledger: Ledger,
    change_id: str = "CHG-1",
    *,
    change_type: ChangeType = ChangeType.NORMAL,
    requester: str = "r.patel",
    ci_ids: tuple[str, ...] = ("ci-db",),
    start: datetime = WINDOW_START,
    end: datetime = WINDOW_END,
    title: str = "Patch core-db-01",
    at: datetime = T0,
) -> None:
    ledger.open_change(
        change_id=change_id,
        title=title,
        change_type=change_type,
        requester=requester,
        summary="Vendor patch. Backout is the previous image.",
        ci_ids=ci_ids,
        window_start=start,
        window_end=end,
        actor=requester,
        at=at,
    )


def cab_approve(
    ledger: Ledger,
    change_id: str = "CHG-1",
    *,
    change_type: ChangeType = ChangeType.NORMAL,
    requester: str = "r.patel",
    at: datetime | None = None,
) -> None:
    """Walk submit -> review -> votes -> approved. Voters are not the requester."""
    moment = at or ts(11, 13)
    ledger.submit(change_id, actor=requester, at=moment)
    review_at = ts(moment.day, moment.hour, min(moment.minute + 1, 59))
    ledger.start_review(change_id, actor="m.cho", at=review_at)
    if change_type is ChangeType.NORMAL:
        ledger.record_decision(
            change_id,
            actor="m.cho",
            decision=Decision.APPROVE,
            comment="Backout is real.",
            at=ts(12, 13, 5),
        )
        ledger.record_decision(
            change_id,
            actor="l.nguyen",
            decision=Decision.APPROVE,
            at=ts(12, 16, 40),
        )
        ledger.approve(change_id, actor="m.cho", at=ts(12, 16, 45))
        return
    approver = "s.ibrahim" if change_type is ChangeType.EMERGENCY else "m.cho"
    ledger.record_decision(
        change_id,
        actor=approver,
        decision=Decision.APPROVE,
        at=ts(12, 13, 5),
    )
    ledger.approve(change_id, actor="m.cho", at=ts(12, 13, 10))
