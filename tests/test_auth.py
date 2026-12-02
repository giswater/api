"""
Copyright © 2026 by BGEO. All rights reserved.
The program is free software: you can redistribute it and/or modify it under the terms of the GNU
General Public License as published by the Free Software Foundation, either version 3 of the License,
or (at your option) any later version.
"""

# Backward-compat tests for KEYCLOAK_ENABLED → AUTH_MODE shim.
# DEPRECATED #22: delete the legacy tests below when releasing 2.0.0 (grep DEPRECATED #22).

import warnings


from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.auth.session import check_tenant_claim, verify_token
from app.core.config import TenantSettings, _build_tenant, _resolve_auth_mode
from app.auth.schemas import ApiUser
from app.db.context import DB_IDENTITY_CTX, DbIdentity, _resolve_db_identity
from app.schemas.admin import (
    AuthSettingsIn,
    DbSettingsIn,
    KeycloakSettingsIn,
    TenantIn,
    build_tenant_settings_from_input,
)
from app.tenancy.registry import serialize_tenant_settings


def test_resolve_auth_mode_explicit_none():
    assert _resolve_auth_mode({"AUTH_MODE": "none"}) == "none"


def test_resolve_auth_mode_explicit_basic():
    assert _resolve_auth_mode({"AUTH_MODE": "basic"}) == "basic"


# DEPRECATED #22: remove in 2.0.0
def test_resolve_auth_mode_keycloak_enabled_legacy():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert _resolve_auth_mode({"KEYCLOAK_ENABLED": "true"}) == "keycloak"
    assert any(issubclass(w.category, DeprecationWarning) for w in caught)


def test_resolve_auth_mode_default_none():
    assert _resolve_auth_mode({}) == "none"


# DEPRECATED #22: remove in 2.0.0
def test_build_tenant_auth_mode_from_keycloak_enabled():
    settings = _build_tenant({"KEYCLOAK_ENABLED": "true", "KEYCLOAK_URL": "https://auth.example.com"})
    assert settings.auth_mode == "keycloak"
    assert settings.keycloak_enabled is True


def test_api_user_roles():
    user = ApiUser(
        sub="1",
        preferred_username="alice",
        auth_method="basic",
        roles=frozenset({"basic", "edit"}),
        db_role="postgres",
    )
    assert user.has_role("edit")
    assert user.has_any_role(["om", "edit"])
    assert not user.has_role("system")


def test_api_user_anonymous():
    user = ApiUser.anonymous()
    assert user.is_anonymous
    assert not user.roles


def test_resolve_db_identity_without_context():
    assert _resolve_db_identity() is None
    assert _resolve_db_identity("alice") == "alice"
    assert _resolve_db_identity("alice", "postgres") == "postgres"


def test_build_tenant_username_claim_default():
    assert _build_tenant({}).keycloak_username_claim == "preferred_username"
    assert _build_tenant({"KEYCLOAK_USERNAME_CLAIM": "  "}).keycloak_username_claim == "preferred_username"


def test_build_tenant_username_claim_override():
    settings = _build_tenant({"KEYCLOAK_USERNAME_CLAIM": " email "})
    assert settings.keycloak_username_claim == "email"


def _idp():
    return SimpleNamespace(public_key="unused", client_id="giswater-api")


def _user_from_payload(
    payload: dict,
    username_claim: str = "preferred_username",
    settings: TenantSettings | None = None,
):
    if settings is None:
        settings = TenantSettings(keycloak_tenant_id_required=False)
    with patch("app.auth.session.jwt.decode", return_value=payload):
        return verify_token("token", _idp(), username_claim=username_claim, settings=settings)


def test_verify_token_uses_configured_claim():
    user = _user_from_payload(
        {"sub": "uuid", "preferred_username": "alice", "db_user": "alice_db"},
        username_claim="db_user",
    )
    assert user.preferred_username == "alice_db"
    assert user.db_role == "alice_db"
    assert user.sub == "uuid"


def test_verify_token_missing_custom_claim_falls_back_to_preferred_username():
    user = _user_from_payload(
        {"sub": "uuid", "preferred_username": "alice"},
        username_claim="db_user",
    )
    assert user.preferred_username == "alice"
    assert user.db_role == "alice"


def test_verify_token_falls_back_to_sub():
    user = _user_from_payload({"sub": "uuid"}, username_claim="db_user")
    assert user.preferred_username == "uuid"
    assert user.db_role == "uuid"
    assert user.sub == "uuid"


def test_verify_token_falls_back_to_unknown():
    user = _user_from_payload({}, username_claim="db_user")
    assert user.preferred_username == "unknown"
    assert user.db_role == "unknown"
    assert user.sub == "unknown"


def test_verify_token_own_tenant_is_accepted():
    settings = TenantSettings(keycloak_tenant_id="bgeo360-aya")
    user = _user_from_payload(
        {"sub": "u1", "preferred_username": "alice", "tenant_id": "bgeo360-aya"},
        settings=settings,
    )
    assert user.preferred_username == "alice"


def test_verify_token_another_tenant_is_refused():
    settings = TenantSettings(keycloak_tenant_id="bgeo360-aya")
    with pytest.raises(HTTPException) as exc:
        _user_from_payload({"sub": "u1", "tenant_id": "bgeo360-amsa"}, settings=settings)
    assert exc.value.status_code == 401
    assert "another tenant" in exc.value.detail
    assert exc.value.headers["WWW-Authenticate"] == "Bearer"


def test_verify_token_without_tenant_id_is_refused():
    settings = TenantSettings(keycloak_tenant_id="bgeo360-aya")
    with pytest.raises(HTTPException) as exc:
        _user_from_payload({"sub": "u1"}, settings=settings)
    assert exc.value.status_code == 401


def test_unset_tenant_id_refuses_every_token():
    with pytest.raises(HTTPException) as exc:
        check_tenant_claim({"tenant_id": "bgeo360-aya"}, TenantSettings(keycloak_tenant_id=""))
    assert exc.value.status_code == 401
    assert "KEYCLOAK_TENANT_ID" in exc.value.detail


def test_dedicated_realm_may_turn_the_check_off():
    check_tenant_claim({}, TenantSettings(keycloak_tenant_id="", keycloak_tenant_id_required=False))


def test_check_off_still_compares_when_a_value_is_set():
    with pytest.raises(HTTPException):
        check_tenant_claim(
            {"tenant_id": "x"},
            TenantSettings(keycloak_tenant_id="bgeo360-aya", keycloak_tenant_id_required=False),
        )


def test_build_tenant_keycloak_tenant_id():
    settings = _build_tenant({})
    assert settings.keycloak_tenant_id == ""
    assert settings.keycloak_tenant_id_required is True
    loaded = _build_tenant({"KEYCLOAK_TENANT_ID": " bgeo360-aya ", "KEYCLOAK_TENANT_ID_REQUIRED": "false"})
    assert loaded.keycloak_tenant_id == "bgeo360-aya"
    assert loaded.keycloak_tenant_id_required is False
    body = serialize_tenant_settings(loaded)
    assert "KEYCLOAK_TENANT_ID=bgeo360-aya" in body
    assert "KEYCLOAK_TENANT_ID_REQUIRED=false" in body


def test_admin_username_claim_round_trip():
    payload = TenantIn(
        db=DbSettingsIn(password="secret"),
        auth=AuthSettingsIn(
            mode="keycloak",
            keycloak=KeycloakSettingsIn(
                url="https://auth.example",
                realm="giswater",
                client_id="giswater-api",
                client_secret="secret",
                admin_client_id="admin-cli",
                admin_client_secret="admin-secret",
                callback_uri="https://api.example/callback",
                username_claim=" email ",
            ),
        ),
    )
    created = build_tenant_settings_from_input(payload)
    assert created.keycloak_username_claim == "email"

    kept = build_tenant_settings_from_input(TenantIn(db=DbSettingsIn(password="secret")), existing=created)
    assert kept.keycloak_username_claim == "email"

    reset = build_tenant_settings_from_input(
        TenantIn(
            db=DbSettingsIn(password="secret"),
            auth=AuthSettingsIn(mode="keycloak", keycloak=KeycloakSettingsIn(username_claim="")),
        ),
        existing=created,
    )
    assert reset.keycloak_username_claim == "preferred_username"

    body = serialize_tenant_settings(created)
    assert "KEYCLOAK_USERNAME_CLAIM=email" in body
    assert created.keycloak_tenant_id == ""
    assert created.keycloak_tenant_id_required is True

    bound = build_tenant_settings_from_input(
        TenantIn(
            db=DbSettingsIn(password="secret"),
            auth=AuthSettingsIn(
                mode="keycloak",
                keycloak=KeycloakSettingsIn(tenant_id=" bgeo360-aya ", tenant_id_required=False),
            ),
        ),
        existing=created,
    )
    assert bound.keycloak_tenant_id == "bgeo360-aya"
    assert bound.keycloak_tenant_id_required is False

    kept = build_tenant_settings_from_input(TenantIn(db=DbSettingsIn(password="secret")), existing=bound)
    assert kept.keycloak_tenant_id == "bgeo360-aya"
    assert kept.keycloak_tenant_id_required is False

    cleared = build_tenant_settings_from_input(
        TenantIn(
            db=DbSettingsIn(password="secret"),
            auth=AuthSettingsIn(mode="keycloak", keycloak=KeycloakSettingsIn(tenant_id="")),
        ),
        existing=bound,
    )
    assert cleared.keycloak_tenant_id == ""
    assert cleared.keycloak_tenant_id_required is False


def test_resolve_db_identity_from_context():
    token = DB_IDENTITY_CTX.set(DbIdentity(username="alice", db_role="postgres"))
    try:
        assert _resolve_db_identity() == "postgres"
        assert _resolve_db_identity("anonymous") == "postgres"
        assert _resolve_db_identity("bob") == "bob"
        assert _resolve_db_identity("alice") == "postgres"
        assert _resolve_db_identity("alice", "other") == "other"
    finally:
        DB_IDENTITY_CTX.reset(token)
