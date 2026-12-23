"""Plan, build and publish tiled terrain for an installed coverage polygon."""

from contextlib import nullcontext
import shutil

import httpx
from osgeo import gdal, ogr, osr

from local_gis.datasets import glo30
from local_gis.datasets.areas import configured, storage_key
from local_gis.datasets.catalog import inventory
from local_gis.datasets.contours import contour_key, contour_layer
from local_gis.datasets.models import REGION, RasterTile, Source
from local_gis.datasets.osm_plan import calibration
from local_gis.datasets.publication import PublicationError, publish
from local_gis.datasets.raster import LIGHT, LOCAL, WARP, validate_tile, wgs84
from local_gis.datasets.storage import sync_manifest
from local_gis.datasets.terrain_grid import SIDE, Block, plan
from local_gis.datasets.terrain_tiles import cache_file, cached_tile, dem_key, mosaic_layer, profile, shaded_tile, warped_tile
from local_gis.db import check_schema, connect
from local_gis.storage_report import check_capacity


def components(settings, area=REGION, transaction=None):
    with nullcontext(transaction) if transaction is not None else connect(settings) as conn:
        regions = inventory(conn, settings.data_root, area=area).regions
        if not regions:
            raise PublicationError("Import the selected OSM coverage first.")
        return {d.component: d for d in regions[0].datasets}


def matching(root, base, current, force):
    if force or not current.ready:
        return False
    layer = current.active.layers[0]
    return not layer.raster or (
        glo30.digest(base / layer.file) == layer.raster.sha256
        and all(glo30.digest(root / t.file) == t.sha256 for t in layer.raster.tiles)
    )


def probes(area):
    policy = configured().get(area) or configured().get("/".join(area.split("/")[:2]))
    return [(p.name, p.lon, p.lat) for p in policy.sample_places] if policy else []


def dem_layers(conn, area, root, base, revision, blocks, tiles, source):
    paths = {}
    for t in tiles:
        path = root / glo30.source_path(t)
        validate_tile(path, t)
        paths[t.name] = str(path)
    outputs = []
    for i, block in enumerate(blocks, 1):
        key = dem_key(block, source.tile_sha256)

        def build(out):
            warped_tile(out, block, [paths[n] for n in block.inputs])

        outputs.append(cached_tile(root, "dem", block, key, build))
        if i % 10 == 0:
            print(f"DEM {i}/{len(blocks)} tiles", flush=True)
    layers = mosaic_layer(root, base, revision, "dem", outputs)
    with gdal.Open(str(base / layers[0].file)) as ds:
        dst = ds.GetSpatialRef()
        dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        transform = osr.CoordinateTransformation(wgs84(), dst)
        for name, lon, lat in probes(area):
            if not conn.execute(
                "SELECT ST_Covers(coverage,ST_Point(%s,%s,4326)) FROM regions WHERE region_id=%s",
                (lon, lat, area),
            ).fetchone()[0]:
                continue
            x, y, _ = transform.TransformPoint(lon, lat)
            col, row = gdal.ApplyGeoTransform(gdal.InvGeoTransform(ds.GetGeoTransform()), x, y)
            band = ds.GetRasterBand(1)
            if (
                not (0 <= col < ds.RasterXSize and 0 <= row < ds.RasterYSize)
                or band.ReadAsArray(int(col), int(row), 1, 1)[0, 0] == band.GetNoDataValue()
            ):
                raise PublicationError(f"No DEM sample at {name}. Check source coverage before publishing.")
    return layers


def derived(settings, area, base, component, interval, force, transaction):
    root = settings.data_root
    current = components(settings, area, transaction)
    dem = current["dem"]
    if not dem.ready or not dem.active.layers[0].raster.tiles:
        raise PublicationError(
            "Import tiled DEM or run --component terrain to upgrade the ready legacy revision."
        )
    parent = dem.active
    layer = parent.layers[0]
    if not matching(root, base, dem, False):
        raise PublicationError("DEM checksum mismatch. Restore the verified tiles before regenerating.")
    setting = interval if component == "contours" else LIGHT
    source = Source(
        provider="Local GDAL / " + parent.source.provider,
        license=parent.source.license,
        attribution=parent.source.attribution,
        version=parent.source.version,
        files=[layer.file],
        sha256=layer.raster.sha256,
        source_bytes=layer.size_bytes,
        parent_revision=parent.revision_id,
        import_profile=profile(component, parent.revision_id, setting),
    )

    def build(conn, revision):
        tiles = layer.raster.tiles
        if component == "contours":
            return contour_layer(conn, revision, settings, tiles, area, parent.revision_id, interval)
        outputs = []
        for tile in tiles:
            block = Block(tile.x, tile.y, tile.pixels, ())
            outputs.append(
                cached_tile(
                    root,
                    component,
                    block,
                    profile(LIGHT, tile.sha256),
                    lambda out: shaded_tile(out, block, root / tile.file),
                )
            )
        return mosaic_layer(root, base, revision, component, outputs)

    return publish(
        settings,
        component,
        source,
        build,
        area_ids=(area,),
        transaction=transaction,
        skip_matching=matching(root, base, current[component], force),
    )


def planned_cores(conn, root, blocks, tiles, interval, component):
    """Reuse candidates from immutable source identities. Apply verifies the actual TIFF checksums."""
    known = {}
    inputs = {glo30.source_path(t).as_posix() for t in tiles}
    for files, hashes in conn.execute(
        "SELECT source->'files',source->'tile_sha256' FROM dataset_revisions "
        "WHERE state='ready' AND component='dem' AND source ? 'tile_sha256'"
    ):
        for path in inputs.intersection(files or ()):
            filename = path.rsplit("/", 1)[-1]
            if filename in (hashes or {}):
                known[filename] = hashes[filename]
    cached = {}
    for block in blocks:
        if all(name + ".tif" in known for name in block.inputs):
            path = root / cache_file("dem", dem_key(block, known))
            record = path.with_suffix(".json")
            if record.is_file() and path.is_file():
                cached[block] = RasterTile.model_validate_json(record.read_bytes())
    lines = {k for (k,) in conn.execute(
        "SELECT key FROM terrain.tile_generations WHERE key=ANY(%s::text[])",
        ([contour_key(tile, interval) for tile in cached.values()],),
    )}
    products = ("dem", "contours", "hillshade") if component in ("all", "terrain") else (component,)
    counts = dict.fromkeys(products, 0)
    for block in blocks:
        tile = cached.get(block)
        existing = {
            "dem": bool(tile),
            "contours": bool(tile and contour_key(tile, interval) in lines),
            "hillshade": bool(tile and (root / cache_file("hillshade", profile(LIGHT, tile.sha256))).is_file()),
        }
        actions = []
        for product in products:
            counts[product] += int(not existing[product])
            actions.append(f"{product}={'verify_reuse' if existing[product] else 'generate'}")
        print(f"core {block.x},{block.y} " + " ".join(actions))
    return counts


def import_terrain(
    settings,
    component,
    directory,
    download,
    interval,
    dry_run,
    force,
    *,
    area=REGION,
    local_pbf=None,
    expected=None,
    extract_outline=None,
):
    root = settings.data_root
    base = root / "global" / storage_key(area)
    with connect(settings) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        check_schema(conn)
        region = conn.execute(
            "SELECT provenance->>'sha256' FROM regions WHERE region_id=%s", (area,)
        ).fetchone()
        if region is None and dry_run and extract_outline:
            print(f"{area}: provisional footprint from Geofabrik. Exact country mask checked after OSM publication.")
            blocks, tiles, absent = plan(conn, area, extract_outline=extract_outline)
        else:
            blocks, tiles, absent = plan(conn, area)
        coverage = region[0] if region else None
    pixels = sum(b.pixels**2 for b in blocks)
    need_dem = component in ("all", "terrain", "dem")
    need_lines = component in ("all", "terrain", "contours")
    missing = [t for t in tiles if not (root / glo30.source_path(t)).is_file()]
    raw_bytes = sum(t.size for t in missing) if need_dem else 0
    check_capacity(
        settings, raw_bytes + pixels * 12, int(pixels * 48 * max(1, 20 / interval)) if need_lines else 0
    )
    print(
        f"{area}: {len(tiles)} tiles, {sum(t.size for t in tiles)} bytes; {len(blocks)} grid cores; "
        f"{raw_bytes} uncached source bytes; {shutil.disk_usage(root).free} bytes free."
    )
    for name in sorted(absent):
        print(f"absent_at_source {name}")
    if dry_run:
        for t in tiles:
            print("acquire" if t in missing else "reuse", t.size, t.url)
        with connect(settings) as conn:
            counts = planned_cores(conn, root, blocks, tiles, interval, component)
        measured = calibration()
        # Fixture grids can have fewer pixels than a production core.
        core_fraction = pixels / (len(blocks) * SIDE**2) if blocks else 0
        fractions = {k: v * core_fraction / measured["grid_cores"] for k, v in counts.items()}
        if "contours" in fractions:
            fractions["contours"] *= measured["interval_m"] / interval
        final = raw_bytes + sum(n * measured[k + "_bytes"] for k, n in fractions.items())
        seconds = sum(n * measured[k + "_seconds"] for k, n in fractions.items())
        print(f"Estimated additional final {round(final)} bytes, build {round(seconds)} s excluding transfer; "
              f"conservative disk check allows {raw_bytes + pixels * 12} file bytes and "
              f"{int(pixels * 48 * max(1, 20 / interval)) if need_lines else 0} database bytes.")
    if component == "all":
        from local_gis.datasets.osm import import_osm

        import_osm(settings, local_pbf, expected, dry_run, force)
    if dry_run:
        return
    (root / "work").mkdir(exist_ok=True)
    if need_dem:
        current = components(settings, area)["dem"]
        if component == "dem" and current.ready and not current.active.layers[0].raster.tiles:
            raise PublicationError("Upgrade legacy terrain together with --component terrain.")
        source_profile = profile(WARP, [b.bounds() for b in blocks], sorted(absent), glo30.INDEX_SHA256)
        with (
            httpx.Client(timeout=30, headers={"Accept-Encoding": "identity"}) if download else nullcontext()
        ) as client:
            source = glo30.acquire(
                tiles, directory or base / "raw/elevation", root, client, source_profile, absent
            )
    bundle = component in ("terrain", "all")
    with gdal.ExceptionMgr(), osr.ExceptionMgr(), ogr.ExceptionMgr(), gdal.config_options(LOCAL):
        with connect(settings) if bundle else nullcontext() as transaction:
            if need_dem:

                def build(conn, revision):
                    actual = conn.execute(
                        "SELECT provenance->>'sha256' FROM regions WHERE region_id=%s FOR SHARE", (area,)
                    ).fetchone()
                    if not actual or actual[0] != coverage:
                        raise PublicationError(
                            "Area coverage changed. Replan terrain against the published boundary."
                        )
                    return dem_layers(conn, area, root, base, revision, blocks, tiles, source)

                revision = publish(
                    settings,
                    "dem",
                    source,
                    build,
                    area_ids=(area,),
                    transaction=transaction,
                    skip_matching=matching(root, base, current, force),
                )
                print(f"DEM revision {revision or 'unchanged'}", flush=True)
            for name in (("contours", "hillshade") if bundle else (component,)):
                if name != "dem":
                    revision = derived(settings, area, base, name, interval, force, transaction)
                    print(f"{name} revision {revision or 'unchanged'}", flush=True)
    if bundle:
        sync_manifest(settings)
