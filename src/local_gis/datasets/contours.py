"""Generate on the padded grid, then assign each line fragment to one grid core."""

from pathlib import Path
from tempfile import TemporaryDirectory

from osgeo import gdal, ogr
from psycopg import sql

from local_gis.datasets.models import Layer, REGION
from local_gis.datasets.publication import PublicationError
from local_gis.datasets.raster import NODATA, VERTICAL
from local_gis.datasets.terrain_tiles import profile
from local_gis.datasets.terrain_grid import PIXEL
from local_gis.db import connect
from local_gis.db.crs import TERRAIN_SRID


def generate(dem, target, interval):
    with gdal.Open(str(dem)) as ds, ogr.GetDriverByName("GPKG").CreateDataSource(str(target)) as out:
        band = ds.GetRasterBand(1)
        if band.GetNoDataValue() != NODATA or ds.GetSpatialRef().GetAuthorityCode(None) != str(TERRAIN_SRID):
            raise PublicationError("Reimport the DEM to restore the expected grid and nodata.")
        band.ComputeStatistics(False)  # sparse coastal cores need exact extrema
        layer = out.CreateLayer("lines", ds.GetSpatialRef(), ogr.wkbLineString, options=["SPATIAL_INDEX=NO"])
        layer.CreateField(ogr.FieldDefn("elevation_m", ogr.OFTReal))
        out.StartTransaction()
        if gdal.ContourGenerate(band, interval, 0, [], 1, NODATA, layer, -1, 0) != gdal.CE_None:
            raise PublicationError("Contour generation failed. Check DEM and staging space.")
        out.CommitTransaction()


def contour_key(tile, interval):
    return profile("clip-east-north-v1", tile.sha256, interval)


def cache_lines(settings, tile, interval, work):
    key = contour_key(tile, interval)
    with connect(settings) as conn:
        conn.execute("SET LOCAL statement_timeout='5min'")
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))
        cached = conn.execute("SELECT records FROM terrain.tile_generations WHERE key=%s", (key,)).fetchone()
        if cached:
            return key, cached[0]
        if not tile.valid_pixels:
            conn.execute("INSERT INTO terrain.tile_generations VALUES (%s,0)", (key,))
            return key, 0
        conn.execute(
            "CREATE TEMP TABLE candidates(height int, geom geometry(LineString,3035)) ON COMMIT DROP"
        )
        with TemporaryDirectory(dir=work) as tmp:
            target = Path(tmp) / "lines.gpkg"
            generate(settings.data_root / tile.file, target, interval)
            with ogr.Open(str(target)) as data, conn.cursor().copy("COPY candidates FROM STDIN") as copy:
                for feature in data.GetLayer(0):
                    height = feature.GetField("elevation_m")
                    if height % interval or not -500 <= height <= 9000:
                        raise PublicationError("Invalid contour height. Check DEM nodata.")
                    copy.write_row((int(height), feature.GetGeometryRef().ExportToWkb().hex()))
        x, y = tile.x, tile.y
        xmax, ymax = x + tile.pixels * PIXEL, y + tile.pixels * PIXEL
        # The east and north edges belong to the neighbouring core if a contour
        # runs along the dividing line. Point-only intersections add no length.
        count = conn.execute(
            """
            WITH bounds AS (SELECT ST_MakeEnvelope(%s,%s,%s,%s,3035) box),
            edges AS (SELECT box, ST_MakeLine(ARRAY[ST_Point(ST_XMin(box),ST_YMax(box),3035),
                 ST_Point(ST_XMax(box),ST_YMax(box),3035),ST_Point(ST_XMax(box),ST_YMin(box),3035)]) edge FROM bounds),
            clipped AS (SELECT height,ST_ClipByBox2D(geom,box::box2d) g,edge FROM candidates,edges),
            parts AS (SELECT height,(ST_Dump(ST_CollectionExtract(CASE WHEN ST_Relate(g,edge,'1********')
                         THEN ST_Difference(g,edge) ELSE g END,2))).geom g FROM clipped WHERE NOT ST_IsEmpty(g))
            INSERT INTO terrain.tile_lines(key,elevation_m,geom)
            SELECT %s,height,g FROM parts WHERE ST_Length(g)>0
        """,
            (x, y, xmax, ymax, key),
        ).rowcount
        conn.execute("INSERT INTO terrain.tile_generations VALUES (%s,%s)", (key, count))
        return key, count


def contour_layer(conn, revision, settings, tiles, area, parent, interval):
    conn.execute("SET LOCAL statement_timeout='5min'")
    count = 0
    for i, tile in enumerate(tiles, 1):
        key, records = cache_lines(settings, tile, interval, settings.data_root / "work")
        conn.execute("INSERT INTO terrain.revision_tiles VALUES (%s,%s)", (revision, key))
        count += records
        if i % 10 == 0:
            print(f"Contours {i}/{len(tiles)} tiles", flush=True)
    name = f"contours_r{revision}"
    table = sql.Identifier("terrain", name)
    conn.execute(sql.SQL("""
        CREATE VIEW {} AS SELECT l.id,l.elevation_m,l.geom FROM terrain.tile_lines l
        JOIN terrain.revision_tiles t USING(key) WHERE t.revision_id={}
    """).format(table, sql.Literal(revision)))
    if area == REGION:
        # Keep the existing SQL view's typmod for callers on upgraded databases.
        conn.execute(sql.SQL("""
            CREATE OR REPLACE VIEW terrain.contours AS
            SELECT id,elevation_m,ST_Transform(geom,3763)::geometry(LineString,3763) geom FROM {}
            WHERE EXISTS (SELECT FROM dataset_revisions WHERE revision_id={} AND published)
        """).format(table, sql.Literal(parent)))
    return [
        Layer(
            name="contours",
            table=f"terrain.{name}",
            records=count,
            srid=TERRAIN_SRID,
            base_interval_m=interval,
            vertical_reference=VERTICAL,
            processing="GDAL contours on halo, clipped to disjoint 30 m grid cores",
        )
    ]
