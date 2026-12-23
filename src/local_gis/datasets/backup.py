"""Portable, operator-invoked database and immutable artifact backups."""

import json
import os
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from psycopg import sql

from local_gis.datasets.areas import LEGACY_MAINLAND, storage_key
from local_gis.datasets.catalog import inventory
from local_gis.datasets.freshness import CHECK_LOCK
from local_gis.datasets.models import REGION, Inventory, Layer, Source
from local_gis.datasets.storage import layout
from local_gis.db import applied, check_schema, connect
from local_gis.db.migrate import migrate

from local_gis.datasets.pack_manifest import (
    COMMIT,
    MIRROR,
    VERSION,
    File,
    Manifest,
    allowed,
    compatibility,
    digest,
    read_manifest,
    summary,
    verify,
    versions,
)
from local_gis.operator_config import load_operator
from local_gis.storage_paths import normalize
from local_gis.storage_report import check_live, container_pack


def pg_tool(program, settings, *args):
    env = dict(
        os.environ,
        PGHOST=settings.db_host,
        PGPORT=str(settings.db_port),
        PGDATABASE=settings.db_name,
        PGUSER=settings.db_user,
        PGPASSWORD=settings.db_password.get_secret_value(),
        PGCONNECT_TIMEOUT=str(settings.db_timeout_seconds),
    )
    proc = subprocess.run([program, "--no-password", *args], env=env)
    if proc.returncode:
        raise RuntimeError(f"{program} failed. Inspect its diagnostic, storage space and database version.")


def backup(settings, destination, *, include_sources=False):
    destination = destination.resolve()
    data = settings.data_root.resolve()
    if destination.is_relative_to(data / "global"):
        raise RuntimeError("Choose a new backup directory outside the geographic tree.")
    if destination.exists() or destination.is_symlink() or destination.name.endswith(".partial"):
        raise RuntimeError("Choose a new pack directory.")
    partial = destination.with_name(destination.name + ".partial")
    with connect(settings) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        schema, _ = check_schema(conn)
        # Hold membership stable while enumerating locks and collecting revision dependencies.
        if not conn.execute("SELECT pg_try_advisory_xact_lock(71342106)").fetchone()[0]:
            raise RuntimeError("An OSM selection import is running. Retry after publication.")
        conn.execute("LOCK TABLE regions IN SHARE MODE")
        for (area,) in conn.execute("SELECT region_id FROM regions ORDER BY region_id"):
            for group in ("osm", "terrain"):
                if not conn.execute(
                    "SELECT pg_try_advisory_xact_lock(71342103,hashtext(%s))", (f"{area}/{group}",)
                ).fetchone()[0]:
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
                expected = {
                    name: checksum for item in inputs.values() for name, checksum in item["files"].items()
                }
                if set(expected) != set(src.files[1:]):
                    raise RuntimeError("Selection dependency list differs from the catalog.")
                files[base / src.files[0]] = src.sha256
                if include_sources:
                    files.update({Path(name): checksum for name, checksum in expected.items()})
            else:
                for name in src.files if include_sources else []:
                    relative = Path(name) if name.startswith("sources/dem/") else base / name
                    files[relative] = (
                        src.tile_sha256.get(Path(name).name) if component == "dem" else src.sha256
                    )
            for record in layers:
                layer = Layer.model_validate(record)
                if layer.file:
                    if layer.raster:
                        files.update({Path(t.file): t.sha256 for t in layer.raster.tiles})
                    files[base / layer.file] = layer.raster.sha256 if layer.raster else None
        snapshot = inventory(conn, data)
        for rel in files:
            if not allowed(str(rel), include_sources) or (data / rel).resolve() != data / rel:
                raise RuntimeError(f"Unexpected catalog dependency {rel}.")
        size, snap = conn.execute(
            "SELECT pg_database_size(current_database()),pg_export_snapshot()"
        ).fetchone()
        estimate = size + sum((data / rel).stat().st_size for rel in files) + (16 << 20)
        if shutil.disk_usage(destination.parent).free < estimate:
            raise RuntimeError(f"Choose a pack destination with at least {estimate} free bytes.")
        partial.mkdir()
        entries = {}
        for rel, expected in sorted(files.items()):
            target = partial / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(data / rel, target)
            entries[str(rel)] = File(size=target.stat().st_size, sha256=digest(target))
            if expected and entries[str(rel)].sha256 != expected:
                raise RuntimeError(f"Catalog checksum mismatch for {rel}. Inspect the source copy.")
        mirror = partial / MIRROR
        mirror.parent.mkdir(parents=True, exist_ok=True)
        mirror.write_text(snapshot.model_dump_json(indent=2) + "\n")
        # Only service catalog relations and revision schemas belong in the archive.
        schemas = {"public", "terrain", "osm"} | {
            f"osm_r{r}"
            for (r,) in conn.execute(
                "SELECT revision_id FROM dataset_revisions WHERE component='osm' AND state='ready'"
            )
        }
        excludes = [
            "--exclude-schema=" + n
            for (n,) in conn.execute(
                "SELECT nspname FROM pg_namespace WHERE nspname !~ '^pg_' AND nspname <> 'information_schema'"
            )
            if n not in schemas
        ]
        excludes += [
            "--exclude-extension=" + sql.Identifier(ext).as_string(conn)
            for (ext,) in conn.execute(
                "SELECT extname FROM pg_extension WHERE extname NOT IN ('postgis','plpgsql')"
            )
        ]
        public = {
            "schema_migrations",
            "regions",
            "datasets",
            "dataset_revisions",
            "revision_areas",
            "revision_coverage",
            "spatial_ref_sys",
            "geometry_columns",
            "geography_columns",
        }
        excludes += [
            "--exclude-table=public." + sql.Identifier(n).as_string(conn)
            for (n,) in conn.execute(
                "SELECT relname FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind IN ('r','v','m','p','f')"
            )
            if n not in public
        ]
        pg_tool(
            "pg_dump",
            settings,
            "-Fd",
            "-j",
            str(load_operator().import_parallelism),
            "--compress=gzip:6",
            "--no-owner",
            "--no-acl",
            "--no-blobs",
            "--snapshot",
            snap,
            *excludes,
            "--file",
            str(partial / "database"),
        )
        for path in [mirror, *(partial / "database").iterdir()]:
            entries[str(path.relative_to(partial))] = File(size=path.stat().st_size, sha256=digest(path))
        pg, gis = versions(conn)
        manifest = Manifest(
            pack_format=1,
            geoservice_version=VERSION,
            git_commit=COMMIT.read_text().strip(),
            schema_level=schema,
            postgresql_version=pg,
            postgis_version=gis,
            areas=summary(snapshot),
            crs={
                "coordinates": "EPSG:4326",
                "terrain_grid": "EPSG:3035",
                "route": "route-centred UTM",
                "country": "EPSG:3035",
            },
            files=entries,
            include_sources=include_sources,
            created_at=datetime.now(UTC),
            host_label=os.environ.get("PACK_HOST_LABEL", "local-gis"),
            total_size=0,
        )
        payload = sum(entry.size for entry in entries.values())
        while True:
            content = (manifest.model_dump_json(indent=2) + "\n").encode()
            if payload + len(content) == manifest.total_size:
                break
            manifest.total_size = payload + len(content)
        (partial / "manifest.json").write_bytes(content)
        verify(partial, partial=True)
        partial.rename(destination)
    print(f"Pack {destination} verified, {manifest.total_size} bytes.")


def restore(settings, bundle, database, data_root, *, verified=None):
    bundle, data_root = bundle.resolve(), data_root.resolve()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", database) or database in (
        "postgres",
        "template0",
        "template1",
    ):
        raise RuntimeError("Choose a new lowercase database name.")
    if (
        data_root.exists()
        or data_root.is_relative_to(bundle)
        or data_root.is_relative_to(settings.data_root.resolve() / "global")
    ):
        raise RuntimeError("Choose a new data directory outside the bundle and geographic tree.")
    if (bundle / "manifest.json").exists():
        manifest = verified or verify(bundle)
        with connect(settings) as conn:
            problem = compatibility(manifest, versions(conn))
        if problem:
            raise RuntimeError(problem)
        hashes = manifest.files
        archive = bundle / "database"
    else:
        hashes = legacy_files(bundle)
        archive = bundle / "database.dump"
    target = settings.model_copy(update={"db_name": database, "data_root": data_root})
    with connect(settings) as conn:
        conn.autocommit = True
        if conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (database,)).fetchone():
            raise RuntimeError("Database already exists. Choose a new database name.")
        data_root.mkdir(mode=0o700)
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(database)))
    # Never clean or drop anything on failure. Only fresh targets are accepted on a retry.
    for name in hashes:
        if not name.startswith("database/") and name != "database.dump":
            dest = data_root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(bundle / name, dest)
            expected_hash = hashes[name].sha256 if isinstance(hashes[name], File) else hashes[name]
            if digest(dest) != expected_hash:
                raise RuntimeError(f"Restored file failed checksum: {name}")
    layout(data_root)
    pg_tool(
        "pg_restore",
        target,
        "--dbname",
        database,
        "--exit-on-error",
        "--single-transaction",
        "--no-owner",
        "--no-acl",
        str(archive),
    )
    expected = json.loads((data_root / MIRROR).read_text())
    for area in expected["regions"]:
        if area["id"] == LEGACY_MAINLAND:
            area["id"] = REGION
            for slot in area["datasets"]:
                if slot["active"]:
                    slot["active"].update(area_ids=[REGION], owner_area=REGION)
    if archive.is_dir():
        with connect(target) as conn:
            history = applied(conn)
            if not history or history[-1] != manifest.schema_level:
                raise RuntimeError("Dump migration level differs from manifest.")
    migrate(target)
    with connect(target) as conn:
        check_schema(conn)
        restored = inventory(conn, data_root).model_dump(mode="json")
    if restored != Inventory.model_validate(expected).model_dump(mode="json"):
        raise RuntimeError(
            "Restored inventory differs from the backup. Inspect targets before switching service."
        )
    from local_gis.enrichment.models import PointQuery
    from local_gis.enrichment.point import enrich_coordinate

    counted = set()
    with connect(target) as conn:
        conn.execute("SET LOCAL statement_timeout='2h'")
        for area in Inventory.model_validate(restored).regions:
            for slot in area.datasets:
                if slot.active:
                    for layer in slot.active.layers:
                        if layer.table and layer.table not in counted:
                            (count,) = conn.execute(
                                sql.SQL("SELECT count(*) FROM {}").format(
                                    sql.Identifier(*layer.table.split("."))
                                )
                            ).fetchone()
                            if count != layer.records:
                                raise RuntimeError(f"Record count mismatch in {layer.table}.")
                            counted.add(layer.table)
            if any(d.ready and d.component == "osm" for d in area.datasets):
                x, y = conn.execute(
                    """SELECT ST_X(p),ST_Y(p) FROM
                    (SELECT ST_PointOnSurface(coverage) p FROM regions WHERE region_id=%s) q""",
                    (area.id,),
                ).fetchone()
                result = enrich_coordinate(target, PointQuery(lon=x, lat=y, region=area.id))
                if result.coverage != "inside" or result.osm_revision is None:
                    raise RuntimeError(f"Restored lookup failed for {area.id}.")
    # Recreate resumable cache descriptors from authoritative restored revisions.
    # The bundle already verified the TIFF digests, including superseded revisions.
    with connect(target) as conn:
        for (record,) in conn.execute("""SELECT layer FROM dataset_revisions,
                jsonb_array_elements(layers) layer WHERE state='ready' AND layer->'raster' ? 'tiles'"""):
            for tile in Layer.model_validate(record).raster.tiles:
                (data_root / tile.file).with_suffix(".json").write_text(tile.model_dump_json())
    print(f"Restore verified. Database {database} and new geographic root are ready for inspection.")


def legacy_files(bundle):
    """Read-only compatibility for trusted V1 custom-format archives."""
    try:
        index = json.loads((bundle / "backup.json").read_text())
        hashes = index["sha256"]
        if (
            index["version"] != 1
            or not isinstance(hashes, dict)
            or not {"database.dump", str(MIRROR)} <= hashes.keys()
        ):
            raise ValueError
        for name, checksum in hashes.items():
            path = bundle / name
            if (
                name not in ("database.dump", str(MIRROR))
                and not re.fullmatch(
                    r"(?:sources/osm/[a-z0-9-]+/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*|sources/dem/glo30/[a-f0-9]{32}/[a-zA-Z0-9_-]+\.tif|derived/(?:dem|hillshade)/3035/[a-f0-9]{64}\.tif)",
                    name,
                )
                and not re.fullmatch(
                    r"global/[a-z]+/(?:[a-z]{2}|portugal)(?:/[a-z0-9-]+)?/(?:raw|derived)/(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)+[A-Za-z0-9_-][A-Za-z0-9_.-]*",
                    name,
                )
            ):
                raise ValueError
            if path.resolve() != path or not path.is_file() or digest(path) != checksum:
                raise ValueError
    except (OSError, KeyError, TypeError, ValueError):
        raise RuntimeError(
            "Backup is incomplete, damaged or incompatible. Verify your backup copy."
        ) from None
    return hashes


def pack_command(settings, args):
    operator = load_operator()
    locations = {k: normalize(v, settings.data_root) for k, v in operator.pack_locations.items()}
    active = settings.active()
    if args.action == "export":
        value = args.location or operator.default_pack_location
        path = locations.get(value) or normalize(value, settings.data_root)
        status = container_pack(str(path), settings.data_root, 0)
        if status["status"] == "unavailable":
            raise RuntimeError(status["error"])
        path.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        backup(active, path / f"geoservice-{stamp}-{uuid4().hex[:8]}", include_sources=args.include_sources)
    elif args.action == "list":
        with connect(active) as conn:
            target = versions(conn)
        for key, path in locations.items():
            print(key, path)
            if not path.is_dir():
                print("Unavailable or empty location")
                continue
            for name in sorted(p.name for p in path.iterdir() if p.is_dir() and not p.is_symlink()):
                if name.endswith(".partial") or not (path / name / "manifest.json").is_file():
                    continue
                try:
                    m = read_manifest(path / name)
                    print(
                        name,
                        m.created_at.isoformat(),
                        m.total_size,
                        sorted(m.areas),
                        f"sources={m.include_sources}",
                        compatibility(m, target) or "compatible",
                    )
                except RuntimeError as exc:
                    print(name, exc)
    else:
        m = verify(args.path)
        with connect(active) as conn:
            problem = compatibility(m, versions(conn))
        if problem:
            raise RuntimeError(problem)
        if args.dry_run:
            print(
                "Verified. Would restore into a fresh database and geographic root, validate and activate:",
                ", ".join(sorted(m.areas)),
            )
            return
        token = uuid4().hex
        root = settings.data_root / "installations" / token
        if root.parent.is_symlink():
            raise RuntimeError("The live installations directory must be a local directory.")
        check_live(settings.data_root)
        root.parent.mkdir(exist_ok=True)
        check_live(root.parent)
        restore(active, args.path, "pack_" + token, root, verified=m)
        pointer = settings.data_root / (".active-" + token)
        pointer.write_text(token + "\n")
        os.replace(pointer, settings.data_root / ".geoservice-active")
        print(f"Activated pack_{token}. Previous pair retained: {active.db_name} {active.data_root}.")
