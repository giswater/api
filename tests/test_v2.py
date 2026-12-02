"""
Copyright © 2026 by BGEO. All rights reserved.
The program is free software: you can redistribute it and/or modify it under the terms of the GNU
General Public License as published by the Free Software Foundation, either version 3 of the License,
or (at your option) any later version.
"""

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.constants import TENANT_PREFIXES
from app.tenancy import state
from app.schemas.om.mincut_models import (
    GetMincutResponse,
    GetMincutsResponse,
    MincutState,
    OmMincut,
    OmMincutValve,
)
from tests.helpers import api, assert_ready
from tests.test_om import _create_mincut, _delete_mincut

_GEOM_COLUMNS = ("anl_the_geom", "exec_the_geom", "polygon_the_geom")
_CHILD_COLLECTIONS = ("arcs", "valves", "nodes", "connecs", "hydrometers")
_CHILD_GEOM_COLLECTIONS = ("arcs", "valves", "nodes", "connecs")


def _assert_bbox(bbox) -> None:
    assert bbox is not None
    assert set(bbox) == {"x1", "y1", "x2", "y2"}
    assert bbox["x1"] <= bbox["x2"]
    assert bbox["y1"] <= bbox["y2"]
    assert -180 <= bbox["x1"] <= 180
    assert -180 <= bbox["x2"] <= 180
    assert -90 <= bbox["y1"] <= 90
    assert -90 <= bbox["y2"] <= 90


def _assert_bbox_or_none(bbox) -> None:
    if bbox is not None:
        _assert_bbox(bbox)


def _assert_init(point) -> None:
    assert point is not None
    assert set(point) == {"x", "y"}
    assert -180 <= point["x"] <= 180
    assert -90 <= point["y"] <= 90


def _assert_init_or_none(point) -> None:
    if point is not None:
        _assert_init(point)


def _assert_geojson_or_none(value) -> None:
    if value is None:
        return
    assert isinstance(value, dict)
    assert "type" in value
    assert "coordinates" in value


def test_om_mincut_rejects_unknown_columns():
    with pytest.raises(ValidationError):
        OmMincut.model_validate({"id": 1, "not_a_column": True})


def test_om_mincut_state_roundtrip():
    row = OmMincut.model_validate({"id": 1, "mincut_state": 0, "mincut_class": 1})
    assert row.mincut_state == MincutState.PLANIFIED
    dumped = row.model_dump(mode="json", exclude_unset=True)
    assert dumped["mincut_state"] == 0
    assert dumped["mincut_class"] == 1
    assert "anl_the_geom" not in dumped
    assert "bbox" not in dumped
    assert "init" not in dumped


def test_om_mincut_bbox_roundtrip():
    row = OmMincut.model_validate({"id": 1, "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4}})
    dumped = row.model_dump(mode="json", exclude_unset=True)
    assert dumped["bbox"] == {"x1": 1.0, "y1": 2.0, "x2": 3.0, "y2": 4.0}


def test_om_mincut_init_roundtrip():
    row = OmMincut.model_validate({"id": 1, "init": {"x": 2.1, "y": 41.4}})
    dumped = row.model_dump(mode="json", exclude_unset=True)
    assert dumped["init"] == {"x": 2.1, "y": 41.4}


def test_v2_mincut_responses_use_flat_body():
    envelope = {
        "status": "Accepted",
        "message": {"level": 3, "text": "ok"},
        "version": {"api": "1.7.0", "db": "4.16.0"},
    }
    GetMincutsResponse.model_validate({**envelope, "body": {"mincuts": [{"id": 1}]}})
    GetMincutResponse.model_validate(
        {
            **envelope,
            "body": {
                "mincut": {"id": 1, "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4}, "init": {"x": 2.1, "y": 41.4}},
                "arcs": [],
                "valves": [],
                "nodes": [],
                "connecs": [],
                "hydrometers": [],
                "conflicts": [],
            },
        }
    )
    with pytest.raises(ValidationError):
        GetMincutResponse.model_validate(
            {
                **envelope,
                "body": {
                    "mincut": {"id": 1},
                    "arcs": [],
                    "valves": [],
                    "nodes": [],
                    "connecs": [],
                    "hydrometers": [],
                    "conflicts": [],
                    "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4},
                },
            }
        )
    with pytest.raises(ValidationError):
        GetMincutsResponse.model_validate(
            {
                **envelope,
                "body": {"form": {}, "feature": {}, "data": {"mincuts": [{"id": 1}]}},
            }
        )


def test_om_mincut_valve_parses_flags():
    valve = OmMincutValve.model_validate({"id": 1, "node_id": 99, "proposed": True, "unaccess": False})
    assert valve.node_id == 99
    assert valve.proposed is True
    assert valve.unaccess is False
    dumped = valve.model_dump(mode="json", exclude_unset=True)
    assert "the_geom" not in dumped


def _with_version_flags(**flags):
    tenant = state.registry.get("test")
    assert tenant is not None
    original = tenant.settings
    tenant.settings = replace(original, **flags)
    return original


def test_api_v2_disabled_hides_v2(client: TestClient, default_params):
    original = _with_version_flags(api_v2=False)
    try:
        hidden = client.get(api("/om/mincuts", "v2"), params=default_params)
        assert hidden.status_code == 404
        assert hidden.json()["detail"] == "API version disabled"
        openapi = client.get(f"{TENANT_PREFIXES['v2']}/openapi.json")
        assert openapi.status_code == 404
        assert client.get(api("/health")).status_code == 200
    finally:
        state.registry.get("test").settings = original


def test_api_v1_disabled_hides_v1(client: TestClient):
    original = _with_version_flags(api_v1=False)
    try:
        hidden = client.get(api("/health"))
        assert hidden.status_code == 404
        assert hidden.json()["detail"] == "API version disabled"
        assert client.get(api("/health", "v2")).status_code == 200
    finally:
        state.registry.get("test").settings = original


def test_v2_health_and_openapi_include_mincuts(client: TestClient):
    health = client.get(api("/health", "v2"))
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    openapi = client.get(f"{TENANT_PREFIXES['v2']}/openapi.json")
    assert openapi.status_code == 200
    paths = openapi.json()["paths"]
    assert "/om/mincuts" in paths
    assert "/om/mincuts/{mincut_id}" in paths
    assert "/basic/getlist" not in paths
    list_params = {p["name"] for p in paths["/om/mincuts"]["get"].get("parameters", [])}
    assert "includeGeometry" in list_params
    assert "filter" in list_params
    detail_params = {p["name"] for p in paths["/om/mincuts/{mincut_id}"]["get"].get("parameters", [])}
    assert "includeGeometry" in detail_params
    assert "/features/reviews" in paths
    review_params = {p["name"] for p in paths["/features/reviews"]["get"].get("parameters", [])}
    assert "filter" in review_params
    assert "limit" in review_params
    assert "status" not in review_params

    schemas = openapi.json()["components"]["schemas"]
    assert "mincuts" in schemas["GetMincutsData"]["properties"]
    assert "form" not in schemas["GetMincutsData"]["properties"]
    assert "data" not in schemas["GetMincutsData"]["properties"]
    assert "mincut" in schemas["GetMincutData"]["properties"]
    assert "bbox" not in schemas["GetMincutData"]["properties"]
    assert "bbox" in schemas["OmMincut"]["properties"]
    assert "init" in schemas["OmMincut"]["properties"]
    assert "form" not in schemas["GetMincutData"]["properties"]
    assert "data" not in schemas["GetMincutData"]["properties"]
    assert schemas["GetMincutsResponse"]["properties"]["body"]["$ref"].endswith("/GetMincutsData")
    assert schemas["GetMincutResponse"]["properties"]["body"]["$ref"].endswith("/GetMincutData")


@pytest.mark.ws
def test_v2_get_mincuts(client: TestClient, default_params):
    assert_ready(client)

    response = client.get(api("/om/mincuts", "v2"), params=default_params)

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "Accepted"
    mincuts = data["body"]["mincuts"]
    assert isinstance(mincuts, list)
    for row in mincuts:
        for col in _GEOM_COLUMNS:
            assert col not in row
        _assert_bbox_or_none(row.get("bbox"))
        _assert_init_or_none(row.get("init"))


@pytest.mark.ws
def test_v2_get_mincuts_include_geometry(client: TestClient, default_params):
    assert_ready(client)

    params = {**default_params, "includeGeometry": "true"}
    response = client.get(api("/om/mincuts", "v2"), params=params)

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "Accepted"
    mincuts = data["body"]["mincuts"]
    assert isinstance(mincuts, list)
    for row in mincuts:
        for col in _GEOM_COLUMNS:
            assert col in row
            geom = row[col]
            _assert_geojson_or_none(geom)
        _assert_bbox_or_none(row.get("bbox"))
        _assert_init_or_none(row.get("init"))


@pytest.mark.ws
@pytest.mark.destructive
def test_v2_get_mincut(client: TestClient, default_params):
    assert_ready(client)
    mincut_id = _create_mincut(client, default_params)
    try:
        response = client.get(api(f"/om/mincuts/{mincut_id}", "v2"), params=default_params)

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "Accepted"
        payload = data["body"]
        assert payload["mincut"]["id"] == mincut_id
        for col in _GEOM_COLUMNS:
            assert col not in payload["mincut"]
        for name in _CHILD_COLLECTIONS:
            assert isinstance(payload[name], list)
            for row in payload[name]:
                assert "result_id" not in row
                assert "the_geom" not in row
        assert isinstance(payload["conflicts"], list)
        for sibling_id in payload["conflicts"]:
            assert isinstance(sibling_id, int)
            assert sibling_id != mincut_id
        _assert_bbox(payload["mincut"]["bbox"])
        _assert_init(payload["mincut"]["init"])
        assert "bbox" not in payload
        assert "init" not in payload
    finally:
        _delete_mincut(client, default_params, mincut_id)


@pytest.mark.ws
@pytest.mark.destructive
def test_v2_get_mincut_include_geometry(client: TestClient, default_params):
    assert_ready(client)
    mincut_id = _create_mincut(client, default_params)
    try:
        params = {**default_params, "includeGeometry": "true"}
        response = client.get(api(f"/om/mincuts/{mincut_id}", "v2"), params=params)

        assert response.status_code == 200
        payload = response.json()["body"]
        assert payload["mincut"]["id"] == mincut_id
        for col in _GEOM_COLUMNS:
            assert col in payload["mincut"]
            _assert_geojson_or_none(payload["mincut"][col])
        for name in _CHILD_GEOM_COLLECTIONS:
            for row in payload[name]:
                assert "the_geom" in row
                _assert_geojson_or_none(row["the_geom"])
        for row in payload["hydrometers"]:
            assert "the_geom" not in row
        _assert_bbox(payload["mincut"]["bbox"])
        _assert_init(payload["mincut"]["init"])
        assert "bbox" not in payload
        assert "init" not in payload
    finally:
        _delete_mincut(client, default_params, mincut_id)


@pytest.mark.ws
def test_v2_get_mincut_not_found(client: TestClient, default_params):
    assert_ready(client)

    response = client.get(api("/om/mincuts/2147483647", "v2"), params=default_params)

    assert response.status_code == 404
    assert "2147483647" in response.json()["detail"]


@pytest.mark.ws
def test_v2_get_mincuts_rejects_bad_filter(client: TestClient, default_params):
    assert_ready(client)

    response = client.get(
        api("/om/mincuts", "v2"),
        params={**default_params, "filter": '{"field":"nope","op":"=","value":1}'},
    )

    assert response.status_code == 422
    assert "Unknown filter field" in response.json()["detail"]


@pytest.mark.ws
@pytest.mark.destructive
def test_v2_get_mincuts_filter_by_id(client: TestClient, default_params):
    assert_ready(client)
    mincut_id = _create_mincut(client, default_params)
    try:
        response = client.get(
            api("/om/mincuts", "v2"),
            params={
                **default_params,
                "filter": json.dumps({"field": "id", "op": "=", "value": mincut_id}),
            },
        )
        assert response.status_code == 200, response.text
        mincuts = response.json()["body"]["mincuts"]
        assert len(mincuts) == 1
        assert mincuts[0]["id"] == mincut_id

        empty = client.get(
            api("/om/mincuts", "v2"),
            params={
                **default_params,
                "filter": json.dumps({"field": "id", "op": "=", "value": 2147483647}),
            },
        )
        assert empty.status_code == 200
        assert empty.json()["body"]["mincuts"] == []
    finally:
        _delete_mincut(client, default_params, mincut_id)
