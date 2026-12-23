"""Immutable raster tiles and relocatable area mosaics."""

import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

import numpy as np
from osgeo import gdal

from local_gis.datasets import glo30
from local_gis.datasets.models import Layer, Raster, RasterTile
from local_gis.datasets.publication import PublicationError
from local_gis.datasets.raster import LIGHT, NODATA, OPTIONS, VERTICAL, WARP
from local_gis.datasets.terrain_grid import HALO, PIXEL
from local_gis.db.crs import TERRAIN_SRID


def profile(*parts):
    return hashlib.sha256(json.dumps([2, gdal.VersionInfo(), *parts], sort_keys=True).encode()).hexdigest()


def warped_tile(out, block, paths):
    # A common point-centred geographic lattice also aligns adjoining latitude bands.
    # This VRT is lazy. GDAL reads only the source windows needed by the small warp.
    step = glo30.STEP
    with gdal.BuildVRT(
        "",
        paths,
        strict=True,
        resolution="user",
        xRes=step,
        yRes=step,
        outputBounds=(-180 - step / 2, -90 + step / 2, 180 - step / 2, 90 + step / 2),
        resampleAlg="bilinear",
        VRTNodata=NODATA,
    ) as mosaic:
        with gdal.Warp(
            str(out),
            mosaic,
            format="GTiff",
            dstSRS=f"EPSG:{TERRAIN_SRID}",
            outputBounds=block.bounds(HALO),
            xRes=PIXEL,
            yRes=PIXEL,
            errorThreshold=0,
            resampleAlg="bilinear",
            overviewLevel="NONE",
            warpOptions=["XSCALE=1", "YSCALE=1"],
            dstNodata=NODATA,
            outputType=gdal.GDT_Float32,
            creationOptions=OPTIONS + ["PREDICTOR=3"],
        ) as ds:
            ds.GetRasterBand(1).SetUnitType("m")
            ds.SetMetadataItem("VERTICAL_REFERENCE", VERTICAL)


def shaded_tile(out, block, dem):
    with gdal.DEMProcessing(
        "", str(dem), "hillshade", format="MEM", alg="Horn", scale=1, azimuth=315, altitude=45
    ) as shade:
        with gdal.Translate(
            str(out), shade, srcWin=[HALO, HALO, block.pixels, block.pixels], creationOptions=OPTIONS
        ):
            pass


def cache_file(component, key):
    return Path("derived", component, str(TERRAIN_SRID), key + ".tif")


def dem_key(block, hashes):
    return profile(WARP, HALO, block.bounds(), [(name, hashes[name + ".tif"]) for name in block.inputs])


def cached_tile(root, component, block, key, build):
    relative = cache_file(component, key)
    path = root / relative
    record = path.with_suffix(".json")
    if record.is_file():
        tile = RasterTile.model_validate_json(record.read_bytes())
        if (
            tile.file == relative.as_posix()
            and (tile.x, tile.y, tile.pixels) == (block.x, block.y, block.pixels)
            and path.is_file()
            and path.stat().st_size == tile.size_bytes
            and glo30.digest(path) == tile.sha256
        ):
            return tile
        raise PublicationError(
            "Cached terrain tile checksum mismatch. Restore the named tile from backup: " + key
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as tmp:
        output = Path(tmp) / "tile.tif"
        build(output)
        halo = HALO if component == "dem" else 0
        with gdal.Open(str(output), gdal.GA_Update) as ds:
            n = block.pixels
            band = ds.GetRasterBand(1)
            nodata = NODATA if halo else 0
            if (
                ds.RasterXSize != n + 2 * halo
                or ds.RasterYSize != n + 2 * halo
                or ds.GetSpatialRef().GetAuthorityCode(None) != str(TERRAIN_SRID)
                or ds.GetGeoTransform()
                != (block.x - halo * PIXEL, PIXEL, 0, block.y + (n + halo) * PIXEL, 0, -PIXEL)
                or band.GetNoDataValue() != nodata
            ):
                raise PublicationError("Incompatible projected raster tile grid.")
            data = band.ReadAsArray(halo, halo, n, n)
            if not np.isfinite(data).all():
                raise PublicationError("Nonfinite projected terrain pixels.")
            valid = int(np.count_nonzero(data != nodata))
            ds.BuildOverviews("AVERAGE", [f for f in (2, 4, 8, 16, 32) if f <= n])
        tile = RasterTile(
            file=relative.as_posix(),
            x=block.x,
            y=block.y,
            pixels=n,
            sha256=glo30.digest(output),
            size_bytes=output.stat().st_size,
            valid_pixels=valid,
        )
        metadata = Path(tmp) / "record"
        metadata.write_text(tile.model_dump_json())
        if path.exists():
            if glo30.digest(path) != tile.sha256:
                raise PublicationError(
                    "Existing tile differs from rebuild. Restore the verified cache: " + key
                )
        else:
            output.chmod(0o444)
            try:
                path.hardlink_to(output)
            except FileExistsError:
                if glo30.digest(path) != tile.sha256:
                    raise PublicationError("Concurrent tile generation disagreed: " + key)
        os.replace(metadata, record)
        return tile


def mosaic_layer(root, base, revision, component, tiles):
    if not tiles or not sum(t.valid_pixels for t in tiles):
        raise PublicationError("No valid terrain samples for this coverage. Inspect the source availability.")
    xmin, ymin = min(t.x for t in tiles), min(t.y for t in tiles)
    xmax = max(t.x + t.pixels * PIXEL for t in tiles)
    ymax = max(t.y + t.pixels * PIXEL for t in tiles)
    width, height = (xmax - xmin) // PIXEL, (ymax - ymin) // PIXEL
    relative = Path("derived/elevation") / f"{component}_r{revision}.vrt"
    path = base / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    vrt = ET.Element("VRTDataset", rasterXSize=str(width), rasterYSize=str(height))
    ET.SubElement(vrt, "SRS", dataAxisToSRSAxisMapping="2,1").text = f"EPSG:{TERRAIN_SRID}"
    ET.SubElement(vrt, "GeoTransform").text = f"{xmin},{PIXEL},0,{ymax},0,-{PIXEL}"
    factors = [n for n in (2, 4, 8, 16, 32) if n <= min(width, height)]
    ET.SubElement(vrt, "OverviewList", resampling="average").text = " ".join(map(str, factors))
    dem = component == "dem"
    nodata = NODATA if dem else 0
    band = ET.SubElement(vrt, "VRTRasterBand", dataType="Float32" if dem else "Byte", band="1")
    ET.SubElement(band, "NoDataValue").text = str(nodata)
    for t in tiles:
        source = ET.SubElement(band, "SimpleSource")
        ET.SubElement(source, "SourceFilename", relativeToVRT="1").text = os.path.relpath(
            root / t.file, path.parent
        )
        ET.SubElement(source, "SourceBand").text = "1"
        size = dict(xSize=str(t.pixels), ySize=str(t.pixels))
        off = str(HALO if dem else 0)
        ET.SubElement(source, "SrcRect", xOff=off, yOff=off, **size)
        ET.SubElement(
            source,
            "DstRect",
            xOff=str((t.x - xmin) // PIXEL),
            yOff=str((ymax - t.y) // PIXEL - t.pixels),
            **size,
        )
    with path.open("xb") as handle:
        ET.ElementTree(vrt).write(handle, encoding="utf-8")
    path.chmod(0o444)
    with gdal.Open(str(path)) as ds:
        if ds.GetRasterBand(1).GetOverviewCount() != len(factors):
            raise PublicationError("Incomplete terrain mosaic overviews.")
    raster = Raster(
        sha256=glo30.digest(path),
        bounds=(xmin, ymin, xmax, ymax),
        width=width,
        height=height,
        valid_pixels=sum(t.valid_pixels for t in tiles),
        nodata=nodata,
        overviews=factors,
        tiles=tiles,
    )
    return [
        Layer(
            name=component,
            file=relative.as_posix(),
            raster=raster,
            srid=TERRAIN_SRID,
            size_bytes=path.stat().st_size,
            resolution_m=PIXEL,
            vertical_reference=VERTICAL if dem else None,
            processing=WARP if dem else LIGHT,
        )
    ]
