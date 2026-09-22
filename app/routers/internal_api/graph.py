from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlmodel import Session

from app.db import get_session
from app.routers.support import (
    _current_user,
    _require_any_permission,
    get_user_allowed_group_ids,
    has_permission,
)
from app.services import graph_service


router = APIRouter(tags=["关系图谱 (Graph)"])


@router.get("/api/graph", summary="获取关系图谱数据", description="获取资源关系或任务追踪图谱数据")
def api_graph(
    request: Request,
    mode: str = "resource",
    days: int = 7,
    run_id: str | None = None,
    group_id: int | None = None,
    platform: str | None = None,
    detail: bool = False,
    query: str | None = None,
    session: Session = Depends(get_session),
):
    _require_any_permission(
        request,
        [
            "devices.view",
            "groups.view",
            "backups.view",
            "schedules.view",
        ],
    )
    user = _current_user(request)
    return graph_service.build_graph_payload(
        session,
        mode=mode,
        days=days,
        allowed_group_ids=get_user_allowed_group_ids(user, session=session),
        can_devices=has_permission(user, "devices.view"),
        can_groups=has_permission(user, "groups.view"),
        can_templates=has_permission(user, "templates.view"),
        can_backups=has_permission(user, "backups.view"),
        can_schedules=has_permission(user, "schedules.view"),
        locale=getattr(request.state, "locale", "zh-CN"),
        focus_run_id=run_id,
        focus_group_id=group_id,
        focus_platform=platform,
        detail=detail,
        query=query,
    )
