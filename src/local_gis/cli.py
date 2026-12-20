"""Local GIS administrative commands."""

import argparse
import sys

import psycopg
from pydantic import ValidationError

from local_gis.config import Settings
from local_gis.datasets.catalog import inventory
from local_gis.datasets.models import REGION, Region
from local_gis.datasets.region import load_region, validate_region
from local_gis.datasets.storage import sync_manifest
from local_gis.db import SchemaError, check_schema, connect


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
            for layer in active.layers:
                print(f"  {layer.name}  {layer.table or layer.file}  EPSG:{layer.srid}  "
                      f"records={layer.records if layer.records is not None else '-'}")
        if detail and item.checked_at:
            print(f"  Checked {item.checked_at.isoformat()}")
    if detail:
        print(f"Coverage {region.coverage.version}  EPSG:4326  W/S/E/N {region.bbox}")
        print(region.coverage.attribution)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m local_gis.cli")
    groups = parser.add_subparsers(dest="group", required=True)
    datasets = groups.add_parser("datasets").add_subparsers(dest="action", required=True)
    datasets.add_parser("list").add_argument("--json", action="store_true")
    datasets.add_parser("status").add_argument("region", choices=[REGION])
    datasets.add_parser("sync", help="refresh the manifest from PostGIS")
    region = groups.add_parser("regions").add_subparsers(dest="action", required=True)
    region.add_parser("validate", help="check the packaged mainland mask using PostGIS")
    region.add_parser("load", help="ensure the packaged region is registered")
    args = parser.parse_args(argv)
    try:
        settings = Settings()
        with connect(settings) as conn:
            check_schema(conn)
            if args.action == "validate":
                definition, _ = validate_region(conn)
                print(f"Valid {definition.id} {definition.coverage.version} EPSG:4326")
            elif args.action == "load":
                load_region(conn)
            elif args.action in ("list", "status"):
                catalog = inventory(conn)
                if getattr(args, "json", False):
                    print(catalog.model_dump_json(indent=2))
                else:
                    display(catalog.regions[0], detail=args.action == "status")
        if args.action in ("load", "sync"):
            sync_manifest(settings)
            print(f"Updated global/{REGION}/manifests/catalog.json")
    except (psycopg.Error, SchemaError, ValidationError, OSError) as exc:
        print(f"{type(exc).__name__}. Check database, migrations, region files and DATA_ROOT permissions.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
