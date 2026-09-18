from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from app.routers.support import _current_user, _require_any_permission
from app.routers.web_context import _layout_context, templates


router = APIRouter(tags=["关系图谱 (Graph)"])


@router.get("/graph", summary="关系图谱页面", description="查看设备资源关系和备份任务追踪图谱")
def graph_page(request: Request):
    if not _current_user(request):
        return RedirectResponse(url="/login", status_code=303)
    _require_any_permission(
        request,
        [
            "devices.view",
            "groups.view",
            "backups.view",
            "schedules.view",
        ],
    )
    return templates.TemplateResponse(
        request=request,
        name="graph.html",
        context={
            **_layout_context(request=request, active="graph"),
            "body_class": "graph-fullscreen-page",
        },
    )
