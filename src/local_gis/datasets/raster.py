"""Local-only terrain processing and point sampling. No vertical transformation."""

import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from osgeo import gdal, osr

from local_gis.db.crs import metric_srid
from local_gis.datasets.areas import storage_key
from local_gis.datasets.glo30 import STEP, digest
from local_gis.datasets.models import REGION, Dataset, Layer, Raster
from local_gis.datasets.publication import PublicationError

VERTICAL = "EGM2008 height (EPSG:3855), metres"
NODATA = -9999
OPTIONS = ["TILED=YES", "COMPRESS=DEFLATE", "BIGTIFF=IF_SAFER"]
LIGHT = "Horn hillshade, azimuth 315°, altitude 45°, z factor 1"
WARP = "GLO-30 EPSG:4326, 1 arcsecond, bilinear to 30 m, clipped to mainland"
LOCAL = {"GDAL_PAM_ENABLED": "NO", "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR"}


def wgs84():
    crs = osr.SpatialReference()
    crs.ImportFromEPSG(4326)
    crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return crs


def validate_tile(path, tile):
    with gdal.OpenEx(str(path), gdal.OF_RASTER, allowed_drivers=["GTiff"]) as ds:
        band = ds.GetRasterBand(1)
        expected = (tile.west - STEP / 2, STEP, 0, tile.north + STEP / 2, 0, -STEP)
        if (ds.RasterCount != 1 or ds.RasterXSize != tile.pixels or ds.RasterYSize != tile.pixels
                or not ds.GetSpatialRef() or not ds.GetSpatialRef().IsSame(wgs84())
                or band.DataType != gdal.GDT_Float32 or band.GetUnitType() not in ("", "m")
                or band.GetScale() not in (None, 1) or band.GetOffset() not in (None, 0)
                or not np.allclose(ds.GetGeoTransform(), expected, rtol=0, atol=1e-10)):
            raise PublicationError(f"Incompatible GLO-30 grid or band in {tile.filename}.")
        # A tile can contain genuine zero-height water. Never infer nodata from zero.
        valid = False
        for offset in range(0, tile.pixels, 256):
            data = band.ReadAsArray(0, offset, tile.pixels, min(256, tile.pixels - offset))
            nodata = band.GetNoDataValue()
            if nodata is not None:
                data = data[~np.isnan(data) if math.isnan(nodata) else data != nodata]
            if data.size:
                valid = True
                if not np.isfinite(data).all() or data.min() < -500 or data.max() > 9000:
                    raise PublicationError(f"Invalid surface heights in {tile.filename}.")
        if not valid:
            raise PublicationError(f"No valid samples in {tile.filename}.")


def cutline(conn):
    return conn.execute("""
        SELECT ST_AsText(g), ST_XMin(g), ST_YMin(g), ST_XMax(g), ST_YMax(g), ST_Area(g)
        FROM (SELECT ST_Transform(coverage,%s) g FROM regions WHERE region_id=%s) mask
    """, (metric_srid(), REGION,)).fetchone()


def warp(output, raw, tiles, mask):
    paths = []
    for tile in tiles:
        path = raw / tile.filename
        validate_tile(path, tile)
        paths.append(str(path))
    # A single virtual source lets bilinear interpolation cross tile boundaries.
    with gdal.BuildVRT("", paths, strict=True, VRTNodata=NODATA) as mosaic:
        with gdal.Warp(
            str(output), mosaic, format="GTiff", creationOptions=OPTIONS + ["PREDICTOR=3"],
            dstSRS=f"EPSG:{metric_srid()}", xRes=30, yRes=30, targetAlignedPixels=True,
            outputBounds=mask[1:5], cutlineWKT=mask[0], cutlineSRS=f"EPSG:{metric_srid()}",
            resampleAlg="bilinear", errorThreshold=0, overviewLevel="NONE",
            dstNodata=NODATA, outputType=gdal.GDT_Float32, warpMemoryLimit=128,
        ) as ds:
            ds.GetRasterBand(1).SetUnitType("m")
            ds.SetMetadataItem("VERTICAL_REFERENCE", VERTICAL)


def raster_layer(base, work, revision, component, mask, *, raw=None, tiles=None, dem=None):
    output = work / f"{component}_r{revision}.tif"
    shade = component == "hillshade"
    with gdal.ExceptionMgr(), osr.ExceptionMgr(), gdal.config_options(LOCAL):
        try:
            if shade:
                with gdal.DEMProcessing(str(output), str(dem), "hillshade", format="GTiff",
                                        creationOptions=OPTIONS, alg="Horn", azimuth=315, altitude=45):
                    pass
            else:
                warp(output, raw, tiles, mask)
            with gdal.Open(str(output), gdal.GA_Update) as ds:
                factors = [n for n in (2, 4, 8, 16, 32, 64) if min(ds.RasterXSize, ds.RasterYSize) >= n]
                ds.BuildOverviews("AVERAGE", factors)
            with gdal.Open(str(output)) as ds:
                band = ds.GetRasterBand(1)
                width, height = ds.RasterXSize, ds.RasterYSize
                x, dx, _, y, _, dy = ds.GetGeoTransform()
                nodata = band.GetNoDataValue()
                if (ds.GetSpatialRef().GetAuthorityCode(None) != str(metric_srid()) or (dx, dy) != (30, -30)
                        or nodata != (0 if shade else NODATA) or band.GetOverviewCount() != len(factors)
                        or band.GetBlockSize() != [256, 256]
                        or ds.GetMetadataItem("COMPRESSION", "IMAGE_STRUCTURE") != "DEFLATE"):
                    raise PublicationError("Invalid projected raster. Check GDAL and DATA_ROOT.")
                count = 0
                for row in range(0, height, 256):
                    data = band.ReadAsArray(0, row, width, min(256, height - row))
                    if not np.isfinite(data).all():
                        raise PublicationError("Nonfinite output pixels. Check the source tiles.")
                    count += int(np.count_nonzero(data != nodata))
                if not count or count * 900 < mask[5] * 0.95:
                    raise PublicationError("Less than 95% of the mask has terrain. Check tile coverage.")
        except PublicationError:
            raise
        except RuntimeError as exc:
            raise PublicationError("GDAL failed. Check GeoTIFFs, grid, permissions and free space.") from exc
    info = Raster(sha256=digest(output), bounds=(x, y + height * dy, x + width * dx, y),
                  width=width, height=height, valid_pixels=count, nodata=nodata, overviews=factors)
    relative = f"derived/elevation/{output.name}"
    with output.open("rb") as stream:
        os.fsync(stream.fileno())
    # Hard link with no clobber, even if a restored DB reuses a revision number.
    (base / relative).hardlink_to(output)
    return [Layer(name=component, file=relative, srid=metric_srid(), resolution_m=30,
                  size_bytes=output.stat().st_size, raster=info, processing=LIGHT if shade else WARP,
                  vertical_reference=None if shade else VERTICAL)]


@dataclass(frozen=True)
class Elevation:
    status: Literal["ok", "not_imported", "unavailable", "outside_raster", "nodata"]
    revision: int | None = None
    elevation_m: float | None = None
    source: str = "Copernicus DEM GLO-30 DSM"
    units: str = "m"
    method: str = "nearest pixel of the projected 30 m surface model"
    vertical_reference: str = VERTICAL


def sample_elevation(root: Path, dem: Dataset, *, lat: float, lon: float) -> Elevation:
    """Nearest projected pixel. Callers check exact supported region separately."""
    if dem.component != "dem" or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Supply the DEM dataset and valid WGS84 coordinates.")
    if not dem.active:
        return Elevation("not_imported")
    revision = dem.active.revision_id
    source = dem.active.source.provider
    if not dem.ready:
        return Elevation("unavailable", revision, source=source)
    path = root / "global" / storage_key(dem.active.owner_area) / dem.active.layers[0].file
    with gdal.ExceptionMgr(), osr.ExceptionMgr(), gdal.config_options(LOCAL):
        try:
            with gdal.OpenEx(str(path), gdal.OF_RASTER, allowed_drivers=["GTiff"]) as ds:
                src = wgs84()
                dst = ds.GetSpatialRef()
                if not dst or dst.GetAuthorityCode(None) != str(metric_srid()) or ds.RasterCount != 1:
                    return Elevation("unavailable", revision, source=source)
                dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                x, y, _ = osr.CoordinateTransformation(src, dst).TransformPoint(lon, lat)
                col, row = gdal.ApplyGeoTransform(gdal.InvGeoTransform(ds.GetGeoTransform()), x, y)
                if not (0 <= col < ds.RasterXSize and 0 <= row < ds.RasterYSize):
                    return Elevation("outside_raster", revision, source=source)
                band = ds.GetRasterBand(1)
                value = float(band.ReadAsArray(int(col), int(row), 1, 1)[0, 0])
                if value == band.GetNoDataValue() or not math.isfinite(value):
                    return Elevation("nodata", revision, source=source)
                return Elevation("ok", revision, value, source=source)
        except RuntimeError:
            return Elevation("unavailable", revision, source=source)
