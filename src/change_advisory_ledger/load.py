"""Replay a YAML or JSON dataset through the ledger.

The file is a script of actions, not a dump of current state. That way the
audit log is produced by the same methods a caller would use.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import assert_never

import yaml

from change_advisory_ledger.cmdb import build_cmdb
from change_advisory_ledger.errors import LedgerError, ValidationError
from change_advisory_ledger.ledger import Ledger
from change_advisory_ledger.models import (
    ChangeType,
    ConfigurationItem,
    Decision,
    Dependency,
    FreezeWindow,
    IncidentLinkKind,
)
from change_advisory_ledger.times import parse_time

_TOP_LEVEL = {"name", "configuration_items", "dependencies", "freeze_windows", "actions"}


class ActionOp(Enum):
    OPEN = "open"
    SUBMIT = "submit"
    REVIEW = "review"
    VOTE = "vote"
    APPROVE = "approve"
    REJECT = "reject"
    SCHEDULE = "schedule"
    IMPLEMENT = "implement"
    CLOSE = "close"
    INCIDENT = "incident"
    LINK = "link"


@dataclass(frozen=True, slots=True)
class Dataset:
    name: str
    ledger: Ledger


def load_dataset(path: Path) -> Dataset:
    raw = _read(path)
    extra = set(raw) - _TOP_LEVEL
    if extra:
        raise ValidationError(f"unknown field {sorted(extra)[0]}")

    name = raw.get("name", "change dataset")
    if not isinstance(name, str) or not name.strip():
        raise ValidationError("name must be a string")

    ledger = Ledger(_cmdb(raw), _freezes(raw))
    actions = raw.get("actions", [])
    if not isinstance(actions, list):
        raise ValidationError("actions must be a list")
    for index, action in enumerate(actions, start=1):
        _apply(ledger, action, index)
    return Dataset(name=name.strip(), ledger=ledger)


def _read(path: Path) -> dict[str, object]:
    text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    try:
        if suffix == ".json":
            loaded = json.loads(text)
        elif suffix in {".yaml", ".yml"}:
            loaded = yaml.safe_load(text)
        else:
            raise ValidationError(f"unsupported file type {suffix or '(none)'}")
    except json.JSONDecodeError as exc:
        raise ValidationError(f"could not parse JSON: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ValidationError(f"could not parse YAML: {exc}") from exc
    if not isinstance(loaded, dict):
        raise ValidationError("dataset must be an object")
    return loaded


def _apply(ledger: Ledger, action: object, index: int) -> None:
    if not isinstance(action, Mapping):
        raise ValidationError(f"action {index} is not an object")
    raw_op = action.get("op")
    if not isinstance(raw_op, str):
        raise ValidationError(f"action {index} is missing op")
    try:
        op = ActionOp(raw_op)
    except ValueError:
        raise ValidationError(f"action {index}: unknown action {raw_op!r}") from None
    try:
        _run(ledger, op, action)
    except LedgerError as exc:
        raise ValidationError(f"action {index} ({raw_op}): {exc}") from exc


def _run(ledger: Ledger, op: ActionOp, action: Mapping[str, object]) -> None:
    _reject_unknown(op, action)
    match op:
        case ActionOp.OPEN:
            ledger.open_change(
                change_id=_str(action, "id"),
                title=_str(action, "title"),
                change_type=_as_enum(ChangeType, action.get("type"), "type"),
                requester=_str(action, "requester"),
                summary=_str(action, "summary"),
                ci_ids=_str_list(action.get("cis"), "cis"),
                window_start=parse_time(action.get("window_start"), "window_start"),
                window_end=parse_time(action.get("window_end"), "window_end"),
                actor=_str(action, "actor"),
                at=parse_time(action.get("at"), "at"),
            )
        case ActionOp.SUBMIT:
            ledger.submit(_str(action, "id"), actor=_str(action, "actor"), at=_at(action))
        case ActionOp.REVIEW:
            ledger.start_review(_str(action, "id"), actor=_str(action, "actor"), at=_at(action))
        case ActionOp.VOTE:
            comment = action.get("comment", "")
            if not isinstance(comment, str):
                raise ValidationError("comment must be a string")
            ledger.record_decision(
                _str(action, "id"),
                actor=_str(action, "actor"),
                decision=_as_enum(Decision, action.get("decision"), "decision"),
                comment=comment,
                at=_at(action),
            )
        case ActionOp.APPROVE:
            ledger.approve(_str(action, "id"), actor=_str(action, "actor"), at=_at(action))
        case ActionOp.REJECT:
            ledger.reject(
                _str(action, "id"),
                actor=_str(action, "actor"),
                reason=_str(action, "reason"),
                at=_at(action),
            )
        case ActionOp.SCHEDULE:
            waiver = action.get("conflict_exception")
            if waiver is not None and not isinstance(waiver, str):
                raise ValidationError("conflict_exception must be a string")
            ledger.schedule(
                _str(action, "id"),
                actor=_str(action, "actor"),
                at=_at(action),
                conflict_exception=waiver if isinstance(waiver, str) else None,
            )
        case ActionOp.IMPLEMENT:
            success = action.get("success")
            if not isinstance(success, bool):
                raise ValidationError("success must be true or false")
            ledger.implement(
                _str(action, "id"),
                actor=_str(action, "actor"),
                success=success,
                summary=_str(action, "summary"),
                at=_at(action),
            )
        case ActionOp.CLOSE:
            ledger.close(_str(action, "id"), actor=_str(action, "actor"), at=_at(action))
        case ActionOp.INCIDENT:
            ledger.open_incident(
                incident_id=_str(action, "id"),
                title=_str(action, "title"),
                severity=_str(action, "severity"),
                actor=_str(action, "actor"),
                at=_at(action),
            )
        case ActionOp.LINK:
            note = action.get("note", "")
            if not isinstance(note, str):
                raise ValidationError("note must be a string")
            ledger.link_incident(
                change_id=_str(action, "change"),
                incident_id=_str(action, "incident"),
                kind=_as_enum(IncidentLinkKind, action.get("kind"), "kind"),
                note=note,
                actor=_str(action, "actor"),
                at=_at(action),
            )
        case _ as unreachable:
            assert_never(unreachable)


_FIELDS: dict[ActionOp, frozenset[str]] = {
    ActionOp.OPEN: frozenset(
        {
            "op",
            "id",
            "title",
            "type",
            "requester",
            "summary",
            "cis",
            "window_start",
            "window_end",
            "actor",
            "at",
        }
    ),
    ActionOp.SUBMIT: frozenset({"op", "id", "actor", "at"}),
    ActionOp.REVIEW: frozenset({"op", "id", "actor", "at"}),
    ActionOp.VOTE: frozenset({"op", "id", "actor", "decision", "comment", "at"}),
    ActionOp.APPROVE: frozenset({"op", "id", "actor", "at"}),
    ActionOp.REJECT: frozenset({"op", "id", "actor", "reason", "at"}),
    ActionOp.SCHEDULE: frozenset({"op", "id", "actor", "at", "conflict_exception"}),
    ActionOp.IMPLEMENT: frozenset({"op", "id", "actor", "success", "summary", "at"}),
    ActionOp.CLOSE: frozenset({"op", "id", "actor", "at"}),
    ActionOp.INCIDENT: frozenset({"op", "id", "title", "severity", "actor", "at"}),
    ActionOp.LINK: frozenset({"op", "change", "incident", "kind", "note", "actor", "at"}),
}


def _reject_unknown(op: ActionOp, action: Mapping[str, object]) -> None:
    unknown = set(action) - _FIELDS[op]
    if unknown:
        name = sorted(unknown)[0]
        raise ValidationError(f"unknown field {name}")


def _cmdb(raw: Mapping[str, object]):
    items_raw = raw.get("configuration_items")
    if not isinstance(items_raw, list) or not items_raw:
        raise ValidationError("configuration_items must be a non-empty list")
    items = tuple(_item(entry) for entry in items_raw)
    deps_raw = raw.get("dependencies", [])
    if not isinstance(deps_raw, list):
        raise ValidationError("dependencies must be a list")
    deps = tuple(_dependency(entry) for entry in deps_raw)
    return build_cmdb(items, deps)


def _item(entry: object) -> ConfigurationItem:
    body = _object(entry, "configuration item")
    return ConfigurationItem(
        id=_str(body, "id"),
        name=_str(body, "name"),
        ci_type=_str(body, "ci_type"),
        environment=_str(body, "environment"),
        owner=_str(body, "owner"),
    )


def _dependency(entry: object) -> Dependency:
    body = _object(entry, "dependency")
    unknown = set(body) - {"upstream", "downstream"}
    if unknown:
        raise ValidationError(f"unknown field {sorted(unknown)[0]}")
    return Dependency(upstream_id=_str(body, "upstream"), downstream_id=_str(body, "downstream"))


def _freezes(raw: Mapping[str, object]) -> tuple[FreezeWindow, ...]:
    listed = raw.get("freeze_windows", [])
    if not isinstance(listed, list):
        raise ValidationError("freeze_windows must be a list")
    return tuple(_freeze(entry) for entry in listed)


def _freeze(entry: object) -> FreezeWindow:
    body = _object(entry, "freeze window")
    allowed = {"id", "name", "start", "end", "environments", "ci_ids"}
    unknown = set(body) - allowed
    if unknown:
        raise ValidationError(f"unknown field {sorted(unknown)[0]}")
    environments = body.get("environments", [])
    ci_ids = body.get("ci_ids", [])
    return FreezeWindow(
        id=_str(body, "id"),
        name=_str(body, "name"),
        start=parse_time(body.get("start"), "start"),
        end=parse_time(body.get("end"), "end"),
        environments=frozenset(_str_list(environments, "environments")),
        ci_ids=frozenset(_str_list(ci_ids, "ci_ids")),
    )


def _at(action: Mapping[str, object]):
    return parse_time(action.get("at"), "at")


def _object(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValidationError(f"{label} must be an object")
    return value


def _str(body: Mapping[str, object], key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{key} is required")
    return value.strip()


def _str_list(value: object, field: str) -> list[str]:
    items_are_text = isinstance(value, list) and all(
        isinstance(item, str) and item.strip() for item in value
    )
    if not items_are_text:
        raise ValidationError(f"{field} must be a list of strings")
    return [item.strip() for item in value]


def _as_enum(enum_cls: type[Enum], value: object, field: str):
    if isinstance(value, enum_cls):
        return value
    if not isinstance(value, str):
        raise ValidationError(f"{field} is invalid")
    try:
        return enum_cls(value)
    except ValueError:
        raise ValidationError(f"{field} is invalid") from None
