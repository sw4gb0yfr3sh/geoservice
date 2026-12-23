"""Shrink the selection and cutline only. Run real GeoTIFF, GDAL, CLI and PostGIS."""

import hashlib
import json
import subprocess
from dataclasses import replace
from pathlib import Path

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from pyproj import Transformer
from local_gis.datasets.terrain_grid import Block
from osgeo import gdal, osr

from local_gis.datasets.areas import storage_key
from local_gis.api import create_app
from local_gis.cli import main
from local_gis.datasets import glo30, terrain
from local_gis.datasets.glo30 import STEP, Tile
from local_gis.datasets.models import REGION
from local_gis.datasets.raster import NODATA, sample_elevation, wgs84
from local_gis.db import connect

pytestmark = pytest.mark.integration
COMMAND = ["datasets", "import", REGION, "--component"]
WEST, NORTH, N = -8.5, 39.5, 120


def point(col, row):
    return dict(lon=WEST + col * STEP, lat=NORTH - row * STEP)


def synthetic(directory, patch, defect=None, *, surface=None):
    directory.mkdir()
    tiles = []
    spacing = STEP * (2 if NORTH > 60 else 1.5 if NORTH > 50 else 1)
    width = round(N * STEP / spacing)
    for index in range(2):
        tile = Tile(f"synthetic_{index}", WEST + index * N * STEP, NORTH, 0, "", N * STEP)
        path = directory / tile.filename
        with gdal.ExceptionMgr(), osr.ExceptionMgr(), gdal.GetDriverByName("GTiff").Create(
            str(path), width, N, 1, gdal.GDT_Float32, options=["COMPRESS=DEFLATE"]
        ) as ds:
            ds.SetSpatialRef(wgs84())
            ds.SetGeoTransform((tile.west - spacing / 2, spacing * (2 if defect == "grid" else 1),
                                0, NORTH + STEP / 2, 0, -STEP))
            band = ds.GetRasterBand(1)
            band.SetNoDataValue(-32768)
            data = np.repeat(np.arange(N, dtype="float32")[:, None], width, axis=1) * 2
            if index == 0:
                data[40:55, 60:75] = -32768
                data[70:80, 60:75] = 0
            if surface is not None:
                data = surface(index).astype("float32")[:, :width]
            if defect == "empty":
                data[:] = -32768
            band.WriteArray(data)
        if defect == "invalid":
            path.write_bytes(b"not a tiff")
        tiles.append(replace(tile, size=path.stat().st_size, etag=hashlib.md5(path.read_bytes()).hexdigest()))
    left, bottom, right, top = Transformer.from_crs(4326, 3035, always_xy=True).transform_bounds(
        WEST, NORTH - N * STEP, WEST + 2*N*STEP, NORTH)
    side = 64
    blocks = [Block(x*side*30,y*side*30,side,tuple(t.name for t in tiles))
              for x in range(int(left//(side*30)),int(right//(side*30))+1)
              for y in range(int(bottom//(side*30)),int(top//(side*30))+1)]
    patch.setattr(terrain, "plan", lambda conn, area: (blocks, tiles, set()))
    patch.setattr(terrain, "probes", lambda area: [("fixture", WEST+10*STEP, NORTH-10*STEP)])
    return tiles


def assert_queryable(settings):
    datasets = terrain.components(settings)
    dem, contours = datasets["dem"], datasets["contours"]
    assert dem.ready and contours.ready and contours.freshness == "current"
    assert contours.active.source.parent_revision == dem.active.revision_id
    layer = dem.active.layers[0]
    assert layer.srid == 3035 and layer.raster.nodata == NODATA and layer.raster.overviews
    assert len(dem.active.source.tile_sha256) == 2

    def sample(x, y):
        return sample_elevation(settings.data_root, dem, **point(x, y))

    for x in [30, 119, 120, 170]:
        result = sample(x, 30)
        assert result.status == "ok" and result.elevation_m == pytest.approx(60, abs=1.5)
        assert result.units == "m" and "EGM2008" in result.vertical_reference
    assert sample(67, 47).status == "nodata"
    assert sample(67, 75).elevation_m == 0
    assert sample(220, 60).status == "ok"
    assert sample(500, 60).status == "outside_raster"
    with connect(settings) as conn:
        count, heights, valid, holes, crossings = conn.execute("""
            SELECT count(*), array_agg(DISTINCT elevation_m ORDER BY elevation_m),
                   bool_and(ST_IsValid(geom) AND ST_SRID(geom)=3035),
                   count(*) FILTER (WHERE ST_DWithin(geom, ST_Transform(ST_Point(%s,%s,4326),3035),60)),
                   sum(ST_Length(geom)) FILTER (WHERE elevation_m=60)
            FROM terrain.tile_lines JOIN terrain.revision_tiles USING(key) WHERE revision_id=%s
        """, (point(67, 47)["lon"], point(67, 47)["lat"], contours.active.revision_id)).fetchone()
        assert count == contours.active.layers[0].records and valid and holes == 0
        assert heights == list(range(0, 221 + 1, 20)) and crossings > 4500
        assert conn.execute("""
            SELECT 1 FROM pg_indexes WHERE schemaname='terrain' AND tablename=%s
            AND indexdef LIKE '%%USING gist%%'
        """, ("tile_lines",)).fetchone()


def test_manual_all_and_refresh(isolated, monkeypatch, capsys):
    root = isolated.data_root
    local = root / "tiles"
    base = root / "global" / storage_key(REGION)
    synthetic(local, monkeypatch)
    pbf = root / "test.osm.pbf"
    xml = Path(__file__).parents[1] / "fixtures/mainland.osm.xml"
    subprocess.run(["osmium", "cat", xml, "-o", pbf], check=True, timeout=30)
    args = COMMAND + ["all", "--from-local", str(pbf), "--dem-dir", str(local)]
    assert main(args + ["--dry-run"]) == 0
    assert not any(d.active for d in terrain.components(isolated).values())
    assert main(args) == 0
    assert_queryable(isolated)
    capsys.readouterr()
    assert main(COMMAND + ["terrain", "--dry-run"]) == 0
    plans = [row for row in capsys.readouterr().out.splitlines() if row.startswith("core ")]
    assert plans and all("dem=verify_reuse contours=verify_reuse hillshade=verify_reuse" in row for row in plans)
    assert main(COMMAND + ["contours", "--interval-m", "10", "--dry-run"]) == 0
    plans = [row for row in capsys.readouterr().out.splitlines() if row.startswith("core ")]
    assert plans and all("contours=generate" in row for row in plans)
    client = TestClient(create_app(isolated))
    for col, row, state in [(30, 30, "ok"), (67, 47, "nodata"), (67, 75, "ok")]:
        result = client.get("/reverse-geocode", params=point(col, row))
        assert result.status_code == 200
        body = result.json()
        coords = point(col, row)
        stamp = "2025-01-02T10:00:00Z"
        gpx = (f'<gpx><trk><trkseg><trkpt lat="{coords["lat"]}" lon="{coords["lon"]}">'
               f'<ele>123</ele><time>{stamp}</time></trkpt></trkseg></trk></gpx>')
        batch = client.post("/geocode/track", files={"gpx": ("route.gpx", gpx)},
                            data={"options": json.dumps({"timestamps": [{"id": "a", "captured_at": stamp}]})})
        assert batch.status_code == 200
        item, = batch.json()["items"]
        assert item["enrichment"] == body and item["match"]["gpx_elevation_m"] == 123
        elevation = body["elevation"]
        assert elevation["status"] == state and elevation["revision"] is not None
        assert body["metadata"]["gps"]["altitude_m"] == elevation["elevation_m"]
        if state == "nodata":
            assert elevation["elevation_m"] is None and "dem_nodata" in body["warnings"]
        else:
            assert elevation["elevation_m"] == pytest.approx(60 if row == 30 else 0, abs=1.5)
            assert body["metadata"]["gps"]["altitude_source"] == elevation["source"]
    first = terrain.components(isolated)
    assert first["osm"].active.revision_id < first["dem"].active.revision_id < first["contours"].active.revision_id
    assert main(args) == 0 and terrain.components(isolated) == first
    assert main(COMMAND + ["hillshade"]) == 0
    shade = terrain.components(isolated)["hillshade"]
    assert shade.ready and shade.active.layers[0].raster.nodata == 0
    assert main(COMMAND + ["contours", "--interval-m", "10"]) == 0
    changed = terrain.components(isolated)["contours"]
    assert changed.active.layers[0].base_interval_m == 10
    real_builder = terrain.contour_layer

    def interrupt(*args, **kwargs):
        real_builder(*args, **kwargs)
        raise RuntimeError("Failure after replacing the view")

    with monkeypatch.context() as patch:
        patch.setattr(terrain, "contour_layer", interrupt)
        assert main(COMMAND + ["contours"]) == 1
    with connect(isolated) as conn:
        assert conn.execute("SELECT FROM terrain.contours WHERE elevation_m=10").fetchone() is not None
    failed = terrain.components(isolated)["contours"]
    assert failed.ready and failed.state == "failed" and failed.active == changed.active
    assert main(COMMAND + ["dem", "--force"]) == 0
    client = TestClient(create_app(isolated))
    status = client.get("/datasets").json()
    assert status == json.loads((base / "manifests/catalog.json").read_text())
    for item in status["regions"][0]["datasets"][2:]:
        assert not item["ready"] and item["freshness"] == "newer_available"
    with connect(isolated) as conn:
        assert not conn.execute("SELECT FROM terrain.contours").fetchone()
    assert main(COMMAND + ["contours"]) == 0
    assert_queryable(isolated)
    current = terrain.components(isolated)
    assert main(COMMAND + ["contours", "--force"]) == 0
    assert terrain.components(isolated)["contours"].active != current["contours"].active
    (base / current["dem"].active.layers[0].file).unlink()
    unavailable = terrain.components(isolated)
    assert not unavailable["dem"].ready and not unavailable["contours"].ready
    assert sample_elevation(root, unavailable["dem"], **point(30, 30)).status == "unavailable"
    assert main(COMMAND + ["dem"]) == 0
    assert terrain.components(isolated)["dem"].ready
    assert main(COMMAND + ["contours"]) == 0
    with connect(isolated) as conn:
        conn.execute("DROP VIEW terrain.contours")
    assert not terrain.components(isolated)["contours"].ready
    assert main(COMMAND + ["contours"]) == 0
    assert_queryable(isolated)
    assert main(["styles", "validate", "topographic"]) == 0
    assert main(COMMAND + ["contours", "--interval-m", "40"]) == 0
    assert main(["styles", "validate", "topographic"]) == 1
    assert main(["styles", "validate", "minimalist"]) == 0


@pytest.mark.parametrize("defect", ["empty", "grid", "invalid"])
def test_failed_raster(isolated, monkeypatch, defect):
    local = isolated.data_root / "tiles"
    synthetic(local, monkeypatch, defect)
    assert main(COMMAND + ["dem", "--from-local", str(local)]) == 1
    dem = terrain.components(isolated)["dem"]
    assert dem.state == "failed" and not dem.ready and dem.latest_attempt.error


def test_plan_and_missing(isolated, capsys, monkeypatch):
    base = isolated.data_root / "global" / storage_key(REGION)
    assert main(COMMAND + ["dem", "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "22 tiles, 779467024 bytes" in output and "free" in output
    assert main(COMMAND + ["dem"]) == 1
    assert main(COMMAND + ["contours"]) == 1
    local = isolated.data_root / "tiles"
    tiles = synthetic(local, monkeypatch)
    path = local / tiles[0].filename
    path.unlink()
    assert main(COMMAND + ["dem", "--from-local", str(local)]) == 1
    path.write_bytes(b"x" * tiles[0].size)
    assert main(COMMAND + ["dem", "--from-local", str(local)]) == 1
    assert not list((isolated.data_root / "sources/dem").rglob("*.tif"))
    dem = terrain.components(isolated)["dem"]
    assert sample_elevation(isolated.data_root, dem, **point(30, 30)).status == "not_imported"


def test_download_and_failed_rebuild(isolated, monkeypatch):
    local = isolated.data_root / "tiles"
    tiles = synthetic(local, monkeypatch)
    requests = []

    def serve(request):
        requests.append(str(request.url))
        return httpx.Response(200, content=(local / request.url.path.split("/")[-1]).read_bytes())

    client = httpx.Client(transport=httpx.MockTransport(serve))
    monkeypatch.setattr(httpx, "Client", lambda **kw: client)
    assert main(COMMAND + ["dem", "--download-dem"]) == 0
    assert requests == [t.url for t in tiles]
    current = terrain.components(isolated)["dem"]
    blocks, _, absent = terrain.plan(None, REGION)
    monkeypatch.setattr(terrain, "plan", lambda conn, area: (blocks, [replace(t, west=0) for t in tiles], absent))
    assert main(COMMAND + ["dem", "--force"]) == 1
    after = terrain.components(isolated)["dem"]
    assert after.ready and after.state == "failed" and after.active == current.active


def test_new_country_terrain_plan_before_publication(isolated, capsys):
    outline = {
        "type": "Polygon",
        "coordinates": [[[14.4, 50.0], [14.5, 50.0], [14.5, 50.1], [14.4, 50.1], [14.4, 50.0]]],
    }
    folder = isolated.data_root / "sources/osm"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index-v1.json").write_text(json.dumps({"features": [{
        "properties": {"id": "czech-republic", "parent": "europe", "iso3166-1:alpha2": ["CZ"]},
        "geometry": outline,
    }]}))
    assert main(["datasets", "terrain-selection", "europe/cz", "--dry-run"]) == 0
    report = capsys.readouterr().out
    assert "provisional footprint" in report and "dem=generate contours=generate hillshade=generate" in report
    assert "Estimated additional final" in report
    with connect(isolated) as conn:
        assert not conn.execute("SELECT FROM regions WHERE region_id='europe/cz'").fetchone()
