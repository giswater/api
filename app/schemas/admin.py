"""
Copyright © 2026 by BGEO. All rights reserved.
The program is free software: you can redistribute it and/or modify it under the terms of the GNU
General Public License as published by the Free Software Foundation, either version 3 of the License,
or (at your option) any later version.
"""

from typing import Literal, Optional

from pydantic import BaseModel, Field

from ..core.config import (
    API_TOGGLES,
    CAPABILITIES,
    TenantSettings,
    normalize_extra_env,
    normalize_files_public_url,
    normalize_role_names,
)
from ..tenancy.registry import Tenant

AuthMode = Literal["none", "basic", "keycloak"]

_REDACTED = "***"


class DbSettingsIn(BaseModel):
    host: str = "localhost"
    port: str = "5432"
    name: str = "postgres"
    user: str = "postgres"
    password: Optional[str] = None
    schema_: str = Field(default="public", alias="schema")
    database_url: Optional[str] = None
    pool_min_size: int = 1
    pool_max_size: int = 10
    pool_timeout: float = 30.0
    pool_max_waiting: int = 0
    pool_max_idle: float = 300.0
    connect_timeout: float = 5.0

    model_config = {"populate_by_name": True}


class DbSettingsOut(BaseModel):
    host: str
    port: str
    name: str
    user: str
    password: Optional[str] = None  # always _REDACTED or null
    schema_: str = Field(alias="schema")
    database_url: Optional[str] = None
    pool_min_size: int
    pool_max_size: int
    pool_timeout: float
    pool_max_waiting: int
    pool_max_idle: float
    connect_timeout: float

    model_config = {"populate_by_name": True}


class KeycloakSettingsIn(BaseModel):
    enabled: bool = False  # DEPRECATED #22: use auth.mode; remove in 2.0.0
    url: Optional[str] = None
    realm: Optional[str] = None
    client_id: Optional[str] = None
    client_secret: Optional[str] = None
    admin_client_id: Optional[str] = None
    admin_client_secret: Optional[str] = None
    callback_uri: Optional[str] = None
    worker_client_id: Optional[str] = None
    worker_client_secret: Optional[str] = None
    username_claim: Optional[str] = None
    tenant_id: Optional[str] = None
    tenant_id_required: Optional[bool] = None


class KeycloakSettingsOut(BaseModel):
    enabled: bool  # DEPRECATED #22: use auth.mode; remove in 2.0.0
    url: Optional[str] = None
    realm: Optional[str] = None
    client_id: Optional[str] = None
    client_secret: Optional[str] = None  # _REDACTED or null
    admin_client_id: Optional[str] = None
    admin_client_secret: Optional[str] = None  # _REDACTED or null
    callback_uri: Optional[str] = None
    worker_client_id: Optional[str] = None
    worker_client_secret: Optional[str] = None  # _REDACTED or null
    username_claim: str = "preferred_username"
    tenant_id: str = ""
    tenant_id_required: bool = True


class AuthSettingsIn(BaseModel):
    mode: AuthMode = "none"
    bootstrap_user: Optional[str] = Field(default=None, alias="bootstrapUser")
    bootstrap_password: Optional[str] = Field(default=None, alias="bootstrapPassword")
    keycloak: Optional[KeycloakSettingsIn] = None

    model_config = {"populate_by_name": True}


class AuthSettingsOut(BaseModel):
    mode: AuthMode
    bootstrap_user: Optional[str] = Field(default=None, alias="bootstrapUser")
    bootstrap_password: Optional[str] = None  # _REDACTED or null
    keycloak: Optional[KeycloakSettingsOut] = None

    model_config = {"populate_by_name": True}


class FilesSettingsIn(BaseModel):
    """Omitted fields keep the current value. public_url null or empty clears it."""

    dir: Optional[str] = None
    public_url: Optional[str] = None
    max_upload_mb: Optional[int] = None


class FilesSettingsOut(BaseModel):
    dir: str
    public_url: Optional[str] = None
    max_upload_mb: int


class JobsSettingsIn(BaseModel):
    """Omitted fields keep the current value. null clears back to the process default."""

    stale_after_seconds: Optional[int] = None
    max_running_seconds: Optional[str] = None


class JobsSettingsOut(BaseModel):
    stale_after_seconds: Optional[int] = None
    max_running_seconds: Optional[str] = None


class TenantIn(BaseModel):
    api: dict[str, bool] = Field(default_factory=dict)
    plugins: Optional[list[str]] = None
    # Capability id -> comma-separated role names. Omitted keys keep the current value.
    roles: Optional[dict[str, str]] = None
    # Omitted object keeps the current files settings. On create, defaults apply.
    files: Optional[FilesSettingsIn] = None
    # Omitted object keeps the current job ceilings. On create, the process default applies.
    jobs: Optional[JobsSettingsIn] = None
    # Plugin env keys this API does not model. Omitted keeps the current map.
    # An object replaces it. null or {} clears it. A blank value is dropped.
    extra: Optional[dict[str, Optional[str]]] = None
    db: DbSettingsIn
    auth: Optional[AuthSettingsIn] = None
    keycloak: Optional[KeycloakSettingsIn] = None  # DEPRECATED #22: use auth.keycloak


class TenantCreateIn(TenantIn):
    id: str


class PoolStatus(BaseModel):
    size: Optional[int] = None
    in_use: Optional[int] = None
    healthy: bool = False


class TenantOut(BaseModel):
    id: str
    api: dict[str, bool]
    plugins: list[str]
    roles: dict[str, str]
    files: FilesSettingsOut
    jobs: JobsSettingsOut
    extra: dict[str, str]
    db: DbSettingsOut
    auth: AuthSettingsOut
    keycloak: Optional[KeycloakSettingsOut] = None  # DEPRECATED #22: use auth.keycloak
    pool: PoolStatus

    @classmethod
    def from_tenant(cls, tenant: Tenant) -> "TenantOut":
        s = tenant.settings
        api = {field.name.removeprefix("api_"): getattr(s, field.name) for field in API_TOGGLES}
        db = DbSettingsOut(
            host=s.db_host,
            port=s.db_port,
            name=s.db_name,
            user=s.db_user,
            password=_REDACTED if s.db_password else None,
            schema=s.db_schema,
            database_url=_REDACTED if s.database_url else None,
            pool_min_size=s.db_pool_min_size,
            pool_max_size=s.db_pool_max_size,
            pool_timeout=s.db_pool_timeout,
            pool_max_waiting=s.db_pool_max_waiting,
            pool_max_idle=s.db_pool_max_idle,
            connect_timeout=s.db_connect_timeout,
        )
        keycloak_out: Optional[KeycloakSettingsOut] = None
        if s.auth_mode == "keycloak" or any(
            (
                s.keycloak_url,
                s.keycloak_realm,
                s.keycloak_client_id,
                s.keycloak_admin_client_id,
                s.keycloak_callback_uri,
                s.worker_keycloak_client_id,
            )
        ):
            keycloak_out = KeycloakSettingsOut(
                enabled=s.keycloak_enabled,
                url=s.keycloak_url,
                realm=s.keycloak_realm,
                client_id=s.keycloak_client_id,
                client_secret=_REDACTED if s.keycloak_client_secret else None,
                admin_client_id=s.keycloak_admin_client_id,
                admin_client_secret=_REDACTED if s.keycloak_admin_client_secret else None,
                callback_uri=s.keycloak_callback_uri,
                worker_client_id=s.worker_keycloak_client_id,
                worker_client_secret=_REDACTED if s.worker_keycloak_client_secret else None,
                username_claim=s.keycloak_username_claim,
                tenant_id=s.keycloak_tenant_id,
                tenant_id_required=s.keycloak_tenant_id_required,
            )
        auth = AuthSettingsOut(
            mode=s.auth_mode,
            bootstrapUser=s.auth_basic_bootstrap_user,
            bootstrap_password=_REDACTED if s.auth_basic_bootstrap_password else None,
            keycloak=keycloak_out if s.auth_mode == "keycloak" else None,
        )
        pool = tenant.db_manager.connection_pool
        pool_status = PoolStatus(
            size=getattr(pool, "max_size", None) if pool is not None else None,
            in_use=None,
            healthy=pool is not None,
        )
        return cls(
            id=tenant.id,
            api=api,
            plugins=sorted(s.enabled_plugins),
            roles={cap.id: getattr(s, cap.field) for cap in CAPABILITIES},
            files=FilesSettingsOut(
                dir=s.files_dir,
                public_url=s.files_public_url,
                max_upload_mb=s.files_max_upload_mb,
            ),
            jobs=JobsSettingsOut(
                stale_after_seconds=s.jobs_stale_after_seconds,
                max_running_seconds=s.jobs_max_running_seconds,
            ),
            extra=dict(sorted(s.extra.items())),
            db=db,
            auth=auth,
            keycloak=keycloak_out,  # DEPRECATED #22: duplicate of auth.keycloak; remove in 2.0.0
            pool=pool_status,
        )


def _role_value(
    payload_roles: dict[str, str] | None,
    capability: str,
    *,
    existing_value: str | None,
    default: str,
) -> str:
    """Resolve one capability's role string. Omitted keys keep ``existing_value``."""
    if payload_roles is not None and capability in payload_roles:
        return normalize_role_names(payload_roles[capability], default=default)
    if existing_value is not None:
        return existing_value
    return default


def _kept(new, old):
    return new if new is not None else old


def _api_flag(api: dict[str, bool], toggle, existing: Optional[TenantSettings]) -> bool:
    name = toggle.name.removeprefix("api_")
    if name in api:
        return bool(api[name])
    if existing is not None:
        return bool(getattr(existing, toggle.name))
    return bool(toggle.default)


def _plugins(payload: TenantIn, existing: Optional[TenantSettings]) -> frozenset[str]:
    if payload.plugins is not None:
        return frozenset(p.strip() for p in payload.plugins if p.strip())
    return existing.enabled_plugins if existing else frozenset()


def _files_from_input(payload: TenantIn, existing: Optional[TenantSettings]) -> tuple[str, Optional[str], int]:
    files_dir = existing.files_dir if existing else "data/files"
    files_public_url = existing.files_public_url if existing else None
    files_max_upload_mb = existing.files_max_upload_mb if existing else 100
    files = payload.files
    if files is not None:
        present = files.model_fields_set
        if "dir" in present:
            files_dir = (files.dir or "").strip()
        if "public_url" in present:
            files_public_url = normalize_files_public_url(files.public_url)
        if "max_upload_mb" in present:
            if files.max_upload_mb is None or files.max_upload_mb < 1:
                raise ValueError("FILES_MAX_UPLOAD_MB must be at least 1")
            files_max_upload_mb = files.max_upload_mb
    return files_dir, files_public_url, files_max_upload_mb


def _jobs_from_input(payload: TenantIn, existing: Optional[TenantSettings]) -> tuple[Optional[int], Optional[str]]:
    """Omitted ``jobs`` or fields keep the current value. null clears it."""
    stale = existing.jobs_stale_after_seconds if existing is not None else None
    listed = existing.jobs_max_running_seconds if existing is not None else None
    jobs = payload.jobs
    if jobs is None:
        return stale, listed
    if "stale_after_seconds" in jobs.model_fields_set:
        stale = jobs.stale_after_seconds
    if "max_running_seconds" in jobs.model_fields_set:
        listed = (jobs.max_running_seconds or "").strip() or None
    return stale, listed


def _extra_from_input(payload: TenantIn, existing: Optional[TenantSettings]) -> dict[str, str]:
    """Omitted `extra` keeps the current map. null or {} clears it."""
    if "extra" not in payload.model_fields_set:
        return dict(existing.extra) if existing is not None else {}
    return normalize_extra_env(payload.extra)


def _kc_tenant_id(kc: Optional[KeycloakSettingsIn], existing: Optional[TenantSettings]) -> str:
    """Omitted keeps the previous id. An explicit empty string clears it."""
    return (_kc_text(kc, "tenant_id", existing, "keycloak_tenant_id") or "").strip()


def _kc_tenant_id_required(kc: Optional[KeycloakSettingsIn], existing: Optional[TenantSettings]) -> bool:
    """Omitted or null keeps the previous flag. Default true on create."""
    if kc is not None and "tenant_id_required" in kc.model_fields_set and kc.tenant_id_required is not None:
        return kc.tenant_id_required
    if existing is not None:
        return existing.keycloak_tenant_id_required
    return True


def _username_claim(kc: Optional[KeycloakSettingsIn], existing: Optional[TenantSettings]) -> str:
    """JWT claim for the DB role. Omitted keeps the previous value; blank resets to the default."""
    raw = kc.username_claim if kc is not None else None
    if raw is None and existing is not None:
        raw = existing.keycloak_username_claim
    cleaned = (raw or "preferred_username").strip()
    return cleaned or "preferred_username"


def _kc_text(kc: Optional[KeycloakSettingsIn], name: str, existing: Optional[TenantSettings], field: str) -> str | None:
    """Omitted keycloak fields keep the previous value. An explicit null clears."""
    if kc is not None and name in kc.model_fields_set:
        return getattr(kc, name)
    return getattr(existing, field) if existing is not None else None


def _kc_secret(
    kc: Optional[KeycloakSettingsIn], name: str, existing: Optional[TenantSettings], field: str
) -> str | None:
    """Secrets stay when omitted or sent back as null."""
    new = getattr(kc, name) if kc is not None else None
    old = getattr(existing, field) if existing is not None else None
    return _kept(new, old)


def build_tenant_settings_from_input(
    payload: TenantIn,
    *,
    existing: Optional[TenantSettings] = None,
) -> TenantSettings:
    """Convert a TenantIn payload into a TenantSettings.

    When `existing` is provided, secrets that come back as `None` keep the
    previous value (so PUT clients don't have to resend the password)."""
    api = payload.api or {}
    db = payload.db
    auth = payload.auth
    # DEPRECATED #22: payload.keycloak fallback; remove in 2.0.0
    kc = auth.keycloak if auth and auth.keycloak else payload.keycloak

    if auth is not None:
        auth_mode = auth.mode
    elif kc and kc.enabled:
        auth_mode = "keycloak"  # DEPRECATED #22: legacy keycloak.enabled; remove in 2.0.0
    elif existing is not None:
        auth_mode = existing.auth_mode
    else:
        auth_mode = "none"

    bootstrap_user = auth.bootstrap_user if auth else None
    bootstrap_password = auth.bootstrap_password if auth else None
    if existing is not None:
        bootstrap_user = _kept(bootstrap_user, existing.auth_basic_bootstrap_user)
        bootstrap_password = _kept(bootstrap_password, existing.auth_basic_bootstrap_password)

    files_dir, files_public_url, files_max_upload_mb = _files_from_input(payload, existing)
    jobs_stale_after_seconds, jobs_max_running_seconds = _jobs_from_input(payload, existing)

    settings = TenantSettings(
        **{toggle.name: _api_flag(api, toggle, existing) for toggle in API_TOGGLES},
        files_dir=files_dir,
        files_max_upload_mb=files_max_upload_mb,
        files_public_url=files_public_url,
        enabled_plugins=_plugins(payload, existing),
        **{
            cap.field: _role_value(
                payload.roles,
                cap.id,
                existing_value=getattr(existing, cap.field) if existing else None,
                default=cap.default,
            )
            for cap in CAPABILITIES
        },
        db_host=db.host,
        db_port=db.port,
        db_name=db.name,
        db_user=db.user,
        db_password=_kept(db.password, existing.db_password if existing else None) or "postgres",
        db_schema=db.schema_,
        database_url=_kept(db.database_url, existing.database_url if existing else None),
        db_pool_min_size=db.pool_min_size,
        db_pool_max_size=db.pool_max_size,
        db_pool_timeout=db.pool_timeout,
        db_pool_max_waiting=db.pool_max_waiting,
        db_pool_max_idle=db.pool_max_idle,
        db_connect_timeout=db.connect_timeout,
        auth_mode=auth_mode,
        auth_basic_bootstrap_user=bootstrap_user,
        auth_basic_bootstrap_password=bootstrap_password,
        keycloak_url=_kc_text(kc, "url", existing, "keycloak_url"),
        keycloak_realm=_kc_text(kc, "realm", existing, "keycloak_realm"),
        keycloak_client_id=_kc_text(kc, "client_id", existing, "keycloak_client_id"),
        keycloak_client_secret=_kc_secret(kc, "client_secret", existing, "keycloak_client_secret"),
        keycloak_admin_client_id=_kc_text(kc, "admin_client_id", existing, "keycloak_admin_client_id"),
        keycloak_admin_client_secret=_kc_secret(kc, "admin_client_secret", existing, "keycloak_admin_client_secret"),
        keycloak_callback_uri=_kc_text(kc, "callback_uri", existing, "keycloak_callback_uri"),
        worker_keycloak_client_id=_kc_secret(kc, "worker_client_id", existing, "worker_keycloak_client_id"),
        worker_keycloak_client_secret=_kc_secret(kc, "worker_client_secret", existing, "worker_keycloak_client_secret"),
        keycloak_username_claim=_username_claim(kc, existing),
        keycloak_tenant_id=_kc_tenant_id(kc, existing),
        keycloak_tenant_id_required=_kc_tenant_id_required(kc, existing),
        jobs_stale_after_seconds=jobs_stale_after_seconds,
        jobs_max_running_seconds=jobs_max_running_seconds,
        extra=_extra_from_input(payload, existing),
    )
    settings.validate()
    return settings
