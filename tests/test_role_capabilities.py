"""Capability role names and require_capability."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth.schemas import ApiUser
from app.auth.session import get_current_user, require_capability
from app.core.config import (
    CAPABILITIES,
    TenantSettings,
    _build_tenant,
    core_tenant_env_keys,
    load_tenant_settings,
    normalize_role_names,
)
from app.schemas.admin import DbSettingsIn, FilesSettingsIn, TenantIn, TenantOut, build_tenant_settings_from_input
from app.tenancy.registry import serialize_tenant_settings, serialized_tenant_env_keys


def _default_roles() -> dict[str, str]:
    return {cap.id: cap.default for cap in CAPABILITIES}


def test_normalize_and_build_tenant_roles():
    assert normalize_role_names(None, default="epa") == "epa"
    assert normalize_role_names(" , ", default="epa") == "epa"
    assert normalize_role_names(" epa-role , epa ", default="epa") == "epa-role,epa"
    settings = _build_tenant({"ROLE_EPA": "epa-role", "ROLE_PLAN": "planning"})
    assert settings.role_names("epa") == frozenset({"epa-role"})
    assert settings.role_names("plan") == frozenset({"planning"})
    bare = _build_tenant({})
    for cap in CAPABILITIES:
        assert bare.role_names(cap.id) == frozenset({cap.default})
        assert getattr(bare, cap.field) == cap.default


def test_unknown_capability_raises():
    try:
        TenantSettings().role_names("run_model")
    except KeyError as exc:
        assert exc.args == ("run_model",)
    else:
        raise AssertionError("expected KeyError")


def _user(*roles: str, anonymous: bool = False) -> ApiUser:
    if anonymous:
        return ApiUser.anonymous()
    return ApiUser(
        sub="user",
        preferred_username="user",
        auth_method="keycloak",
        roles=frozenset(roles),
    )


def _client(user: ApiUser, *, capability: str = "epa", settings: TenantSettings | None = None, tenant=True):
    app = FastAPI()

    @app.middleware("http")
    async def _tenant(request, call_next):
        if tenant:
            request.state.tenant = SimpleNamespace(settings=settings or TenantSettings())
        return await call_next(request)

    @app.post("/epa", dependencies=[Depends(require_capability(capability))])
    async def epa():
        return {"ok": True}

    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


def test_epa_forbidden_without_role():
    response = _client(_user()).post("/epa")
    assert response.status_code == 403
    assert response.json()["detail"] == "Insufficient role"


def test_epa_allowed_with_default_role():
    assert _client(_user("epa")).post("/epa").status_code == 200


def test_epa_uses_renamed_role():
    settings = TenantSettings(role_epa="epa-role,legacy")
    assert _client(_user("epa"), settings=settings).post("/epa").status_code == 403
    assert _client(_user("legacy"), settings=settings).post("/epa").status_code == 200


def test_plan_allowed_with_default_role():
    assert _client(_user("plan"), capability="plan").post("/epa").status_code == 200


def test_plan_forbidden_without_role():
    assert _client(_user("epa"), capability="plan").post("/epa").status_code == 403


def test_epa_skipped_for_anonymous():
    assert _client(_user(anonymous=True)).post("/epa").status_code == 200


def test_unknown_capability_fails_closed():
    assert _client(_user("epa"), capability="nope").post("/epa").status_code == 500


def test_admin_round_trip_roles():
    payload = TenantIn(db=DbSettingsIn(password="secret"), roles={"epa": " epa-role ", "plan": "planning"})
    created = build_tenant_settings_from_input(payload)
    assert created.role_epa == "epa-role"
    assert created.role_plan == "planning"
    assert created.role_basic == "basic"

    kept = build_tenant_settings_from_input(TenantIn(db=DbSettingsIn(password="secret")), existing=created)
    assert kept.role_epa == "epa-role"
    assert kept.role_plan == "planning"
    assert kept.role_om == "om"

    reset = build_tenant_settings_from_input(
        TenantIn(db=DbSettingsIn(password="secret"), roles={"epa": ""}),
        existing=created,
    )
    assert reset.role_epa == "epa"
    assert reset.role_plan == "planning"

    ignored = build_tenant_settings_from_input(
        TenantIn(db=DbSettingsIn(password="secret"), roles={"crm": "crm-role"}),
        existing=created,
    )
    assert ignored.role_epa == "epa-role"
    assert ignored.role_plan == "planning"

    body = serialize_tenant_settings(created)
    assert "ROLE_BASIC=basic" in body
    assert "ROLE_EPA=epa-role" in body
    assert "ROLE_PLAN=planning" in body
    assert "ROLE_SYSTEM=system" in body

    assert created.files_dir == "data/files"
    assert created.files_public_url is None
    assert created.files_max_upload_mb == 100

    with_files = replace(
        created,
        files_dir="/data/acme",
        files_public_url="https://files.example/giswater/files",
        files_max_upload_mb=50,
    )
    kept_files = build_tenant_settings_from_input(TenantIn(db=DbSettingsIn(password="secret")), existing=with_files)
    assert kept_files.files_dir == "/data/acme"
    assert kept_files.files_public_url == "https://files.example/giswater/files"
    assert kept_files.files_max_upload_mb == 50
    serialized = serialize_tenant_settings(with_files)
    assert "FILES_DIR=/data/acme" in serialized
    assert "FILES_PUBLIC_URL=https://files.example/giswater/files" in serialized
    assert "FILES_MAX_UPLOAD_MB=50" in serialized

    partial = build_tenant_settings_from_input(
        TenantIn(db=DbSettingsIn(password="secret"), files=FilesSettingsIn(max_upload_mb=10)),
        existing=with_files,
    )
    assert partial.files_max_upload_mb == 10
    assert partial.files_dir == "/data/acme"
    assert partial.files_public_url == with_files.files_public_url

    cleared = build_tenant_settings_from_input(
        TenantIn(db=DbSettingsIn(password="secret"), files=FilesSettingsIn(public_url="")),
        existing=with_files,
    )
    assert cleared.files_public_url is None
    assert cleared.files_dir == "/data/acme"
    assert "FILES_PUBLIC_URL=" not in serialize_tenant_settings(cleared)

    cleared_null = build_tenant_settings_from_input(
        TenantIn(db=DbSettingsIn(password="secret"), files=FilesSettingsIn(public_url=None)),
        existing=with_files,
    )
    assert cleared_null.files_public_url is None

    with pytest.raises(ValueError, match="FILES_DIR"):
        build_tenant_settings_from_input(
            TenantIn(db=DbSettingsIn(password="secret"), files=FilesSettingsIn(dir="  ")),
            existing=with_files,
        )
    with pytest.raises(ValueError, match="FILES_MAX_UPLOAD_MB"):
        build_tenant_settings_from_input(
            TenantIn(db=DbSettingsIn(password="secret"), files=FilesSettingsIn(max_upload_mb=0)),
            existing=with_files,
        )

    tenant = SimpleNamespace(id="acme", settings=created, db_manager=SimpleNamespace(connection_pool=None))
    body = TenantOut.from_tenant(tenant)  # type: ignore[arg-type]
    assert body.roles == {
        **_default_roles(),
        "epa": "epa-role",
        "plan": "planning",
    }
    assert body.files.dir == "data/files"
    assert body.files.public_url is None
    assert body.files.max_upload_mb == 100


def test_version_toggles_survive_serialize(tmp_path):
    settings = replace(_build_tenant({}), api_v1=False, api_v2=True)
    path = tmp_path / "tenant.env"
    path.write_text(serialize_tenant_settings(settings))
    reloaded = load_tenant_settings(path)
    assert reloaded.api_v1 is False
    assert reloaded.api_v2 is True
    assert reloaded.extra == {}

    tenant = SimpleNamespace(id="acme", settings=settings, db_manager=SimpleNamespace(connection_pool=None))
    body = TenantOut.from_tenant(tenant)  # type: ignore[arg-type]
    assert body.api["v1"] is False
    assert body.api["v2"] is True


def test_extra_env_round_trip():
    assert core_tenant_env_keys() == serialized_tenant_env_keys()

    created = build_tenant_settings_from_input(
        TenantIn(
            db=DbSettingsIn(password="secret"),
            extra={
                "HENGINE_API_URL": "https://acme.example/hengine/v1",
                "ARTIFACT_API_URL": "https://acme.example/artifact/v1",
                "BLANK_PLUGIN": "  ",
            },
        )
    )
    assert created.extra == {
        "ARTIFACT_API_URL": "https://acme.example/artifact/v1",
        "HENGINE_API_URL": "https://acme.example/hengine/v1",
    }
    body = serialize_tenant_settings(created)
    assert body.index("ARTIFACT_API_URL=") < body.index("HENGINE_API_URL=")
    assert "BLANK_PLUGIN=" not in body
    assert body.index("ARTIFACT_API_URL=") > body.index("API_BASIC=")

    kept = build_tenant_settings_from_input(TenantIn(db=DbSettingsIn(password="secret")), existing=created)
    assert kept.extra == created.extra

    replaced = build_tenant_settings_from_input(
        TenantIn(db=DbSettingsIn(password="secret"), extra={"PLUGIN_FLAG": "yes"}),
        existing=created,
    )
    assert replaced.extra == {"PLUGIN_FLAG": "yes"}
    assert "ARTIFACT_API_URL=" not in serialize_tenant_settings(replaced)

    cleared = build_tenant_settings_from_input(
        TenantIn(db=DbSettingsIn(password="secret"), extra=None),
        existing=created,
    )
    assert cleared.extra == {}

    with pytest.raises(ValueError, match="DB_HOST"):
        build_tenant_settings_from_input(
            TenantIn(db=DbSettingsIn(password="secret"), extra={"DB_HOST": "other"}),
        )

    loaded = _build_tenant({"DB_HOST": "db", "ARTIFACT_API_URL": " http://artifact ", "FILES_PUBLIC_URL": ""})
    assert loaded.extra == {"ARTIFACT_API_URL": "http://artifact"}
    tenant = SimpleNamespace(id="acme", settings=loaded, db_manager=SimpleNamespace(connection_pool=None))
    assert TenantOut.from_tenant(tenant).extra == {"ARTIFACT_API_URL": "http://artifact"}  # type: ignore[arg-type]
