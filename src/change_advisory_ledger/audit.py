"""Append-only SHA-256 chain.

`verify` catches a changed event, a removed event, or a broken link. It does
not catch someone rewriting the whole chain and recomputing every hash. There
is no signature and no outside anchor.
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from change_advisory_ledger.errors import ValidationError
from change_advisory_ledger.times import stamp

GENESIS_HASH = "0" * 64


def event_hash(
    *,
    sequence: int,
    at: str,
    actor: str,
    action: str,
    subject: str,
    detail: Mapping[str, object],
    previous_hash: str,
) -> str:
    payload = {
        "sequence": sequence,
        "at": at,
        "actor": actor,
        "action": action,
        "subject": subject,
        "detail": dict(detail),
        "previous_hash": previous_hash,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _canonical_detail(detail: Mapping[str, object]) -> str:
    try:
        encoded = json.dumps(detail, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    except TypeError as exc:
        raise ValidationError("audit detail must be JSON") from exc
    loaded = json.loads(encoded)
    if not isinstance(loaded, dict):
        raise ValidationError("audit detail must be a JSON object")
    return encoded


@dataclass(frozen=True, slots=True)
class AuditEvent:
    sequence: int
    at: str
    actor: str
    action: str
    subject: str
    detail_json: str
    previous_hash: str
    event_hash: str

    @property
    def detail(self) -> dict[str, object]:
        loaded = json.loads(self.detail_json)
        if not isinstance(loaded, dict):
            return {}
        return loaded


class AuditLog:
    def __init__(self) -> None:
        self._events: list[AuditEvent] = []

    @property
    def events(self) -> tuple[AuditEvent, ...]:
        return tuple(self._events)

    def append(
        self,
        *,
        actor: str,
        action: str,
        subject: str,
        detail: Mapping[str, object],
        at: datetime,
    ) -> AuditEvent:
        detail_json = _canonical_detail(detail)
        previous = self._events[-1].event_hash if self._events else GENESIS_HASH
        sequence = len(self._events) + 1
        stamped = stamp(at)
        digest = event_hash(
            sequence=sequence,
            at=stamped,
            actor=actor,
            action=action,
            subject=subject,
            detail=json.loads(detail_json),
            previous_hash=previous,
        )
        event = AuditEvent(
            sequence=sequence,
            at=stamped,
            actor=actor,
            action=action,
            subject=subject,
            detail_json=detail_json,
            previous_hash=previous,
            event_hash=digest,
        )
        self._events.append(event)
        return event

    def verify(self) -> tuple[str, ...]:
        problems: list[str] = []
        previous = GENESIS_HASH
        for index, event in enumerate(self._events, start=1):
            if event.sequence != index:
                problems.append(f"event {index}: sequence is {event.sequence}, expected {index}")
            if event.previous_hash != previous:
                problems.append(f"event {index}: previous hash does not match the prior event")
            expected = _recomputed_hash(event)
            if expected is None or event.event_hash != expected:
                problems.append(f"event {index}: stored hash does not match contents")
            previous = event.event_hash
        return tuple(problems)


def _recomputed_hash(event: AuditEvent) -> str | None:
    try:
        detail = json.loads(event.detail_json)
    except json.JSONDecodeError:
        return None
    if not isinstance(detail, dict):
        return None
    return event_hash(
        sequence=event.sequence,
        at=event.at,
        actor=event.actor,
        action=event.action,
        subject=event.subject,
        detail=detail,
        previous_hash=event.previous_hash,
    )
