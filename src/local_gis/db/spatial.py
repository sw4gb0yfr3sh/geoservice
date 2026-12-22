"""WGS84 coordinates are named at call sites. PostGIS expects x=lon, y=lat."""

import psycopg

from local_gis.datasets.areas import canonical_id
from local_gis.datasets.models import REGION


def covers(conn: psycopg.Connection, *, lat: float, lon: float, region: str = REGION) -> bool:
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Check latitude and longitude ranges")
    row = conn.execute("""
        SELECT ST_Covers(coverage, ST_Point(%s,%s,4326))
        FROM regions WHERE region_id = %s
    """, (lon, lat, canonical_id(region))).fetchone()
    if row is None:
        raise ValueError("Unknown region")
    return row[0]

def detect_area(conn, lat: float, lon: float, area: str | None = None) -> str | None:
    row = conn.execute("""
        SELECT region_id FROM regions
        WHERE (%s::text IS NULL OR region_id=%s) AND ST_Covers(coverage,ST_Point(%s,%s,4326))
        ORDER BY EXISTS (SELECT FROM revision_areas m WHERE m.region_id=regions.region_id
                         AND m.component='osm' AND m.published) DESC,
                 (split_part(region_id,'/',3)<>'') DESC,
                 ST_Area(coverage::geography),region_id COLLATE "C" LIMIT 1
    """, (area, area, lon, lat)).fetchone()
    return row[0] if row else None
