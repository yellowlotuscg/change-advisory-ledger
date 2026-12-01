"""Build a CMDB and reject edges that point at nothing."""

from collections.abc import Sequence

from change_advisory_ledger.errors import ValidationError
from change_advisory_ledger.models import Cmdb, ConfigurationItem, Dependency


def build_cmdb(
    items: Sequence[ConfigurationItem],
    dependencies: Sequence[Dependency],
) -> Cmdb:
    seen: set[str] = set()
    for item in items:
        if not all((item.id, item.name, item.ci_type, item.environment, item.owner)):
            raise ValidationError(
                f"{item.id or '(blank)'} needs an id, name, type, environment, and owner"
            )
        if item.id in seen:
            raise ValidationError(f"duplicate configuration item {item.id}")
        seen.add(item.id)

    edges: set[tuple[str, str]] = set()
    for dep in dependencies:
        if dep.upstream_id not in seen:
            raise ValidationError(f"unknown configuration item {dep.upstream_id}")
        if dep.downstream_id not in seen:
            raise ValidationError(f"unknown configuration item {dep.downstream_id}")
        if dep.upstream_id == dep.downstream_id:
            raise ValidationError(f"{dep.upstream_id} cannot depend on itself")
        key = (dep.upstream_id, dep.downstream_id)
        if key in edges:
            raise ValidationError(f"duplicate dependency {dep.upstream_id} -> {dep.downstream_id}")
        edges.add(key)

    return Cmdb(items=tuple(items), dependencies=tuple(dependencies))
