from __future__ import annotations

import logging
from datetime import datetime, timedelta
from uuid import UUID

from sqlmodel import Session, select

from app import crud
from app.celery_app import celery_app
from app.core.settings import settings
from app.i18n import translate
from app.models import BackupRecord
from app.services import task_state_service


logger = logging.getLogger(__name__)

STALE_FAILURE_TYPE = "TASK_STALE"


def _worker_task_ids(*, timeout: float = 2.0) -> set[str] | None:
    """Return task ids known by responding workers, or None if inspection is unavailable."""
    try:
        inspector = celery_app.control.inspect(timeout=timeout)
        active = inspector.active()
        reserved = inspector.reserved()
    except Exception as exc:
        logger.warning("Could not inspect Celery workers for stale backup recovery: %s", exc)
        return None

    worker_names: set[str] = set()
    task_ids: set[str] = set()
    for response in (active, reserved):
        if not isinstance(response, dict):
            continue
        worker_names.update(str(name) for name in response.keys())
        for tasks in response.values():
            if not isinstance(tasks, list):
                continue
            for task in tasks:
                if not isinstance(task, dict):
                    continue
                task_id = str(task.get("id") or "").strip()
                if task_id:
                    task_ids.add(task_id)

    # Never turn a broker/worker outage into a mass failure.  Recovery is only
    # allowed after at least one worker has answered the inspect request.
    if not worker_names:
        logger.warning("No Celery worker responded; skipping stale backup recovery")
        return None
    return task_ids


def _recovery_threshold_seconds(value: int | None) -> int:
    try:
        configured = int(value if value is not None else settings.celery.stale_task_recovery_seconds)
    except (TypeError, ValueError):
        configured = 3600
    return max(300, configured)


def recover_stale_running_backups(
    session: Session,
    *,
    now: datetime | None = None,
    stale_after_seconds: int | None = None,
) -> list[UUID]:
    """Fail old running records absent from all responding workers.

    This deliberately does not recover anything when worker inspection cannot
    prove that a worker is alive, preventing a temporary Redis outage from
    changing valid running tasks into failures.
    """
    now = now or datetime.utcnow()
    threshold_seconds = _recovery_threshold_seconds(stale_after_seconds)
    cutoff = now - timedelta(seconds=threshold_seconds)
    candidates = list(
        session.exec(
            select(BackupRecord)
            .where(
                BackupRecord.status == task_state_service.BACKUP_RECORD_STATUS_RUNNING,
                BackupRecord.started_at < cutoff,
            )
            .order_by(BackupRecord.started_at.asc())
        )
    )
    if not candidates:
        return []

    worker_task_ids = _worker_task_ids()
    if worker_task_ids is None:
        return []

    recovered: list[UUID] = []
    for record in candidates:
        record_id = getattr(record, "id", None)
        if not record_id or str(record_id) in worker_task_ids:
            continue

        duration = max(0.0, (now - record.started_at).total_seconds())
        locale = str(getattr(record, "locale", "") or settings.default_locale)
        error_message = translate(
            locale,
            "error.backup.failure.TASK_STALE",
            fallback="Backup task became stale and was not found on any worker",
        )
        updated = crud.finish_backup_record(
            session,
            record_id=record_id,
            success=False,
            config_text=None,
            error_message=error_message,
            duration_seconds=duration,
            failure_type=STALE_FAILURE_TYPE,
        )
        if updated and updated.status == task_state_service.BACKUP_RECORD_STATUS_FAILED:
            recovered.append(record_id)
            logger.warning(
                "Recovered stale backup task record=%s age_seconds=%.1f failure_type=%s",
                record_id,
                duration,
                STALE_FAILURE_TYPE,
            )

    return recovered
