"""Public multipart and YAML errors before a render can start."""

import pytest
from fastapi.testclient import TestClient

from local_gis.api import create_app
from local_gis.config import Settings
from local_gis.maps.styles import DEFAULT_DIR, MAX_BYTES

BASE = (DEFAULT_DIR / "street.yaml").read_bytes().replace(b"id: street", b"id: custom", 1)
GPX = ("gpx", ("route.gpx", b"<gpx/>"))


def upload(data):
    return ("style_file", ("PRIVATE-FILENAME.yaml", data, "application/octet-stream"))


def error(response, status, code, field):
    assert response.status_code == status
    body = response.json()
    assert body["code"] == code
    message = body["message"]
    assert field.lower() in message.lower()
    assert message.isprintable() and len(message) <= 300
    assert "PRIVATE-FILENAME" not in message


@pytest.fixture
def client():
    return TestClient(create_app(Settings(db_password="unused", gpx_max_bytes=128)))


@pytest.mark.parametrize("data,field", [
    (b"", "style_file"), (b"id: custom\n#\xff", "line 2"),
    (b"id: custom\npage: [", "line"), (BASE.replace(b"id: custom", b"id: street", 1), "id"),
    (BASE.replace(b"page:", b"missing_page:", 1), "page"),
    (BASE + b"\nunexpected: true", "unexpected"),
    (BASE.replace(b"width_mm: 1.05", b"width_mm: -1", 1), "width_mm"),
    (BASE + b"\nid: custom", "duplicate"), (b"id: &style custom", "line 1"),
    (b"id: *style", "line 1"), (b"id: !!str custom", "line 1"),
    (b"page: " + b"[" * 18 + b"]" * 18, "nesting"),
    (b"layers: [" + b"0," * 6050 + b"]", "collection size"),
    (BASE + b'\n"' + b'x' * 340 + b'\\n": 1', "Extra inputs"),
])
def test_style_validation(client, data, field, caplog):
    response = client.post("/maps/gpx", files=[GPX, upload(data)], data={"format": "png"})
    error(response, 422, "invalid_custom_style", field)
    assert response.json()["message"] not in caplog.text and "PRIVATE-FILENAME" not in caplog.text


def test_style_parts(client, monkeypatch, tmp_path):
    options = {"format": "png"}
    for files, data in [([GPX], options), ([GPX, upload(BASE)], dict(options, style="street"))]:
        response = client.post("/maps/gpx", files=files, data=data)
        error(response, 422, "invalid_map_options", "style_file")
        assert "style and style_file" in response.json()["message"]
    for files in ([GPX, ("style_file", (None, "id: custom"))], [GPX, upload(BASE), upload(BASE)]):
        error(client.post("/maps/gpx", files=files, data=options), 422, "invalid_multipart", "style_file")
    for length in (MAX_BYTES + 1, MAX_BYTES * 3):
        error(client.post("/maps/gpx", files=[GPX, upload(b"x" * length)], data=options),
              413, "style_limit", "style_file")
    error(client.post("/maps/gpx", files=[("gpx", ("route", b"x" * 129)), upload(BASE)], data=options),
          413, "upload_limit", "gpx")
    # At exactly 64 KiB the YAML reaches normal page validation.
    error(client.post("/maps/gpx", files=[GPX, upload(BASE.ljust(MAX_BYTES))], data=dict(options, dpi="600")),
          422, "invalid_map_options", "page")
    error(client.post("/geocode/track", files=[GPX, upload(BASE)], data={"options": "{}"}),
          422, "invalid_multipart", "multipart")
    monkeypatch.setenv("STYLES_DIR", str(tmp_path))
    (tmp_path / "custom.yaml").write_bytes(BASE)
    error(client.post("/maps/gpx", files=[GPX], data=dict(options, style="custom")),
          422, "invalid_map_options", "style")
    (tmp_path / "street.yaml").write_text("id: street")
    error(client.post("/maps/gpx", files=[GPX], data=dict(options, style="street")), 503, "invalid_style", "preset")
