"""Register verified coverages without changing published geography behind readers."""

from hashlib import sha256
from pathlib import Path
from typing import get_args

import psycopg
import yaml
from psycopg.types.json import Jsonb

from local_gis.datasets.areas import configured
from local_gis.datasets.models import Component, Definition
from local_gis.db import SchemaError

CONFIG = Path(__file__).resolve().parents[3] / "config" / "regions"


def read_definition() -> tuple[Definition, str]:
    try:
        config = yaml.safe_load((CONFIG / "portugal-mainland.yaml").read_text("utf-8"))
        definition = Definition.model_validate(config)
        geometry = (CONFIG / definition.coverage.file).read_bytes()
    except (ValueError, yaml.YAMLError, OSError) as exc:
        raise SchemaError("Check packaged region configuration") from exc
    if sha256(geometry).hexdigest() != definition.coverage.sha256:
        raise SchemaError("Coverage digest mismatch")
    return definition, geometry.decode("utf-8")


def validate_region(conn: psycopg.Connection) -> tuple[Definition, str]:
    definition, geometry = read_definition()
    validate_coverage(conn, geometry)
    country_id = "/".join(definition.id.split("/")[:2])
    for probe in configured()[country_id].sample_places:
        if not conn.execute("SELECT ST_Covers(ST_GeomFromGeoJSON(%s::text),ST_Point(%s,%s,4326))",
                            (geometry, probe.lon, probe.lat)).fetchone()[0]:
            raise SchemaError(f"Coverage misses configured sample {probe.name}")
    return definition, geometry


def validate_coverage(conn, geometry):
    valid, = conn.execute("""
        WITH mask AS (SELECT ST_GeomFromGeoJSON(%s::text) AS g)
        SELECT ST_SRID(g)=4326 AND ST_GeometryType(g)='ST_MultiPolygon'
            AND NOT ST_IsEmpty(g) AND ST_IsValid(g)
            AND ST_CoveredBy(g,ST_MakeEnvelope(-180,-90,180,90,4326)) FROM mask
    """, (geometry,)).fetchone()
    if not valid:
        raise SchemaError("Provide a valid nonempty WGS84 MultiPolygon coverage.")


def register_area(conn, definition: Definition, geometry: str):
    if sha256(geometry.encode("utf-8")).hexdigest() != definition.coverage.sha256:
        raise SchemaError("Coverage digest mismatch")
    validate_coverage(conn, geometry)
    # Never silently change the coverage behind existing dataset revisions.
    conn.execute("""
        INSERT INTO regions (region_id,name,country_code,coverage,provenance)
        VALUES (%s,%s,%s,ST_GeomFromGeoJSON(%s::text),%s)
        ON CONFLICT (region_id) DO NOTHING
    """, (definition.id, definition.name, definition.country_code, geometry,
          Jsonb(definition.coverage.model_dump())))
    matches, = conn.execute("""
        SELECT name = %s AND country_code = %s AND provenance = %s
            AND ST_OrderingEquals(coverage,ST_GeomFromGeoJSON(%s::text))
        FROM regions WHERE region_id = %s
    """, (definition.name, definition.country_code, Jsonb(definition.coverage.model_dump()),
          geometry, definition.id)).fetchone()
    if not matches:
        raise SchemaError("Region differs from packaged definition. Review migrations.")
    conn.execute("""
        INSERT INTO datasets (region_id,component)
        SELECT %s, unnest(%s::text[]) ON CONFLICT DO NOTHING
    """, (definition.id, list(get_args(Component))))


def load_region(conn: psycopg.Connection) -> None:
    configured()  # Validate all shipped policies, including countries with no loaded coverage.
    definition, geometry = validate_region(conn)
    register_area(conn, definition, geometry)
