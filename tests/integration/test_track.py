import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from local_gis.api import create_app
from local_gis.cli import main
from local_gis.datasets.models import REGION

pytestmark = pytest.mark.integration
FIXTURES = Path(__file__).parents[1] / "fixtures"
GPX = (FIXTURES / "timestamp-track.xml").read_bytes()
TIME = {"id": "sample", "captured_at": "2025-01-02T10:00:00Z"}
URL = "/geocode/track"


def post(client, options, gpx=GPX):
    return client.post(URL, files={"gpx": ("route.gpx", gpx, "application/gpx+xml")},
                       data={"options": json.dumps(options)})


def test_batch(isolated):
    client = TestClient(create_app(isolated))
    options = dict(timestamps=[TIME, {"id": "later", "captured_at": "2025-01-02T11:00:00Z"},
                               {"id": "early", "captured_at": "2024-12-30T10:00:00Z"},
                               {"id": "missing"}, {"id": "quarter", "captured_at": "2025-01-02T10:00:02.5"},
                               TIME], camera_timezone="Europe/Lisbon", lang="en")
    absent = post(client, options)
    assert absent.status_code == 200
    empty, outside = absent.json()["items"][:2]
    assert empty["status"] == "data_unavailable" and empty["match"]["lon"] == -9.14
    assert outside["status"] == "out_of_coverage"
    pbf = isolated.data_root / "fixture.osm.pbf"
    subprocess.run(["osmium", "cat", FIXTURES / "mainland.osm.xml", "-o", pbf], check=True, timeout=30)
    assert main(["datasets", "import", REGION, "--component", "osm", "--from-local", str(pbf)]) == 0
    response = post(client, options)
    assert response.status_code == 200
    items = response.json()["items"]
    assert [i["id"] for i in items] == [i["id"] for i in options["timestamps"]]
    assert [i["status"] for i in items] == ["matched", "out_of_coverage", "no_match",
                                            "invalid_timestamp", "matched", "matched"]
    assert items[0] == items[-1]
    too_wide = post(client, {"timestamps": [TIME], "clock_offset_seconds": 2, "max_gap_seconds": 3})
    rejected = too_wide.json()["items"][0]
    assert rejected["reason"] == "gap_exceeded" and rejected["rejected_bracket"]["gap_seconds"] == 10
    assert rejected["corrected_utc"] == "2025-01-02T10:00:02Z"
    direct = client.get("/reverse-geocode", params=dict(lat=38.72, lon=-9.14, lang="en")).json()
    assert items[0]["enrichment"] == direct
    assert direct["metadata"]["location"]["city_municipality"] == "Município Teste"
    assert items[1]["match"]["lat"] == 32.65 and items[1]["enrichment"]["coverage"] == "outside"
    assert items[4]["corrected_utc"] == "2025-01-02T10:00:02.500000Z"
    assert items[4]["match"]["gpx_elevation_m"] == 22.5
    assert items[4]["enrichment"]["elevation"]["status"] == "not_imported"


def test_invalid_requests(isolated):
    client = TestClient(create_app(isolated))
    for xml in [b"private", b"<gpx>", b"<!DOCTYPE gpx><gpx/>", b"<svg/>"]:
        response = post(client, {"timestamps": [TIME]}, xml)
        assert response.status_code == 422 and response.json()["code"] == "invalid_gpx"
    for extra in [dict(camera_timezone="../test"), dict(camera_timezone="Does/NotExist"),
                  dict(other=True), dict(max_gap_seconds=0), dict(radius_m=5001),
                  dict(clock_offset_seconds=86401), dict(timestamps=[]), dict(timestamps=[{}])]:
        response = post(client, {"timestamps": [TIME]} | extra)
        assert response.status_code == 422 and response.json()["code"] == "invalid_options"
    assert client.post(URL, json={"filename": "/bad"}).status_code == 415
    assert client.post(URL, files={"gpx": ("route.gpx", GPX)}, data={"options": "{"}).status_code == 422
    assert client.post(URL, files={"other": ("image.jpg", b"private")}).status_code == 422
    for limit, value, code in [("gpx_max_bytes", 100, "upload_limit"), ("track_max_timestamps", 1, "timestamp_limit"),
                               ("gpx_max_points", 2, "point_limit"), ("gpx_max_elements", 4, "xml_limit")]:
        client = TestClient(create_app(isolated.model_copy(update={limit: value})))
        response = post(client, {"timestamps": [TIME, TIME]})
        assert response.status_code == 413 and response.json()["code"] == code


def test_stream_limits_without_content_length(isolated):
    import asyncio

    import httpx

    async def verify():
        settings = isolated.model_copy(update={"gpx_max_bytes": 100, "track_timeout_seconds": 1})
        transport = httpx.ASGITransport(app=create_app(settings))

        async def oversized():
            yield b"--test\r\nContent-Disposition: form-data; name=\"gpx\"; filename=\"track\"\r\n\r\n"
            for _ in range(18):
                yield b"x" * 65536

        async def stalled():
            yield b"--test\r\n"
            await asyncio.sleep(2)

        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers = {"Content-Type": "multipart/form-data; boundary=test"}
            for stream, status, code in [(oversized, 413, "upload_limit"), (stalled, 503, "track_timeout")]:
                response = await client.post(URL, headers=headers, content=stream())
                assert "content-length" not in response.request.headers
                assert (response.status_code, response.json()["code"]) == (status, code)

    asyncio.run(verify())
