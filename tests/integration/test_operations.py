"""Operator workflows against disposable PostGIS databases and actual terrain files."""

import json
import subprocess
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from local_gis.datasets.areas import storage_key
from local_gis.api import create_app
from local_gis.cli import main
from local_gis.datasets import freshness, osm_source, terrain
from local_gis.datasets.models import REGION
from local_gis.datasets.publication import publish
from local_gis.db import connect
from tests.integration.test_catalog import SOURCE, build
from tests.integration.test_terrain import COMMAND, assert_queryable, point, synthetic

pytestmark = pytest.mark.integration
FILES = Path(__file__).parents[1] / "fixtures"


def test_metadata_cache_and_single_flight(isolated, monkeypatch):
    client = TestClient(create_app(isolated))
    explicit = "/health?check_updates=true"
    filename = "portugal-261219.osm.pbf"
    source = SOURCE.model_copy(update={"provider": "Geofabrik", "version": filename, "provider_md5": "a" * 32})
    publish(isolated, "osm", source, build)
    remote_name, md5, offline = filename, source.provider_md5, False
    calls = []

    def provider(req):
        calls.append((req.method, str(req.url)))
        if offline:
            raise httpx.ReadTimeout("offline")
        url = osm_source.BASE + remote_name
        if req.url == osm_source.LATEST:
            assert req.method == "HEAD"
            return httpx.Response(302, headers={"location": url})
        if req.url == url:
            assert req.method == "HEAD"
            return httpx.Response(200, headers={"content-length": str(source.source_bytes)})
        assert req.method == "GET" and req.url == url + ".md5"
        return httpx.Response(200, content=f"{md5}  {remote_name}\n".encode())

    def metadata(timeout):
        # A second HTTP caller and CLI share the DB lock. Neither waits for the provider.
        assert client.get(explicit).headers["X-Update-Check"] == "in_progress"
        with httpx.Client(transport=httpx.MockTransport(provider)) as transport:
            try:
                return osm_source.discover(transport)
            except osm_source.ImportFailure:
                return None

    monkeypatch.setattr(osm_source.time, "sleep", lambda _: None)
    monkeypatch.setattr(freshness, "probe", metadata)
    assert client.get("/health").json()["components"][0]["freshness"] == "not_checked"
    assert client.get("/datasets").status_code == 200 and not calls
    response = client.get(explicit)
    entries = response.json()["components"]
    assert response.headers["X-Update-Check"] == "updated"
    assert [i["freshness"] for i in entries] == ["current", "unknown", "unknown", "unknown"]
    checked = entries[0]["checked_at"]
    assert checked and len(calls) == 3
    assert client.get(explicit).headers["X-Update-Check"] == "cached"
    assert client.get("/health").json()["components"] == entries and len(calls) == 3
    remote_name, md5 = "portugal-261220.osm.pbf", "b" * 32
    assert main(["datasets", "check-updates", REGION]) == 0
    assert client.get("/datasets").json()["regions"][0]["datasets"][0]["freshness"] == "newer_available"
    with connect(isolated) as conn:
        conn.execute("UPDATE datasets SET checked_at=now()-interval '2 hours'")
    offline = True
    assert len(calls) == 6
    response = client.get(explicit)
    assert response.status_code == 200 and response.json()["ready"] and len(calls) == 9
    entry = response.json()["components"][0]
    assert entry["freshness"] == "unknown" and entry["checked_at"] != checked
    assert client.get(explicit).headers["X-Update-Check"] == "cached" and len(calls) == 9
    mirror = isolated.data_root / "global" / storage_key(REGION) / "manifests/catalog.json"
    assert json.loads(mirror.read_text()) == client.get("/datasets").json()


def test_restore_drill(isolated, tmp_path, monkeypatch):
    local = tmp_path / "tiles"
    synthetic(local, monkeypatch)
    pbf = tmp_path / "source.osm.pbf"
    subprocess.run(["osmium", "cat", FILES / "mainland.osm.xml", "-o", pbf], check=True)
    assert main(COMMAND + ["all", "--from-local", str(pbf), "--dem-dir", str(local)]) == 0
    assert main(COMMAND + ["hillshade"]) == 0
    previous = terrain.components(isolated)
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise RuntimeError("Interrupted generation")
        patch.setattr(terrain, "contour_layer", fail)
        assert main(COMMAND + ["contours", "--interval-m", "10", "--force"]) == 1
    assert_queryable(isolated)
    assert terrain.components(isolated)["contours"].active == previous["contours"].active
    monkeypatch.setattr(freshness, "probe", lambda _: pytest.fail("local imports have no provider reference"))
    assert main(["datasets", "check-updates", REGION]) == 0
    assert terrain.components(isolated)["contours"].freshness == "current"
    bundle, root = tmp_path / "bundle", tmp_path / "recovered"
    with connect(isolated) as writer:
        writer.execute("SELECT pg_advisory_xact_lock(71342103,hashtext(%s))", (f"{REGION}/terrain",))
        assert main(["backup", str(bundle)]) == 1 and not bundle.exists()
    partial = tmp_path / "interrupted"
    from local_gis.datasets import backup as packs
    with monkeypatch.context() as patch:
        def stop_dump(*args):
            raise RuntimeError("Simulated interruption")
        patch.setattr(packs, "pg_tool", stop_dump)
        assert main(["backup", str(partial)]) == 1
        assert not partial.exists()
        assert main(["pack", "verify", str(partial) + ".partial"]) == 1
    assert main(["backup", str(bundle), "--include-sources"]) == 0
    assert main(["backup", str(bundle)]) == 1
    assert main(["pack", "verify", str(bundle)]) == 0
    manifest = bundle / "manifest.json"
    original = manifest.read_bytes()
    assert json.loads(original)["include_sources"]
    assert any(n.endswith(".pbf") for n in json.loads(original)["files"])
    version = json.loads(original)["postgresql_version"].encode()
    manifest.write_bytes(original.replace(b'"postgresql_version": "' + version,
                                          b'"postgresql_version": "99.' + version.split(b".", 1)[1]))
    assert main(["pack", "restore", str(bundle), "--dry-run"]) == 1
    manifest.write_bytes(original)
    database = "test_restore_" + uuid4().hex
    target = isolated.model_copy(update={"db_name": database, "data_root": root})
    args = ["restore", str(bundle), "--new-data-root", str(root), "--new-database"]
    assert main(args + [isolated.db_name]) == 1 and not root.exists()
    dump = bundle / "database/toc.dat"
    with dump.open("ab") as stream:
        size = stream.tell()
        stream.write(b"bad")
    assert main(["pack", "verify", str(bundle)]) == 1
    assert main(args + [database]) == 1 and not root.exists()
    with dump.open("rb+") as stream:
        stream.truncate(size)
    try:
        assert main(args + [database]) == 0
        assert main(args + [database]) == 1
        assert_queryable(target)
        source = TestClient(create_app(isolated))
        recovered = TestClient(create_app(target))
        assert source.get("/datasets").json() == recovered.get("/datasets").json()
        location = point(30, 30)
        sample = recovered.get("/reverse-geocode", params=location)
        assert sample.status_code == 200 and sample.json()["elevation"]["elevation_m"] == pytest.approx(60, abs=1.5)
        gpx = f'<gpx><trk><trkseg><trkpt lat="{location["lat"]}" lon="{location["lon"]}"/></trkseg></trk></gpx>'
        render = recovered.post("/maps/gpx", files={"gpx": ("route.gpx", gpx)}, data={"style": "topographic", "format": "png"})
        assert render.status_code == 200 and render.content.startswith(b"\x89PNG")
        assert set(json.loads(render.headers["X-Map-Sources"])) == {"coverage", "osm", "dem", "contours", "hillshade"}
        assert main(COMMAND + ["dem", "--force"]) == 0
        assert main(["datasets", "check-updates", REGION]) == 0
        assert terrain.components(isolated)["contours"].freshness == "newer_available"
        assert main(COMMAND + ["contours", "--interval-m", "10"]) == 0
        with monkeypatch.context() as patch:
            patch.setattr(terrain, "profile", lambda *parts: "0" * 64)
            assert main(["datasets", "check-updates", REGION]) == 0
            assert terrain.components(isolated)["contours"].freshness == "newer_available"
        assert_queryable(target)
        print(f"Drill backup bytes {sum(p.stat().st_size for p in bundle.rglob('*') if p.is_file())}, "
              f"database dump {dump.stat().st_size}, restored topographic PNG {len(render.content)}.")
    finally:
        with connect(isolated) as admin:
            admin.autocommit = True
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(database)))


def test_restore_migrates_previous_schema(isolated, tmp_path, monkeypatch):
    from local_gis import db
    from local_gis.datasets.backup import backup, restore

    previous = db.scripts()[:-1]
    assert db.scripts()[-1].name.startswith("007_")
    with connect(isolated) as conn:
        conn.execute("DROP TABLE terrain.revision_tiles, terrain.tile_lines, terrain.tile_generations")
        conn.execute("DELETE FROM schema_migrations WHERE name=%s", (db.scripts()[-1].name,))
    bundle = tmp_path / "schema-six"
    with monkeypatch.context() as patch:
        patch.setattr(db, "scripts", lambda: previous)
        backup(isolated, bundle)
    assert json.loads((bundle / "manifest.json").read_bytes())["schema_level"] == previous[-1].name
    name = "test_forward_" + uuid4().hex
    target = isolated.model_copy(update={"db_name": name, "data_root": tmp_path / "forward"})
    try:
        restore(isolated, bundle, name, target.data_root)
        with connect(target) as conn:
            assert db.check_schema(conn)[0] == db.scripts()[-1].name
            assert conn.execute("SELECT count(*) FROM terrain.tile_generations").fetchone() == (0,)
    finally:
        with connect(isolated) as admin:
            admin.autocommit = True
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
