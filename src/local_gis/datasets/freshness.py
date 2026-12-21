"""Explicit operator checks. The provider subprocess can be killed even during DNS resolution."""

import json
import logging
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import httpx

from local_gis.datasets.catalog import inventory
from local_gis.datasets.models import REGION
from local_gis.datasets.osm_source import ImportFailure, Snapshot, discover, snapshot_date
from local_gis.datasets.storage import sync_manifest

# Transaction-scoped and shared across API processes, CLI checks and backups.
CHECK_LOCK = 71342104


def probe(timeout):
    try:
        job = subprocess.run(
            [sys.executable, "-m", "local_gis.datasets.freshness", str(timeout)],
            capture_output=True, timeout=timeout, check=True,
        )
        return Snapshot(**json.loads(job.stdout))
    except (subprocess.SubprocessError, OSError, TypeError, ValueError):
        return None


def osm_result(source, remote):
    if remote is None or source.provider != "Geofabrik" or not source.provider_md5:
        return "unknown"
    if remote.md5 == source.provider_md5:
        return "current" if remote.size == source.source_bytes else "unknown"
    previous = snapshot_date(source.version)
    latest = snapshot_date(remote.url.rsplit("/", 1)[1])
    return "newer_available" if previous and latest and latest > previous else "unknown"


def derived_result(item, dem):
    if not item.active or not dem.ready:
        return "unknown"
    parent = dem.active.revision_id
    if item.active.source.parent_revision != parent:
        return "newer_available"
    if not item.ready:
        return "unknown"
    from local_gis.datasets.terrain import LIGHT, profile

    setting = item.active.layers[0].base_interval_m if item.component == "contours" else LIGHT
    if not setting or not item.active.source.import_profile:
        return "unknown"
    matches = item.active.source.import_profile == profile(item.component, parent, setting)
    return "current" if matches else "newer_available"


def check_updates(conn, settings, *, use_cache):
    """Call after checking the schema. Concurrent callers immediately get the last committed result."""
    if not conn.execute("SELECT pg_try_advisory_xact_lock(%s)", (CHECK_LOCK,)).fetchone()[0]:
        return "in_progress"
    region, = inventory(conn, settings.data_root, area=REGION).regions
    cutoff = datetime.now(UTC) - timedelta(seconds=settings.freshness_ttl_seconds)
    if use_cache and all(d.checked_at and d.checked_at > cutoff for d in region.datasets):
        return "cached"
    osm = next(d for d in region.datasets if d.component == "osm")
    remote = None
    if osm.active and osm.active.source.provider == "Geofabrik" and osm.active.source.provider_md5:
        remote = probe(settings.freshness_timeout_seconds)

    # Read the active revisions again after I/O. Lock DEM before its dependants,
    # matching publication order. A concurrent promotion resets its own cache after us.
    conn.execute("""SELECT component FROM datasets WHERE region_id=%s
                    ORDER BY CASE WHEN component='dem' THEN 0 ELSE 1 END,component FOR UPDATE""", (REGION,))
    region, = inventory(conn, settings.data_root, area=REGION).regions
    items = {d.component: d for d in region.datasets}
    results = {"dem": "unknown", "osm": osm_result(items["osm"].active.source, remote)
               if items["osm"].active else "unknown"}
    for name in ("contours", "hillshade"):
        results[name] = derived_result(items[name], items["dem"])
    checked = datetime.now(UTC)
    with conn.cursor() as cur:
        cur.executemany("UPDATE datasets SET freshness=%s,checked_at=%s WHERE region_id=%s AND component=%s",
                        [(value, checked, REGION, key) for key, value in results.items()])
    conn.commit()
    try:
        sync_manifest(settings)
    except OSError:
        logging.warning("Freshness committed. Repair the filesystem mirror with datasets sync.")
    return "updated"


if __name__ == "__main__":
    try:
        with httpx.Client(timeout=min(2, int(sys.argv[1])), max_redirects=3,
                          headers={"Accept-Encoding": "identity"}) as client:
            remote = discover(client)
        print(json.dumps({"url": remote.url, "size": remote.size, "md5": remote.md5}))
    except (ImportFailure, httpx.HTTPError):
        sys.exit(1)
