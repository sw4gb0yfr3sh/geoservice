"""Validate per-country scope and build indexed, revision-owned context layers."""

import hashlib
from typing import get_args

from psycopg import sql
from psycopg.types.json import Jsonb

from local_gis.datasets.areas import MAINLAND, configured, policy_for
from local_gis.datasets.models import Component, Coverage
from local_gis.datasets.osm_layers import LAYERS, mainland_context, overview_layers, validate_layer
from local_gis.datasets.publication import PublicationError

def coverage(conn, schema, area, extract, outline):
    if area == MAINLAND:
        return conn.execute(
            "SELECT name,ST_AsEWKB(coverage),provenance FROM regions WHERE region_id=%s", (area,)
        ).fetchone()
    iso = area.split("/")[1].upper()
    rows = conn.execute(
        sql.SQL("""
        WITH outline AS (
          SELECT ST_Difference(ST_UnaryUnion(ST_GeomFromGeoJSON(%s::text)),
                  ST_UnaryUnion(ST_GeomFromGeoJSON(%s::text))) geom
        ), country AS (
          SELECT name, a.geom FROM {} a WHERE osm_type='R' AND admin_level='2'
            AND coalesce(tags->>'ISO3166-1:alpha2',tags->>'ISO3166-1')=%s
        ) SELECT name, ST_AsEWKB(ST_Multi(ST_CollectionExtract(ST_Intersection(c.geom,o.geom),3)))
          FROM country c, outline o WHERE ST_IsValid(c.geom) AND ST_Intersects(c.geom,o.geom)
    """).format(sql.Identifier(schema, "admin")),
        (*outline, iso),
    ).fetchall()
    if len(rows) != 1 or not rows[0][1]:
        raise PublicationError(
            f"{area}: expected one complete ISO-tagged admin_level=2 relation inside the extract."
        )
    name, mask = rows[0]
    valid = conn.execute(
        "SELECT ST_IsValid(g) AND NOT ST_IsEmpty(g) FROM (SELECT ST_GeomFromEWKB(%s) g) s", (mask,)
    ).fetchone()[0]
    if not valid:
        raise PublicationError(f"{area}: invalid or empty supported country geometry.")
    cfg = configured().get(area)
    provenance = Coverage(
        version=extract.date,
        provider="OpenStreetMap / Geofabrik",
        source_url=extract.url,
        source_sha256=extract.pbf_sha256,
        license="ODbL 1.0",
        license_url="https://www.openstreetmap.org/copyright",
        attribution="© OpenStreetMap contributors https://www.openstreetmap.org/copyright",
        sha256=hashlib.sha256(mask).hexdigest(),
        srid=4326,
    )
    return (cfg.english_name if cfg else name or iso), mask, provenance.model_dump()


def stage_areas(conn, schema, areas, artifacts):
    masks = {}
    for area, key in areas.items():
        artifact = artifacts[key]
        masks[area] = coverage(conn, schema, area, artifact, artifact.outline)
    return masks


def register_missing(conn, masks):
    for area, (name, mask, provenance) in masks.items():
        conn.execute(
            """INSERT INTO regions(region_id,name,country_code,coverage,provenance)
            VALUES(%s,%s,%s,ST_GeomFromEWKB(%s),%s) ON CONFLICT DO NOTHING""",
            (area, name, area.split("/")[1].upper(), mask, Jsonb(provenance)),
        )
        conn.execute(
            """INSERT INTO datasets(region_id,component) SELECT %s,unnest(%s::text[])
                        ON CONFLICT DO NOTHING""",
            (area, list(get_args(Component))),
        )


def validate_country(conn, schema, area, mask):
    params = (mask,)
    for name in LAYERS:
        found = conn.execute(
            sql.SQL("SELECT EXISTS(SELECT FROM {} WHERE ST_Intersects(geom,ST_GeomFromEWKB(%s)))").format(
                sql.Identifier(schema, name)
            ),
            params,
        ).fetchone()[0]
        if not found:
            raise PublicationError(f"{area}: missing {name} features inside the supported boundary.")
    cfg = configured().get(area) or configured().get("/".join(area.split("/")[:2]))
    if not cfg:
        return
    policy = policy_for(area)
    level = policy.admin_levels
    municipal = next((k for k, v in level.items() if v == "municipality"), None)
    for probe in cfg.sample_places:
        checks = conn.execute(
            sql.SQL("""
            WITH point AS (SELECT ST_Point(%s,%s,4326) g), mask AS (SELECT ST_GeomFromEWKB(%s) g)
            SELECT ST_Covers(mask.g,point.g)
              , EXISTS(SELECT FROM {} p WHERE class IN ('city','town','village')
                         AND p.geom && ST_Expand(point.g,0.15) AND ST_Intersects(p.geom,mask.g)
                         AND ST_DWithin(p.geom::geography,point.g::geography,10000)
                         AND (p.name=%s OR EXISTS(SELECT FROM jsonb_each_text(p.tags) t
                              WHERE (t.key LIKE 'name:%%' OR t.key IN ('int_name','name:latin')) AND t.value=%s)))
              , (%s::text IS NULL OR EXISTS(SELECT FROM {} a WHERE
                    (a.admin_level=%s OR (a.osm_type='R' AND a.osm_id=ANY(%s::bigint[])))
                    AND ST_Covers(a.geom,point.g))) FROM point,mask
        """).format(sql.Identifier(schema, "places"), sql.Identifier(schema, "admin")),
            (probe.lon, probe.lat, mask, probe.name, probe.name, municipal, municipal, policy.municipal_relations),
        ).fetchone()
        if not all(checks):
            missing = ", ".join(label for label, ok in zip(("country coverage", "named place", "municipality"), checks) if not ok)
            raise PublicationError(
                f"{area}: sample {probe.name} failed validation for {missing}."
            )


def promote_countries(conn, staging, revision, masks):
    schema = f"osm_r{revision}"
    conn.execute("SET LOCAL statement_timeout='48h'")
    conn.execute(
        sql.SQL("ALTER SCHEMA {} RENAME TO {}").format(sql.Identifier(staging), sql.Identifier(schema))
    )
    crop = set(masks) == {MAINLAND}
    if crop:
        mainland_context(conn)
    layers = [validate_layer(conn, schema, name, crop_mainland=crop) for name in LAYERS]
    for area, (name, mask, provenance) in masks.items():
        validate_country(conn, schema, area, mask)
        if area != MAINLAND:
            conn.execute(
                "UPDATE regions SET name=%s,coverage=ST_GeomFromEWKB(%s),provenance=%s WHERE region_id=%s",
                (name, mask, Jsonb(provenance), area),
            )
    layers.extend(overview_layers(conn, schema))
    if MAINLAND in masks:
        for name in LAYERS:
            conn.execute(
                sql.SQL("CREATE OR REPLACE VIEW {} AS SELECT * FROM {}").format(
                    sql.Identifier("osm", name), sql.Identifier(schema, name)
                )
            )
    return layers
