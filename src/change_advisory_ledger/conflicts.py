"""Overlap checks.

Windows are half-open: a change that starts when another ends is a handoff,
not a conflict.

A dependency conflict means one change's CI is upstream or downstream of the
other's, including through a middle tier. Two applications that only share a
database do not conflict with each other. Drafts and rejections are ignored,
including a rejection that was later closed. A change that was implemented
and then closed still counts, so the overlap stays on the record.
"""

from collections import deque
from collections.abc import Sequence
from datetime import datetime
from typing import assert_never

from change_advisory_ledger.models import (
    ChangeRequest,
    ChangeState,
    ChangeType,
    Cmdb,
    Conflict,
    ConflictKind,
    FreezeWindow,
)

# Draft hasn't been submitted. A rejected change, including one later closed,
# never ran. Implemented and closed changes still count: the overlap happened.
_OCCUPYING = frozenset(
    {
        ChangeState.SUBMITTED,
        ChangeState.CAB_REVIEW,
        ChangeState.APPROVED,
        ChangeState.SCHEDULED,
        ChangeState.IMPLEMENTED,
        ChangeState.CLOSED,
    }
)


def find_conflicts(
    changes: Sequence[ChangeRequest],
    cmdb: Cmdb,
    freezes: Sequence[FreezeWindow],
    *,
    emergency_overrides_freeze: bool = True,
) -> tuple[Conflict, ...]:
    occupying = sorted(
        (
            change
            for change in changes
            if change.state in _OCCUPYING and change.rejection_reason is None
        ),
        key=lambda change: change.id,
    )
    found: list[Conflict] = []
    for index, left in enumerate(occupying):
        for right in occupying[index + 1 :]:
            pair = _pair_conflict(left, right, cmdb)
            if pair is not None:
                found.append(pair)
    for change in occupying:
        found.extend(
            _freeze_conflicts(
                change,
                cmdb,
                freezes,
                emergency_overrides_freeze=emergency_overrides_freeze,
            )
        )
    kind_order = {
        ConflictKind.SAME_CI: 0,
        ConflictKind.DEPENDENCY: 1,
        ConflictKind.FREEZE: 2,
    }
    found.sort(key=lambda item: (kind_order[item.kind], item.change_ids, item.freeze_id or ""))
    return tuple(found)


def describe_conflict(conflict: Conflict) -> str:
    joined = " ".join(conflict.change_ids)
    match conflict.kind:
        case ConflictKind.SAME_CI:
            return f"same CI  {joined}  on {', '.join(conflict.ci_ids)}"
        case ConflictKind.DEPENDENCY:
            return f"dependency  {joined}  {conflict.note}"
        case ConflictKind.FREEZE:
            return f"freeze  {joined}  {conflict.freeze_id}  {conflict.note}"
        case _ as unreachable:
            assert_never(unreachable)


def _windows_overlap(
    a_start: datetime,
    a_end: datetime,
    b_start: datetime,
    b_end: datetime,
) -> bool:
    # Half-open [start, end). Touching at the boundary is not an overlap.
    return a_start < b_end and b_start < a_end


def _pair_conflict(left: ChangeRequest, right: ChangeRequest, cmdb: Cmdb) -> Conflict | None:
    overlaps = _windows_overlap(
        left.window_start,
        left.window_end,
        right.window_start,
        right.window_end,
    )
    if not overlaps:
        return None
    shared = tuple(sorted(set(left.ci_ids) & set(right.ci_ids)))
    change_ids = (left.id, right.id)
    if shared:
        return Conflict(
            kind=ConflictKind.SAME_CI,
            change_ids=change_ids,
            ci_ids=shared,
            blocking=True,
        )
    note = _dependency_note(left.ci_ids, right.ci_ids, cmdb)
    if note is None:
        return None
    return Conflict(
        kind=ConflictKind.DEPENDENCY,
        change_ids=change_ids,
        ci_ids=(),
        blocking=True,
        note=note,
    )


def _freeze_conflicts(
    change: ChangeRequest,
    cmdb: Cmdb,
    freezes: Sequence[FreezeWindow],
    *,
    emergency_overrides_freeze: bool,
) -> list[Conflict]:
    found: list[Conflict] = []
    for freeze in freezes:
        if not _windows_overlap(change.window_start, change.window_end, freeze.start, freeze.end):
            continue
        matched = tuple(ci_id for ci_id in change.ci_ids if _freeze_covers(freeze, cmdb, ci_id))
        if not matched:
            continue
        blocking = not (emergency_overrides_freeze and change.change_type is ChangeType.EMERGENCY)
        found.append(
            Conflict(
                kind=ConflictKind.FREEZE,
                change_ids=(change.id,),
                ci_ids=matched,
                blocking=blocking,
                freeze_id=freeze.id,
                note=freeze.name,
            )
        )
    return found


def _freeze_covers(freeze: FreezeWindow, cmdb: Cmdb, ci_id: str) -> bool:
    item = cmdb.require(ci_id)
    if freeze.environments and item.environment not in freeze.environments:
        return False
    if freeze.ci_ids and ci_id not in freeze.ci_ids:
        return False
    return True


def _dependency_note(
    left_ids: Sequence[str],
    right_ids: Sequence[str],
    cmdb: Cmdb,
) -> str | None:
    """Shortest upstream/downstream path, if one change's CI sits on the other's chain."""
    down: dict[str, set[str]] = {}
    up: dict[str, set[str]] = {}
    for dep in cmdb.dependencies:
        down.setdefault(dep.upstream_id, set()).add(dep.downstream_id)
        up.setdefault(dep.downstream_id, set()).add(dep.upstream_id)

    goals = set(right_ids)
    best: tuple[int, str] | None = None
    for start in left_ids:
        if start in goals:
            continue
        for graph, direction in ((down, "down"), (up, "up")):
            path = _shortest(start, goals, graph)
            if path is None:
                continue
            note = _path_note(path, direction)
            if best is None or len(path) < best[0]:
                best = (len(path), note)
    if best is None:
        return None
    return best[1]


def _shortest(start: str, goals: set[str], graph: dict[str, set[str]]) -> list[str] | None:
    previous: dict[str, str | None] = {start: None}
    queue: deque[str] = deque([start])
    while queue:
        node = queue.popleft()
        for nxt in sorted(graph.get(node, ())):
            if nxt in previous:
                continue
            previous[nxt] = node
            if nxt in goals:
                path = [nxt]
                while previous[path[-1]] is not None:
                    parent = previous[path[-1]]
                    assert parent is not None
                    path.append(parent)
                path.reverse()
                return path
            queue.append(nxt)
    return None


def _path_note(path: list[str], direction: str) -> str:
    if direction == "down":
        upstream, downstream, middle = path[0], path[-1], path[1:-1]
    elif direction == "up":
        downstream, upstream, middle = path[0], path[-1], path[1:-1]
    else:
        raise ValueError(direction)
    text = f"{downstream} depends on {upstream}"
    if middle:
        text += f" (via {', '.join(middle)})"
    return text
