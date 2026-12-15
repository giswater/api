"""Tests for the stale-job reconciliation Celery Beat task."""

import asyncio
import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from app.jobs.models import JobRecord, JobStatus
from app.tasks import maintenance


def _running_record(*, age_seconds: int, job_type: str = "test_job") -> JobRecord:
    now = datetime.now(timezone.utc)
    return JobRecord(
        id=uuid4(),
        type=job_type,
        status=JobStatus.RUNNING,
        tenant_id="test",
        schema_name="public",
        payload={"key": "value"},
        result=None,
        error=None,
        side_effects={},
        progress={},
        created_at=now - timedelta(seconds=age_seconds),
        started_at=now - timedelta(seconds=age_seconds),
        finished_at=None,
        created_by=None,
        user_name=None,
    )


class _FakeJob:
    requires_auth = False
    max_running_seconds = None

    cancelled = False

    async def repair(self, ctx, payload, side_effects):
        return None

    async def cancel(self, ctx, payload, side_effects):
        type(self).cancelled = True


def _wire(monkeypatch, *, running, created=None, job_cls=_FakeJob):
    tenant = SimpleNamespace(
        id="test",
        db_manager=SimpleNamespace(connection_pool=object()),
        api_logger=logging.getLogger("test"),
    )
    monkeypatch.setattr(maintenance, "iter_tenants", lambda: [tenant])

    repo = MagicMock()
    repo.list_running_jobs = AsyncMock(return_value=running)
    repo.list_jobs_by_status = AsyncMock(return_value=list(created or []))
    repo.fail_job = AsyncMock()
    repo.mark_cancelled = AsyncMock()
    monkeypatch.setattr(maintenance, "JobRepository", lambda *_a, **_k: repo)
    monkeypatch.setattr(maintenance, "get_job_class", lambda _t: job_cls)
    monkeypatch.setattr("app.jobs.stale_config.get_job_class", lambda _t: job_cls)
    monkeypatch.setattr(maintenance, "job_context_from_tenant", lambda *_a, **_k: object())
    monkeypatch.setattr(maintenance, "get_worker_token", AsyncMock(return_value="tok"))
    return repo


def test_reconcile_fails_stale_jobs(monkeypatch):
    stale = _running_record(age_seconds=10_000)
    repo = _wire(monkeypatch, running=[stale])
    monkeypatch.setattr(
        "app.jobs.stale_config.global_settings",
        __import__("types").SimpleNamespace(jobs_stale_after_seconds=7200),
    )
    asyncio.run(maintenance._reconcile_async())
    repo.fail_job.assert_awaited_once()
    assert repo.fail_job.await_args.args[0] == stale.id


def test_reconcile_cancelling_discards(monkeypatch):
    stale = replace(_running_record(age_seconds=10_000), status=JobStatus.CANCELLING)
    repo = _wire(monkeypatch, running=[stale])
    monkeypatch.setattr(
        "app.jobs.stale_config.global_settings",
        __import__("types").SimpleNamespace(jobs_stale_after_seconds=7200),
    )
    asyncio.run(maintenance._reconcile_async())
    assert _FakeJob.cancelled is True
    repo.mark_cancelled.assert_awaited_once()
    repo.fail_job.assert_not_awaited()


def test_reconcile_ignores_fresh_jobs(monkeypatch):
    fresh = _running_record(age_seconds=5)
    repo = _wire(monkeypatch, running=[fresh])
    asyncio.run(maintenance._reconcile_async())
    repo.fail_job.assert_not_awaited()


def test_reconcile_uses_per_job_max_running_seconds(monkeypatch):
    stale = _running_record(age_seconds=500, job_type="long_job")

    class _LongJob(_FakeJob):
        max_running_seconds = 300

    repo = _wire(monkeypatch, running=[stale], job_cls=_LongJob)
    asyncio.run(maintenance._reconcile_async())
    repo.fail_job.assert_awaited_once()


def test_reconcile_skips_job_when_max_running_seconds_disabled(monkeypatch):
    stale = _running_record(age_seconds=10_000, job_type="no_reconcile")

    class _NoReconcileJob(_FakeJob):
        max_running_seconds = 0

    repo = _wire(monkeypatch, running=[stale], job_cls=_NoReconcileJob)
    asyncio.run(maintenance._reconcile_async())
    repo.fail_job.assert_not_awaited()


def _created_record(*, age_seconds: int):
    return replace(
        _running_record(age_seconds=age_seconds),
        status=JobStatus.CREATED,
        started_at=None,
    )


def test_reconcile_reenqueues_old_created_jobs(monkeypatch):
    old = _created_record(age_seconds=10_000)
    repo = _wire(monkeypatch, running=[], created=[old])
    enqueued = []
    monkeypatch.setattr(
        maintenance,
        "_enqueue_job",
        lambda tenant_id, job_id: enqueued.append((tenant_id, job_id)),
    )
    asyncio.run(maintenance._reconcile_async())
    assert enqueued == [("test", old.id)]
    repo.fail_job.assert_not_awaited()


def test_reconcile_leaves_fresh_created_jobs(monkeypatch):
    fresh = _created_record(age_seconds=5)
    _wire(monkeypatch, running=[], created=[fresh])
    enqueued = []
    monkeypatch.setattr(
        maintenance,
        "_enqueue_job",
        lambda tenant_id, job_id: enqueued.append((tenant_id, job_id)),
    )
    asyncio.run(maintenance._reconcile_async())
    assert enqueued == []


def test_reconcile_leaves_created_when_enqueue_fails(monkeypatch):
    old = _created_record(age_seconds=10_000)
    repo = _wire(monkeypatch, running=[], created=[old])

    def _boom(_tenant_id, _job_id):
        raise RuntimeError("redis down")

    monkeypatch.setattr(maintenance, "_enqueue_job", _boom)
    asyncio.run(maintenance._reconcile_async())
    repo.fail_job.assert_not_awaited()


def test_reconcile_created_cutoff_follows_reconcile_interval(monkeypatch):
    monkeypatch.setattr(
        maintenance,
        "global_settings",
        SimpleNamespace(jobs_reconcile_interval_seconds=10),
    )
    fresh = _created_record(age_seconds=5)
    old = _created_record(age_seconds=15)
    _wire(monkeypatch, running=[], created=[fresh, old])
    enqueued = []
    monkeypatch.setattr(
        maintenance,
        "_enqueue_job",
        lambda tenant_id, job_id: enqueued.append((tenant_id, job_id)),
    )
    asyncio.run(maintenance._reconcile_async())
    assert enqueued == [("test", old.id)]
