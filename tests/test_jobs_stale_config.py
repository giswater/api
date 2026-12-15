"""Tests for per-job stale reconciliation limits."""

from app.jobs.stale_config import stale_after_seconds_for


class _JobWithLimit:
    max_running_seconds = 600


class _JobNoReconcile:
    max_running_seconds = 0


class _JobDefault:
    max_running_seconds = None


def test_stale_after_seconds_uses_job_class_limit(monkeypatch):
    monkeypatch.setattr("app.jobs.stale_config.get_job_class", lambda _t: _JobWithLimit)
    assert stale_after_seconds_for("any") == 600


def test_stale_after_seconds_disabled_when_zero(monkeypatch):
    monkeypatch.setattr("app.jobs.stale_config.get_job_class", lambda _t: _JobNoReconcile)
    assert stale_after_seconds_for("any") is None


def test_stale_after_seconds_falls_back_to_global(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr("app.jobs.stale_config.get_job_class", lambda _t: _JobDefault)
    monkeypatch.setattr(
        "app.jobs.stale_config.global_settings",
        SimpleNamespace(jobs_stale_after_seconds=7200),
    )
    assert stale_after_seconds_for("any") == 7200


def test_stale_after_seconds_tenant_list_overrides_class(monkeypatch):
    monkeypatch.setattr("app.jobs.stale_config.get_job_class", lambda _t: _JobWithLimit)
    assert stale_after_seconds_for("any", tenant_max_running_seconds="any:90,other:10") == 90


def test_stale_after_seconds_absent_type_uses_tenant_default(monkeypatch):
    monkeypatch.setattr("app.jobs.stale_config.get_job_class", lambda _t: _JobDefault)
    assert stale_after_seconds_for("any", tenant_stale_after_seconds=50, tenant_max_running_seconds="other:10") == 50


def test_stale_after_seconds_without_tenant_default_uses_process(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr("app.jobs.stale_config.get_job_class", lambda _t: _JobDefault)
    monkeypatch.setattr(
        "app.jobs.stale_config.global_settings",
        SimpleNamespace(jobs_stale_after_seconds=7200),
    )
    assert stale_after_seconds_for("any", tenant_max_running_seconds="other:10") == 7200


def test_tenant_env_and_admin_jobs_round_trip():
    from app.core.config import _build_tenant
    from app.schemas.admin import DbSettingsIn, JobsSettingsIn, TenantIn, build_tenant_settings_from_input

    loaded = _build_tenant(
        {
            "JOBS_STALE_AFTER_SECONDS": "86400",
            "JOBS_MAX_RUNNING_SECONDS": "demo:120",
        }
    )
    assert loaded.jobs_stale_after_seconds == 86400
    assert loaded.jobs_max_running_seconds == "demo:120"
    assert loaded.extra == {}

    created = build_tenant_settings_from_input(
        TenantIn(
            db=DbSettingsIn(password="secret"),
            jobs=JobsSettingsIn(stale_after_seconds=86400, max_running_seconds="demo:120"),
        )
    )
    kept = build_tenant_settings_from_input(TenantIn(db=DbSettingsIn(password="secret")), existing=created)
    assert kept.jobs_stale_after_seconds == 86400
    assert kept.jobs_max_running_seconds == "demo:120"
    cleared = build_tenant_settings_from_input(
        TenantIn(db=DbSettingsIn(password="secret"), jobs=JobsSettingsIn(stale_after_seconds=None)),
        existing=created,
    )
    assert cleared.jobs_stale_after_seconds is None
    assert cleared.jobs_max_running_seconds == "demo:120"


def test_stale_after_seconds_zero_disables_check(monkeypatch):
    monkeypatch.setattr("app.jobs.stale_config.get_job_class", lambda _t: _JobWithLimit)
    assert stale_after_seconds_for("any", tenant_max_running_seconds="any:0") is None
    monkeypatch.setattr("app.jobs.stale_config.get_job_class", lambda _t: _JobDefault)
    assert stale_after_seconds_for("any", tenant_stale_after_seconds=0) is None
