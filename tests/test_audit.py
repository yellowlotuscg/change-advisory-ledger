"""Append-only hash chain. verify() catches an edit that does not rebuild the chain."""

from dataclasses import replace
from datetime import UTC, datetime

from change_advisory_ledger.audit import GENESIS_HASH, AuditLog, event_hash
from tests.conftest import cab_approve, open_change

T0 = datetime(2026, 11, 10, 15, 0, tzinfo=UTC)
T1 = datetime(2026, 11, 10, 15, 10, tzinfo=UTC)
T2 = datetime(2026, 11, 10, 15, 20, tzinfo=UTC)


def _log() -> AuditLog:
    log = AuditLog()
    log.append(actor="r.patel", action="open", subject="CHG-1", detail={"title": "patch"}, at=T0)
    log.append(actor="r.patel", action="submit", subject="CHG-1", detail={}, at=T1)
    log.append(actor="m.cho", action="review", subject="CHG-1", detail={}, at=T2)
    return log


def test_chain_links_and_verifies():
    log = _log()
    events = log.events
    assert events[0].sequence == 1
    assert events[0].previous_hash == GENESIS_HASH
    assert events[1].previous_hash == events[0].event_hash
    assert events[2].previous_hash == events[1].event_hash
    assert log.verify() == ()


def test_hash_is_the_published_formula():
    log = _log()
    event = log.events[0]
    assert event.event_hash == event_hash(
        sequence=event.sequence,
        at=event.at,
        actor=event.actor,
        action=event.action,
        subject=event.subject,
        detail=event.detail,
        previous_hash=event.previous_hash,
    )


def test_same_inputs_same_hash():
    first = _log().events[0].event_hash
    second = _log().events[0].event_hash
    assert first == second


def test_rewritten_detail_fails_verification():
    log = _log()
    forged = replace(log.events[0], detail_json='{"title":"quietly rewritten"}')
    log._events[0] = forged
    problems = log.verify()
    assert any("hash" in problem for problem in problems)
    assert any("CHG-1" in problem or "event 1" in problem for problem in problems)


def test_deleted_event_breaks_the_link():
    log = _log()
    del log._events[1]
    problems = log.verify()
    assert problems


def test_events_tuple_is_not_the_live_list():
    log = _log()
    snapshot = log.events
    log.append(actor="m.cho", action="approve", subject="CHG-1", detail={}, at=T2)
    assert len(snapshot) == 3
    assert len(log.events) == 4


def test_ledger_trail_verifies_after_a_real_change(ledger):
    open_change(ledger)
    cab_approve(ledger)
    actions = [event.action for event in ledger.audit.events]
    assert actions == ["open", "submit", "review", "vote", "vote", "approve"]
    assert ledger.audit.verify() == ()
