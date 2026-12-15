"""
Copyright © 2026 by BGEO. All rights reserved.
The program is free software: you can redistribute it and/or modify it under the terms of the GNU
General Public License as published by the Free Software Foundation, either version 3 of the License,
or (at your option) any later version.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from uuid import UUID

from app.celery_app import celery_app
from app.core.config import global_settings
from app.jobs.context import job_context_from_tenant
from app.jobs.stale_config import stale_after_seconds_for
from app.jobs.exceptions import UnknownJobTypeError, WorkerAuthError
from app.jobs.models import CANCELLED_BY_USER, JobStatus
from app.jobs.registry import get_job_class
from app.jobs.repository import JobRepository
from app.jobs.worker_auth import get_worker_token
from app.tasks.runtime import iter_tenants, run_async

logger = logging.getLogger(__name__)

STALE_JOB_ERROR = "Job exceeded maximum running time and was reconciled to failed"

# Session lock so one prefork child recovers a tenant database. Not the migrate lock.
_RECOVER_LOCK_KEY = 748392165016


@celery_app.task(name="giswater.reconcile_stale_jobs")
def reconcile_stale_jobs() -> None:
    run_async(_reconcile_async())


async def _reconcile_async() -> None:
    now = datetime.now(timezone.utc)
    for tenant in iter_tenants():
        if tenant.db_manager.connection_pool is None:
            continue
        repo = JobRepository(tenant.db_manager)
        try:
            running = await repo.list_running_jobs(tenant.id)
        except Exception:
            logger.exception("[%s] reconcile: failed to list running jobs", tenant.id)
            running = []
        for job in running:
            if job.started_at is None:
                continue
            settings = getattr(tenant, "settings", None)
            limit = stale_after_seconds_for(
                job.type,
                tenant_stale_after_seconds=getattr(settings, "jobs_stale_after_seconds", None),
                tenant_max_running_seconds=getattr(settings, "jobs_max_running_seconds", None),
            )
            if limit is None:
                continue
            cutoff = now - timedelta(seconds=limit)
            if job.started_at > cutoff:
                continue
            logger.warning("[%s] reconcile: job %s is stale, repairing+failing", tenant.id, job.id)
            await _reconcile_one(tenant, repo, job)
        await _reenqueue_old_created(tenant, repo, now)


async def _reconcile_one(tenant, repo: JobRepository, job) -> None:
    discard = job.status == JobStatus.CANCELLING
    try:
        job_impl = get_job_class(job.type)()
    except UnknownJobTypeError:
        if discard:
            await repo.mark_cancelled(job.id, CANCELLED_BY_USER)
        else:
            await repo.fail_job(job.id, STALE_JOB_ERROR)
        return

    bearer_token = None
    if job_impl.requires_auth:
        try:
            bearer_token = await get_worker_token(tenant)
        except WorkerAuthError:
            logger.warning("[%s] reconcile: no worker token, skipping repair for job %s", tenant.id, job.id)

    try:
        ctx = job_context_from_tenant(tenant, bearer_token=bearer_token, logger=tenant.api_logger)
        side_effects = dict(job.side_effects or {})
        if discard:
            await job_impl.cancel(ctx, job.payload, side_effects)
        else:
            await job_impl.repair(ctx, job.payload, side_effects)
    except Exception:
        logger.exception("[%s] reconcile: cleanup failed for job %s", tenant.id, job.id)
    if discard:
        await repo.mark_cancelled(job.id, CANCELLED_BY_USER)
    else:
        await repo.fail_job(job.id, STALE_JOB_ERROR)


async def recover_interrupted_jobs() -> None:
    """Re-enqueue jobs left behind by a dead worker.

    ``created`` lost its Redis message. ``running`` was mid-attempt, so it is
    repaired and started again on the same id. ``cancelling`` is closed.
    """
    for tenant in iter_tenants():
        if tenant.db_manager.connection_pool is None:
            continue
        try:
            async with _recover_lock(tenant.db_manager) as acquired:
                if not acquired:
                    logger.info("[%s] recover: another process holds the lock, skipping", tenant.id)
                    continue
                repo = JobRepository(tenant.db_manager)
                await _reenqueue_created(tenant, repo)
                await _rerun_running(tenant, repo)
                await _close_cancelling(tenant, repo)
        except Exception:
            logger.exception("[%s] recover: failed", tenant.id)


@asynccontextmanager
async def _recover_lock(db_manager):
    """Hold a session advisory lock on one pool connection for the whole sweep."""
    async with db_manager.get_db() as conn:
        if conn is None:
            yield False
            return
        acquired = False
        try:
            async with conn.cursor() as cursor:
                await cursor.execute("SELECT pg_try_advisory_lock(%s)", (_RECOVER_LOCK_KEY,))
                row = await cursor.fetchone()
            acquired = bool(row and row[0])
            await conn.commit()
            yield acquired
        finally:
            if acquired:
                try:
                    async with conn.cursor() as cursor:
                        await cursor.execute("SELECT pg_advisory_unlock(%s)", (_RECOVER_LOCK_KEY,))
                    await conn.commit()
                except Exception:
                    logger.exception("recover: failed to release advisory lock")


def _enqueue_job(tenant_id: str, job_id: UUID) -> None:
    from app.tasks.jobs import execute_job

    execute_job.apply_async(
        kwargs={"tenant_id": tenant_id, "job_id": str(job_id)},
        task_id=str(job_id),
    )


async def _enqueue_or_leave(tenant, job) -> None:
    """Enqueue ``job``. A broker failure leaves the row in ``created`` for a later retry."""
    try:
        await asyncio.to_thread(_enqueue_job, tenant.id, job.id)
    except Exception:
        logger.exception(
            "[%s] failed to enqueue job %s (%s); leaving it created",
            tenant.id,
            job.id,
            job.type,
        )


async def _list_status(tenant, repo: JobRepository, status: JobStatus):
    try:
        return await repo.list_jobs_by_status(tenant.id, status)
    except Exception:
        logger.exception("[%s] recover: failed to list %s jobs", tenant.id, status.value)
        return []


async def _reenqueue_created(tenant, repo: JobRepository) -> None:
    for job in await _list_status(tenant, repo, JobStatus.CREATED):
        logger.info("[%s] recover: re-enqueue created job %s (%s)", tenant.id, job.id, job.type)
        await _enqueue_or_leave(tenant, job)


async def _rerun_running(tenant, repo: JobRepository) -> None:
    for job in await _list_status(tenant, repo, JobStatus.RUNNING):
        if not await _repair_running(tenant, job):
            continue
        if not await repo.reset_running_to_created(job.id):
            logger.info("[%s] recover: job %s is no longer running, skipping rerun", tenant.id, job.id)
            continue
        logger.info("[%s] recover: rerun job %s (%s)", tenant.id, job.id, job.type)
        await _enqueue_or_leave(tenant, job)


async def _reenqueue_old_created(tenant, repo: JobRepository, now: datetime) -> None:
    cutoff = now - timedelta(seconds=global_settings.jobs_reconcile_interval_seconds)
    for job in await _list_status(tenant, repo, JobStatus.CREATED):
        if job.created_at > cutoff:
            continue
        logger.info("[%s] reconcile: re-enqueue created job %s (%s)", tenant.id, job.id, job.type)
        await _enqueue_or_leave(tenant, job)


async def _repair_running(tenant, job) -> bool:
    try:
        job_impl = get_job_class(job.type)()
    except UnknownJobTypeError:
        logger.warning(
            "[%s] recover: unknown job type %s for job %s, leaving running",
            tenant.id,
            job.type,
            job.id,
        )
        return False
    try:
        ctx = await _open_context(tenant, job_impl)
    except WorkerAuthError:
        logger.warning("[%s] recover: no worker token, leaving job %s running", tenant.id, job.id)
        return False
    try:
        await job_impl.repair(ctx, job.payload, dict(job.side_effects or {}))
    except Exception:
        logger.exception("[%s] recover: repair failed for job %s, leaving running", tenant.id, job.id)
        return False
    return True


async def _open_context(tenant, job_impl):
    bearer_token = None
    if job_impl.requires_auth:
        bearer_token = await get_worker_token(tenant)
    return job_context_from_tenant(tenant, bearer_token=bearer_token, logger=tenant.api_logger)


async def _close_cancelling(tenant, repo: JobRepository) -> None:
    for job in await _list_status(tenant, repo, JobStatus.CANCELLING):
        await _close_one_cancelling(tenant, repo, job)


async def _close_one_cancelling(tenant, repo: JobRepository, job) -> None:
    try:
        job_impl = get_job_class(job.type)()
    except UnknownJobTypeError:
        await repo.mark_cancelled(job.id, CANCELLED_BY_USER)
        return

    bearer_token = None
    if job_impl.requires_auth:
        try:
            bearer_token = await get_worker_token(tenant)
        except WorkerAuthError:
            logger.warning(
                "[%s] recover: no worker token, skipping cancel cleanup for job %s",
                tenant.id,
                job.id,
            )

    try:
        ctx = job_context_from_tenant(tenant, bearer_token=bearer_token, logger=tenant.api_logger)
        await job_impl.cancel(ctx, job.payload, dict(job.side_effects or {}))
    except Exception:
        logger.exception("[%s] recover: cancel cleanup failed for job %s", tenant.id, job.id)
    await repo.mark_cancelled(job.id, CANCELLED_BY_USER)
