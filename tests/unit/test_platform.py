import logging

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from local_gis import api
from local_gis.config import Settings
from local_gis.db import SchemaError


@pytest.mark.parametrize("override", [
    {"db_password": ""}, {"db_port": 0}, {"api_port": 65536},
    {"db_timeout_seconds": 11}, {"data_root": "relative"},
])
def test_config_boundaries(override):
    with pytest.raises(ValidationError):
        Settings(**{"db_password": "test-secret", **override})


def test_db_errors_do_not_echo_inputs(monkeypatch, caplog):
    settings = Settings(db_password="test-secret")
    assert "test-secret" not in repr(settings)
    client = TestClient(api.create_app(settings))
    for failure, code, state in [
        (psycopg.OperationalError, "database_unavailable", "unavailable"),
        (SchemaError, "schema_unavailable", "connected"),
    ]:
        def fail(_settings):
            raise failure("test-secret")

        monkeypatch.setattr(api, "connect", fail)
        with caplog.at_level(logging.WARNING):
            response = client.get("/health?private=private-query")
        assert response.status_code == 503
        body = response.json()
        assert (body["code"], body["database"], body["ready"]) == (code, state, False)
        assert "test-secret" not in response.text + caplog.text
        assert "private-query" not in caplog.text


def test_public_contract():
    client = TestClient(api.create_app(Settings(db_password="test")))
    paths = client.get("/openapi.json").json()["paths"]
    assert set(paths) == {"/health", "/datasets", "/reverse-geocode", "/geocode/track", "/maps/gpx"}
    for path in paths:
        assert {"200", "503", "500"} <= paths[path]["post" if path in ("/geocode/track", "/maps/gpx") else "get"]["responses"].keys()
    health = paths["/health"]["get"]["responses"]
    assert health["422"]["content"]["application/json"]["schema"]["$ref"].endswith("/Error")
    assert "X-Update-Check" in health["200"]["headers"]
    form = paths["/maps/gpx"]["post"]["requestBody"]["content"]["multipart/form-data"]["schema"]
    assert set(form["required"]) == {"format", "gpx"}
    assert form["oneOf"] == [{"required": ["style"]}, {"required": ["style_file"]}]
    assert form["properties"]["style_file"]["format"] == "binary"
    assert form["properties"]["style"]["enum"] == ["minimalist", "topographic", "street", "monochrome"]
    assert client.get("/openapi.json").json()["info"]["version"] == "0.5.0"
    for field, bounds in [("width_px", (256, 8192)), ("height_px", (256, 8192)),
                          ("dpi", (72, 600)), ("padding_m", (10, 50000))]:
        number = next(t for t in form["properties"][field]["anyOf"] if t["type"] != "null")
        assert (number["minimum"], number["maximum"]) == bounds
    assert client.post("/health").json()["code"] == "method_not_allowed"
    assert client.get("/missing").json()["code"] == "not_found"
    for path in ("/docs", "/redoc"):
        response = client.get(path)
        assert response.status_code == 200
        assert "/openapi.json" in response.text
        assert "https://" not in response.text
