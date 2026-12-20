"""WGS84 coordinates are named at call sites. PostGIS expects x=lon, y=lat."""

import psycopg

from local_gis.datasets.models import REGION


def covers(conn: psycopg.Connection, *, lat: float, lon: float, region: str = REGION) -> bool:
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Check latitude and longitude ranges")
    row = conn.execute("""
        SELECT ST_Covers(coverage, ST_Point(%s,%s,4326))
        FROM regions WHERE region_id = %s
    """, (lon, lat, region)).fetchone()
    if row is None:
        raise ValueError("Unknown region")
    return row[0]
