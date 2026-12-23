"""Validate and promote one osm2pgsql flex schema inside the catalog transaction."""

import psycopg
from psycopg import sql

from local_gis.datasets.areas import configured
from local_gis.datasets.models import REGION, Layer
from local_gis.datasets.publication import PublicationError

LAYERS = ("admin", "places", "pois", "roads", "buildings", "water", "landcover")
def validate_layer(conn: psycopg.Connection, schema: str, name: str, *, crop_mainland=True) -> Layer:
    table = sql.Identifier(schema, name)
    reference = f"{schema}.{name}"
    rejected, = conn.execute(sql.SQL("""
        SELECT count(*) FROM {} WHERE layer=%s
    """).format(sql.Identifier(schema, "rejected")), (name,)).fetchone()
    warnings = []
    if rejected:
        warnings.append(f"{rejected} selected geometries could not be assembled and were omitted.")

    # Use the subdivided mask as an indexed lookup. Preserve whole crossing features,
    # including their off-mask vertices. Discard detached offshore polygon components.
    if crop_mainland:
        conn.execute(sql.SQL("""
            DELETE FROM {} AS f WHERE NOT EXISTS (
                SELECT FROM context_mask m WHERE ST_Intersects(m.geom,f.geom)
            )
        """).format(table))
        conn.execute(sql.SQL("""
            UPDATE {} AS f SET geom = (
                SELECT ST_Multi(ST_Collect(d.geom)) FROM ST_Dump(f.geom) d
                WHERE EXISTS (SELECT FROM context_mask m WHERE ST_Intersects(m.geom,d.geom))
            ) WHERE ST_NumGeometries(f.geom) > 1
        """).format(table))
    records, invalid = conn.execute(sql.SQL("""
        SELECT count(*), count(*) FILTER (WHERE geom IS NULL OR ST_IsEmpty(geom)
            OR ST_SRID(geom) <> 4326 OR NOT ST_IsValid(geom)
            OR osm_type NOT IN ('N','W','R') OR osm_id <= 0 OR class = '')
        FROM {}
    """).format(table)).fetchone()
    if not records or invalid:
        raise PublicationError(f"OSM {name} has {records} rows, {invalid} invalid. Check PBF completeness.")
    indexed, = conn.execute("""
        SELECT EXISTS (
            SELECT FROM pg_index i JOIN pg_class x ON x.oid=i.indexrelid
            JOIN pg_am a ON a.oid=x.relam
            JOIN pg_attribute c ON c.attrelid=i.indrelid AND c.attnum=i.indkey[0]
            WHERE i.indrelid=%s::regclass AND i.indisvalid AND a.amname='gist' AND c.attname='geom'
        )
    """, (reference,)).fetchone()
    if not indexed:
        raise PublicationError(f"Missing spatial index for {name}. Check the flex profile.")
    conn.execute(sql.SQL("CREATE UNIQUE INDEX ON {} (osm_type,osm_id)").format(table))
    if name == "admin":
        conn.execute(sql.SQL("CREATE INDEX ON {} (admin_level)").format(table))
    if name == "pois":
        conn.execute(sql.SQL("CREATE INDEX ON {} USING gist ((geom::geography))").format(table))
    conn.execute(sql.SQL("ANALYZE {}").format(table))
    size, = conn.execute("SELECT pg_total_relation_size(%s::regclass)", (reference,)).fetchone()
    return Layer(name=name, table=reference, records=records, srid=4326,
                 size_bytes=size, warnings=warnings)


def mainland_context(conn):
    conn.execute("""
        CREATE TEMP TABLE context_mask ON COMMIT DROP AS
        SELECT ST_Subdivide(ST_Transform(ST_Buffer(ST_Transform(coverage,%s),2000),4326),128) geom
        FROM regions WHERE region_id=%s
    """, (3763, REGION,))
    conn.execute("CREATE INDEX ON context_mask USING gist(geom)")
    conn.execute("ANALYZE context_mask")


def promote(conn: psycopg.Connection, staging: str, revision: int) -> list[Layer]:
    schema = f"osm_r{revision}"
    conn.execute("SET LOCAL statement_timeout = '2h'")
    conn.execute("SET LOCAL lock_timeout = '15s'")
    conn.execute(sql.SQL("ALTER SCHEMA {} RENAME TO {}").format(
        sql.Identifier(staging), sql.Identifier(schema)))
    mainland_context(conn)
    layers = [validate_layer(conn, schema, name) for name in LAYERS]
    policy = configured()[REGION.rsplit("/", 1)[0]]
    level = next(k for k, v in policy.admin_levels.items() if v == "municipality")
    for probe in policy.sample_places:
        passed, = conn.execute(sql.SQL("""
            WITH probe AS (SELECT ST_Point(%s,%s,4326) p)
            SELECT EXISTS (SELECT FROM {} a, probe
                WHERE a.osm_type='R' AND a.admin_level=%s AND a.name IS NOT NULL
                  AND ST_Covers(a.geom,p))
              AND EXISTS (SELECT FROM {} l, probe WHERE l.name=%s
                  AND l.class IN ('city','town') AND ST_DWithin(l.geom::geography,p::geography,10000))
        """).format(sql.Identifier(schema, "admin"), sql.Identifier(schema, "places")),
            (probe.lon, probe.lat, level, probe.name)).fetchone()
        if not passed:
            raise PublicationError(f"Missing {probe.name} place or municipality relation. Check mainland coverage.")
    # Switch all consumers and the catalog pointer together. Keep the prior schema intact.
    for name in LAYERS:
        conn.execute(sql.SQL("CREATE OR REPLACE VIEW {} AS SELECT * FROM {}").format(
            sql.Identifier("osm", name), sql.Identifier(schema, name)))
    return layers + overview_layers(conn, schema)


# Degrees in WGS84 for overview display only. Keep the original country masks for lookup.
CONTEXT = {
    "countries": ("admin", "admin_level='2'"),
    "coastline": ("water", "class='coastline'"),
    "major_roads": ("roads", "class IN ('motorway','trunk','primary')"),
    "major_water": ("water", "class IN ('river','lake','reservoir','sea','strait')"),
    "major_places": ("places", "class IN ('city','town')"),
}


def overview_layers(conn, schema):
    layers = []
    for name, (origin, condition) in CONTEXT.items():
        table = sql.Identifier(schema, "context_" + name)
        conn.execute(
            sql.SQL("""CREATE TABLE {} AS SELECT osm_type,osm_id,class,name,tags,
                     ST_SimplifyPreserveTopology(geom,0.002) geom FROM {} WHERE {}""").format(
                table, sql.Identifier(schema, origin), sql.SQL(condition)
            )
        )
        conn.execute(sql.SQL("CREATE INDEX ON {} USING gist(geom)").format(table))
        conn.execute(sql.SQL("ANALYZE {}").format(table))
        count, invalid = conn.execute(
            sql.SQL(
                "SELECT count(*),count(*) FILTER(WHERE NOT ST_IsValid(geom) "
                "OR ST_IsEmpty(geom) OR ST_SRID(geom)<>4326) FROM {}"
            ).format(table)
        ).fetchone()
        if invalid:
            raise PublicationError(f"Invalid generalized {name} geometry.")
        reference = f"{schema}.context_{name}"
        size = conn.execute("SELECT pg_total_relation_size(%s::regclass)", (reference,)).fetchone()[0]
        layers.append(
            Layer(name="context_" + name, table=reference, records=count, srid=4326, size_bytes=size)
        )
    return layers
