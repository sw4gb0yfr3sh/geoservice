"""Capacity estimates for a fresh revision while the prior revision remains online."""

import json
import os
import shutil
from pathlib import Path

from local_gis.db import connect
from local_gis.storage_report import GIB, database_disk, file_usage

# The Windows launcher and the service use the same measured workload.
def calibration():
    path = Path(__file__).resolve().parents[3] / "config/country-choices.json"
    return json.loads(path.read_bytes())["calibration"]


def resources():
    values = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
    memory = int(values["MemTotal"].split()[0]) * 1024
    limit = Path("/sys/fs/cgroup/memory.max")
    if limit.exists() and (n := limit.read_text().strip()).isdigit():
        memory = min(memory, int(n))
    cpu = len(os.sched_getaffinity(0))
    quota = Path("/sys/fs/cgroup/cpu.max")
    if quota.exists():
        n, period = quota.read_text().split()
        if n != "max":
            cpu = min(cpu, max(1, int(n) // int(period)))
    return memory, cpu


def estimate(root, areas, extracts, config, db_used, db_free, data_used, data_free, shared_disk=False):
    memory, cpu = resources()
    total = sum(e.size for e in extracts)
    measured = calibration()
    factor = total / measured["pbf_bytes"]
    final = round(factor * measured["osm_final_db_bytes"])
    large = total >= 8 * GIB or any(e.id == "europe" for e in extracts)
    inputs = []
    remaining = 0
    for e in extracts:
        path = e.path(root)
        partial = path.with_suffix(".pbf.partial")
        present = path.exists() and path.stat().st_size == e.size
        offset = min(partial.stat().st_size, e.size) if partial.exists() else 0
        remaining += 0 if present else e.size - offset
        inputs.append(
            dict(
                id=e.id,
                url=e.url,
                poly=e.poly,
                md5=e.md5,
                bytes=e.size,
                action="verify_reuse" if present else "resume" if offset else "download",
            )
        )
    merged = total if len(extracts) > 1 else 0
    flat = 128 * GIB if large else 0  # conservative planning allowance, refined from PBF max node ID
    work = merged + flat + (128 << 20)
    # Middle tables, validation/index builds and WAL are additional to the published tables.
    db_peak = round(factor * measured["osm_peak_db_bytes"] * measured["db_peak_margin"]) + (256 << 20)
    reserve = config.free_space_reserve_gib * GIB
    additional = remaining + work + db_peak
    refusals = []
    if remaining + work + reserve > data_free:
        refusals.append("DATA_ROOT free space including reserve")
    if db_peak + reserve > db_free:
        refusals.append("PostgreSQL volume free space including reserve")
    if shared_disk and additional + reserve > min(data_free, db_free):
        refusals.append("Combined DATA_ROOT and PostgreSQL volume demand including reserve")
    if (
        config.live_budget_gib is not None
        and data_used + db_used + additional > config.live_budget_gib * GIB
    ):
        refusals.append("live_budget_gib")
    return dict(
        areas=areas,
        inputs=inputs,
        estimated_final_db_bytes=final,
        estimated_temporary_db_bytes=db_peak - final,
        estimated_db_peak_additional_bytes=db_peak,
        estimated_work_bytes=work,
        flat_nodes_bytes=flat,
        download_remaining_bytes=remaining,
        estimated_build_seconds=max(1, round(factor * measured["osm_build_seconds"])),
        estimate_basis="Measured Czechia + Slovenia build, with 25% peak margin plus WAL allowance. Transfer excluded.",
        data_free_bytes=data_free,
        db_free_bytes=db_free,
        shared_live_filesystem=shared_disk,
        db_used_bytes=db_used,
        data_allocated_bytes=data_used,
        reserve_bytes=reserve,
        budget_gib=config.live_budget_gib,
        memory_bytes=memory,
        visible_cpus=cpu,
        workers=min(config.import_parallelism, cpu),
        cache_mb=0 if large else max(1, min(total // (1 << 20) + 1, memory // (4 << 20))),
        warnings=(
            ["Limited visible RAM for this selection. Inspect WSL and container limits."]
            if memory < (32 * GIB if large else max(2 * GIB, min(total, 16 * GIB)))
            else []
        ),
        refused=refusals,
    )


def plan(settings, areas, extracts, config):
    with connect(settings) as conn:
        used = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]
        free, device = database_disk(conn)
    return estimate(
        settings.data_root,
        areas,
        extracts,
        config,
        used,
        free,
        sum(file_usage(settings.data_root).values()),
        shutil.disk_usage(settings.data_root).free,
        settings.data_root.stat().st_dev == device,
    )
