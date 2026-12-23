"""Public HTTP and transactional multi-area catalog tests using only synthetic inputs."""
import json
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.types.json import Jsonb

from local_gis.api import create_app
from local_gis.datasets.areas import LEGACY_MAINLAND, MAINLAND
from local_gis.datasets.models import Definition, Layer, Source
from local_gis.datasets.publication import PublicationError, publish
from local_gis.datasets.region import read_definition, register_area
from local_gis.db import connect, scripts
from local_gis.db.migrate import migrate

pytestmark = pytest.mark.integration
SOURCE = Source.model_validate_json((Path(__file__).parents[1] / "fixtures/catalog.json").read_bytes())


def test_v1_database_copy(isolated):
    # Construct a populated V1 database with original migrations, copy it, upgrade only the copy.
    original = "test_v1_" + uuid4().hex
    copy = original + "_copy"
    with connect(isolated) as admin:
        admin.autocommit = True
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(original)))
        try:
            v1 = isolated.model_copy(update={"db_name": original})
            with connect(v1) as conn:
                conn.execute("CREATE TABLE schema_migrations(name text PRIMARY KEY, applied_at timestamptz DEFAULT now())")
                for path in scripts():
                    if path.name.startswith("005"):
                        break
                    conn.execute(path.read_text())
                    conn.execute("INSERT INTO schema_migrations(name) VALUES(%s)", (path.name,))
                area, geometry = read_definition()
                conn.execute("""INSERT INTO regions VALUES (%s,%s,%s,ST_GeomFromGeoJSON(%s::text),%s)""",
                             (LEGACY_MAINLAND, area.name, area.country_code, geometry, Jsonb(area.coverage.model_dump())))
                conn.execute("""INSERT INTO datasets(region_id,component)
                    SELECT %s,unnest(ARRAY['osm','dem','contours','hillshade'])""", (LEGACY_MAINLAND,))
                conn.execute("CREATE TABLE v1_places(name text)")
                conn.execute("INSERT INTO v1_places VALUES('Lisboa')")
                revision, stamp = conn.execute("""INSERT INTO dataset_revisions
                    (region_id,component,state,published,finished_at,source,layers)
                    VALUES(%s,'osm','ready',true,clock_timestamp(),%s,%s) RETURNING revision_id,finished_at""",
                    (LEGACY_MAINLAND, Jsonb(SOURCE.model_dump(mode="json")), Jsonb([
                        Layer(name="places", table="v1_places", srid=4326, records=1).model_dump()]))).fetchone()
            admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(copy), sql.Identifier(original)))
            upgraded = isolated.model_copy(update={"db_name": copy})
            migrate(upgraded)
            migrate(upgraded)
            with connect(upgraded) as conn:
                assert conn.execute("SELECT region_id,revision_id,finished_at FROM dataset_revisions").fetchone() == (
                    MAINLAND, revision, stamp)
                assert conn.execute("SELECT name FROM v1_places").fetchone() == ("Lisboa",)
            api = TestClient(create_app(upgraded))
            region, = api.get("/datasets").json()["regions"]
            slot = region["datasets"][0]
            assert region["storage"] == f"global/{LEGACY_MAINLAND}/"
            assert slot["ready"] and slot["active"]["area_ids"] == [MAINLAND]
            with connect(v1) as conn:
                assert conn.execute("SELECT region_id FROM regions").fetchone() == (LEGACY_MAINLAND,)
        finally:
            for name in (copy, original):
                admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))


def test_adjacent_areas(isolated):
    # Identical-sized rectangles at the same latitude share the meridian at 21 E.
    # The west fixture uses Greece's semantics; the east uses a generic country policy.
    with connect(isolated) as conn:
        for cc, west in [("GR",20), ("HU",21), ("BG",22)]:
            geom, = conn.execute("SELECT ST_AsGeoJSON(ST_Multi(ST_MakeEnvelope(%s,40,%s,41,4326)))",
                                 (west, west+1)).fetchone()
            area = Definition(id=f"europe/{cc.lower()}", country_code=cc, name=f"Fixture {cc}",
                              coverage=dict(version="synthetic", provider="Synthetic", file=None,
                                source_url="https://example.org/fixture", source_sha256="0"*64,
                                sha256=sha256(geom.encode()).hexdigest(), license="Synthetic",
                                license_url="https://example.org/license", attribution="Invented", srid=4326))
            register_area(conn, area, geom)

    def build(conn, revision):
        schema = sql.Identifier(f"osm_r{revision}")
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        layers = []
        for name in ("admin","places","pois"):
            table = sql.Identifier(f"osm_r{revision}", name)
            conn.execute(sql.SQL("""CREATE TABLE {}(osm_type text,osm_id bigint,name text,tags jsonb,
                            class text,admin_level text,geom geometry(Geometry,4326))""").format(table))
            if name == "admin":
                conn.execute(sql.SQL("""INSERT INTO {} SELECT 'R',id,n,tags::jsonb,'administrative',lvl,
                    ST_MakeEnvelope(w,40,w+1,41,4326) FROM (VALUES
                    (1,20,'Original','{{"name:el":"Δήμος"}}','7'),(2,21,'Kelet','{{}}','7'),
                    (3,22,'Община','{{}}','5'),(4,22,'Селище','{{}}','8')) v(id,w,n,tags,lvl)
                    """).format(table))
            if name == "places":
                conn.execute(sql.SQL("""INSERT INTO {} VALUES ('N',5,'Settlement node','{{}}','town',
                                        NULL,ST_Point(22.5,40.5,4326))""").format(table))
            count, = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()
            layers.append(Layer(name=name, table=f"osm_r{revision}.{name}", records=count,srid=4326))
        return layers

    areas = ("europe/gr","europe/hu","europe/bg")
    revision = publish(isolated, "osm", SOURCE, build, area_ids=areas)
    with connect(isolated) as conn:
        covered, = conn.execute("""SELECT ST_Equals(coverage,ST_MakeEnvelope(20,40,23,41,4326))
                                FROM revision_coverage WHERE revision_id=%s""", (revision,)).fetchone()
        assert covered
    client = TestClient(create_app(isolated))

    def point(lon, **query):
        response = client.get("/reverse-geocode", params={"lat":40.5, "lon":lon, **query})
        assert response.status_code == 200, response.text
        return response.json()

    assert point(20.5)["hierarchy"]["municipality"]["name"] == "Δήμος"
    assert point(21.5)["hierarchy"]["municipality"] is None
    assert point(21.5)["raw_admin_levels"][0]["name"] == "Kelet"
    for lon, mapping, city in [(20.5, "europe/gr", "Δήμος"), (21.5, "generic", None),
                               (22.5, "europe/bg", "Община")]:
        direct = point(lon)
        assert direct["hierarchy"]["mapping"] == mapping
        assert direct["metadata"]["location"]["city_municipality"] == city
        assert "missing_municipality" not in direct["warnings"]
        stamp = "2026-01-01T10:00:00Z"
        track = f'<gpx><trk><trkseg><trkpt lat="40.5" lon="{lon}"><time>{stamp}</time></trkpt></trkseg></trk></gpx>'
        response = client.post("/geocode/track", files={"gpx": ("public.gpx", track)}, data={
            "options": json.dumps({"timestamps": [{"id": "sample", "captured_at": stamp}]})})
        item, = response.json()["items"]
        assert item["status"] == "matched" and item["enrichment"] == direct
    bulgarian = point(22.5)
    assert bulgarian["hierarchy"]["locality"]["admin_level"] == "8"
    assert bulgarian["hierarchy"]["covering_place"]["name"] == "Settlement node"
    assert bulgarian["metadata"]["location"]["sublocation"] == "Селище"
    assert point(21)["region"] == areas[0]
    assert point(21, region=areas[1])["raw_admin_levels"][0]["name"] == "Kelet"
    assert point(21.5,region=areas[0])["coverage"] == "outside"
    assert point(20.5,lang="en")["hierarchy"]["municipality"]["name"] == "Original"
    assert point(20.5)["osm_revision"] == point(21.5)["osm_revision"] == revision
    slots = client.get("/datasets").json()["regions"]
    assert all(r["datasets"][0]["active"]["area_ids"] == sorted(areas) for r in slots if r["id"] in areas)
    assert client.get("/health").json()["area_readiness"] == {MAINLAND:False, **dict.fromkeys(areas,True)}
    with pytest.raises(PublicationError, match="every area"):
        publish(isolated, "osm", SOURCE, build, area_ids=areas[:1])
    def fail_build(conn, revision):
        raise RuntimeError("fixture failure")

    with pytest.raises(RuntimeError, match="fixture failure"):
        publish(isolated, "osm", SOURCE, fail_build, area_ids=areas)
    assert point(20.5)["osm_revision"] == point(21.5)["osm_revision"] == revision
    # Both canonical and V1 names select the same mask even when other areas are installed.
    assert point(20.5,region=MAINLAND) == point(20.5,region=LEGACY_MAINLAND)
