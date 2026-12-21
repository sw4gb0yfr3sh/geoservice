"""Files mirror committed catalog data. Readers never infer availability from disk."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from local_gis.datasets.areas import storage_key
from local_gis.config import Settings
from local_gis.datasets.catalog import inventory
from local_gis.datasets.models import REGION
from local_gis.db import connect


def layout(root: Path) -> Path:
    base = root / "global" / storage_key(REGION)
    for directory in ("raw/osm", "raw/elevation", "staging", "derived/elevation", "manifests"):
        path = base / directory
        for parent in path.relative_to(root).parents:
            if (root / parent).is_symlink():
                raise OSError("Symlink in data layout")
        if path.is_symlink():
            raise OSError("Symlink in data layout")
        path.mkdir(parents=True, exist_ok=True)
    return base


def sync_manifest(settings: Settings) -> Path:
    with connect(settings) as conn:
        # Serialize writers before taking a fresh READ COMMITTED snapshot.
        conn.execute("SELECT pg_advisory_xact_lock(71342102)")
        snapshot = inventory(conn, settings.data_root).model_dump_json(indent=2)
        directory = layout(settings.data_root) / "manifests"
        target = directory / "catalog.json"
        with NamedTemporaryFile(dir=directory, delete=False) as handle:
            temp = Path(handle.name)
            try:
                handle.write((snapshot + "\n").encode())
                handle.flush()
                os.fsync(handle.fileno())
                handle.close()
                os.replace(temp, target)
            finally:
                temp.unlink(missing_ok=True)
        return target
