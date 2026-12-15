"""Tests for recovering interrupted jobs when a Celery worker starts."""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from app.jobs.models import JobRecord, JobStatus
from app.tasks import maintenance


def _record(*, status: JobStatus, job_type: str = "test_job") -> JobRecord:
    now = datetime.now(timezone.utc)
    return JobRecord(
        id=uuid4(),
        type=job_type,
        status=status,
        tenant_id="test",
        schema_name="public",
        payload={"key": "value"},
        result=None,
        error=None,
        side_effects={"uploaded": ["a"]},
        progress={"percentage": 40.0},
        created_at=now - timedelta(seconds=30),
        started_at=now - timedelta(seconds=10) if status != JobStatus.CREATED else None,
        finished_at=None,
        created_by=None,
        user_name=None,
    )


class _FakeJob:
    requires_auth = False
    repaired = False
    cancelled = False

    async def repair(self, ctx, payload, side_effects):
        type(self).repaired = True

    async def cancel(self, ctx, payload, side_effects):
        type(self).cancelled = True


class _BrokenJob(_FakeJob):
    async def repair(self, ctx, payload, side_effects):
        raise RuntimeError("disk")


def _wire(monkeypatch, *, created=None, running=None, cancelling=None, job_cls=_FakeJob, locked=True):
    job_cls.repaired = False
    job_cls.cancelled = False
    tenant = SimpleNamespace(
        id="test",
        db_manager=SimpleNamespace(connection_pool=object()),
        api_logger=logging.getLogger("test"),
    )
    monkeypatch.setattr(maintenance, "iter_tenants", lambda: [tenant])

    lists = {
        JobStatus.CREATED: list(created or []),
        JobStatus.RUNNING: list(running or []),
        JobStatus.CANCELLING: list(cancelling or []),
    }
    repo = MagicMock()
    repo.list_jobs_by_status = AsyncMock(side_effect=lambda _tenant_id, status: lists[status])
    repo.reset_running_to_created = AsyncMock(return_value=True)
    repo.fail_job = AsyncMock()
    repo.mark_cancelled = AsyncMock()
    monkeypatch.setattr(maintenance, "JobRepository", lambda *_a, **_k: repo)
    monkeypatch.setattr(maintenance, "get_job_class", lambda _t: job_cls)
    monkeypatch.setattr(maintenance, "job_context_from_tenant", lambda *_a, **_k: object())
    monkeypatch.setattr(maintenance, "get_worker_token", AsyncMock(return_value="tok"))

    enqueued: list[tuple[str, object]] = []

    def _enqueue(tenant_id, job_id):
        enqueued.append((tenant_id, job_id))

    monkeypatch.setattr(maintenance, "_enqueue_job", _enqueue)

    @asynccontextmanager
    async def _lock(_db):
        yield locked

    monkeypatch.setattr(maintenance, "_recover_lock", _lock)
    return repo, enqueued


def test_recover_reenqueues_created_jobs(monkeypatch):
    created = _record(status=JobStatus.CREATED)
    repo, enqueued = _wire(monkeypatch, created=[created])
    asyncio.run(maintenance.recover_interrupted_jobs())
    assert enqueued == [("test", created.id)]
    repo.reset_running_to_created.assert_not_awaited()
    repo.fail_job.assert_not_awaited()
    assert _FakeJob.repaired is False


def test_recover_repairs_and_reruns_running_jobs(monkeypatch):
    running = _record(status=JobStatus.RUNNING)
    events: list[str] = []

    class _Ordered(_FakeJob):
        async def repair(self, ctx, payload, side_effects):
            events.append("repair")

    repo, enqueued = _wire(monkeypatch, running=[running], job_cls=_Ordered)

    async def _reset(job_id):
        events.append("reset")
        return True

    repo.reset_running_to_created = AsyncMock(side_effect=_reset)

    def _enqueue(tenant_id, job_id):
        events.append("enqueue")
        enqueued.append((tenant_id, job_id))

    monkeypatch.setattr(maintenance, "_enqueue_job", _enqueue)
    asyncio.run(maintenance.recover_interrupted_jobs())
    assert events == ["repair", "reset", "enqueue"]
    assert enqueued == [("test", running.id)]
    repo.fail_job.assert_not_awaited()


def test_recover_closes_cancelling_jobs(monkeypatch):
    cancelling = _record(status=JobStatus.CANCELLING)
    repo, enqueued = _wire(monkeypatch, cancelling=[cancelling])
    asyncio.run(maintenance.recover_interrupted_jobs())
    assert _FakeJob.cancelled is True
    repo.mark_cancelled.assert_awaited_once()
    assert repo.mark_cancelled.await_args.args[0] == cancelling.id
    assert enqueued == []
    repo.reset_running_to_created.assert_not_awaited()
    repo.fail_job.assert_not_awaited()


def test_recover_leaves_running_when_repair_fails(monkeypatch):
    running = _record(status=JobStatus.RUNNING)
    repo, enqueued = _wire(monkeypatch, running=[running], job_cls=_BrokenJob)
    asyncio.run(maintenance.recover_interrupted_jobs())
    repo.reset_running_to_created.assert_not_awaited()
    repo.fail_job.assert_not_awaited()
    assert enqueued == []


def test_recover_fails_job_when_enqueue_fails(monkeypatch):
    created = _record(status=JobStatus.CREATED)
    repo, _enqueued = _wire(monkeypatch, created=[created])

    def _boom(_tenant_id, _job_id):
        raise RuntimeError("redis down")

    monkeypatch.setattr(maintenance, "_enqueue_job", _boom)
    asyncio.run(maintenance.recover_interrupted_jobs())
    repo.fail_job.assert_awaited_once()
    assert repo.fail_job.await_args.args[0] == created.id
    assert repo.fail_job.await_args.args[1] == "enqueue failed: redis down"


def test_recover_skips_tenant_when_lock_is_held(monkeypatch):
    created = _record(status=JobStatus.CREATED)
    running = _record(status=JobStatus.RUNNING)
    repo, enqueued = _wire(monkeypatch, created=[created], running=[running], locked=False)
    asyncio.run(maintenance.recover_interrupted_jobs())
    repo.list_jobs_by_status.assert_not_awaited()
    repo.reset_running_to_created.assert_not_awaited()
    repo.fail_job.assert_not_awaited()
    assert enqueued == []
