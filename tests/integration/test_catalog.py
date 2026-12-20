import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from local_gis.api import create_app
from local_gis.cli import main
from local_gis.config import Settings
from local_gis.datasets.models import REGION, Layer, Source
from local_gis.datasets.publication import publish
from local_gis.datasets.storage import sync_manifest
from local_gis.db import connect
from local_gis.db.migrate import migrate
from local_gis.db.spatial import covers

pytestmark = pytest.mark.integration
SOURCE = Source.model_validate_json((Path(__file__).parents[1] / "fixtures/catalog.json").read_bytes())


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    # No synthetic publications, manifest replacements or table drops in the operator DB.
    settings = Settings()
    name = "test_catalog_" + uuid4().hex
    with connect(settings) as admin:
        admin.autocommit = True
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            monkeypatch.setenv("DB_NAME", name)
            monkeypatch.setenv("DATA_ROOT", str(tmp_path))
            migrate(Settings())
            yield Settings()
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


def test_mask():
    with connect(Settings()) as conn:
        for lat, lon in [(38.7223, -9.1393), (41.1496, -8.611), (40.32, -7.61), (37.02, -7.93)]:
            assert covers(conn, lat=lat, lon=lon)
        # Funchal, Ponta Delgada, Badajoz and open water inside the bbox, swapped axes.
        for lat, lon in [(32.65, -16.91), (37.74, -25.67), (38.88, -6.97),
                         (40, -9.45), (-9.1393, 38.7223)]:
            assert not covers(conn, lat=lat, lon=lon)
        with pytest.raises(ValueError):
            covers(conn, lat=38, lon=-8, region="x' OR true --")
        point = conn.execute("""
            SELECT ST_Y(p),ST_X(p),srid,valid FROM (
                SELECT ST_PointN(ST_ExteriorRing(ST_GeometryN(coverage,1)),1) p,
                       ST_SRID(coverage) srid, ST_IsValid(coverage) valid
                FROM regions WHERE region_id=%s
            ) r
        """, (REGION,)).fetchone()
        assert point[2:] == (4326, True)
        assert covers(conn, lat=point[0], lon=point[1])
        assert conn.execute("""
            SELECT 1 FROM pg_indexes WHERE indexname='regions_coverage_gist'
            AND indexdef LIKE '%%USING gist%%'
        """).fetchone()


def build(conn, revision):
    table = f"synthetic_{revision}"
    identifier = sql.Identifier(table)
    conn.execute(sql.SQL("CREATE TABLE {} (geom geometry(Point,4326))").format(identifier))
    conn.execute(sql.SQL("INSERT INTO {} VALUES (ST_Point(-9.14,38.72,4326))").format(identifier))
    records, = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(identifier)).fetchone()
    return [Layer(name="places", table=table, srid=4326, records=records)]


def test_catalog_lifecycle(isolated, capsys):
    client = TestClient(create_app(isolated))
    path = isolated.data_root / "global" / REGION / "manifests/catalog.json"

    def snapshot():
        api = client.get("/datasets")
        assert api.status_code == 200 and str(isolated.data_root) not in api.text
        assert main(["datasets", "list", "--json"]) == 0
        assert api.json() == json.loads(capsys.readouterr().out) == json.loads(path.read_text())
        region, = api.json()["regions"]
        health = client.get("/health").json()
        assert health["ready"] == region["datasets"][0]["ready"]
        for component, dataset in zip(health["components"], region["datasets"], strict=True):
            assert component == {k: dataset[k] for k in (
                "component", "ready", "state", "freshness", "checked_at")}
        return region["datasets"]

    for command in ("validate", "load"):
        assert main(["regions", command]) == 0
    capsys.readouterr()
    assert client.get("/health").json()["reason"] == "no_geographic_data"
    for component in snapshot():
        assert component["state"] == "absent" and not component["ready"]
        assert component["freshness"] == "not_checked" and component["checked_at"] is None
        assert component["active"] is None and component["latest_attempt"] is None
    original = publish(isolated, "osm", SOURCE, build)
    ready = snapshot()[0]
    assert ready["ready"] and ready["active"]["revision_id"] == original
    assert ready["active"]["source"] == SOURCE.model_dump(mode="json")
    assert ready["active"]["layers"][0]["records"] == 1
    with connect(isolated) as conn:
        conn.execute("UPDATE datasets SET freshness='unknown', checked_at=now() WHERE component='osm'")
    sync_manifest(isolated)

    def interrupted(conn, revision):
        build(conn, revision)
        during = snapshot()[0]
        assert during["state"] == "importing" and during["active"] == ready["active"]
        with pytest.raises(RuntimeError, match="already running"):
            publish(isolated, "osm", SOURCE, build)
        raise KeyboardInterrupt("private marker")

    with pytest.raises(KeyboardInterrupt):
        publish(isolated, "osm", SOURCE, interrupted)
    failed = snapshot()[0]
    assert failed["state"] == "failed" and failed["ready"] and failed["freshness"] == "unknown"
    assert failed["active"] == ready["active"] and failed["latest_attempt"]["error"]
    assert "private marker" not in path.read_text()
    assert main(["datasets", "status", REGION]) == 0
    output = capsys.readouterr().out
    assert "failed" in output and "yes" in output and "Synthetic fixture" in output
    with connect(isolated) as conn:
        assert conn.execute("SELECT to_regclass(%s)", (
            "synthetic_" + str(failed["latest_attempt"]["revision_id"]),)).fetchone() == (None,)
        # Simulate SIGKILL after the initial commit, before any work is published.
        conn.execute("""
            INSERT INTO dataset_revisions(region_id,component,source)
            SELECT region_id,component,source FROM dataset_revisions WHERE published
        """)
    current = publish(isolated, "osm", SOURCE, build)
    migrate(isolated)
    last = snapshot()[0]
    assert last["active"]["revision_id"] == current != original
    assert last["freshness"] == "not_checked" and last["checked_at"] is None
    with connect(isolated) as conn:
        assert conn.execute("""
            SELECT state,published FROM dataset_revisions ORDER BY revision_id
        """).fetchall() == [("ready", False), ("failed", False), ("failed", False), ("ready", True)]


def test_failed_initial_and_manifest_repair(isolated, monkeypatch):
    path = isolated.data_root / "global" / REGION / "manifests/catalog.json"
    initial = path.read_bytes()
    with pytest.raises(ValueError):
        publish(isolated, "dem", SOURCE, lambda conn, revision: [])
    dataset = TestClient(create_app(isolated)).get("/datasets").json()["regions"][0]["datasets"][1]
    assert dataset["state"] == "failed" and not dataset["ready"]
    final = path.read_bytes()
    path.write_bytes(initial)

    def fail(*args):
        raise OSError("replacement failed")

    with monkeypatch.context() as patch:
        patch.setattr("os.replace", fail)
        with pytest.raises(OSError):
            sync_manifest(isolated)
    assert path.read_bytes() == initial and list(path.parent.iterdir()) == [path]
    assert main(["datasets", "sync"]) == 0
    assert path.read_bytes() == final


def test_committed_revision_survives_manifest_error(isolated, monkeypatch):
    import os
    original_replace = os.replace

    def builder(conn, revision):
        def fail(*args):
            raise OSError("disk full")
        monkeypatch.setattr("os.replace", fail)
        return build(conn, revision)

    with pytest.raises(RuntimeError, match="published"):
        publish(isolated, "osm", SOURCE, builder)
    client = TestClient(create_app(isolated))
    assert client.get("/health").json()["ready"]
    monkeypatch.setattr("os.replace", original_replace)
    path = sync_manifest(isolated)
    assert json.loads(path.read_text()) == client.get("/datasets").json()


def test_definition_drift_fails_closed(isolated):
    with connect(isolated) as conn:
        conn.execute("UPDATE regions SET name='Unreviewed change'")
    client = TestClient(create_app(isolated))
    for path in ("/health", "/datasets"):
        response = client.get(path)
        assert response.status_code == 503
        assert response.json()["code"] == "schema_unavailable"
    assert main(["regions", "load"]) == 1
