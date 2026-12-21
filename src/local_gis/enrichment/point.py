"""Offline lookups against immutable layers from one catalog snapshot."""

from contextlib import contextmanager
from functools import partial

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from pydantic import ValidationError

from local_gis.config import Settings
from local_gis.datasets.catalog import inventory
from local_gis.datasets.models import REGION
from local_gis.datasets.raster import sample_elevation
from local_gis.db import SchemaError, check_schema, connect
from local_gis.db.spatial import covers
from local_gis.enrichment.models import (
    GPS, Area, Candidate, Feature, Hierarchy, Location, PointQuery, PointResult, Suggestions,
)


class LookupFailure(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code


def lookup_layers(conn, revision, q, country_code):
    schema = f"osm_r{revision}"
    params = {"lon": q.lon, "lat": q.lat, "lang": "name:" + q.lang,
              "base": "name:" + q.lang.split("-")[0], "radius": q.radius_m}
    point = sql.SQL("ST_Point(%(lon)s,%(lat)s,4326)")
    name = sql.SQL("""COALESCE(NULLIF(tags->>%(lang)s,''), NULLIF(tags->>%(base)s,''),
                              NULLIF(name,''), NULLIF(tags->>'name:pt',''))""")
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(sql.SQL("""
            SELECT DISTINCT ON (admin_level) admin_level, tags->>'border_type' AS border_type,
                   osm_type, osm_id, {name} AS name, count(*) OVER (PARTITION BY admin_level) AS matches
            FROM {table} WHERE ST_Covers(geom,{point}) AND admin_level IN ('2','4','6','7','8')
              AND (admin_level <> '2' OR coalesce(tags->>'ISO3166-1:alpha2',
                          tags->>'ISO3166-1', %(country)s) = %(country)s)
            ORDER BY admin_level, ST_Area(ST_Transform(geom,3763)), osm_type, osm_id
        """).format(table=sql.Identifier(schema, "admin"), name=name, point=point),
            {**params, "country": country_code}).fetchall()
        locality = cur.execute(sql.SQL("""
            SELECT osm_type, osm_id, {name} AS name FROM {table}
            WHERE class IN ('city','town','village','hamlet','locality','suburb','neighbourhood')
              AND ST_Dimension(geom) IN (0,2) AND ST_Covers(geom,{point})
            ORDER BY ST_Area(ST_Transform(geom,3763)), osm_type, osm_id LIMIT 1
        """).format(table=sql.Identifier(schema, "places"), name=name, point=point), params).fetchone()
        candidates = cur.execute(sql.SQL("""
            SELECT osm_type, osm_id, class AS feature_class, {name} AS name,
                   ST_Distance(geom::geography,{point}::geography) AS distance_m
            FROM {table} WHERE ST_DWithin(geom::geography,{point}::geography,%(radius)s)
              AND {name} IS NOT NULL ORDER BY distance_m, osm_type, osm_id LIMIT 20
        """).format(table=sql.Identifier(schema, "pois"), name=name, point=point), params).fetchall()
    levels = {r["admin_level"]: Area(**r) for r in rows}
    district = levels.get("6")
    region = levels.get("4") or district
    region_kind = None
    if region:
        region_kind = "administrative_region" if "4" in levels else "district"
    hierarchy = Hierarchy(country=levels.get("2"), country_code=country_code, region=region,
                          region_kind=region_kind,
                          district=district, municipality=levels.get("7"), parish=levels.get("8"),
                          locality=Feature(**locality) if locality else None)
    warnings = []
    if any(r["matches"] > 1 for r in rows):
        warnings.append("overlapping_admin")
    if any(r["name"] is None for r in rows):
        warnings.append("unnamed_admin")
    if hierarchy.municipality is None:
        warnings.append("missing_municipality")
    return hierarchy, [Candidate(**r) for r in candidates], warnings


def suggestions(q, hierarchy, nearby, elevation):
    def name(feature):
        return feature.name if feature else None

    gps = GPS(latitude=q.lat, longitude=q.lon)
    if elevation and elevation.status == "ok":
        gps.altitude_m = elevation.elevation_m
        gps.altitude_source = elevation.source
    location = Location(country_name=name(hierarchy.country), country_code=hierarchy.country_code,
                        province_state=name(hierarchy.region), city_municipality=name(hierarchy.municipality),
                        sublocation=name(hierarchy.locality) or name(hierarchy.parish))
    return Suggestions(gps=gps, location=location,
                       keyword_candidates=list(dict.fromkeys(c.name for c in nearby)))


@contextmanager
def coordinate_reader(settings: Settings):
    """One read-only catalog snapshot for all points in a request."""
    try:
        with connect(settings) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            check_schema(conn)
            region = inventory(conn, settings.data_root).regions[0]
            yield partial(lookup_coordinate, conn, settings, region)
    except (SchemaError, ValidationError, psycopg.ProgrammingError) as exc:
        raise LookupFailure(503, "schema_unavailable", "Check migrations and the published OSM layers.") from exc
    except psycopg.Error as exc:
        raise LookupFailure(503, "database_unavailable", "Check database connectivity and retry.") from exc


def lookup_coordinate(conn, settings, region, q: PointQuery) -> PointResult:
    inside = covers(conn, lat=q.lat, lon=q.lon, region=q.region)
    hierarchy, nearby, warnings = Hierarchy(), [], []
    revision = elevation = None
    if inside:
        datasets = {d.component: d for d in region.datasets}
        if not datasets["osm"].ready:
            raise LookupFailure(503, "osm_unavailable", "Import the mainland OSM component and retry.")
        revision = datasets["osm"].active.revision_id
        hierarchy, nearby, warnings = lookup_layers(conn, revision, q, region.country_code)
        elevation = sample_elevation(settings.data_root, datasets["dem"], lat=q.lat, lon=q.lon)
        if elevation.status != "ok":
            warnings.append("dem_" + elevation.status)
    else:
        warnings.append("outside_coverage")
    return PointResult(region=q.region, coverage="inside" if inside else "outside",
                       coverage_version=region.coverage.version, osm_revision=revision, hierarchy=hierarchy,
                       nearby=nearby, elevation=elevation, metadata=suggestions(q, hierarchy, nearby, elevation),
                       warnings=warnings)


def enrich_coordinate(settings: Settings, q: PointQuery) -> PointResult:
    if q.region != REGION:
        raise LookupFailure(422, "unsupported_region", f"Use the supported region {REGION}.")
    with coordinate_reader(settings) as lookup:
        return lookup(q)
