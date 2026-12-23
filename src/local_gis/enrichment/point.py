"""Offline lookups against immutable layers from one catalog snapshot."""

from contextlib import contextmanager
from functools import partial

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from pydantic import ValidationError

from local_gis.config import Settings
from local_gis.datasets.catalog import inventory
from local_gis.datasets.areas import canonical_id, policy_for
from local_gis.datasets.raster import sample_elevation
from local_gis.db import SchemaError, check_schema, connect
from local_gis.db.spatial import detect_area
from local_gis.enrichment.models import (
    GPS, Area, Candidate, Feature, Hierarchy, Location, PointQuery, PointResult, Suggestions,
)


class LookupFailure(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code


def lookup_layers(conn, revision, q, region):
    policy = policy_for(region.id)
    schema = f"osm_r{revision}"
    preferred = q.lang or next(iter(policy.default_languages), None)
    requested = [preferred, preferred.split("-")[0]] if preferred else []
    params = {"lon": q.lon, "lat": q.lat, "radius": q.radius_m, "area": region.id}
    names = []
    for index, lang in enumerate(dict.fromkeys([*requested, None, *policy.default_languages])):
        if lang is None:
            names.append(sql.SQL("NULLIF(name,'')"))
        else:
            key = f"lang{index}"
            params[key] = "name:" + lang
            names.append(sql.SQL("NULLIF(tags->>{},'')").format(sql.Placeholder(key)))
    name = sql.SQL("COALESCE({})").format(sql.SQL(",").join(names))
    point = sql.SQL("ST_Point(%(lon)s,%(lat)s,4326)")
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(sql.SQL("""
            SELECT DISTINCT ON (admin_level) admin_level, tags->>'border_type' AS border_type,
                   osm_type, osm_id, {name} AS name, count(*) OVER (PARTITION BY admin_level) AS matches
            FROM {table} WHERE ST_Covers(geom,{point}) AND admin_level ~ '^[1-9][0-9]?$'
              AND (ST_Contains(geom,{point}) OR ST_Relate(geom,
                  (SELECT coverage FROM regions WHERE region_id=%(area)s),'T********'))
              AND (admin_level <> '2' OR coalesce(tags->>'ISO3166-1:alpha2',
                          tags->>'ISO3166-1', %(country)s) = %(country)s)
            ORDER BY admin_level, ST_Area(geom::geography), osm_type, osm_id
        """).format(table=sql.Identifier(schema, "admin"), name=name, point=point),
            {**params, "country": region.country_code}).fetchall()
        locality = cur.execute(sql.SQL("""
            SELECT osm_type, osm_id, {name} AS name FROM {table}
            WHERE class IN ('city','town','village','hamlet','locality','suburb','neighbourhood')
              AND ST_Dimension(geom) IN (0,2) AND ST_Covers(geom,{point})
            ORDER BY ST_Area(geom::geography), osm_type, osm_id LIMIT 1
        """).format(table=sql.Identifier(schema, "places"), name=name, point=point), params).fetchone()
        candidates = cur.execute(sql.SQL("""
            SELECT osm_type, osm_id, class AS feature_class, {name} AS name,
                   ST_Distance(geom::geography,{point}::geography) AS distance_m
            FROM {table} WHERE ST_DWithin(geom::geography,{point}::geography,%(radius)s)
              AND {name} IS NOT NULL ORDER BY distance_m, osm_type, osm_id LIMIT 20
        """).format(table=sql.Identifier(schema, "pois"), name=name, point=point), params).fetchall()
    levels = {r["admin_level"]: Area(**r) for r in rows}
    mapped = {role: levels[level] for level, role in policy.admin_levels.items() if level in levels}
    for boundary in levels.values():
        if boundary.osm_type == "R" and boundary.osm_id in policy.municipal_relations:
            mapped.setdefault("municipality", boundary)
    district = mapped.get("district")
    admin_region = mapped.get("region") or district
    place = Feature(**locality) if locality else None
    hierarchy = Hierarchy(mapping=getattr(policy, "id", "generic"), country=mapped.get("country"), country_code=region.country_code,
                          region=admin_region, region_kind=("administrative_region" if mapped.get("region")
                                                           else "district" if district else None),
                          district=district, municipality=mapped.get("municipality"), parish=mapped.get("parish"),
                          locality=mapped.get("locality") or place, covering_place=place)
    warnings = []
    if any(r["matches"] > 1 for r in rows):
        warnings.append("overlapping_admin")
    if any(r["name"] is None for r in rows):
        warnings.append("unnamed_admin")
    if "municipality" in policy.admin_levels.values() and hierarchy.municipality is None:
        warnings.append("missing_municipality")
    return hierarchy, [Candidate(**r) for r in candidates], warnings, sorted(levels.values(), key=lambda a: int(a.admin_level))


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
            regions = {r.id: r for r in inventory(conn, settings.data_root).regions}
            yield partial(lookup_coordinate, conn, settings, regions)
    except (SchemaError, ValidationError, psycopg.ProgrammingError) as exc:
        raise LookupFailure(503, "schema_unavailable", "Check migrations and the published OSM layers.") from exc
    except psycopg.Error as exc:
        raise LookupFailure(503, "database_unavailable", "Check database connectivity and retry.") from exc


def lookup_coordinate(conn, settings, regions, q: PointQuery):
    explicit = None
    if q.region is not None:
        try:
            explicit = canonical_id(q.region)
        except ValueError:
            pass
        if explicit not in regions:
            raise LookupFailure(422, "unsupported_region", "Choose an installed area from /datasets.")
    selected = detect_area(conn, q.lat, q.lon, explicit)
    # A sole mask remains identifiable on V1 outside responses. Multiple masks have no single version.
    region = regions.get(selected or explicit)
    if region is None and len(regions) == 1:
        region = next(iter(regions.values()))
    hierarchy, nearby, warnings, raw = Hierarchy(), [], [], []
    revision = elevation = None
    if selected:
        datasets = {d.component: d for d in region.datasets}
        if not datasets["osm"].ready:
            raise LookupFailure(503, "osm_unavailable", "Import the OSM component for this area and retry.")
        revision = datasets["osm"].active.revision_id
        hierarchy, nearby, warnings, raw = lookup_layers(conn, revision, q, region)
        elevation = sample_elevation(settings.data_root, datasets["dem"], lat=q.lat, lon=q.lon)
        if elevation.status != "ok":
            warnings.append("dem_" + elevation.status)
    else:
        warnings.append("outside_coverage")
    return PointResult(region=region.id if region else None, coverage="inside" if selected else "outside",
                       raw_admin_levels=raw,
                       coverage_version=region.coverage.version if region else None, osm_revision=revision, hierarchy=hierarchy,
                       nearby=nearby, elevation=elevation, metadata=suggestions(q, hierarchy, nearby, elevation),
                       warnings=warnings)


def enrich_coordinate(settings: Settings, q: PointQuery) -> PointResult:
    with coordinate_reader(settings) as lookup:
        return lookup(q)
