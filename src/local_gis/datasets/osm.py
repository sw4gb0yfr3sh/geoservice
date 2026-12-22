"""Manual OSM orchestration. The API never invokes this module."""

import hashlib
import json
import logging
import os
import subprocess
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import psycopg
from psycopg import sql

from local_gis.datasets.models import REGION
from local_gis.config import Settings
from local_gis.datasets.catalog import inventory
from local_gis.datasets.models import Source
from local_gis.datasets.osm_layers import promote
from local_gis.datasets.osm_source import LATEST, ImportFailure, acquire, discover, local_snapshot
from local_gis.datasets.publication import PublicationError, publish
from local_gis.datasets.region import CONFIG
from local_gis.datasets.storage import layout
from local_gis.db import check_schema, connect

FLEX = CONFIG.parent / "osm-flex.lua"
EXTRACT = "-9.8,36.7,-5.95,42.4"


def run_tool(args, *, env=None, capture=False, timeout=4 * 3600):
    """No shells, credentials in argv, raw source diagnostics or unbounded waits."""
    try:
        return subprocess.run(
            args, check=True, timeout=timeout, env=env, stderr=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        ).stdout
    except subprocess.TimeoutExpired as exc:
        raise PublicationError(f"{args[0]} exceeded its time limit. Check resources and staging.") from exc
    except (OSError, subprocess.CalledProcessError) as exc:
        command = f"osmium {args[1]}" if args[0] == "osmium" else "osm2pgsql flex"
        raise PublicationError(
            f"{command} failed. Check PBF validity, tool versions, memory, storage and DB logs."
        ) from exc


def inspect(path: Path, *, timeout=4 * 3600) -> datetime | None:
    report = json.loads(run_tool(["osmium", "fileinfo", "-e", "-j", "--no-crc", path], capture=True, timeout=timeout))
    data = report["data"]
    if (report["file"]["format"] != "PBF" or report["header"]["with_history"]
            or not data["objects_ordered"] or data["multiple_versions"]
            or any(not data["count"][kind] for kind in ("nodes", "ways", "relations"))):
        raise ImportFailure("Expected a sorted OSM snapshot PBF with nodes, ways and relations.")
    value = report["header"].get("option", {}).get("osmosis_replication_timestamp") or data["timestamp"]["last"]
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            raise ValueError
        return stamp
    except ValueError as exc:
        raise ImportFailure("Invalid PBF data timestamp. Check osmium fileinfo.") from exc


def stage(settings, conn, revision, path, base, schema):
    from local_gis.operator_config import load_operator
    with TemporaryDirectory(dir=base / "staging") as work:
        clip = Path(work) / "mainland.osm.pbf"
        run_tool(["osmium", "extract", "-s", "smart", "-S", "types=multipolygon,boundary",
                  "-b", EXTRACT, "-o", clip, path])
        run_tool(["osmium", "check-refs", clip])
        env = dict(os.environ, PGPASSWORD=settings.db_password.get_secret_value(),
                   PGCONNECT_TIMEOUT=str(settings.db_timeout_seconds))
        run_tool(["osm2pgsql", "--create", "--slim", "--drop", "--schema", schema,
                  "--output", "flex", "--style", FLEX, "--cache", "512", "--number-processes", str(load_operator().import_parallelism),
                  "--host", settings.db_host, "--port", str(settings.db_port),
                  "--user", settings.db_user,
                  "--database", settings.db_name, clip], env=env)
        return promote(conn, schema, revision)


def import_osm(settings: Settings, local: Path | None, expected: str | None,
               dry_run: bool, force: bool) -> None:
    with connect(settings) as conn:
        check_schema(conn)
        region, = inventory(conn, settings.data_root, area=REGION).regions
    with httpx.Client(timeout=30, max_redirects=3, headers={"Accept-Encoding": "identity"}) as client:
        snapshot = local_snapshot(local, expected) if local else discover(client)
        report, enough = snapshot.plan(settings.data_root)
        print(report, flush=True)
        if not enough:
            raise ImportFailure("Insufficient DATA_ROOT space. Free space or change the bind mount.")
        from local_gis.storage_report import check_capacity
        check_capacity(settings, *snapshot.space_estimate())
        if dry_run:
            return
        base = layout(settings.data_root)
        raw = base / "raw/osm"
        dataset = next(d for d in region.datasets if d.component == "osm")
        active = dataset.active
        source = None
        # A repeat import can reuse previously inspected bytes. For a local
        # snapshot, hash the operator input as well as the content-addressed copy.
        if active and active.source.source_bytes == snapshot.size:
            if local:
                with local.open("rb") as supplied:
                    match = hashlib.file_digest(supplied, "sha256").hexdigest() == active.source.sha256
                if match and snapshot.sha256 and snapshot.sha256 != active.source.sha256:
                    raise ImportFailure("Local SHA-256 mismatch. Verify the input file.")
            else:
                match = snapshot.md5 == active.source.provider_md5
        else:
            match = False
        if match:
            path = raw / f"{active.source.sha256}.osm.pbf"
            if path.is_file() and not path.is_symlink() and path.stat().st_size == snapshot.size:
                with path.open("rb") as cached:
                    if hashlib.file_digest(cached, "sha256").hexdigest() == active.source.sha256:
                        source = active.source
        if source is None:
            path, digest, stamp = acquire(client, snapshot, raw, inspect)
            source = Source(
                provider="Geofabrik" if snapshot.url else "Operator-provided OSM PBF",
                urls=[LATEST, snapshot.url] if snapshot.url else [],
                version=snapshot.url.rsplit("/", 1)[1] if snapshot.url else f"sha256-{digest}",
                source_date=stamp.date() if stamp else None, data_timestamp=stamp,
                license="ODbL 1.0", attribution="© OpenStreetMap contributors https://www.openstreetmap.org/copyright",
                sha256=digest, provider_md5=snapshot.md5, source_bytes=snapshot.size,
                files=[f"raw/osm/{path.name}"],
            )
    source.import_profile = hashlib.sha256(
        FLEX.read_bytes() + f"v1:{region.coverage.sha256}:{EXTRACT}:2000".encode()
    ).hexdigest()

    staging = None

    def build(conn, revision):
        nonlocal staging
        # osm2pgsql uses independent connections and must see a committed schema.
        schema = f"osm_stage_{revision}"
        with connect(settings) as admin:
            admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        staging = schema
        return stage(settings, conn, revision, path, base, schema)

    try:
        revision = publish(settings, "osm", source, build, skip_matching=not force and (dataset.ready or active is None))
    except BaseException:
        # Promotion renames the schema inside the transaction. Only the original
        # staging name from this attempt may be removed, after rollback.
        if staging:
            try:
                with connect(settings) as admin:
                    admin.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(staging)))
            except psycopg.Error:
                logging.warning("Check abandoned staging schema %s before retrying.", staging)
        raise
    if revision is None:
        print("Unchanged OSM content and profile. No new revision.")
    else:
        print(f"Published OSM revision {revision}. Check datasets status {region.id}.")
