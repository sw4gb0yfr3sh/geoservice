"""One explicit Geofabrik OSM selection, built outside the currently published schemas."""

import fcntl
import hashlib
import json
import os
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
from psycopg import sql

from local_gis.datasets import geofabrik as gf
from local_gis.datasets.areas import policy_for, storage_key
from local_gis.datasets.models import Source
from local_gis.datasets.osm import FLEX, inspect, run_tool
from local_gis.datasets.osm_countries import promote_countries, register_missing, stage_areas
from local_gis.datasets.osm_plan import plan
from local_gis.datasets.osm_source import ImportFailure, retry
from local_gis.datasets.publication import PublicationError, publish
from local_gis.db import check_schema, connect
from local_gis.operator_config import load_operator
from local_gis.storage_report import check_capacity


@dataclass
class Input:
    url: str
    date: str
    path: Path
    pbf_sha256: str
    outline: tuple[str, str]
    manifest: dict


def get_input(client, item, root):
    path = gf.acquire(client, item, root)
    checksum = gf.digest(path, "sha256")
    raw = retry(lambda: gf.small(client, item.poly, 16 << 20))
    outline = gf.polygon(raw)
    files = {str(path.relative_to(root)): checksum}
    for ext, data in (("poly", raw), ("md5", f"{item.md5}  {item.url.rsplit('/',1)[1]}\n".encode())):
        digest = hashlib.sha256(data).hexdigest()
        target = path.parent / f"{digest}.{ext}"
        gf.atomic(target, data)
        files[str(target.relative_to(root))] = digest
    return Input(
        item.url,
        item.date,
        path,
        checksum,
        outline,
        dict(pbf=item.url, poly=item.poly, md5=item.md5, date=item.date, bytes=item.size, files=files),
    )


def build_selection(settings, areas, artifacts, source, estimates, replace_shared):
    work_root = gf.checked_path(settings.data_root / "work")
    work_root.mkdir(parents=True, exist_ok=True)
    languages = list(
        dict.fromkeys(lang for area in sorted(areas) for lang in policy_for(area).default_languages)
    )
    env = dict(
        os.environ,
        PGPASSWORD=settings.db_password.get_secret_value(),
        GEOSERVICE_OSM_LANGUAGES=",".join(languages),
        PGCONNECT_TIMEOUT=str(settings.db_timeout_seconds),
    )
    # Bound each subprocess while allowing multi-hour continental imports.
    timeout = min(7 * 86400, max(4 * 3600, estimates["estimated_build_seconds"] * 16))
    staging = "osm_stage_" + uuid4().hex
    with TemporaryDirectory(dir=work_root) as tmp, connect(settings) as admin:
        admin.autocommit = True
        paths = [a.path for a in artifacts.values()]
        path = paths[0]
        if len(paths) > 1:
            path = Path(tmp) / "merged.osm.pbf"
            print(f"Merging {len(paths)} sorted snapshots; verifying the merged snapshot.", flush=True)
            run_tool(["osmium", "merge", *paths, "-o", path], timeout=timeout)
        # Reject any duplicate versions left by merging differing snapshot vintages.
        inspect(path, timeout=timeout)
        run_tool(["osmium", "check-refs", path], timeout=timeout)
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(staging)))
        try:
            flags = ["--cache", str(estimates["cache_mb"]), "--number-processes", str(estimates["workers"])]
            if estimates["flat_nodes_bytes"]:
                max_id = int(
                    run_tool(
                        ["osmium", "fileinfo", "-e", "-g", "data.maxid.nodes", path],
                        capture=True,
                        timeout=timeout,
                    )
                )
                flat_bytes = (max_id + 1) * 8
                if flat_bytes > estimates["flat_nodes_bytes"]:
                    print(f"Refining the flat-node allowance to {flat_bytes:,} bytes.", flush=True)
                    db_peak = estimates["estimated_db_peak_additional_bytes"]
                    check_capacity(
                        settings,
                        flat_bytes + (128 << 20) + (db_peak if estimates["shared_live_filesystem"] else 0),
                        0 if estimates["shared_live_filesystem"] else db_peak,
                    )
                flags += ["--flat-nodes", str(Path(tmp) / "nodes.bin")]
            print("Building the new osm2pgsql flex schema.", flush=True)
            run_tool(
                [
                    "osm2pgsql",
                    "--create",
                    "--slim",
                    "--drop",
                    "--schema",
                    staging,
                    "--output",
                    "flex",
                    "--style",
                    FLEX,
                    *flags,
                    "--host",
                    settings.db_host,
                    "--port",
                    str(settings.db_port),
                    "--user",
                    settings.db_user,
                    "--database",
                    settings.db_name,
                    path,
                ],
                env=env,
                timeout=timeout,
            )
            admin.execute("SET statement_timeout='48h'")
            masks = stage_areas(admin, staging, areas, artifacts)
            return publish(
                settings,
                "osm",
                source,
                lambda conn, rev: promote_countries(conn, staging, rev, masks),
                area_ids=tuple(areas),
                prepare_areas=lambda conn: register_missing(conn, masks),
                skip_matching=False,
                replace_shared=replace_shared,
            )
        finally:
            # Successful promotion renames this exact private schema. Interrupted attempts never own published names.
            admin.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(staging)))


def execute(
    settings, requested, *, apply=False, refresh=False, replace_shared=False, force=False, client=None
):
    config = load_operator()
    session = (
        nullcontext(client)
        if client is not None
        else httpx.Client(timeout=30, headers={"Accept-Encoding": "identity"})
    )
    with session as http:
        return run_selection(
            settings,
            requested or config.selected_areas,
            config,
            http,
            apply=apply,
            refresh=refresh,
            replace_shared=replace_shared,
            force=force,
        )


def run_selection(settings, requested, config, client, *, apply, refresh, replace_shared, force):
    root = settings.data_root
    folder = gf.checked_path(root / "sources/osm")
    folder.mkdir(parents=True, exist_ok=True)
    with gf.checked_path(folder / ".selection.lock").open("a") as lock, connect(settings) as guard:
        guard.autocommit = True
        check_schema(guard)
        if apply and not guard.execute("SELECT pg_try_advisory_lock(71342106)").fetchone()[0]:
            raise ImportFailure("Another OSM selection import or backup is running.")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ImportFailure(
                "Another OSM selection operation is running. Retry after it completes."
            ) from None
        items, index_sha = gf.index(client, root, refresh)
        areas = gf.selection(items, requested)
        selection_id = hashlib.sha256(json.dumps(areas, sort_keys=True).encode()).hexdigest()
        pending = gf.checked_path(folder / f"pending-{selection_id}.json")
        if pending.exists():
            pinned = json.loads(pending.read_bytes())
            if areas != pinned["areas"]:
                raise ImportFailure("Pending selection does not match the requested areas.")
            index_sha = pinned["index_sha256"]
            extracts = [gf.Extract(**record) for record in pinned["extracts"]]
            if sorted(e.id for e in extracts) != sorted(set(areas.values())):
                raise ImportFailure("Pending snapshot has inconsistent extract IDs.")
        else:
            extracts = [gf.describe(client, items[key]) for key in sorted(set(areas.values()))]
        if len({item.date for item in extracts}) != 1:
            raise ImportFailure(
                "Geofabrik snapshot dates differ. Retry after the daily publication completes."
            )
        estimates = plan(settings, areas, extracts, config)
        fetched = datetime.fromtimestamp((folder / "index-v1.json").stat().st_mtime, UTC).isoformat()
        estimates.update(
            index_url=gf.INDEX,
            index_sha256=index_sha,
            index_fetched_at=pinned["index_fetched_at"] if pending.exists() else fetched,
            pinned_plan=str(pending.relative_to(root)),
        )
        with connect(settings) as conn:
            retired = [
                r[0]
                for r in conn.execute(
                    """
                SELECT DISTINCT other.region_id FROM revision_areas shared JOIN revision_areas other USING(revision_id)
                 WHERE shared.region_id=ANY(%s) AND shared.component='osm' AND shared.published
                   AND NOT other.region_id=ANY(%s) ORDER BY other.region_id""",
                    (list(areas), list(areas)),
                )
            ]
        estimates["retire_on_publication"] = retired
        if retired and not replace_shared:
            estimates["refused"].append("Include all overlapping members or explicitly --replace-shared.")
        print(json.dumps(estimates, indent=2), flush=True)
        if estimates["refused"]:
            raise ImportFailure("Selection refused: " + ", ".join(estimates["refused"]))
        if not apply:
            return estimates
        if not pending.exists():
            gf.atomic(
                pending,
                json.dumps(
                    dict(
                        areas=areas,
                        index_sha256=index_sha,
                        index_fetched_at=fetched,
                        extracts=[asdict(e) for e in extracts],
                    )
                ).encode(),
            )
        artifacts = {}
        for item in extracts:
            print(f"Acquiring/verifying {item.id} ({item.size:,} bytes).", flush=True)
            artifacts[item.id] = get_input(client, item, root)
            artifacts[item.id].manifest["latest"] = items[item.id]["urls"]["pbf"]
        manifest = dict(
            index_url=gf.INDEX,
            index_sha256=index_sha,
            areas=areas,
            extracts={k: a.manifest for k, a in artifacts.items()},
        )
        raw = json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode()
        digest = hashlib.sha256(raw).hexdigest()
        relative = f"raw/osm/{digest}.json"
        gf.atomic(root / "global" / storage_key(min(areas)) / relative, raw)
        # Include policy and profile changes when identifying a repeat build.
        profile = hashlib.sha256(FLEX.read_bytes() + b"/country-validation-v1")
        for area in areas:
            profile.update(policy_for(area).model_dump_json().encode())
        source = Source(
            provider="Geofabrik selection",
            license="ODbL 1.0",
            version=extracts[0].date,
            attribution="© OpenStreetMap contributors https://www.openstreetmap.org/copyright",
            source_date=datetime.strptime(extracts[0].date, "%y%m%d").date(),
            sha256=digest,
            source_bytes=sum(e.size for e in extracts),
            import_profile=profile.hexdigest(),
            urls=[gf.INDEX, *[e.url for e in extracts]],
            files=[relative, *sorted({name for a in artifacts.values() for name in a.manifest["files"]})],
        )
        if not force:
            with connect(settings) as conn:
                existing = conn.execute(
                    """SELECT revision_id FROM dataset_revisions WHERE published AND component='osm'
                    AND region_id=%s AND source->>'sha256'=%s AND source->>'import_profile'=%s
                    AND NOT EXISTS (SELECT FROM jsonb_array_elements(layers) l WHERE to_regclass(l->>'table') IS NULL)""",
                    (min(areas), digest, source.import_profile),
                ).fetchone()
                if existing:
                    pending.unlink(missing_ok=True)
                    print(f"Verified cached inputs. Already published revision {existing[0]}.")
                    return existing[0]
        rev = build_selection(settings, areas, artifacts, source, estimates, replace_shared)
        pending.unlink(missing_ok=True)
        print(f"Published OSM revision {rev}." if rev else "Selection already published.")
        return rev
