"""Local-only terrain processing and point sampling. No vertical transformation."""

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from osgeo import gdal, osr

from local_gis.datasets.areas import storage_key
from local_gis.datasets.glo30 import STEP, index, point_cell
from local_gis.datasets.models import Dataset
from local_gis.datasets.publication import PublicationError

VERTICAL = "EGM2008 height (EPSG:3855), metres"
NODATA = -9999
OPTIONS = ["TILED=YES", "COMPRESS=DEFLATE", "BIGTIFF=IF_SAFER"]
LIGHT = "Horn hillshade, azimuth 315°, altitude 45°, z factor 1"
WARP = "Bilinear GLO-30 to aligned 30 m EPSG:3035 grid with two-pixel halo"
LOCAL = {"GDAL_PAM_ENABLED": "NO", "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR"}


def wgs84():
    crs = osr.SpatialReference()
    crs.ImportFromEPSG(4326)
    crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return crs


def validate_tile(path, tile):
    with gdal.OpenEx(str(path), gdal.OF_RASTER, allowed_drivers=["GTiff"]) as ds:
        band = ds.GetRasterBand(1)
        width, height = ds.RasterXSize, ds.RasterYSize
        dx, dy = tile.span / width, tile.span / height
        expected = (tile.west - dx / 2, dx, 0, tile.north + dy / 2, 0, -dy)
        latitude = abs(tile.north - tile.span / 2)
        factor = next(
            n for limit, n in [(50, 1), (60, 1.5), (70, 2), (80, 3), (85, 5), (91, 10)] if latitude < limit
        )
        if (
            ds.RasterCount != 1
            or not math.isclose(dy, STEP)
            or not math.isclose(dx, STEP * factor)
            or not ds.GetSpatialRef()
            or not ds.GetSpatialRef().IsSame(wgs84())
            or band.DataType != gdal.GDT_Float32
            or band.GetUnitType() not in ("", "m")
            or band.GetScale() not in (None, 1)
            or band.GetOffset() not in (None, 0)
            or not np.allclose(ds.GetGeoTransform(), expected, rtol=0, atol=1e-10)
        ):
            raise PublicationError(f"Incompatible GLO-30 grid or band in {tile.filename}.")
        # A tile can contain genuine zero-height water. Never infer nodata from zero.
        valid = False
        for offset in range(0, height, 256):
            data = band.ReadAsArray(0, offset, width, min(256, height - offset))
            nodata = band.GetNoDataValue()
            if nodata is not None:
                data = data[~np.isnan(data) if math.isnan(nodata) else data != nodata]
            if data.size:
                valid = True
                if not np.isfinite(data).all() or data.min() < -500 or data.max() > 9000:
                    raise PublicationError(f"Invalid surface heights in {tile.filename}.")
        if not valid:
            raise PublicationError(f"No valid samples in {tile.filename}.")


@dataclass(frozen=True)
class Elevation:
    status: Literal["ok", "not_imported", "unavailable", "outside_raster", "nodata", "absent_at_source"]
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
    cell = point_cell(lon, lat)
    if not dem.active:
        return Elevation("not_imported" if cell in index() else "absent_at_source")
    revision = dem.active.revision_id
    source = dem.active.source.provider
    if not dem.ready:
        return Elevation("unavailable", revision, source=source)
    if cell in dem.active.source.absent_at_source:
        return Elevation("absent_at_source", revision, source=source)
    path = root / "global" / storage_key(dem.active.owner_area) / dem.active.layers[0].file
    with gdal.ExceptionMgr(), osr.ExceptionMgr(), gdal.config_options(LOCAL):
        try:
            with gdal.OpenEx(str(path), gdal.OF_RASTER, allowed_drivers=["GTiff", "VRT"]) as ds:
                src = wgs84()
                dst = ds.GetSpatialRef()
                if (
                    not dst
                    or dst.GetAuthorityCode(None) != str(dem.active.layers[0].srid)
                    or ds.RasterCount != 1
                ):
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
