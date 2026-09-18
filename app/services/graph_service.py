from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlmodel import Session, select

from app import crud
from app.i18n import translate
from app.models import (
    BackupRecord,
    BackupSchedule,
    BackupScheduleRun,
    BackupScheduleRunItem,
    BackupTemplate,
    Device,
    DeviceGroup,
    TaskEvent,
)
from app.services import task_state_service
from app.services.backup_error_service import localize_backup_error_message


GRAPH_MAX_RECENT_RUNS = 240
GRAPH_MAX_ITEMS_PER_RUN = 160
GRAPH_MAX_TASK_EVENTS = 1600
GRAPH_MAX_ERROR_LENGTH = 240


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
    group = group_by_name.get(normalized)
    return int(group.id) if group and group.id else None


def _add_node(nodes: dict[str, dict[str, Any]], value: dict[str, Any]) -> None:
    nodes.setdefault(str(value["id"]), value)


def _add_edge(edges: dict[str, dict[str, Any]], value: dict[str, Any]) -> None:
    edges.setdefault(str(value["id"]), value)


def _status_summary(status: str | None, *, locale: str) -> str:
    return task_state_service.get_backup_record_status_label(status, locale)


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
    group_by_name = {str(group.name).strip(): group for group in groups if group.id and group.name}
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


def _build_resource_graph(context: dict[str, Any]) -> dict[str, Any]:
    session: Session = context["session"]
    locale = str(context["locale"] or "zh-CN")
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[str, dict[str, Any]] = {}

    groups: list[DeviceGroup] = context["groups"]
    devices: list[Device] = context["devices"]
    template_by_id: dict[int, BackupTemplate] = context["template_by_id"]
    group_by_id: dict[int, DeviceGroup] = context["group_by_id"]
    group_by_name: dict[str, DeviceGroup] = context["group_by_name"]
    device_by_id: dict[int, Device] = context["device_by_id"]
    schedules: list[BackupSchedule] = context["schedules"]

    for group in groups:
        group_id = int(group.id)
        _add_node(
            nodes,
            _node(
                f"group:{group_id}",
                "group",
                group.name,
                href="/groups",
                meta={
                    "id": group_id,
                    "parent_id": int(group.parent_id) if group.parent_id else None,
                    "path": group.path,
                    "depth": int(group.depth or 0),
                },
            ),
        )
        if group.parent_id and f"group:{int(group.parent_id)}" in nodes:
            _add_edge(edges, _edge(f"group:{int(group.parent_id)}", f"group:{group_id}", "contains"))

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
            _add_edge(edges, _edge(f"group:{group_id}", f"device:{device_id}", "contains"))
        if device.default_template_id:
            template_ids.add(int(device.default_template_id))
            if int(device.default_template_id) in template_by_id:
                _add_edge(
                    edges,
                    _edge(
                        f"device:{device_id}",
                        f"template:{int(device.default_template_id)}",
                        "uses_template",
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
                        "targets": schedule.targets or "",
                    },
                ),
            )
            tokens = _parse_target_tokens(schedule)
            if not tokens:
                continue
            for token in tokens:
                lower = token.lower()
                target_id: str | None = None
                if lower == "all":
                    target_id = "scope:all"
                    _add_node(
                        nodes,
                        _node(
                            target_id,
                            "scope",
                            translate(locale, "graph.scope.all_devices"),
                            meta={"scope": "all"},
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
                elif lower.startswith("platform:"):
                    platform = token.split(":", 1)[1].strip()
                    if platform:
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
                    _add_edge(
                        edges,
                        _edge(
                            f"schedule:{schedule_id}",
                            target_id,
                            "targets",
                            label=translate(locale, "graph.edge.targets"),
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
                    translate(locale, "graph.node.latest_backup"),
                    status=status,
                    href=f"/devices/{int(record.device_id)}",
                    meta={
                        "id": backup_id,
                        "device_id": int(record.device_id),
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
                    status=status,
                ),
            )
            backup_count += 1

    device_count = len(device_by_id)
    return {
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
        "summary": {
            "groups": len(groups),
            "devices": device_count,
            "templates": len([node for node in nodes.values() if node["type"] == "template"]),
            "schedules": len([node for node in nodes.values() if node["type"] == "schedule"]),
            "backups": backup_count,
        },
        "meta": {
            "mode": "resource",
            "truncated": False,
            "message": translate(locale, "graph.mode.resource.description"),
        },
    }


def _build_trace_graph(context: dict[str, Any], *, days: int) -> dict[str, Any]:
    session: Session = context["session"]
    locale = str(context["locale"] or "zh-CN")
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[str, dict[str, Any]] = {}
    schedules: list[BackupSchedule] = context["schedules"]
    schedule_ids = [int(schedule.id) for schedule in schedules if schedule.id]
    schedule_by_id = {int(schedule.id): schedule for schedule in schedules if schedule.id}
    device_by_id: dict[int, Device] = context["device_by_id"]

    threshold = datetime.utcnow() - timedelta(days=max(1, int(days)))
    visible_run_schedule_ids = [*schedule_ids, 0]
    runs = list(
        session.exec(
            select(BackupScheduleRun)
            .where(BackupScheduleRun.schedule_id.in_(visible_run_schedule_ids))
            .where(BackupScheduleRun.started_at >= threshold)
            .order_by(BackupScheduleRun.started_at.desc())
            .limit(GRAPH_MAX_RECENT_RUNS)
        )
    )
    run_ids = [run.id for run in runs if run.id]
    items = (
        list(
            session.exec(
                select(BackupScheduleRunItem).where(BackupScheduleRunItem.run_id.in_(run_ids))
            )
        )
        if run_ids
        else []
    )
    items_by_run: dict[Any, list[BackupScheduleRunItem]] = {}
    for item in items:
        items_by_run.setdefault(item.run_id, []).append(item)

    backup_ids = [item.backup_id for item in items if item.backup_id]
    records = (
        list(session.exec(select(BackupRecord).where(BackupRecord.id.in_(backup_ids))))
        if backup_ids and context["can_backups"]
        else []
    )
    records_by_id = {record.id: record for record in records if record.id}
    record_ids = [str(record.id) for record in records if record.id]
    events = (
        list(
            session.exec(
                select(TaskEvent)
                .where(TaskEvent.record_id.in_(record_ids))
                .order_by(TaskEvent.created_at.desc())
                .limit(GRAPH_MAX_TASK_EVENTS)
            )
        )
        if record_ids
        else []
    )
    events_by_record: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        record_id = str(event.record_id or "")
        if not record_id:
            continue
        bucket = events_by_record.setdefault(record_id, [])
        if len(bucket) >= 6:
            continue
        bucket.append(
            {
                "event": event.event,
                "created_at": _iso(event.created_at),
                "success": event.success,
                "failure_type": event.failure_type or "",
                "storage_type": event.storage_type or "",
            }
        )

    for run in runs:
        if not run.id:
            continue
        run_id = str(run.id)
        schedule_id = int(run.schedule_id)
        status = str(run.status or "unknown")
        run_items = [
            item
            for item in items_by_run.get(run.id, [])
            if int(item.device_id or 0) in device_by_id
        ]
        if not run_items:
            continue

        if schedule_id in schedule_by_id:
            schedule_node_id = f"schedule:{schedule_id}"
            _add_node(
                nodes,
                _node(
                    schedule_node_id,
                    "schedule",
                    schedule_by_id[schedule_id].name,
                    status="enabled" if schedule_by_id[schedule_id].enabled else "disabled",
                    href=f"/schedules/{schedule_id}/stats",
                    meta={
                        "id": schedule_id,
                        "crontab": schedule_by_id[schedule_id].crontab,
                        "enabled": bool(schedule_by_id[schedule_id].enabled),
                    },
                ),
            )
        else:
            schedule_node_id = "scope:manual"
            _add_node(
                nodes,
                _node(
                    schedule_node_id,
                    "scope",
                    translate(locale, "graph.scope.manual"),
                    status="manual",
                    href="/backups",
                    meta={"scope": "manual"},
                ),
            )

        _add_node(
            nodes,
            _node(
                f"run:{run_id}",
                "run",
                run.started_at.strftime("%Y-%m-%d %H:%M"),
                status=status,
                href=f"/schedules/{schedule_id}/stats" if schedule_id else "/backups",
                meta={
                    "id": run_id,
                    "schedule_id": schedule_id,
                    "trigger": run.trigger or "manual",
                    "started_at": _iso(run.started_at),
                    "finished_at": _iso(run.finished_at),
                    "status": status,
                    "status_label": task_state_service.get_schedule_run_status_label(status, locale),
                    "total_devices": int(run.total_devices or 0),
                    "success_count": int(run.success_count or 0),
                    "fail_count": int(run.fail_count or 0),
                    "error_message": (run.error_message or "")[:GRAPH_MAX_ERROR_LENGTH],
                },
            ),
        )
        _add_edge(edges, _edge(schedule_node_id, f"run:{run_id}", "starts_run"))

        for item in run_items[:GRAPH_MAX_ITEMS_PER_RUN]:
            device_id = int(item.device_id or 0)
            device = device_by_id.get(device_id)
            if not device:
                continue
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
                        "run_id": run_id,
                    },
                ),
            )
            _add_edge(
                edges,
                _edge(
                    f"run:{run_id}",
                    f"device:{device_id}",
                    "runs_on",
                    status=status,
                ),
            )

            if not context["can_backups"] or not item.backup_id:
                continue
            record = records_by_id.get(item.backup_id)
            if not record or not record.id:
                continue
            record_id = str(record.id)
            record_status = str(record.status or "unknown")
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
                    translate(locale, "graph.node.backup_record"),
                    status=record_status,
                    href=f"/devices/{device_id}",
                    meta={
                        "id": record_id,
                        "device_id": device_id,
                        "run_id": run_id,
                        "status": record_status,
                        "status_label": _status_summary(record_status, locale=locale),
                        "started_at": _iso(record.started_at),
                        "finished_at": _iso(record.finished_at),
                        "success": bool(record.success),
                        "failure_type": record.failure_type or "",
                        "error_message": error_message[:GRAPH_MAX_ERROR_LENGTH],
                        "duration_seconds": record.duration_seconds,
                        "events": events_by_record.get(record_id, []),
                    },
                ),
            )
            _add_edge(
                edges,
                _edge(
                    f"device:{device_id}",
                    f"backup:{record_id}",
                    "produces_backup",
                    status=record_status,
                ),
            )

    failure_count = sum(
        1
        for node in nodes.values()
        if node["type"] in {"run", "backup"} and node.get("status") in {"failed", "partial_failed"}
    )
    return {
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
        "summary": {
            "runs": len([node for node in nodes.values() if node["type"] == "run"]),
            "failures": failure_count,
            "devices": len([node for node in nodes.values() if node["type"] == "device"]),
            "backups": len([node for node in nodes.values() if node["type"] == "backup"]),
        },
        "meta": {
            "mode": "trace",
            "window_days": max(1, int(days)),
            "truncated": len(runs) >= GRAPH_MAX_RECENT_RUNS,
            "message": translate(locale, "graph.mode.trace.description"),
        },
    }


def build_graph_payload(
    session: Session,
    *,
    mode: str,
    days: int = 7,
    allowed_group_ids: list[int] | None,
    can_devices: bool,
    can_groups: bool,
    can_templates: bool,
    can_backups: bool,
    can_schedules: bool,
    locale: str,
) -> dict[str, Any]:
    normalized_mode = (mode or "resource").strip().lower()
    if normalized_mode not in {"resource", "trace"}:
        normalized_mode = "resource"
    normalized_days = max(1, min(int(days or 7), 30))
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
    if normalized_mode == "trace":
        payload = _build_trace_graph(context, days=normalized_days)
    else:
        payload = _build_resource_graph(context)
    payload["mode"] = normalized_mode
    payload["permissions"] = {
        "devices": can_devices,
        "groups": can_groups,
        "templates": can_templates,
        "backups": can_backups,
        "schedules": can_schedules,
    }
    return payload
