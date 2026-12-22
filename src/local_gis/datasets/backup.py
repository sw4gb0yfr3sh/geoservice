"""Portable, operator-invoked database and immutable artifact backups."""

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from psycopg import sql

from local_gis.datasets.areas import LEGACY_MAINLAND, storage_key
from local_gis.datasets.catalog import inventory
from local_gis.datasets.freshness import CHECK_LOCK
from local_gis.datasets.models import REGION, Inventory, Layer, Source
from local_gis.datasets.storage import layout
from local_gis.db import check_schema, connect
from local_gis.db.migrate import migrate

REGION_DIR = Path("global") / storage_key(REGION)
MIRROR = REGION_DIR / "manifests/catalog.json"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pg_tool(program, settings, *args):
    env = dict(os.environ, PGHOST=settings.db_host, PGPORT=str(settings.db_port),
               PGDATABASE=settings.db_name, PGUSER=settings.db_user,
               PGPASSWORD=settings.db_password.get_secret_value(),
               PGCONNECT_TIMEOUT=str(settings.db_timeout_seconds))
    proc = subprocess.run([program, "--no-password", *args], env=env)
    if proc.returncode:
        raise RuntimeError(f"{program} failed. Inspect its diagnostic, storage space and database version.")


def backup(settings, destination):
    destination = destination.resolve()
    data = settings.data_root.resolve()
    if destination.is_relative_to(data / "global"):
        raise RuntimeError("Choose a new backup directory outside the geographic tree.")
    with connect(settings) as conn:
        check_schema(conn)
        # Hold membership stable while enumerating locks and collecting revision dependencies.
        if not conn.execute("SELECT pg_try_advisory_xact_lock(71342106)").fetchone()[0]:
            raise RuntimeError("An OSM selection import is running. Retry after publication.")
        conn.execute("LOCK TABLE regions IN SHARE MODE")
        for (area,) in conn.execute("SELECT region_id FROM regions ORDER BY region_id"):
            for group in ("osm", "terrain"):
                if not conn.execute("SELECT pg_try_advisory_xact_lock(71342103,hashtext(%s))",
                                    (f"{area}/{group}",)).fetchone()[0]:
                    raise RuntimeError("An import is running. Retry after publication.")
        if not conn.execute("SELECT pg_try_advisory_xact_lock(%s)", (CHECK_LOCK,)).fetchone()[0]:
            raise RuntimeError("A freshness check is running. Retry after completion.")
        # Include every successful revision so retained history can be recovered too.
        files = {}
        for area, component, source, layers in conn.execute(
            "SELECT region_id, component, source, layers FROM dataset_revisions WHERE state='ready'"
        ):
            base = Path("global") / storage_key(area)
            src = Source.model_validate(source)
            if component == "osm" and src.provider == "Geofabrik selection":
                manifest = data / base / src.files[0]
                if digest(manifest) != src.sha256:
                    raise RuntimeError("Selection input manifest checksum mismatch.")
                inputs = json.loads(manifest.read_bytes())["extracts"]
                expected = {name: checksum for item in inputs.values() for name,checksum in item["files"].items()}
                if set(expected) != set(src.files[1:]):
                    raise RuntimeError("Selection dependency list differs from the catalog.")
                files[base / src.files[0]] = src.sha256
                files.update({Path(name): checksum for name,checksum in expected.items()})
            else:
                for name in src.files:
                    relative = Path(name) if name.startswith("sources/dem/") else base / name
                    files[relative] = src.tile_sha256.get(Path(name).name) if component == "dem" else src.sha256
            for record in layers:
                layer = Layer.model_validate(record)
                if layer.file:
                    if layer.raster:
                        files.update({Path(t.file): t.sha256 for t in layer.raster.tiles})
                    files[base / layer.file] = layer.raster.sha256 if layer.raster else None
        snapshot = inventory(conn, data)
        try:
            destination.mkdir(mode=0o700)
        except FileExistsError:
            raise RuntimeError("Backup destination already exists. Choose a new directory name.") from None
        except FileNotFoundError:
            raise RuntimeError("Create the backup parent directory on the intended filesystem first.") from None
        # An interrupted bundle has no completion manifest.
        manifest = {"version": 1, "created_at": datetime.now(UTC).isoformat(), "sha256": {}}
        hashes = manifest["sha256"]
        for rel, expected in sorted(files.items()):
            source_path = data / rel
            if source_path.resolve() != source_path or not source_path.is_file():
                raise RuntimeError(f"Missing catalog dependency {rel}. Recover it before backing up.")
            target = destination / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_path, target)
            hashes[str(rel)] = digest(target)
            if expected and hashes[str(rel)] != expected:
                raise RuntimeError(f"Catalog checksum mismatch for {rel}. Inspect the source copy.")
        mirror = destination / MIRROR
        mirror.parent.mkdir(parents=True, exist_ok=True)
        mirror.write_text(snapshot.model_dump_json(indent=2) + "\n")
        hashes[str(MIRROR)] = digest(mirror)
        dump = destination / "database.dump"
        pg_tool("pg_dump", settings, "--format=custom", "--no-owner", "--no-acl", "--file", str(dump))
        hashes[dump.name] = digest(dump)
        complete = destination / "backup.json.partial"
        complete.write_text(json.dumps(manifest, indent=2) + "\n")
        complete.rename(destination / "backup.json")
    print(f"Backup complete. {len(files)} geographic files plus the catalog mirror and database dump.")


def restore(settings, bundle, database, data_root):
    bundle, data_root = bundle.resolve(), data_root.resolve()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", database) or database in ("postgres", "template0", "template1"):
        raise RuntimeError("Choose a new lowercase database name.")
    if data_root.exists() or data_root.is_relative_to(bundle) or data_root.is_relative_to(settings.data_root.resolve() / "global"):
        raise RuntimeError("Choose a new data directory outside the bundle and geographic tree.")
    try:
        index = json.loads((bundle / "backup.json").read_text())
        hashes = index["sha256"]
        if index["version"] != 1 or not isinstance(hashes, dict) or not {"database.dump", str(MIRROR)} <= hashes.keys():
            raise ValueError
        for name, checksum in hashes.items():
            path = bundle / name
            if name not in ("database.dump", str(MIRROR)) and not re.fullmatch(
                r"(?:sources/osm/[a-z0-9-]+/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*|sources/dem/glo30/[a-f0-9]{32}/[a-zA-Z0-9_-]+\.tif|derived/(?:dem|hillshade)/3035/[a-f0-9]{64}\.tif)", name
            ) and not re.fullmatch(
                r"global/[a-z]+/(?:[a-z]{2}|portugal)(?:/[a-z0-9-]+)?/(?:raw|derived)/(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)+[A-Za-z0-9_-][A-Za-z0-9_.-]*", name
            ):
                raise ValueError
            if path.resolve() != path or not path.is_file() or digest(path) != checksum:
                raise ValueError
    except (OSError, KeyError, TypeError, ValueError):
        raise RuntimeError("Backup is incomplete, damaged or incompatible. Verify your backup copy.") from None
    target = settings.model_copy(update={"db_name": database, "data_root": data_root})
    with connect(settings) as conn:
        conn.autocommit = True
        if conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (database,)).fetchone():
            raise RuntimeError("Database already exists. Choose a new database name.")
        data_root.mkdir(mode=0o700)
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(database)))
    # Never clean or drop anything on failure. Only fresh targets are accepted on a retry.
    for name in hashes:
        if name != "database.dump":
            dest = data_root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(bundle / name, dest)
    layout(data_root)
    pg_tool("pg_restore", target, "--dbname", database, "--exit-on-error", "--single-transaction",
            "--no-owner", "--no-acl", str(bundle / "database.dump"))
    expected = json.loads((data_root / MIRROR).read_text())
    for area in expected["regions"]:
        if area["id"] == LEGACY_MAINLAND:
            area["id"] = REGION
            for slot in area["datasets"]:
                if slot["active"]:
                    slot["active"].update(area_ids=[REGION], owner_area=REGION)
    migrate(target)
    with connect(target) as conn:
        check_schema(conn)
        restored = inventory(conn, data_root).model_dump(mode="json")
    if restored != Inventory.model_validate(expected).model_dump(mode="json"):
        raise RuntimeError("Restored inventory differs from the backup. Inspect targets before switching service.")
    # Recreate resumable cache descriptors from authoritative restored revisions.
    # The bundle already verified the TIFF digests, including superseded revisions.
    with connect(target) as conn:
        for (record,) in conn.execute("""SELECT layer FROM dataset_revisions,
                jsonb_array_elements(layers) layer WHERE state='ready' AND layer->'raster' ? 'tiles'"""):
            for tile in Layer.model_validate(record).raster.tiles:
                (data_root / tile.file).with_suffix(".json").write_text(tile.model_dump_json())
    print(f"Restore verified. Database {database} and new geographic root are ready for inspection.")
