from __future__ import annotations

from datetime import datetime
from typing import Any
from sqlmodel import Session, select

from app import crud
from app.i18n import translate
from app.models import (
    BackupRecord,
    BackupSchedule,
    BackupTemplate,
    Device,
    DeviceGroup,
)
from app.scheduler import resolve_schedule_device_ids
from app.services import task_state_service
from app.services.backup_error_service import localize_backup_error_message


# Resource graphs have no natural run boundary, so choose the representation
# from an estimated node/edge budget instead of a device-count switch. The
# aggregate node is still part of the graph and can be expanded into the same
# force layout by scope.
GRAPH_RESOURCE_NODE_BUDGET = 260
GRAPH_RESOURCE_EDGE_BUDGET = 900
GRAPH_RESOURCE_DETAIL_NODE_BUDGET = 520
GRAPH_RESOURCE_DETAIL_EDGE_BUDGET = 1800
GRAPH_RESOURCE_MIN_REAL_DEVICES = 24
GRAPH_RESOURCE_MAX_REAL_DEVICES = 128
GRAPH_MAX_ERROR_LENGTH = 240
GRAPH_FAILURE_STATUSES = {"failed", "partial_failed", "cancelled", "aborted", "revoked", "error"}
GRAPH_FAILURE_NODE_STATUSES = GRAPH_FAILURE_STATUSES | {"offline"}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _node(
    node_id: str,
    node_type: str,
    label: str,
    *,
    status: str | None = None,
    href: str | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": node_type,
        "label": label,
        "status": status or "neutral",
        "href": href,
        "meta": meta or {},
    }


def _edge(
    source: str,
    target: str,
    edge_type: str,
    *,
    label: str = "",
    status: str | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": f"{edge_type}:{source}:{target}",
        "source": source,
        "target": target,
        "type": edge_type,
        "label": label,
        "status": status or "neutral",
        "meta": meta or {},
    }


def _device_visibility(device: Device, allowed_group_ids: list[int] | None) -> bool:
    if allowed_group_ids is None:
        return True
    allowed = set(int(item) for item in allowed_group_ids)
    group_id = int(device.group_id or 0)
    return group_id in allowed or (group_id == 0 and (-1 in allowed or 0 in allowed))


def _status_for_device(device: Device) -> str:
    if device.reachability_status is True:
        return "online"
    if device.reachability_status is False:
        return "offline"
    return "unknown"


def _parse_target_tokens(schedule: BackupSchedule) -> list[str]:
    return [token.strip() for token in (schedule.targets or "").splitlines() if token.strip()]


def _group_target_id(
    value: str,
    *,
    group_by_id: dict[int, DeviceGroup],
    group_by_name: dict[str, DeviceGroup],
) -> int | None:
    normalized = (value or "").strip()
    if normalized.isdigit():
        group_id = int(normalized)
        return group_id if group_id in group_by_id else None
    group = group_by_name.get(normalized.lower())
    return int(group.id) if group and group.id else None


def _add_node(nodes: dict[str, dict[str, Any]], value: dict[str, Any]) -> None:
    nodes.setdefault(str(value["id"]), value)


def _add_edge(edges: dict[str, dict[str, Any]], value: dict[str, Any]) -> None:
    edges.setdefault(str(value["id"]), value)


def _status_summary(status: str | None, *, locale: str) -> str:
    return task_state_service.get_backup_record_status_label(status, locale)


def _is_failure_status(status: str | None) -> bool:
    return str(status or "").strip().lower() in GRAPH_FAILURE_STATUSES


def _group_root_id(device: Device, *, group_by_id: dict[int, DeviceGroup]) -> int | None:
    """Resolve a device to its highest known group without trusting user input."""
    group_id = int(device.group_id or 0)
    if not group_id or group_id not in group_by_id:
        return None
    seen: set[int] = set()
    current_id = group_id
    while current_id not in seen:
        seen.add(current_id)
        group = group_by_id.get(current_id)
        if not group or not group.parent_id or int(group.parent_id) not in group_by_id:
            return current_id
        current_id = int(group.parent_id)
    return current_id


def _aggregate_status(
    *,
    total: int,
    success_count: int,
    failure_count: int,
    offline_count: int,
) -> str:
    if failure_count:
        return "failed"
    if offline_count:
        return "offline"
    if total and success_count == total:
        return "succeeded"
    return "neutral"


def _backup_node_label(
    record: BackupRecord,
    *,
    locale: str,
    latest: bool = False,
) -> str:
    """Give backup nodes a compact, time-based label."""
    key = "graph.node.latest_backup" if latest else "graph.node.backup_record"
    kind = translate(locale, key)
    timestamp = record.finished_at or record.started_at
    if not timestamp:
        return kind
    return f"{kind} · {timestamp.strftime('%m-%d %H:%M')}"


def _build_shared_context(
    session: Session,
    *,
    allowed_group_ids: list[int] | None,
    can_devices: bool,
    can_groups: bool,
    can_templates: bool,
    can_backups: bool,
    can_schedules: bool,
    locale: str,
) -> dict[str, Any]:
    groups = crud.list_groups(session)
    group_by_id = {int(group.id): group for group in groups if group.id}
    group_by_name = {str(group.name).strip().lower(): group for group in groups if group.id and group.name}
    visible_groups = [
        group
        for group in groups
        if group.id and (allowed_group_ids is None or int(group.id) in set(allowed_group_ids))
    ]

    devices = crud.list_devices(session) if can_devices else []
    visible_devices = [
        device
        for device in devices
        if device.id and _device_visibility(device, allowed_group_ids)
    ]
    device_by_id = {int(device.id): device for device in visible_devices if device.id}

    templates = crud.list_templates(session) if can_templates else []
    template_by_id = {int(template.id): template for template in templates if template.id}

    schedules = crud.list_schedules(session) if can_schedules else []

    return {
        "groups": visible_groups if can_groups else [],
        "group_by_id": group_by_id,
        "group_by_name": group_by_name,
        "devices": visible_devices,
        "device_by_id": device_by_id,
        "device_by_host": {
            str(device.host).strip(): int(device.id)
            for device in visible_devices
            if device.id and device.host
        },
        "template_by_id": template_by_id,
        "schedules": schedules,
        "allowed_group_ids": allowed_group_ids,
        "can_devices": can_devices,
        "can_groups": can_groups,
        "can_templates": can_templates,
        "can_backups": can_backups,
        "can_schedules": can_schedules,
        "locale": locale,
    }


def _device_in_group_scope(
    device: Device,
    *,
    group_id: int,
    group_by_id: dict[int, DeviceGroup],
) -> bool:
    """Return whether a device belongs to a group or one of its descendants."""
    current_id = int(device.group_id or 0)
    target_id = int(group_id or 0)
    if target_id == 0:
        return current_id == 0
    seen: set[int] = set()
    while current_id and current_id not in seen:
        if current_id == target_id:
            return True
        seen.add(current_id)
        group = group_by_id.get(current_id)
        if not group or not group.parent_id:
            break
        current_id = int(group.parent_id)
    return False


def _resource_bucket(
    device: Device,
    *,
    context: dict[str, Any],
) -> tuple[str, str, str, int | None, str | None]:
    """Return the stable bucket used by the resource overview graph."""
    locale = str(context["locale"] or "zh-CN")
    group_by_id: dict[int, DeviceGroup] = context["group_by_id"]
    visible_group_ids = {int(group.id) for group in context["groups"] if group.id}
    root_group_id = _group_root_id(device, group_by_id=group_by_id)
    if context["can_groups"] and root_group_id in visible_group_ids:
        group = group_by_id[root_group_id]
        return ("group", str(root_group_id), group.name, root_group_id, None)

    platform = (device.platform or "").strip()
    if platform:
        return ("platform", platform.lower(), platform, None, platform)
    return (
        "scope",
        "unassigned",
        translate(locale, "graph.scope.unassigned_devices"),
        0,
        None,
    )


def _resource_device_matches_query(device: Device, query: str) -> bool:
    normalized_query = str(query or "").strip().lower()
    if not normalized_query:
        return False
    haystack = " ".join(
        str(value or "").lower()
        for value in (
            device.name,
            device.host,
            device.platform,
            device.id,
        )
    )
    return normalized_query in haystack


def _resource_graph_estimate(
    context: dict[str, Any],
    devices: list[Device],
    *,
    detail: bool = False,
) -> tuple[int, int]:
    """Estimate the unaggregated resource graph cost before building it."""
    device_count = len(devices)
    group_count = len(context["groups"])
    schedule_count = len(context["schedules"]) if context["can_schedules"] else 0
    template_count = (
        min(len(context["template_by_id"]), 64)
        if context["can_templates"]
        else 0
    )
    per_device_nodes = 1 + (1 if context["can_backups"] else 0)
    per_device_edges = 2 + (1 if context["can_backups"] else 0)
    estimated_nodes = group_count + schedule_count + template_count + per_device_nodes * device_count
    estimated_edges = (
        max(0, group_count - 1)
        + schedule_count * 2
        + per_device_edges * device_count
    )
    return estimated_nodes, estimated_edges


def _resource_graph_requires_overview(
    context: dict[str, Any],
    devices: list[Device],
    *,
    detail: bool = False,
) -> bool:
    estimated_nodes, estimated_edges = _resource_graph_estimate(
        context,
        devices,
        detail=detail,
    )
    node_budget = GRAPH_RESOURCE_DETAIL_NODE_BUDGET if detail else GRAPH_RESOURCE_NODE_BUDGET
    edge_budget = GRAPH_RESOURCE_DETAIL_EDGE_BUDGET if detail else GRAPH_RESOURCE_EDGE_BUDGET
    return (
        estimated_nodes > node_budget
        or estimated_edges > edge_budget
    )


def _resource_real_device_budget(
    context: dict[str, Any],
    devices: list[Device],
    *,
    detail: bool = False,
) -> int:
    """Reserve room for graph structure before keeping real device nodes."""
    bucket_keys = {
        _resource_bucket(device, context=context)[:2]
        for device in devices
    }
    fixed_nodes = (
        len(context["groups"])
        + (len(context["schedules"]) if context["can_schedules"] else 0)
        + (min(len(context["template_by_id"]), 64) if context["can_templates"] else 0)
        + len(bucket_keys)
    )
    node_budget = GRAPH_RESOURCE_DETAIL_NODE_BUDGET if detail else GRAPH_RESOURCE_NODE_BUDGET
    available = node_budget - fixed_nodes
    return max(
        GRAPH_RESOURCE_MIN_REAL_DEVICES,
        min(GRAPH_RESOURCE_MAX_REAL_DEVICES, available),
    )


def _build_resource_overview_graph(
    context: dict[str, Any],
    *,
    query: str = "",
    detail: bool = False,
) -> dict[str, Any]:
    """Build the large resource graph directly at overview granularity.

    This path deliberately avoids constructing the full device/backup graph and
    then collapsing it. It only keeps anomaly/search-match devices as real
    nodes; healthy devices are represented by aggregate nodes from the start.
    """
    session: Session = context["session"]
    locale = str(context["locale"] or "zh-CN")
    groups: list[DeviceGroup] = context["groups"]
    devices: list[Device] = context["devices"]
    device_by_id: dict[int, Device] = context["device_by_id"]
    device_by_host: dict[str, int] = context["device_by_host"]
    group_by_id: dict[int, DeviceGroup] = context["group_by_id"]
    group_by_name: dict[str, DeviceGroup] = context["group_by_name"]
    template_by_id: dict[int, BackupTemplate] = context["template_by_id"]
    schedules: list[BackupSchedule] = context["schedules"]
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[str, dict[str, Any]] = {}

    for group in groups:
        group_id = int(group.id)
        _add_node(
            nodes,
            _node(
                f"group:{group_id}",
                "group",
                group.name,
                href=f"/groups?group_id={group_id}#group-{group_id}",
                meta={
                    "id": group_id,
                    "parent_id": int(group.parent_id) if group.parent_id else None,
                    "path": group.path,
                    "depth": int(group.depth or 0),
                },
            ),
        )
        if group.parent_id and f"group:{int(group.parent_id)}" in nodes:
            _add_edge(
                edges,
                _edge(
                    f"group:{int(group.parent_id)}",
                    f"group:{group_id}",
                    "contains",
                    label=translate(locale, "graph.edge.contains"),
                ),
            )

    latest_by_device: dict[int, BackupRecord] = {}
    if context["can_backups"] and device_by_id:
        for record in crud.get_latest_backups_per_device(session):
            device_id = int(record.device_id or 0)
            if device_id in device_by_id:
                latest_by_device[device_id] = record

    anomaly_ids = {
        device_id
        for device_id, device in device_by_id.items()
        if _status_for_device(device) == "offline"
    }
    anomaly_ids.update(
        device_id
        for device_id, record in latest_by_device.items()
        if _is_failure_status(record.status)
    )
    search_match_ids = {
        device_id
        for device_id, device in device_by_id.items()
        if _resource_device_matches_query(device, query)
    }
    priority_ids = anomaly_ids | search_match_ids
    real_device_budget = _resource_real_device_budget(context, devices, detail=detail)
    kept_ids = set(
        sorted(
            priority_ids,
            key=lambda device_id: (
                0 if device_id in search_match_ids else 1,
                str(device_by_id[device_id].name or "").lower(),
            ),
        )[:real_device_budget]
    )
    hidden_ids = set(device_by_id) - kept_ids

    buckets: dict[tuple[str, str], dict[str, Any]] = {}
    cluster_by_device: dict[int, str] = {}
    cluster_template_counts: dict[tuple[str, int], int] = {}
    for device_id in sorted(hidden_ids):
        device = device_by_id[device_id]
        bucket_type, bucket_key, bucket_label, group_id, platform = _resource_bucket(
            device,
            context=context,
        )
        bucket = buckets.setdefault(
            (bucket_type, bucket_key),
            {
                "type": bucket_type,
                "key": bucket_key,
                "label": bucket_label,
                "group_id": group_id,
                "platform": platform,
                "device_ids": [],
            },
        )
        bucket["device_ids"].append(device_id)

    for bucket in buckets.values():
        device_ids = bucket["device_ids"]
        cluster_id = f"cluster:resource:{bucket['type']}:{bucket['key']}"
        for device_id in device_ids:
            cluster_by_device[device_id] = cluster_id
            template_id = device_by_id[device_id].default_template_id
            if template_id and int(template_id) in template_by_id:
                key = (cluster_id, int(template_id))
                cluster_template_counts[key] = cluster_template_counts.get(key, 0) + 1

        bucket_records = [latest_by_device[device_id] for device_id in device_ids if device_id in latest_by_device]
        failure_count = sum(
            1
            for device_id in device_ids
            if _status_for_device(device_by_id[device_id]) == "offline"
            or _is_failure_status(latest_by_device.get(device_id).status if device_id in latest_by_device else None)
        )
        offline_count = sum(
            1 for device_id in device_ids if _status_for_device(device_by_id[device_id]) == "offline"
        )
        success_count = sum(
            1
            for record in bucket_records
            if str(record.status or "").lower() in {"succeeded", "success", "completed"}
        )
        group_id = bucket["group_id"]
        _add_node(
            nodes,
            _node(
                cluster_id,
                "cluster",
                f"{bucket['label']} · {len(device_ids)}",
                status=_aggregate_status(
                    total=len(device_ids),
                    success_count=success_count,
                    failure_count=failure_count,
                    offline_count=offline_count,
                ),
                href=f"/groups?group_id={group_id}" if group_id else "/devices",
                meta={
                    "resource_scope": True,
                    "aggregate_kind": bucket["type"],
                    "group_id": group_id,
                    "platform": bucket["platform"],
                    "total_devices": len(device_ids),
                    "success_count": success_count,
                    "fail_count": failure_count,
                    "offline_count": offline_count,
                    "anomaly_count": sum(1 for device_id in device_ids if device_id in anomaly_ids),
                    "backup_count": len(bucket_records),
                },
            ),
        )
        if group_id and f"group:{group_id}" in nodes:
            _add_edge(
                edges,
                _edge(
                    f"group:{group_id}",
                    cluster_id,
                    "aggregates",
                    label=translate(locale, "graph.edge.aggregates"),
                ),
            )

    template_ids: set[int] = set()
    for device_id in sorted(kept_ids):
        device = device_by_id[device_id]
        group_id = int(device.group_id or 0)
        _add_node(
            nodes,
            _node(
                f"device:{device_id}",
                "device",
                device.name,
                status=_status_for_device(device),
                href=f"/devices/{device_id}",
                meta={
                    "id": device_id,
                    "host": device.host,
                    "port": int(device.port or 0),
                    "platform": device.platform,
                    "login_method": device.login_method,
                    "group_id": group_id or None,
                    "reachability_error": device.reachability_error or "",
                },
            ),
        )
        if group_id and f"group:{group_id}" in nodes:
            _add_edge(
                edges,
                _edge(
                    f"group:{group_id}",
                    f"device:{device_id}",
                    "contains",
                    label=translate(locale, "graph.edge.contains"),
                ),
            )
        if device.default_template_id and int(device.default_template_id) in template_by_id:
            template_id = int(device.default_template_id)
            template_ids.add(template_id)
            _add_edge(
                edges,
                _edge(
                    f"device:{device_id}",
                    f"template:{template_id}",
                    "default_template",
                    label=translate(locale, "graph.edge.default_template"),
                ),
            )

    for (cluster_id, template_id), _count in cluster_template_counts.items():
        template_ids.add(template_id)
        _add_edge(
            edges,
            _edge(
                cluster_id,
                f"template:{template_id}",
                "default_template",
                label=translate(locale, "graph.edge.default_template"),
                meta={"aggregated": True, "record_count": _count},
            ),
        )

    for template_id in sorted(template_ids):
        template = template_by_id.get(template_id)
        if not template:
            continue
        _add_node(
            nodes,
            _node(
                f"template:{template_id}",
                "template",
                template.name,
                href=f"/templates?edit={template_id}",
                meta={"id": template_id, "platform": template.platform},
            ),
        )

    for device_id in sorted(kept_ids):
        record = latest_by_device.get(device_id)
        if not record or not record.id:
            continue
        record_id = str(record.id)
        status = str(record.status or "unknown")
        error_message = localize_backup_error_message(
            record.error_message,
            record.failure_type,
            locale=locale,
        )
        _add_node(
            nodes,
            _node(
                f"backup:{record_id}",
                "backup",
                _backup_node_label(record, locale=locale, latest=True),
                status=status,
                href=f"/backups?device_id={device_id}&backup_id={record_id}",
                meta={
                    "id": record_id,
                    "device_id": device_id,
                    "device_name": device_by_id[device_id].name,
                    "status": status,
                    "status_label": _status_summary(status, locale=locale),
                    "started_at": _iso(record.started_at),
                    "finished_at": _iso(record.finished_at),
                    "success": bool(record.success),
                    "failure_type": record.failure_type or "",
                    "error_message": error_message[:GRAPH_MAX_ERROR_LENGTH],
                    "duration_seconds": record.duration_seconds,
                },
            ),
        )
        _add_edge(
            edges,
            _edge(
                f"device:{device_id}",
                f"backup:{record_id}",
                "produces_backup",
                label=translate(locale, "graph.edge.produces_backup"),
                status=status,
            ),
        )
        if context["can_templates"] and record.template_id and int(record.template_id) in template_by_id:
            template_id = int(record.template_id)
            template_ids.add(template_id)
            _add_edge(
                edges,
                _edge(
                    f"backup:{record_id}",
                    f"template:{template_id}",
                    "uses_template",
                    label=translate(locale, "graph.edge.actual_template"),
                ),
            )

    # A latest backup can reference a template different from the device
    # default. Add those nodes after backup processing so the edge never points
    # to a missing template in the fast overview payload.
    for template_id in sorted(template_ids):
        template = template_by_id.get(template_id)
        if not template:
            continue
        _add_node(
            nodes,
            _node(
                f"template:{template_id}",
                "template",
                template.name,
                href=f"/templates?edit={template_id}",
                meta={"id": template_id, "platform": template.platform},
            ),
        )

    if context["can_schedules"]:
        visible_schedule_device_ids = set(device_by_id)

        def target_node_for_device(device_id: int) -> str | None:
            if device_id not in device_by_id:
                return None
            if device_id in kept_ids:
                return f"device:{device_id}"
            return cluster_by_device.get(device_id)

        for schedule in schedules:
            if not schedule.id:
                continue
            schedule_id = int(schedule.id)
            target_ids: set[str] = set()
            visible_target_tokens: list[str] = []
            for token in _parse_target_tokens(schedule):
                lower = token.lower()
                target_id: str | None = None
                if lower == "all":
                    if visible_schedule_device_ids:
                        target_id = "scope:all"
                        _add_node(
                            nodes,
                            _node(
                                target_id,
                                "scope",
                                translate(locale, "graph.scope.all_devices"),
                                meta={
                                    "scope": "all",
                                    "visible_device_count": len(visible_schedule_device_ids),
                                },
                            ),
                        )
                elif lower.startswith("group:"):
                    group_id = _group_target_id(
                        token.split(":", 1)[1],
                        group_by_id=group_by_id,
                        group_by_name=group_by_name,
                    )
                    if group_id and f"group:{group_id}" in nodes:
                        target_id = f"group:{group_id}"
                elif lower.startswith("device:"):
                    value = token.split(":", 1)[1].strip()
                    if value.isdigit():
                        target_id = target_node_for_device(int(value))
                elif lower.startswith("host:"):
                    value = token.split(":", 1)[1].strip()
                    device_id = device_by_host.get(value)
                    if device_id is not None:
                        target_id = target_node_for_device(device_id)
                elif lower.startswith("platform:"):
                    platform = token.split(":", 1)[1].strip()
                    if platform and any(
                        (device.platform or "").strip() == platform
                        for device in devices
                        if int(device.id or 0) in visible_schedule_device_ids
                    ):
                        target_id = f"platform:{platform.lower()}"
                        _add_node(
                            nodes,
                            _node(
                                target_id,
                                "platform",
                                platform,
                                meta={"platform": platform},
                            ),
                        )
                elif token.isdigit():
                    target_id = target_node_for_device(int(token))
                if target_id:
                    target_ids.add(target_id)
                    visible_target_tokens.append(token)
                    _add_edge(
                        edges,
                        _edge(
                            f"schedule:{schedule_id}",
                            target_id,
                            "targets",
                            label=translate(locale, "graph.edge.targets"),
                        ),
                    )

            _add_node(
                nodes,
                _node(
                    f"schedule:{schedule_id}",
                    "schedule",
                    schedule.name,
                    status="enabled" if schedule.enabled else "disabled",
                    href=f"/schedules?edit={schedule_id}",
                    meta={
                        "id": schedule_id,
                        "crontab": schedule.crontab,
                        "enabled": bool(schedule.enabled),
                        "targets": "\n".join(visible_target_tokens),
                        "visible_target_count": len(target_ids),
                    },
                ),
            )

    failure_node_count = sum(
        1 for node in nodes.values() if node.get("status") in GRAPH_FAILURE_NODE_STATUSES
    )
    estimated_nodes, estimated_edges = _resource_graph_estimate(
        context,
        devices,
        detail=detail,
    )
    node_budget = GRAPH_RESOURCE_DETAIL_NODE_BUDGET if detail else GRAPH_RESOURCE_NODE_BUDGET
    edge_budget = GRAPH_RESOURCE_DETAIL_EDGE_BUDGET if detail else GRAPH_RESOURCE_EDGE_BUDGET
    return {
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
        "summary": {
            "groups": len(groups),
            "devices": len(devices),
            "total_devices": len(devices),
            "displayed_devices": len(kept_ids),
            "aggregated_devices": len(hidden_ids),
            "anomaly_devices": len(anomaly_ids),
            "templates": len([node for node in nodes.values() if node["type"] == "template"]),
            "schedules": len([node for node in nodes.values() if node["type"] == "schedule"]),
            "backups": len(latest_by_device),
            "failures": failure_node_count,
            "offline_devices": sum(
                1 for device in devices if _status_for_device(device) == "offline"
            ),
        },
        "meta": {
            "mode": "resource",
            "truncated": False,
            "aggregated": True,
            "aggregated_device_count": len(hidden_ids),
            "displayed_anomaly_device_count": len(kept_ids & anomaly_ids),
            "node_budget": node_budget,
            "edge_budget": edge_budget,
            "estimated_nodes": estimated_nodes,
            "estimated_edges": estimated_edges,
            "real_device_budget": real_device_budget,
            "resource_scope": True,
            "fast_overview": True,
            "search_matches": len(search_match_ids),
            "message": translate(locale, "graph.mode.resource.description"),
        },
    }


def _collapse_resource_graph(
    payload: dict[str, Any],
    *,
    context: dict[str, Any],
    device_by_id: dict[int, Device],
    locale: str,
    query: str = "",
) -> dict[str, Any]:
    """Collapse the resource overview without changing its force-graph semantics.

    Devices with an anomaly or a search match remain real device nodes. Healthy
    devices become aggregate nodes, and their original relations are rewired to
    those nodes. This keeps the overview useful while preserving the exact same
    resource graph when a scope is expanded.
    """
    raw_nodes = list(payload.get("nodes") or [])
    raw_edges = list(payload.get("edges") or [])
    device_nodes = {
        int(str(node["id"]).split(":", 1)[1]): node
        for node in raw_nodes
        if node.get("type") == "device" and str(node.get("id", "")).startswith("device:")
    }
    if not device_nodes:
        return payload

    normalized_query = str(query or "").strip().lower()
    anomaly_ids = {
        device_id
        for device_id, node in device_nodes.items()
        if node.get("status") in GRAPH_FAILURE_NODE_STATUSES
    }
    backup_by_device: dict[int, list[dict[str, Any]]] = {}
    for node in raw_nodes:
        if node.get("type") != "backup":
            continue
        device_id = node.get("meta", {}).get("device_id")
        if device_id is None:
            continue
        backup_by_device.setdefault(int(device_id), []).append(node)
        if _is_failure_status(node.get("status")):
            anomaly_ids.add(int(device_id))

    search_match_ids: set[int] = set()
    if normalized_query:
        for device_id, node in device_nodes.items():
            device = device_by_id.get(device_id)
            haystack = " ".join(
                str(value or "")
                for value in (
                    node.get("label"),
                    device.host if device else "",
                    device.platform if device else "",
                    device_id,
                )
            ).lower()
            if normalized_query in haystack:
                search_match_ids.add(device_id)

    priority_ids = anomaly_ids | search_match_ids
    real_device_budget = _resource_real_device_budget(context, list(device_by_id.values()))
    ordered_priority_ids = sorted(
        priority_ids,
        key=lambda device_id: (
            0 if device_id in search_match_ids else 1,
            str(device_nodes[device_id].get("label") or "").lower(),
        ),
    )
    kept_ids = set(ordered_priority_ids[:real_device_budget])
    hidden_ids = set(device_nodes) - kept_ids
    if not hidden_ids:
        return payload

    buckets: dict[tuple[str, str], dict[str, Any]] = {}
    cluster_by_device: dict[int, str] = {}
    for device_id in sorted(hidden_ids):
        device = device_by_id.get(device_id)
        if not device:
            continue
        bucket_type, bucket_key, bucket_label, group_id, platform = _resource_bucket(
            device,
            context=context,
        )
        bucket = buckets.setdefault(
            (bucket_type, bucket_key),
            {
                "type": bucket_type,
                "key": bucket_key,
                "label": bucket_label,
                "group_id": group_id,
                "platform": platform,
                "device_ids": [],
            },
        )
        bucket["device_ids"].append(device_id)

    collapsed_nodes: dict[str, dict[str, Any]] = {}
    removed_backup_ids = {
        str(node["id"])
        for node in raw_nodes
        if node.get("type") == "backup"
        and int(node.get("meta", {}).get("device_id") or 0) in hidden_ids
    }
    for node in raw_nodes:
        node_id = str(node.get("id", ""))
        if node_id in hidden_ids or node_id in {f"device:{device_id}" for device_id in hidden_ids}:
            continue
        if node_id in removed_backup_ids:
            continue
        collapsed_nodes[node_id] = node

    for bucket in buckets.values():
        device_ids = bucket["device_ids"]
        backup_nodes = [
            backup
            for device_id in device_ids
            for backup in backup_by_device.get(device_id, [])
        ]
        failure_count = sum(
            1
            for device_id in device_ids
            if device_nodes[device_id].get("status") in GRAPH_FAILURE_NODE_STATUSES
        )
        failure_count += sum(
            1 for backup in backup_nodes if _is_failure_status(backup.get("status"))
        )
        offline_count = sum(
            1
            for device_id in device_ids
            if device_nodes[device_id].get("status") == "offline"
        )
        success_count = sum(
            1
            for backup in backup_nodes
            if str(backup.get("status") or "").lower() in {"succeeded", "success", "completed"}
        )
        cluster_id = f"cluster:resource:{bucket['type']}:{bucket['key']}"
        for device_id in device_ids:
            cluster_by_device[device_id] = cluster_id
        group_id = bucket["group_id"]
        href = f"/groups?group_id={group_id}" if group_id else "/devices"
        collapsed_nodes[cluster_id] = _node(
            cluster_id,
            "cluster",
            f"{bucket['label']} · {len(device_ids)}",
            status=_aggregate_status(
                total=len(device_ids),
                success_count=success_count,
                failure_count=failure_count,
                offline_count=offline_count,
            ),
            href=href,
            meta={
                "resource_scope": True,
                "aggregate_kind": bucket["type"],
                "group_id": group_id,
                "platform": bucket["platform"],
                "total_devices": len(device_ids),
                "success_count": success_count,
                "fail_count": failure_count,
                "offline_count": offline_count,
                "anomaly_count": failure_count,
                "backup_count": len(backup_nodes),
            },
        )

    collapsed_edges: dict[str, dict[str, Any]] = {}
    for edge in raw_edges:
        source = str(edge.get("source", ""))
        target = str(edge.get("target", ""))
        source_device_id = int(source.split(":", 1)[1]) if source.startswith("device:") else None
        target_device_id = int(target.split(":", 1)[1]) if target.startswith("device:") else None
        if source_device_id in hidden_ids:
            source = cluster_by_device.get(source_device_id, "")
        if target_device_id in hidden_ids:
            target = cluster_by_device.get(target_device_id, "")
        if not source or not target or source == target:
            continue
        if source in removed_backup_ids or target in removed_backup_ids:
            continue

        edge_type = str(edge.get("type") or "")
        if edge_type == "contains" and target_device_id in hidden_ids:
            edge_type = "aggregates"
            label = translate(locale, "graph.edge.aggregates")
        elif edge_type in {"default_template", "uses_template"} and source_device_id in hidden_ids:
            edge_type = "uses_template"
            label = translate(locale, "graph.edge.actual_template")
        else:
            label = edge.get("label", "")
        _add_edge(
            collapsed_edges,
            _edge(
                source,
                target,
                edge_type,
                label=label,
                status=edge.get("status"),
                meta={**(edge.get("meta") or {}), "aggregated": True},
            ),
        )

    summary = dict(payload.get("summary") or {})
    total_devices = len(device_nodes)
    summary.update(
        {
            "devices": total_devices,
            "total_devices": total_devices,
            "displayed_devices": len(kept_ids),
            "aggregated_devices": len(hidden_ids),
            "anomaly_devices": len(anomaly_ids),
            "offline_devices": sum(
                1 for device_id in device_nodes if device_nodes[device_id].get("status") == "offline"
            ),
        }
    )
    meta = dict(payload.get("meta") or {})
    estimated_nodes, estimated_edges = _resource_graph_estimate(
        context,
        list(device_by_id.values()),
    )
    meta.update(
        {
            "aggregated": True,
            "aggregated_device_count": len(hidden_ids),
            "displayed_anomaly_device_count": len(kept_ids & anomaly_ids),
            "node_budget": GRAPH_RESOURCE_NODE_BUDGET,
            "edge_budget": GRAPH_RESOURCE_EDGE_BUDGET,
            "estimated_nodes": estimated_nodes,
            "estimated_edges": estimated_edges,
            "real_device_budget": real_device_budget,
            "resource_scope": True,
            "search_matches": len(search_match_ids),
        }
    )
    return {
        **payload,
        "nodes": list(collapsed_nodes.values()),
        "edges": list(collapsed_edges.values()),
        "summary": summary,
        "meta": meta,
    }


def _build_resource_graph(
    context: dict[str, Any],
    *,
    focus_group_id: int | None = None,
    focus_platform: str | None = None,
    detail: bool = False,
    query: str = "",
) -> dict[str, Any]:
    session: Session = context["session"]
    locale = str(context["locale"] or "zh-CN")
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[str, dict[str, Any]] = {}

    groups: list[DeviceGroup] = context["groups"]
    all_devices: list[Device] = context["devices"]
    template_by_id: dict[int, BackupTemplate] = context["template_by_id"]
    group_by_id: dict[int, DeviceGroup] = context["group_by_id"]
    group_by_name: dict[str, DeviceGroup] = context["group_by_name"]
    devices = [
        device
        for device in all_devices
        if (
            focus_group_id is None
            or _device_in_group_scope(
                device,
                group_id=int(focus_group_id),
                group_by_id=group_by_id,
            )
        )
        and (
            not focus_platform
            or (device.platform or "").strip().lower() == str(focus_platform).strip().lower()
        )
    ]
    device_by_id = {int(device.id): device for device in devices if device.id}
    device_by_host = {
        str(device.host).strip(): int(device.id)
        for device in devices
        if device.id and device.host
    }
    schedules: list[BackupSchedule] = context["schedules"]

    if _resource_graph_requires_overview(context, devices, detail=detail):
        overview_context = {
            **context,
            "devices": devices,
            "device_by_id": device_by_id,
            "device_by_host": device_by_host,
        }
        return _build_resource_overview_graph(
            overview_context,
            query=query,
            detail=detail,
        )

    for group in groups:
        group_id = int(group.id)
        _add_node(
            nodes,
            _node(
                f"group:{group_id}",
                "group",
                group.name,
                href=f"/groups?group_id={group_id}#group-{group_id}",
                meta={
                    "id": group_id,
                    "parent_id": int(group.parent_id) if group.parent_id else None,
                    "path": group.path,
                    "depth": int(group.depth or 0),
                },
            ),
        )
        if group.parent_id and f"group:{int(group.parent_id)}" in nodes:
            _add_edge(
                edges,
                _edge(
                    f"group:{int(group.parent_id)}",
                    f"group:{group_id}",
                    "contains",
                    label=translate(locale, "graph.edge.contains"),
                ),
            )

    template_ids: set[int] = set()
    for device in devices:
        device_id = int(device.id)
        group_id = int(device.group_id or 0)
        _add_node(
            nodes,
            _node(
                f"device:{device_id}",
                "device",
                device.name,
                status=_status_for_device(device),
                href=f"/devices/{device_id}",
                meta={
                    "id": device_id,
                    "host": device.host,
                    "port": int(device.port or 0),
                    "platform": device.platform,
                    "login_method": device.login_method,
                    "group_id": group_id or None,
                    "reachability_error": device.reachability_error or "",
                },
            ),
        )
        if group_id and f"group:{group_id}" in nodes:
            _add_edge(
                edges,
                _edge(
                    f"group:{group_id}",
                    f"device:{device_id}",
                    "contains",
                    label=translate(locale, "graph.edge.contains"),
                ),
            )
        if device.default_template_id:
            template_ids.add(int(device.default_template_id))
            if int(device.default_template_id) in template_by_id:
                _add_edge(
                    edges,
                    _edge(
                        f"device:{device_id}",
                        f"template:{int(device.default_template_id)}",
                        "default_template",
                        label=translate(locale, "graph.edge.default_template"),
                    ),
                )

    for template_id in sorted(template_ids):
        template = template_by_id.get(template_id)
        if not template:
            continue
        _add_node(
            nodes,
            _node(
                f"template:{template_id}",
                "template",
                template.name,
                href=f"/templates?edit={template_id}",
                meta={"id": template_id, "platform": template.platform},
            ),
        )

    if context["can_schedules"]:
        for schedule in schedules:
            if not schedule.id:
                continue
            schedule_id = int(schedule.id)
            visible_schedule_device_ids = (
                set(
                    resolve_schedule_device_ids(
                        session,
                        schedule=schedule,
                        allowed_group_ids=context["allowed_group_ids"],
                    )
                ) & set(device_by_id)
                if context["can_devices"]
                else set()
            )
            target_ids: set[str] = set()
            visible_target_tokens: list[str] = []
            for token in _parse_target_tokens(schedule):
                lower = token.lower()
                target_id: str | None = None
                if lower == "all":
                    if visible_schedule_device_ids:
                        target_id = "scope:all"
                        _add_node(
                            nodes,
                            _node(
                                target_id,
                                "scope",
                                translate(locale, "graph.scope.all_devices"),
                                meta={
                                    "scope": "all",
                                    "visible_device_count": len(visible_schedule_device_ids),
                                },
                            ),
                        )
                elif lower.startswith("group:"):
                    group_id = _group_target_id(
                        token.split(":", 1)[1],
                        group_by_id=group_by_id,
                        group_by_name=group_by_name,
                    )
                    if group_id and f"group:{group_id}" in nodes:
                        target_id = f"group:{group_id}"
                elif lower.startswith("device:"):
                    value = token.split(":", 1)[1].strip()
                    if value.isdigit() and int(value) in device_by_id:
                        target_id = f"device:{int(value)}"
                elif lower.startswith("host:"):
                    value = token.split(":", 1)[1].strip()
                    device_id = device_by_host.get(value)
                    if device_id is not None:
                        target_id = f"device:{device_id}"
                elif lower.startswith("platform:"):
                    platform = token.split(":", 1)[1].strip()
                    if platform and any(
                        int(device.id or 0) in visible_schedule_device_ids
                        and (device.platform or "").strip() == platform
                        for device in context["devices"]
                    ):
                        target_id = f"platform:{platform.lower()}"
                        _add_node(
                            nodes,
                            _node(
                                target_id,
                                "platform",
                                platform,
                                meta={"platform": platform},
                            ),
                        )
                elif token.isdigit() and int(token) in device_by_id:
                    target_id = f"device:{int(token)}"
                if target_id:
                    target_ids.add(target_id)
                    visible_target_tokens.append(token)
                    _add_edge(
                        edges,
                        _edge(
                            f"schedule:{schedule_id}",
                            target_id,
                            "targets",
                            label=translate(locale, "graph.edge.targets"),
                        ),
                    )

            _add_node(
                nodes,
                _node(
                    f"schedule:{schedule_id}",
                    "schedule",
                    schedule.name,
                    status="enabled" if schedule.enabled else "disabled",
                    href=f"/schedules?edit={schedule_id}",
                    meta={
                        "id": schedule_id,
                        "crontab": schedule.crontab,
                        "enabled": bool(schedule.enabled),
                        # Do not send raw target tokens for resources outside the
                        # current device/group scope.
                        "targets": "\n".join(visible_target_tokens),
                        "visible_target_count": len(target_ids),
                    },
                ),
            )

    backup_count = 0
    if context["can_backups"] and device_by_id:
        latest_records = crud.get_latest_backups_per_device(session)
        for record in latest_records:
            if not record.id or int(record.device_id) not in device_by_id:
                continue
            backup_id = str(record.id)
            status = str(record.status or "unknown")
            error_message = localize_backup_error_message(
                record.error_message,
                record.failure_type,
                locale=locale,
            )
            _add_node(
                nodes,
                _node(
                    f"backup:{backup_id}",
                    "backup",
                    _backup_node_label(record, locale=locale, latest=True),
                    status=status,
                    href=f"/backups?device_id={int(record.device_id)}&backup_id={backup_id}",
                    meta={
                        "id": backup_id,
                        "device_id": int(record.device_id),
                        "device_name": device_by_id[int(record.device_id)].name,
                        "status": status,
                        "status_label": _status_summary(status, locale=locale),
                        "started_at": _iso(record.started_at),
                        "finished_at": _iso(record.finished_at),
                        "success": bool(record.success),
                        "failure_type": record.failure_type or "",
                        "error_message": error_message[:GRAPH_MAX_ERROR_LENGTH],
                        "duration_seconds": record.duration_seconds,
                    },
                ),
            )
            _add_edge(
                edges,
                _edge(
                    f"device:{int(record.device_id)}",
                    f"backup:{backup_id}",
                    "produces_backup",
                    label=translate(locale, "graph.edge.produces_backup"),
                    status=status,
                ),
            )
            if context["can_templates"] and record.template_id:
                template = template_by_id.get(int(record.template_id))
                if template:
                    template_id = int(template.id)
                    _add_node(
                        nodes,
                        _node(
                            f"template:{template_id}",
                            "template",
                            template.name,
                            href=f"/templates?edit={template_id}",
                            meta={"id": template_id, "platform": template.platform},
                        ),
                    )
                    _add_edge(
                        edges,
                    _edge(
                        f"backup:{backup_id}",
                        f"template:{template_id}",
                        "uses_template",
                        label=translate(locale, "graph.edge.actual_template"),
                        ),
                    )
            backup_count += 1

    device_count = len(device_by_id)
    failure_node_count = sum(
        1 for node in nodes.values() if node.get("status") in GRAPH_FAILURE_NODE_STATUSES
    )
    payload = {
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
        "summary": {
            "groups": len(groups),
            "devices": device_count,
            "total_devices": device_count,
            "displayed_devices": device_count,
            "anomaly_devices": sum(
                1
                for node in nodes.values()
                if node["type"] == "device" and node.get("status") in GRAPH_FAILURE_NODE_STATUSES
            ),
            "templates": len([node for node in nodes.values() if node["type"] == "template"]),
            "schedules": len([node for node in nodes.values() if node["type"] == "schedule"]),
            "backups": backup_count,
            "failures": failure_node_count,
            "offline_devices": sum(
                1 for node in nodes.values() if node["type"] == "device" and node.get("status") == "offline"
            ),
        },
        "meta": {
            "mode": "resource",
            "truncated": False,
            "message": translate(locale, "graph.mode.resource.description"),
        },
    }
    return payload


def build_graph_payload(
    session: Session,
    *,
    allowed_group_ids: list[int] | None,
    can_devices: bool,
    can_groups: bool,
    can_templates: bool,
    can_backups: bool,
    can_schedules: bool,
    locale: str,
    focus_group_id: int | None = None,
    focus_platform: str | None = None,
    detail: bool = False,
    query: str | None = None,
) -> dict[str, Any]:
    context = _build_shared_context(
        session,
        allowed_group_ids=allowed_group_ids,
        can_devices=can_devices,
        can_groups=can_groups,
        can_templates=can_templates,
        can_backups=can_backups,
        can_schedules=can_schedules,
        locale=locale,
    )
    context["session"] = session
    payload = _build_resource_graph(
        context,
        focus_group_id=focus_group_id,
        focus_platform=focus_platform,
        detail=bool(detail),
        query=query or "",
    )
    payload["mode"] = "resource"
    payload["permissions"] = {
        "devices": can_devices,
        "groups": can_groups,
        "templates": can_templates,
        "backups": can_backups,
        "schedules": can_schedules,
    }
    return payload
