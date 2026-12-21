"""Read the active revision and latest attempt in a single database snapshot."""

from functools import lru_cache
from pathlib import Path
from typing import get_args

import psycopg
from psycopg.rows import dict_row

from local_gis.datasets.models import (
    REGION, Attempt, Component, Dataset, Inventory, Region, Revision,
)
from local_gis.datasets.region import read_definition
from local_gis.db import SchemaError


@lru_cache(maxsize=1)
def packaged_region():
    # The service image contains an immutable, checksum-verified mask.
    return read_definition()[0]


def artifact_present(base: Path, layer) -> bool:
    path = base / layer.file
    try:
        return (path.resolve() == path and path.is_file()
                and path.stat().st_size == layer.size_bytes)
    except OSError:
        return False


def inventory(conn: psycopg.Connection, data_root: Path | None = None) -> Inventory:
    with conn.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute("""
            SELECT r.region_id, r.name, r.country_code, r.provenance,
                   ARRAY[ST_XMin(r.coverage), ST_YMin(r.coverage),
                         ST_XMax(r.coverage), ST_YMax(r.coverage)] AS bbox,
                   d.component, d.freshness, d.checked_at,
                   CASE WHEN d.component='contours' THEN
                       to_regclass(a.layers->0->>'table') IS NOT NULL AND
                       to_regclass('terrain.contours') IS NOT NULL
                   WHEN d.component='osm' THEN NOT EXISTS (
                       SELECT FROM jsonb_array_elements(a.layers) layer
                       WHERE to_regclass(layer->>'table') IS NULL
                   ) ELSE true END AS relations_present,
                   a.revision_id, a.source, a.layers, a.finished_at AS imported_at,
                   last.revision_id AS attempt_id, last.state, last.error,
                   last.started_at, last.finished_at
            FROM regions r JOIN datasets d USING (region_id)
            LEFT JOIN dataset_revisions a ON a.region_id=d.region_id
                AND a.component=d.component AND a.published
            LEFT JOIN LATERAL (
                SELECT revision_id, state, error, started_at, finished_at
                FROM dataset_revisions
                WHERE region_id=d.region_id AND component=d.component
                ORDER BY revision_id DESC LIMIT 1
            ) last ON true
            WHERE r.region_id=%s
            ORDER BY array_position(%s::text[], d.component)
        """, (REGION, list(get_args(Component)))).fetchall()
    if len(rows) != len(get_args(Component)):
        raise SchemaError("Incomplete region catalog")
    datasets = []
    for row in rows:
        active = latest = None
        if row["revision_id"] is not None:
            active = Revision(revision_id=row["revision_id"], imported_at=row["imported_at"],
                              source=row["source"], layers=row["layers"])
        if row["attempt_id"] is not None:
            latest = Attempt(revision_id=row["attempt_id"], state=row["state"],
                             started_at=row["started_at"], finished_at=row["finished_at"],
                             error=row["error"])
        if latest and latest.state == "ready" and latest.revision_id != row["revision_id"]:
            raise SchemaError("Latest successful revision is unpublished")
        datasets.append(Dataset(
            component=row["component"], ready=active is not None and row["relations_present"],
            state=latest.state if latest else "absent", latest_attempt=latest,
            freshness=row["freshness"], checked_at=row["checked_at"], active=active,
        ))
    if data_root is None:
        from local_gis.config import Settings
        data_root = Settings().data_root
    base = data_root.resolve() / "global" / REGION
    by_name = {item.component: item for item in datasets}
    dem = by_name["dem"]
    for item in datasets:
        if not item.active:
            continue
        if any(layer.file and not artifact_present(base, layer) for layer in item.active.layers):
            item.ready = False
        if item.component in ("contours", "hillshade"):
            if not dem.ready or item.active.source.parent_revision != dem.active.revision_id:
                item.ready = False
            if not item.ready and item.freshness == "current":
                item.freshness = "unknown"
    region = Region(
        id=REGION, name=rows[0]["name"], country_code=rows[0]["country_code"],
        coverage=rows[0]["provenance"], bbox=rows[0]["bbox"],
        storage=f"global/{REGION}/", datasets=datasets,
    )
    expected = packaged_region()
    if (region.name, region.country_code, region.coverage) != (
        expected.name, expected.country_code, expected.coverage
    ):
        raise SchemaError("Catalog region differs from packaged definition")
    return Inventory(regions=[region])
