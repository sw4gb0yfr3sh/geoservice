"""Plan and publish local, revision-specific terrain products."""

import hashlib
import shutil
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from osgeo import gdal

from local_gis.db.crs import metric_srid
from local_gis.datasets.areas import storage_key
from local_gis.datasets import glo30
from local_gis.datasets.catalog import inventory
from local_gis.datasets.contours import contour_layer
from local_gis.datasets.models import REGION, Source
from local_gis.datasets.publication import PublicationError, publish
from local_gis.datasets.raster import LIGHT, WARP, cutline, raster_layer
from local_gis.datasets.storage import layout
from local_gis.db import check_schema, connect


def profile(*parts):
    return hashlib.sha256(repr((1, gdal.VersionInfo(), *parts)).encode()).hexdigest()


def components(settings):
    with connect(settings) as conn:
        return {d.component: d for d in inventory(conn, settings.data_root, area=REGION).regions[0].datasets}


def build_product(settings, base, mask, component, source, force, **kwargs):
    def build(conn, revision):
        with TemporaryDirectory(dir=base / "staging") as work:
            if component == "contours":
                return contour_layer(conn, revision, Path(work), parent=source.parent_revision, **kwargs)
            return raster_layer(base, Path(work), revision, component, mask, **kwargs)

    previous = components(settings)[component]
    matching_allowed = previous.ready and not force
    if matching_allowed and previous.active.layers[0].raster:
        layer = previous.active.layers[0]
        matching_allowed = glo30.digest(base / layer.file) == layer.raster.sha256
    result = publish(settings, component, source, build, skip_matching=matching_allowed)
    print(f"Published {component} revision {result}." if result else f"Unchanged {component}. No new revision.")


def import_terrain(settings, component, directory, download, interval, dry_run, force,
                   *, local_pbf=None, expected=None):
    with connect(settings) as conn:
        check_schema(conn)
        region, = inventory(conn, settings.data_root, area=REGION).regions
        mask = cutline(conn)
        tiles = glo30.select_tiles(conn) if component in ("dem", "all") else []
    root = settings.data_root
    raw = root / "global" / storage_key(REGION) / "raw/elevation"
    directory = directory or raw
    # Extra space above existing artifacts. Allow for overviews, scratch and vector staging.
    pixels = (int((mask[3] - mask[1]) / 30) + 2) * (int((mask[4] - mask[2]) / 30) + 2)
    extra = 128 * 1024**2
    if tiles:
        missing = glo30.describe(tiles, directory)
        extra += pixels * 7 + sum(t.size for t in tiles if not (raw / t.filename).exists())
        print("Acquisition:", "public AWS HTTPS" if download else "local files only")
    database = 0
    if component in ("contours", "all"):
        factor = max(1, 20 / interval)
        extra += int(pixels * 16 * factor)
        database = int(pixels * 48 * factor)
        print(f"Contours every {interval} m. Separate PostGIS allowance {int(pixels * 48 * factor)} bytes.")
    if component == "hillshade":
        extra += pixels * 2
    free = shutil.disk_usage(root).free
    print(f"EPSG:{metric_srid()} at 30 m, mainland mask {mask[5] / 1e6:.2f} km². "
          f"Estimated additional DATA_ROOT {extra} bytes, free {free} bytes.")
    if free < extra:
        raise PublicationError("Insufficient DATA_ROOT space for terrain. Free space and retry.")
    from local_gis.storage_report import check_capacity
    check_capacity(settings, extra, database)
    if tiles and missing and not download and not dry_run:
        raise PublicationError("Missing or incomplete GLO-30 tiles. Supply the listed files or use --download-dem.")
    if component == "all":
        from local_gis.datasets.osm import import_osm
        import_osm(settings, local_pbf, expected, dry_run, force)
    if dry_run:
        if not tiles and not components(settings)["dem"].ready:
            print("Blocked until a DEM is published.")
        return
    base = layout(root)
    if tiles:
        session = httpx.Client(timeout=30, headers={"Accept-Encoding": "identity"}) if download else nullcontext()
        with session as client:
            source = glo30.acquire(tiles, directory, raw, client, profile(WARP, region.coverage.sha256))
        build_product(settings, base, mask, "dem", source, force, raw=raw, tiles=tiles)
        if component == "dem":
            return
        component = "contours"
    dem = components(settings)["dem"]
    if not dem.ready:
        raise PublicationError("Import or restore a usable DEM before generating terrain products.")
    parent = dem.active
    layer = parent.layers[0]
    path = base / layer.file
    if glo30.digest(path) != layer.raster.sha256:
        raise PublicationError("DEM checksum mismatch. Reimport the DEM before regenerating.")
    settings_key = interval if component == "contours" else LIGHT
    source = Source(
        provider="Local GDAL / " + parent.source.provider, license=parent.source.license,
        attribution=parent.source.attribution, version=parent.source.version,
        source_date=parent.source.source_date, files=[layer.file], urls=parent.source.urls,
        sha256=layer.raster.sha256, source_bytes=layer.size_bytes, parent_revision=parent.revision_id,
        import_profile=profile(component, parent.revision_id, settings_key),
    )
    kwargs = {"interval": interval} if component == "contours" else {}
    build_product(settings, base, mask, component, source, force, dem=path, **kwargs)
