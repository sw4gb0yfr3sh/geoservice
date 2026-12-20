"""Only the packaged mainland definition is supported in V1."""

from hashlib import sha256
from pathlib import Path
from typing import get_args

import psycopg
import yaml
from psycopg.types.json import Jsonb

from local_gis.datasets.models import REGION, Component, Definition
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
    valid, = conn.execute("""
        WITH mask AS MATERIALIZED (SELECT ST_GeomFromGeoJSON(%s::text) AS g)
        SELECT ST_SRID(g) = 4326 AND ST_GeometryType(g) = 'ST_MultiPolygon'
            AND ST_IsValid(g) AND NOT ST_IsEmpty(g)
            AND ST_CoveredBy(g, ST_MakeEnvelope(-10,36,-6,43,4326))
            AND ST_Area(ST_Transform(g,3763)) BETWEEN 89000000000 AND 89300000000
            AND ST_Covers(g, ST_Point(-9.1393,38.7223,4326))
            AND ST_Covers(g, ST_Point(-8.611,41.1496,4326))
            AND NOT ST_Covers(g, ST_Point(-6.97,38.88,4326))
        FROM mask
    """, (geometry,)).fetchone()
    if not valid:
        raise SchemaError("Invalid Portugal mainland coverage")
    return definition, geometry


def load_region(conn: psycopg.Connection) -> None:
    definition, geometry = validate_region(conn)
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
          geometry, REGION)).fetchone()
    if not matches:
        raise SchemaError("Region differs from packaged definition. Review migrations.")
    conn.execute("""
        INSERT INTO datasets (region_id,component)
        SELECT %s, unnest(%s::text[]) ON CONFLICT DO NOTHING
    """, (REGION, list(get_args(Component))))
