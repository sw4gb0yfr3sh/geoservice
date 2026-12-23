"""Local GIS administrative commands."""

import argparse
import json
import sys
from pathlib import Path

import psycopg
from pydantic import ValidationError

from local_gis.config import Settings
from local_gis.datasets.catalog import inventory
from local_gis.datasets.areas import canonical_id, storage_key
from local_gis.datasets.models import REGION, Region
from local_gis.datasets.region import load_region, validate_region
from local_gis.datasets.storage import sync_manifest
from local_gis.maps.schema import PRESETS
from local_gis.maps.styles import StyleError, load_style
from local_gis.db import SchemaError, check_schema, connect


def selection_area(value):
    return value if value == "europe" else canonical_id(value)


def display(region: Region, *, detail: bool) -> None:
    print(f"{region.name} ({region.id})  DATA_ROOT/{region.storage}")
    print(f"{'Component':<11} {'Last state':<11} {'Usable':<7} {'Revision':<10} {'Freshness':<17} Imported UTC")
    for item in region.datasets:
        active = item.active
        revision = active.revision_id if active else "-"
        stamp = active.imported_at.isoformat() if active else "-"
        print(f"{item.component:<11} {item.state:<11} {'yes' if item.ready else 'no':<7} "
              f"{revision!s:<10} {item.freshness:<17} {stamp}")
        if item.latest_attempt and item.latest_attempt.error:
            print(f"  Attempt {item.latest_attempt.revision_id}: {item.latest_attempt.error}")
        if detail and active:
            source = active.source
            print(f"  {source.provider} {source.version} ({source.source_bytes} bytes), {source.license}")
            print(f"  {source.attribution}  SHA-256 {source.sha256}")
            print(f"  Source date {source.source_date or '-'}  {' '.join(source.urls)}")
            for name in source.absent_at_source:
                print(f"  absent_at_source {name}")
            for path in source.files:
                print(f"  Source file {path}")
            for layer in active.layers:
                print(f"  {layer.name}  {layer.table or layer.file}  EPSG:{layer.srid}  "
                      f"records={layer.records if layer.records is not None else '-'} "
                      f"bytes={layer.size_bytes if layer.size_bytes is not None else '-'}")
                if layer.raster and layer.raster.tiles:
                    tiles = layer.raster.tiles
                    print(f"  {len(tiles)} shared tiles, {sum(t.size_bytes for t in tiles)} bytes plus the VRT")
                if layer.processing:
                    print(f"  {layer.processing}")
                if source.parent_revision:
                    print(f"  DEM parent revision {source.parent_revision}")
                if layer.base_interval_m:
                    print(f"  Contour interval {layer.base_interval_m} m")
                if layer.vertical_reference:
                    print(f"  {layer.vertical_reference}")
                for warning in layer.warnings:
                    print(f"  Warning: {warning}")
        if detail and item.checked_at:
            print(f"  Checked {item.checked_at.isoformat()}")
    if detail:
        print(f"Coverage {region.coverage.version}  EPSG:4326  W/S/E/N {region.bbox}")
        print(region.coverage.attribution)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m local_gis.cli")
    groups = parser.add_subparsers(dest="group", required=True)
    storage = groups.add_parser("storage").add_subparsers(dest="action", required=True)
    storage_report = storage.add_parser("report", help="measure local storage")
    storage_report.add_argument("--json", action="store_true")
    storage_report.add_argument("--required-bytes", type=int, default=0, help="size a pack destination must accommodate")
    pack = groups.add_parser("pack").add_subparsers(dest="action", required=True)
    export = pack.add_parser("export")
    export.add_argument("--location")
    export.add_argument("--include-sources", action="store_true")
    pack.add_parser("list")
    pack.add_parser("verify").add_argument("path", type=Path)
    recover = pack.add_parser("restore")
    recover.add_argument("path", type=Path)
    recover.add_argument("--dry-run", action="store_true")
    backup = groups.add_parser("backup", help="create a new database and geographic artifact bundle")
    backup.add_argument("destination", type=Path)
    backup.add_argument("--include-sources", action="store_true")
    restore = groups.add_parser("restore", help="restore only into a new database and new directory")
    restore.add_argument("bundle", type=Path)
    restore.add_argument("--new-database", required=True)
    restore.add_argument("--new-data-root", required=True, type=Path)
    datasets = groups.add_parser("datasets").add_subparsers(dest="action", required=True)
    selection = datasets.add_parser("osm-selection", help="plan or publish a Geofabrik country selection")
    selection.add_argument("areas", nargs="*", help="area IDs, convenience group, or europe; default selected_areas")
    mode = selection.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="plan using metadata only (default)")
    mode.add_argument("--apply", action="store_true", help="authorize bulk acquisition and publication")
    selection.add_argument("--refresh-index", action="store_true")
    selection.add_argument("--replace-shared", action="store_true", help="retire omitted overlapping OSM members")
    selection.add_argument("--force", action="store_true", help="build a new revision from verified cached inputs")
    datasets.add_parser("build-overview", help="add indexed overview layers to a legacy OSM revision offline").add_argument("region", type=canonical_id)
    pipeline = datasets.add_parser("import-selection", help="publish OSM then terrain for a confirmed selection")
    pipeline.add_argument("areas", nargs="+", type=selection_area)
    pipeline.add_argument("--apply", action="store_true", required=True)
    pipeline.add_argument("--interval-m", type=int, required=True, choices=range(1, 1001), metavar="METRES")
    terrain_selection = datasets.add_parser("terrain-selection", help="plan or publish terrain for installed area masks")
    terrain_selection.add_argument("areas", nargs="*", type=selection_area, help="defaults to selected_areas")
    mode = terrain_selection.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="offline plan (default)")
    mode.add_argument("--apply", action="store_true", help="acquire missing source tiles and publish each area")
    terrain_selection.add_argument("--interval-m", type=int, help="base contour interval in metres")
    datasets.add_parser("list").add_argument("--json", action="store_true")
    datasets.add_parser("status").add_argument("region", type=canonical_id)
    datasets.add_parser("check-updates", help="explicit metadata-only source check").add_argument("region", type=canonical_id)
    datasets.add_parser("sync", help="refresh the manifest from PostGIS")
    importer = datasets.add_parser("import", help="publish OSM, local terrain or both")
    importer.add_argument("region", type=canonical_id)
    importer.add_argument("--component", required=True, choices=["osm", "dem", "contours", "hillshade", "terrain", "all"])
    importer.add_argument("--from-local", type=Path, help="PBF for osm/all, GLO-30 directory for dem")
    importer.add_argument("--sha256", help="expected SHA-256 for a local PBF")
    acquire = importer.add_mutually_exclusive_group()
    acquire.add_argument("--dem-dir", type=Path, help="directory of original GLO-30 COG files")
    acquire.add_argument("--download-dem", action="store_true", help="fetch missing pinned AWS tiles")
    importer.add_argument("--interval-m", type=int, help="contour spacing in metres, default from geoservice.yaml")
    importer.add_argument("--dry-run", action="store_true", help="plan without bulk downloads or writes")
    importer.add_argument("--force", action="store_true", help="rebuild even if content matches")
    region = groups.add_parser("regions").add_subparsers(dest="action", required=True)
    region.add_parser("validate", help="check the packaged mainland mask using PostGIS")
    region.add_parser("load", help="ensure the packaged region is registered")
    styles = groups.add_parser("styles").add_subparsers(dest="action", required=True)
    validate = styles.add_parser("validate", help="check one preset or all four against published contours")
    validate.add_argument("preset", choices=PRESETS, nargs="?")
    validate.add_argument("--base-interval-m", type=int, help="offline check against this proposed base")
    args = parser.parse_args(argv)
    # Serialize activation against administrative writers, across both old and new
    # databases. Requests already hold their own immutable database/root pair.
    import fcntl
    import os
    from contextlib import ExitStack
    with ExitStack() as locks:
        switching = args.group == "pack" and args.action == "restore" and not args.dry_run
        writer = args.group in {"backup","restore"} or (args.group == "datasets" and
            args.action not in {"list","status"}) or (args.group == "regions" and args.action == "load")
        if switching or writer:
            root = Settings().data_root
            root.mkdir(parents=True, exist_ok=True)
            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            locks.callback(os.close, fd)
            try:
                fcntl.flock(fd, (fcntl.LOCK_EX if switching else fcntl.LOCK_SH) | fcntl.LOCK_NB)
            except BlockingIOError:
                print("Another maintenance operation holds the installation. Retry after it completes.", file=sys.stderr)
                return 1
        if args.group == "datasets" and args.action == "import-selection":
            job = locks.enter_context((root / ".selection-job.lock").open("a"))
            try:
                fcntl.flock(job, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("Another launcher import is running. Use import-progress.", file=sys.stderr)
                return 1
        return run(args, parser)


def run(args, parser):
    try:
        if args.group == "pack" and args.action == "verify":
            from local_gis.datasets.pack_manifest import verify
            manifest = verify(args.path)
            print(f"Verified {len(manifest.files)} files, {manifest.total_size} bytes.")
            return 0
        if args.group == "styles":
            base = args.base_interval_m
            if base is None:
                settings = Settings().active()
                with connect(settings) as conn:
                    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    check_schema(conn)
                    region = inventory(conn, settings.data_root, area=REGION).regions[0]
                    contours = next(d for d in region.datasets if d.component == "contours")
                    if contours.ready:
                        base = contours.active.layers[0].base_interval_m
                        if base is None:
                            raise StyleError("Published contour metadata lacks a base interval; check datasets status.")
                print(f"Published contour base: {base} m." if base else
                      "No ready contours. Checking schema only; terrain availability is unverified.")
            else:
                print(f"Checking proposed base {base} m; catalog availability is unverified.")
            for preset in ([args.preset] if args.preset else PRESETS):
                load_style(preset, base_interval_m=base)
                print(f"Valid {preset}.yaml")
            return 0
        settings = Settings()
        from local_gis.storage_report import check_live, report
        if args.group == "pack":
            from local_gis.datasets.backup import pack_command
            pack_command(settings, args)
            return 0
        install_root = settings.data_root
        settings = settings.active()
        if args.group == "storage":
            from local_gis.storage_paths import display as display_storage
            if args.required_bytes < 0:
                parser.error("--required-bytes must be nonnegative")
            display_storage(report(settings, args.required_bytes, pack_root=install_root), args.json)
            return 0
        check_live(settings.data_root)
        if args.group == "backup":
            from local_gis.datasets.backup import backup
            backup(settings, args.destination, include_sources=args.include_sources)
            return 0
        if args.group == "restore":
            from local_gis.datasets.backup import restore
            check_live(args.new_data_root)
            restore(settings, args.bundle, args.new_database, args.new_data_root)
            return 0
        if args.action in {"import-selection", "terrain-selection"}:
            from local_gis.datasets.terrain import import_terrain
            from local_gis.operator_config import load_operator
            operator = load_operator()
            areas = list(dict.fromkeys(args.areas or operator.selected_areas))
            if args.action == "import-selection":
                from local_gis.datasets.osm_selection import execute
                print("Stage 1/2: OpenStreetMap selection", flush=True)
                execute(settings, areas, apply=True)
            outlines = {}
            if areas == ["europe"] or not args.apply:
                from local_gis.datasets.geofabrik import selection
                index = settings.data_root / "sources/osm/index-v1.json"
                if not index.is_file() and areas == ["europe"]:
                    raise RuntimeError("Plan the Europe OSM selection first to cache the provider index.")
                if index.is_file():
                    features = json.loads(index.read_bytes())["features"]
                    items = {f["properties"]["id"]: f["properties"] for f in features}
                    areas = list(selection(items, areas))
                    if not args.apply:
                        shapes = {f["properties"]["id"]: f["geometry"] for f in features}
                        outlines = {area: json.dumps(shapes[selection(items, [area])[area]]) for area in areas}
            interval = operator.default_contour_interval_m if args.interval_m is None else args.interval_m
            if not areas or not 1 <= interval <= 1000:
                parser.error("Choose installed areas and an interval from 1 to 1000 metres.")
            for i, area in enumerate(areas, 1):
                print(f"Terrain {i}/{len(areas)}: {area} (DEM, contours, hillshade)", flush=True)
                import_terrain(settings, "terrain", None, args.apply, interval, not args.apply, False, area=area,
                               extract_outline=outlines.get(area))
                if args.action == "import-selection":
                    with connect(settings) as conn:
                        display(inventory(conn, settings.data_root, area=area).regions[0], detail=True)
            return 0
        if args.action == "osm-selection":
            from local_gis.datasets.osm_selection import execute
            try:
                execute(settings, args.areas, apply=args.apply, refresh=args.refresh_index,
                        replace_shared=args.replace_shared, force=args.force)
            except ValueError as exc:
                raise RuntimeError(f"Invalid selection or Geofabrik metadata: {exc}") from None
            return 0
        if args.action == "import":
            component = args.component
            if args.sha256 is not None and (component not in ("osm", "all") or not args.from_local):
                parser.error("--sha256 requires a local PBF with osm or all")
            if args.from_local and component in ("hillshade", "contours"):
                parser.error("Derived terrain uses the active DEM. Omit --from-local.")
            if (args.dem_dir or args.download_dem) and component not in ("dem", "terrain", "all"):
                parser.error("Use --dem-dir or --download-dem only with dem or all")
            if component in ("dem", "terrain") and args.from_local:
                if args.dem_dir or args.download_dem:
                    parser.error("Choose only one DEM input")
                args.dem_dir = args.from_local
            if args.interval_m is not None and (
                component not in ("all", "terrain", "contours") or not 1 <= args.interval_m <= 1000
            ):
                parser.error("--interval-m requires contours or all and an integer from 1 to 1000")
            if component in ("osm", "all") and args.region != REGION:
                parser.error("Use osm-selection for country OSM, then --component terrain.")
            if component == "osm":
                from local_gis.datasets.osm import import_osm
                import_osm(settings, args.from_local, args.sha256, args.dry_run, args.force)
            else:
                from local_gis.datasets.terrain import import_terrain
                from local_gis.operator_config import load_operator
                import_terrain(settings, component, args.dem_dir, args.download_dem,
                               args.interval_m or load_operator().default_contour_interval_m, args.dry_run, args.force,
                               area=args.region, local_pbf=args.from_local if component == "all" else None, expected=args.sha256)
            return 0
        with connect(settings) as conn:
            check_schema(conn)
            if args.action == "build-overview":
                from psycopg.types.json import Jsonb
                from local_gis.datasets.osm_layers import CONTEXT, overview_layers
                if not conn.execute("SELECT pg_try_advisory_xact_lock(71342106) AND "
                                    "pg_try_advisory_xact_lock(71342103,hashtext(%s))",
                                    (f"{args.region}/osm",)).fetchone()[0]:
                    raise RuntimeError("An import or backup is running. Retry after it completes.")
                row = conn.execute("""SELECT r.revision_id,r.layers FROM dataset_revisions r
                    JOIN revision_areas a USING(revision_id) WHERE a.region_id=%s AND a.published
                    AND a.component='osm' FOR UPDATE OF r""", (args.region,)).fetchone()
                if not row:
                    raise RuntimeError("Import OSM for the selected area first.")
                revision, layers = row
                expected = {"context_" + key for key in CONTEXT}
                existing = {layer["name"] for layer in layers} & expected
                if existing and existing != expected:
                    raise RuntimeError("Incomplete overview inventory. Reimport OSM for this area.")
                if not existing:
                    conn.execute("SET LOCAL statement_timeout='2h'")
                    additions = overview_layers(conn, f"osm_r{revision}")
                    conn.execute("UPDATE dataset_revisions SET layers=%s WHERE revision_id=%s",
                                 (Jsonb(layers + [layer.model_dump() for layer in additions]), revision))
                print(f"Overview layers ready for OSM revision {revision}.")
            elif args.action == "check-updates":
                from local_gis.datasets.freshness import check_updates
                outcome = check_updates(conn, settings, use_cache=False, area=args.region)
                print("Freshness check:", outcome)
                display(inventory(conn, settings.data_root, area=args.region).regions[0], detail=True)
            elif args.action == "validate":
                definition, _ = validate_region(conn)
                print(f"Valid {definition.id} {definition.coverage.version} EPSG:4326")
            elif args.action == "load":
                load_region(conn)
            elif args.action in ("list", "status"):
                catalog = inventory(conn, settings.data_root)
                if getattr(args, "json", False):
                    print(catalog.model_dump_json(indent=2))
                else:
                    areas = [r for r in catalog.regions if args.action == "list" or r.id == args.region]
                    if not areas:
                        raise RuntimeError("Unknown installed area. Run datasets list.")
                    for entry in areas:
                        display(entry, detail=args.action == "status")
        if args.action in ("load", "sync", "build-overview"):
            sync_manifest(settings)
            print(f"Updated global/{storage_key(REGION)}/manifests/catalog.json")
    except KeyboardInterrupt:
        print("Interrupted. Check datasets status before retrying.", file=sys.stderr)
        return 130
    except (psycopg.Error, SchemaError, ValidationError, OSError) as exc:
        print(f"{type(exc).__name__}. Check database, migrations, region files and DATA_ROOT permissions.",
              file=sys.stderr)
        return 1
    except (StyleError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
