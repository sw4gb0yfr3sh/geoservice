"""Run real Osmium and osm2pgsql in a new database with a temporary DATA_ROOT."""

import hashlib
import json
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from local_gis.datasets.areas import storage_key
from local_gis.api import create_app
from local_gis.cli import main
from local_gis.datasets import osm, osm_source
from local_gis.datasets.models import REGION
from local_gis.datasets.osm_layers import CONTEXT, LAYERS
from local_gis.db import connect

pytestmark = pytest.mark.integration
XML = (Path(__file__).parents[1] / "fixtures" / "mainland.osm.xml").read_text()
COMMAND = ["datasets", "import", REGION, "--component", "osm", "--from-local"]


def fixture(root, xml=XML):
    path = root / "input.osm.pbf"
    subprocess.run(["osmium", "cat", "-F", "osm", "-o", path, "--overwrite", "-"],
                   input=xml.encode(), check=True, timeout=30)
    return path


def test_osm(isolated, capsys, monkeypatch):
    root = isolated.data_root
    pbf = fixture(root)
    base = root / "global" / storage_key(REGION)
    args = [*COMMAND, str(pbf)]
    manifest = base / "manifests/catalog.json"
    client = TestClient(create_app(isolated))

    def status():
        catalog = client.get("/datasets").json()
        assert catalog == json.loads(manifest.read_text())
        assert main(["datasets", "list", "--json"]) == 0
        assert catalog == json.loads(capsys.readouterr().out)
        dataset = catalog["regions"][0]["datasets"][0]
        health = client.get("/health").json()
        assert health["ready"] == dataset["ready"]
        assert health["components"][0]["state"] == dataset["state"]
        return dataset

    assert main(args + ["--dry-run"]) == 0
    assert "local PBF" in capsys.readouterr().out
    assert status()["state"] == "absent"
    assert not list((base / "raw/osm").iterdir())
    digest = hashlib.sha256(pbf.read_bytes()).hexdigest()
    assert main(args + ["--sha256", digest]) == 0
    capsys.readouterr()
    ready = status()
    active = ready["active"]
    assert ready["ready"] and ready["state"] == "ready"
    assert active["source"]["source_date"] == "2025-01-02"
    assert active["source"]["sha256"] == digest
    assert active["source"]["source_bytes"] == pbf.stat().st_size
    assert (base / active["source"]["files"][0]).read_bytes() == pbf.read_bytes()
    assert {layer["name"] for layer in active["layers"]} == set(LAYERS) | {"context_" + key for key in CONTEXT}
    with connect(isolated) as conn:
        for layer in active["layers"]:
            assert layer["srid"] == 4326 and layer["size_bytes"] > 0 and not layer["warnings"]
            assert conn.execute(sql.SQL("""
                SELECT count(*),bool_and(ST_IsValid(geom) AND ST_SRID(geom)=4326) FROM {}
            """).format(sql.Identifier(*layer["table"].split(".")))).fetchone() == (layer["records"], True if layer["records"] else None)
            assert conn.execute("""
                SELECT 1 FROM pg_indexes WHERE schemaname=%s AND tablename=%s
                AND indexdef LIKE '%%USING gist (geom)%%'
            """, tuple(layer["table"].split("."))).fetchone()
        assert conn.execute("""
            SELECT osm_type,name,admin_level,ST_Covers(geom, ST_Point(-9.14,38.72,4326)),
                   ST_Covers(geom, ST_Point(-9.147,38.732,4326))
            FROM osm.admin WHERE osm_id=201
        """).fetchone() == ("R", "Município Teste", "7", True, False)
        assert conn.execute("SELECT array_agg(osm_id ORDER BY osm_id) FROM osm.places").fetchone()[0] == [1,2,3]
        assert conn.execute("""
            SELECT name,tags->>'name:en',class,osm_type FROM osm.pois ORDER BY osm_id
        """).fetchall() == [("Café do Teste", "Test Cafe", "cafe", "N"),
                            ("Monte Sintético", None, "peak", "N")]
        assert conn.execute("""
            SELECT osm_type,class,tags->>'surface',ST_X(ST_EndPoint(geom))
            FROM osm.roads WHERE osm_id=105
        """).fetchone() == ("W", "path", "gravel", -10.1)
        assert conn.execute("SELECT class, ST_Dimension(geom) FROM osm.water ORDER BY osm_id").fetchall() == [
            ("stream",1), ("pond",2)]
        assert conn.execute("""
            SELECT osm_id,osm_type,class,ST_NumGeometries(geom),ST_XMin(geom)>-10
            FROM osm.landcover
        """).fetchone() == (202, "R", "forest", 1, True)
        assert conn.execute("SELECT osm_id,ST_Dimension(geom) FROM osm.buildings").fetchone() == (106,2)

    assert main(args + ["--sha256", "0" * 64]) == 1
    capsys.readouterr()
    assert main(args) == 0 and "Unchanged" in capsys.readouterr().out
    assert status() == ready
    assert main(args + ["--force"]) == 0
    capsys.readouterr()
    refreshed = status()["active"]
    assert refreshed["revision_id"] == active["revision_id"] + 1
    with connect(isolated) as conn:
        conn.execute("DROP VIEW osm.roads")
        conn.execute(sql.SQL("DROP TABLE {}.roads").format(sql.Identifier(f"osm_r{refreshed['revision_id']}")))
    # The filesystem mirror describes the last sync. Health detects the missing live table immediately.
    assert not client.get("/health").json()["ready"]
    assert main(args) == 0
    capsys.readouterr()
    repaired = status()
    assert repaired["ready"] and repaired["active"]["revision_id"] > refreshed["revision_id"]
    refreshed = repaired["active"]

    # Delete one outer member from the input. The existing views must survive validation failure.
    fixture(root, XML.replace('ref="102" role="outer"', 'ref="999" role="outer"'))
    assert main(args) == 1
    capsys.readouterr()
    failed = status()
    assert failed["state"] == "failed" and failed["active"] == refreshed
    assert failed["latest_attempt"]["error"]
    with connect(isolated) as conn:
        assert conn.execute("SELECT count(*) FROM osm.admin").fetchone() == (3,)

    fixture(root)
    promote = osm.promote

    def interrupted(*args):
        promote(*args)
        raise KeyboardInterrupt
    monkeypatch.setattr(osm, "promote", interrupted)
    assert main(args + ["--force"]) == 130
    capsys.readouterr()
    assert status()["active"] == refreshed
    assert not list((base / "staging").iterdir())
    with connect(isolated) as conn:
        assert not conn.execute("SELECT FROM pg_namespace WHERE nspname ~ '^osm_stage_'").fetchall()
        assert conn.execute("SELECT count(*) FROM osm.admin").fetchone() == (3,)
        view, = conn.execute("SELECT pg_get_viewdef('osm.admin'::regclass)").fetchone()
        assert refreshed["layers"][0]["table"] in view


def test_invalid_local_pbf(isolated):
    path = isolated.data_root / "bad.pbf"
    path.write_bytes(b"not an OSM file")
    assert main([*COMMAND, str(path)]) == 1
    assert main([*COMMAND, str(path), "--sha256", "0" * 64]) == 1
    assert not list((isolated.data_root / "global" / storage_key(REGION) / "raw/osm").iterdir())
    assert not TestClient(create_app(isolated)).get("/health").json()["ready"]
    with connect(isolated) as conn:
        assert conn.execute("SELECT to_regclass('osm.admin')").fetchone() == (None,)


def test_provider_protocol_to_real_postgis(isolated, monkeypatch):
    # Only the HTTPS transport is synthetic. Process the actual received PBF.
    body = fixture(isolated.data_root).read_bytes()
    digest = hashlib.md5(body, usedforsecurity=False).hexdigest()
    filename = "portugal-250102.osm.pbf"
    url = osm_source.BASE + filename
    downloads = []

    def provider(request):
        if request.url == osm_source.LATEST and request.method == "HEAD":
            return httpx.Response(307, headers={"Location": url})
        if request.url == url and request.method == "HEAD":
            return httpx.Response(200, headers={"Content-Length": str(len(body))})
        if request.url == url + ".md5":
            return httpx.Response(200, content=f"{digest}  {filename}".encode())
        assert request.url == url and request.method == "GET"
        downloads.append(url)
        return httpx.Response(200, content=body)

    client = httpx.Client
    with monkeypatch.context() as patch:
        patch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(provider), **kw))
        assert main(COMMAND[:-1] + ["--dry-run"]) == 0
        assert not downloads
        assert main(COMMAND[:-1]) == main(COMMAND[:-1]) == 0
        assert downloads == [url]
    with connect(isolated) as conn:
        assert conn.execute("SELECT count(*) FROM dataset_revisions").fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM osm.admin").fetchone() == (3,)
    region, = TestClient(create_app(isolated)).get("/datasets").json()["regions"]
    source = region["datasets"][0]["active"]["source"]
    assert source["urls"] == [osm_source.LATEST, url] and source["provider_md5"] == digest
    assert source["provider"] == "Geofabrik" and source["license"] == "ODbL 1.0"
