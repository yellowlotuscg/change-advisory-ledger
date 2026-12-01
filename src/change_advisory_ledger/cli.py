"""`cal` prints conflicts and the audit trail for one dataset."""

import argparse
import sys
from pathlib import Path

from change_advisory_ledger.conflicts import describe_conflict
from change_advisory_ledger.errors import LedgerError
from change_advisory_ledger.load import Dataset, load_dataset
from change_advisory_ledger.models import Conflict


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cal",
        description="Replay a change dataset, then print conflicts and the audit trail.",
    )
    parser.add_argument("dataset", help="path to a YAML or JSON dataset")
    args = parser.parse_args(argv)
    path = Path(args.dataset)
    try:
        dataset = load_dataset(path)
    except (OSError, LedgerError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    sys.stdout.write(format_report(path, dataset))
    if dataset.ledger.audit.verify():
        return 2
    conflicts = dataset.ledger.conflicts()
    if any(item.blocking and not _waived(item, dataset) for item in conflicts):
        return 1
    return 0


def console_main() -> None:
    raise SystemExit(main())


def format_report(path: Path, dataset: Dataset) -> str:
    ledger = dataset.ledger
    problems = ledger.audit.verify()
    chain = "chain ok" if not problems else "chain broken"
    lines = [
        dataset.name,
        f"file: {path}",
        (
            f"changes: {len(ledger.changes())}   "
            f"incidents: {len(ledger.incidents())}   "
            f"links: {len(ledger.links())}"
        ),
        f"audit: {len(ledger.audit.events)} events, {chain}",
        "",
        "changes",
    ]
    for change in sorted(ledger.changes(), key=lambda item: item.id):
        failed = ""
        if change.implementation is not None and not change.implementation.success:
            failed = "  [failed]"
        lines.append(
            f"  {change.id}  {change.state.value:<11}  {change.change_type.value:<9}  "
            f"{change.title}{failed}"
        )

    lines.extend(["", "conflicts"])
    found = ledger.conflicts()
    if not found:
        lines.append("  none")
    for conflict in found:
        lines.append(f"  {describe_conflict(conflict)}")
        waivers = _waiver_lines(conflict, dataset)
        if waivers:
            lines.extend(waivers)
        elif conflict.blocking:
            lines.append("    blocking")
        else:
            lines.append("    not blocking")

    if problems:
        lines.extend(["", "audit problems"])
        lines.extend(f"  {problem}" for problem in problems)

    lines.extend(["", "audit"])
    for event in ledger.audit.events:
        lines.append(
            f"  {event.sequence:3d}  {event.at}  {event.actor:<10}  "
            f"{event.action:<22}  {event.subject}"
        )
    lines.append("")
    return "\n".join(lines)


def _waived(conflict: Conflict, dataset: Dataset) -> bool:
    return bool(_waiver_lines(conflict, dataset))


def _waiver_lines(conflict: Conflict, dataset: Dataset) -> list[str]:
    lines: list[str] = []
    for change_id in conflict.change_ids:
        change = dataset.ledger.get(change_id)
        if change.conflict_exception:
            lines.append(f"    waived on {change_id}: {change.conflict_exception}")
    return lines
