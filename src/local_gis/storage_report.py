"""Measure the active PostGIS database and geographic artifact tree without changing them."""
import os
import shutil
import subprocess
from pathlib import Path

from local_gis.db import connect
from local_gis.operator_config import ROOT, load_operator
from local_gis.storage_paths import normalize, probe

GIB = 1024**3


def check_live(path):
    done = subprocess.run(["sh", str(ROOT / "config/live-storage.sh"), "check", str(path)],
                          capture_output=True, text=True, timeout=10)
    if done.returncode:
        raise RuntimeError(done.stderr.strip() or "Cannot identify live storage. Check the bind mount.")


def file_usage(root):
    sizes = dict(sources=0, derived_rasters=0, work=0, other=0)
    links = set()
    device = root.stat().st_dev
    categories = {"raw": "sources", "sources": "sources", "derived": "derived_rasters",
                  "staging": "work", "work": "work"}

    def walk(directory, group, in_area_tree=False):
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_symlink():
                    continue
                stat = entry.stat(follow_symlinks=False)
                if stat.st_dev != device:
                    continue
                if entry.is_dir(follow_symlinks=False):
                    category = group
                    if directory == root or (in_area_tree and group == "other"):
                        category = categories.get(entry.name, group)
                    walk(entry.path, category, in_area_tree or (directory == root and entry.name == "global"))
                elif entry.is_file(follow_symlinks=False):
                    if stat.st_nlink > 1:
                        key = (stat.st_dev, stat.st_ino)
                        if key in links:
                            continue
                        links.add(key)
                    sizes[group] += stat.st_blocks * 512
    walk(root, "other")
    return sizes


def database_disk(conn):
    # Fixed operator-only probes inside the DB mount namespace.
    conn.execute("CREATE TEMP TABLE filesystem_free(bytes bigint) ON COMMIT DROP")
    conn.execute("""COPY filesystem_free FROM PROGRAM 'df -B1 --output=avail "$PGDATA" | tail -1'""")
    conn.execute("CREATE TEMP TABLE database_device(device bigint) ON COMMIT DROP")
    conn.execute("""COPY database_device FROM PROGRAM 'stat -c %d "$PGDATA"'""")
    return conn.execute("SELECT bytes,device FROM filesystem_free,database_device").fetchone()


def check_capacity(settings, artifacts, database):
    operator = load_operator()
    if shutil.disk_usage(settings.data_root).free < artifacts + operator.free_space_reserve_gib * GIB:
        raise RuntimeError("Insufficient DATA_ROOT free space including the configured reserve. Check the storage report.")
    if database:
        with connect(settings) as conn:
            db_free, device = database_disk(conn)
        required = database + operator.free_space_reserve_gib * GIB
        if settings.data_root.stat().st_dev == device:
            required += artifacts
        if required > db_free:
            raise RuntimeError("Insufficient database disk space including the configured reserve.")
    if operator.live_budget_gib is not None:
        with connect(settings) as conn:
            used = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]
        used += sum(file_usage(settings.data_root).values())
        if used + artifacts + database > operator.live_budget_gib * GIB:
            raise RuntimeError("Estimated import exceeds live_budget_gib. Review the budget and storage report.")


def container_pack(value, root, required):
    path = normalize(value, root)
    info = probe(path, required=required)
    if not path.is_relative_to(root) and info["status"] != "unavailable":
        parent = path
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        target = subprocess.check_output(["findmnt", "-rn", "-o", "TARGET", "-T", str(parent)], text=True).strip()
        if target == "/":
            info.update(status="unavailable", filesystem=None, free_bytes=None, packs=[],
                        error="Host directory is outside DATA_ROOT. Bind it at its normalized path or use the launcher.")
    return info


def report(settings, required=0, *, pack_root=None):
    operator = load_operator()
    root = settings.data_root
    check_live(root)
    with connect(settings) as conn:
        total, fs = conn.execute("SELECT pg_database_size(current_database()), "
                                 "current_setting('geoservice.storage_fs', true)").fetchone()
        rows = conn.execute("""
            SELECT CASE WHEN n.nspname ~ '^osm_r[0-9]+$' THEN 'osm'
                        WHEN n.nspname ~ '^osm_stage_[0-9a-f]+$' THEN 'osm_staging'
                        WHEN n.nspname='public' AND c.relname IN
                            ('datasets','dataset_revisions','regions','revision_areas','schema_migrations')
                        THEN 'catalog' ELSE n.nspname END AS category,
                   sum(pg_total_relation_size(c.oid))::bigint
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE c.relkind IN ('r','m') AND n.nspname NOT LIKE 'pg_%'
              AND n.nspname != 'information_schema'
            GROUP BY category ORDER BY category""").fetchall()
    groups = dict(rows)
    return dict(database={"total_bytes": total, "table_groups_bytes": groups,
                          "system_and_other_bytes": total - sum(groups.values()), "filesystem": fs},
                data_root={k: v for k, v in probe(root, list_packs=False).items() if k != "packs"},
                allocated_file_bytes=file_usage(root), operator=operator.model_dump(),
                pack_locations={k: container_pack(v, pack_root or root, required) for k, v in operator.pack_locations.items()},
                disk_images={"wsl_distribution": None, "docker_desktop": None,
                             "detection": "Use the host launcher to inspect Windows disk locations."})
