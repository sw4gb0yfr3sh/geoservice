"""Generate once on the continuous projected grid and COPY into revision storage."""

from osgeo import gdal, ogr
from psycopg import sql

from local_gis.db.crs import metric_srid
from local_gis.datasets.models import Layer
from local_gis.datasets.publication import PublicationError
from local_gis.datasets.raster import LOCAL, NODATA, VERTICAL


def generate(dem, target, interval):
    with gdal.Open(str(dem)) as ds, ogr.GetDriverByName("GPKG").CreateDataSource(str(target)) as out:
        band = ds.GetRasterBand(1)
        if band.GetNoDataValue() != NODATA or ds.GetSpatialRef().GetAuthorityCode(None) != str(metric_srid()):
            raise PublicationError("Reimport the DEM to restore the expected grid and nodata.")
        layer = out.CreateLayer("lines", ds.GetSpatialRef(), ogr.wkbLineString,
                                options=["SPATIAL_INDEX=NO"])
        layer.CreateField(ogr.FieldDefn("elevation_m", ogr.OFTReal))
        out.StartTransaction()
        result = gdal.ContourGenerate(band, interval, 0, [], 1, NODATA, layer, -1, 0)
        if result != gdal.CE_None:
            raise PublicationError("Contour generation failed. Check DEM and staging space.")
        out.CommitTransaction()


def contour_layer(conn, revision, work, dem, parent, interval):
    target = work / "lines.gpkg"
    name = f"contours_r{revision}"
    table = sql.Identifier("terrain", name)
    conn.execute("SET LOCAL statement_timeout='2h'")
    conn.execute("SET LOCAL lock_timeout='15s'")
    conn.execute(sql.SQL("""
        CREATE TABLE {} (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            elevation_m integer NOT NULL,
            geom geometry(LineString,{}) NOT NULL
                CHECK (NOT ST_IsEmpty(geom) AND ST_IsValid(geom) AND ST_Length(geom)>0)
        )
    """).format(table, sql.Literal(metric_srid())))
    with gdal.ExceptionMgr(), ogr.ExceptionMgr(), gdal.config_options(LOCAL):
        try:
            generate(dem, target, interval)
            with ogr.Open(str(target)) as data, conn.cursor() as cursor:
                layer = data.GetLayer(0)
                expected = layer.GetFeatureCount()
                with cursor.copy(sql.SQL("COPY {} (elevation_m,geom) FROM STDIN").format(table)) as copy:
                    for feature in layer:
                        height = feature.GetField("elevation_m")
                        if height % interval or not -500 <= height <= 9000:
                            raise PublicationError("Invalid contour heights. Verify DEM and nodata.")
                        # PostGIS applies the column SRID to two-dimensional WKB.
                        copy.write_row((int(height), feature.GetGeometryRef().ExportToWkb().hex()))
        except PublicationError:
            raise
        except RuntimeError as exc:
            raise PublicationError("GDAL could not generate contours. Check staging space and DEM.") from exc
    count, = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()
    if not count or count != expected:
        raise PublicationError("Empty or incomplete contours. Check interval and raster coverage.")
    conn.execute(sql.SQL("CREATE INDEX ON {} USING gist(geom)").format(table))
    conn.execute(sql.SQL("CREATE INDEX ON {} (elevation_m)").format(table))
    conn.execute(sql.SQL("ANALYZE {}").format(table))
    # Readers of the stable view cannot see contours from a superseded DEM.
    conn.execute(sql.SQL("""
        CREATE OR REPLACE VIEW terrain.contours AS
        SELECT id,elevation_m,geom FROM {}
        WHERE EXISTS (SELECT FROM public.dataset_revisions WHERE revision_id={} AND published)
    """).format(table, sql.Literal(parent)))
    size, = conn.execute("SELECT pg_total_relation_size(%s)", (f"terrain.{name}",)).fetchone()
    return [Layer(name="contours", table=f"terrain.{name}", records=count, size_bytes=size,
                  srid=metric_srid(), base_interval_m=interval, vertical_reference=VERTICAL,
                  processing="GDAL ContourGenerate, zero offset, masked nodata")]
