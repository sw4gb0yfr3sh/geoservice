import hashlib
from types import SimpleNamespace

import httpx
import pytest

from local_gis.datasets import geofabrik as gf
from local_gis.datasets.osm_plan import estimate
from local_gis.datasets.osm_source import ImportFailure


def test_special_and_whole_europe():
    items = {
        "europe": {"parent": None},
        "russia": {"id": "russia", "parent": None, "iso3166-1:alpha2": ["RU"]},
    }
    for iso, key in (
        ("DE", "germany"),
        ("AT", "austria"),
        ("CH", "switzerland"),
        ("IE", "ireland-and-northern-ireland"),
    ):
        items[key] = {"id": key, "parent": "europe", "iso3166-1:alpha2": [iso]}
    assert gf.selection(items, ["dach", "europe/ch"]) == {
        "europe/at": "austria",
        "europe/ch": "switzerland",
        "europe/de": "germany",
    }
    assert gf.selection(items, ["europe/ru"]) == {"europe/ru": "russia"}
    union = gf.selection(items, ["europe"])
    assert "europe/ru" not in union and set(union.values()) == {"europe"}
    with pytest.raises(ImportFailure):
        gf.selection(items, ["europe", "europe/ru"])


def test_resume_and_verify(tmp_path, monkeypatch):
    data = b"a" * (1 << 20) + b"finish"
    item = gf.Extract(
        "fixture",
        "https://download.geofabrik.de/fixture-260101.osm.pbf",
        "https://download.geofabrik.de/fixture.poly",
        "260101",
        len(data),
        hashlib.md5(data).hexdigest(),
    )

    class Interrupted(httpx.SyncByteStream):
        def __iter__(self):
            yield data[:-6]
            raise httpx.ReadError("synthetic disconnect")

    calls = []

    def handler(req):
        calls.append(req.headers.get("Range"))
        if len(calls) == 1:
            return httpx.Response(200, stream=Interrupted())
        assert calls[-1] == f"bytes={len(data)-6}-"
        return httpx.Response(
            206,
            headers={"Content-Range": f"bytes {len(data)-6}-{len(data)-1}/{len(data)}"},
            content=data[-6:],
        )

    monkeypatch.setattr("time.sleep", lambda n: None)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        path = gf.acquire(client, item, tmp_path)
        assert path.read_bytes() == data and gf.acquire(client, item, tmp_path) == path and len(calls) == 2
        path.write_bytes(b"b" * len(data))
        with pytest.raises(ImportFailure, match="Corrupt cached"):
            gf.acquire(client, item, tmp_path)


def test_plan_refuses_each_disk_and_budget(tmp_path):
    e = gf.Extract(
        "europe",
        "https://download.geofabrik.de/europe-260101.osm.pbf",
        "https://download.geofabrik.de/europe.poly",
        "260101",
        33 << 30,
        "0" * 32,
    )
    cfg = SimpleNamespace(free_space_reserve_gib=1, live_budget_gib=1, import_parallelism=2)
    result = estimate(tmp_path, {"europe/at": "europe"}, [e], cfg, 0, 1, 0, 1)
    assert len(result["refused"]) == 3 and result["cache_mb"] == 0 and result["flat_nodes_bytes"] > 0
    assert result["inputs"][0]["action"] == "download" and result["estimated_build_seconds"] > 0
    capacity = max(result["estimated_db_peak_additional_bytes"], result["download_remaining_bytes"] + result["estimated_work_bytes"]) + (1 << 30)
    cfg.live_budget_gib = None
    shared = estimate(tmp_path, {"europe/at": "europe"}, [e], cfg, 0, capacity, 0, capacity, shared_disk=True)
    assert shared["refused"] == ["Combined DATA_ROOT and PostgreSQL volume demand including reserve"]


def test_selection_freshness_uses_only_metadata(monkeypatch):
    from local_gis.datasets.freshness import compare_selection

    url = "https://download.geofabrik.de/fixture-260101.osm.pbf"
    item = gf.Extract("fixture", url, url.replace(".osm.pbf", ".poly"), "260101", 100, "0" * 32)
    previous = {
        "fixture": {"latest": url, "poly": item.poly, "date": item.date, "bytes": 100, "md5": item.md5}
    }
    monkeypatch.setattr(gf, "describe", lambda c, p: item)
    assert compare_selection(None, previous) == "current"
    previous["fixture"]["md5"] = "1" * 32
    assert compare_selection(None, previous) == "unknown"
    previous["fixture"]["date"] = "251231"
    assert compare_selection(None, previous) == "newer_available"


def test_moving_mirror_pins_verified_dated_asset():
    source = "https://download.geofabrik.de/europe/europe"

    def handler(req):
        name = req.url.path.split("/")[-1]
        assert req.url.host == "download.geofabrik.de"
        if name == "europe-latest.osm.pbf":
            assert req.method == "HEAD"
            return httpx.Response(
                307,
                headers={
                    "Date": "Thu, 01 Jan 2026 10:00:00 GMT",
                    "Location": "https://ftp.gwdg.de/pub/misc/openstreetmap/download.geofabrik.de/europe-latest.osm.pbf",
                },
            )
        if name == "europe-260101.osm.pbf.md5":
            return httpx.Response(404)
        if name.endswith(".md5"):
            return httpx.Response(200, text="b" * 32 + "  " + name[:-4])
        assert name == "europe-251231.osm.pbf" and req.method == "HEAD"
        return httpx.Response(200, headers={"Content-Length": "40000000000"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        e = gf.describe(
            client, {"id": "europe", "urls": {"pbf": source + "-latest.osm.pbf", "poly": source + ".poly"}}
        )
    assert e.date == "251231" and e.url == source + "-251231.osm.pbf" and e.size == 40000000000
