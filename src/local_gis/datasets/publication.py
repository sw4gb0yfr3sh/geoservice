"""Transactional catalog promotion for trusted, component-specific importers."""

import logging
from collections.abc import Callable
from contextlib import nullcontext
from typing import get_args

import psycopg
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter

from local_gis.config import Settings
from local_gis.datasets.areas import canonical_id
from local_gis.datasets.models import REGION, Component, Layer, Source
from local_gis.datasets.storage import sync_manifest
from local_gis.db import connect


class PublicationError(RuntimeError):
    """A safe, actionable error suitable for the public attempt record."""


Builder = Callable[[psycopg.Connection, int], list[Layer]]


def publish(settings: Settings, component: Component, source: Source, build: Builder,
            *, skip_matching: bool = False, area_ids: tuple[str, ...] = (REGION,),
            prepare_areas=None, replace_shared=False, transaction=None) -> int | None:
    """Build and validate revision-specific artifacts, then atomically switch visibility.

    The callback receives a transaction and revision ID. Never overwrite published
    paths, commit the connection, or return before checking the actual artifacts.
    """
    if component not in get_args(Component):
        raise ValueError("Unsupported component")
    areas = sorted({canonical_id(area) for area in area_ids})
    if not areas:
        raise ValueError("A revision must cover at least one installed area.")
    owner = areas[0]
    source = Source.model_validate(source.model_dump())
    with (nullcontext(transaction) if transaction is not None else connect(settings)) as conn:
        if transaction is None:
            conn.autocommit = True
        key = (owner, component)
        # Session lock survives commits, and releases even on a killed connection.
        # Serialize the DEM and all of its dependants across their entire builds.
        lock_group = component if component == "osm" else "terrain"
        locked_areas = set(areas)
        if component == "osm":
            if not conn.execute("SELECT pg_try_advisory_lock(71342105)").fetchone()[0]:
                raise PublicationError("Another OSM publication is already running.")
            if replace_shared:
                locked_areas.update(row[0] for row in conn.execute("""
                    SELECT other.region_id FROM revision_areas shared JOIN revision_areas other USING(revision_id)
                    WHERE shared.region_id=ANY(%s) AND shared.component='osm' AND shared.published""", (areas,)))
        for area in sorted(locked_areas):
            acquired, = conn.execute(
                "SELECT pg_try_advisory_lock(71342103, hashtext(%s))", (f"{area}/{lock_group}",)
            ).fetchone()
            if not acquired:
                raise RuntimeError("Import or backup already running for this component")
        with conn.transaction():
            conn.execute("""
                UPDATE dataset_revisions SET state='failed', finished_at=clock_timestamp(),
                    error='Previous importer disconnected. Inspect abandoned staging files.'
                WHERE region_id=%s AND component=%s AND state='importing'
            """, key)
            derived = component in ("contours", "hillshade")
            # A ready shared revision is replaced as a whole. Prevent losing unaffected members.
            if not replace_shared and conn.execute("""
                SELECT 1 FROM revision_areas shared JOIN revision_areas other USING (revision_id)
                WHERE shared.region_id=ANY(%s) AND shared.component=%s AND shared.published
                  AND NOT (other.region_id=ANY(%s)) LIMIT 1
            """, (areas, component, areas)).fetchone():
                raise PublicationError("Include every area of the overlapping published revision.")
            if derived:
                parents, = conn.execute("""
                    SELECT count(*) FROM revision_areas WHERE region_id=ANY(%s)
                    AND component='dem' AND published AND revision_id=%s
                """, (areas, source.parent_revision)).fetchone()
                if parents != len(areas):
                    raise PublicationError("DEM changed. Retry against the current revision.")
            # Recover abandoned attempts even when this invocation is a no-op.
            duplicate = skip_matching and conn.execute("""
                SELECT 1 FROM dataset_revisions WHERE region_id=%s AND component=%s AND published
                  AND (SELECT array_agg(region_id ORDER BY region_id) FROM revision_areas m
                       WHERE m.revision_id=dataset_revisions.revision_id)=%s::text[]
                  AND (component <> 'dem' OR NOT EXISTS (
                      SELECT FROM revision_areas m JOIN regions r USING(region_id)
                      WHERE m.revision_id=dataset_revisions.revision_id AND NOT ST_OrderingEquals(m.coverage,r.coverage)))
                  AND source->>'sha256'=%s AND source->>'import_profile'=%s
            """, (*key, areas, source.sha256, source.import_profile)).fetchone()
        if duplicate:
            if transaction is None:
                sync_manifest(settings)
            return None
        bootstrap = prepare_areas and conn.execute(
            "SELECT count(*) FROM regions WHERE region_id=ANY(%s)", (areas,)
        ).fetchone()[0] != len(areas)
        with conn.transaction() if bootstrap else nullcontext():
            with conn.transaction():
                if prepare_areas:
                    prepare_areas(conn)
                revision, = conn.execute("""
                    INSERT INTO dataset_revisions(region_id,component,source)
                    VALUES (%s,%s,%s) RETURNING revision_id
                """, (*key, Jsonb(source.model_dump(mode="json")))).fetchone()
                conn.execute("""
                    INSERT INTO revision_areas(revision_id,region_id,component,published)
                    SELECT %s,unnest(%s::text[]),%s,false
                """, (revision, areas[1:], component))
            try:
                if not bootstrap and transaction is None:
                    sync_manifest(settings)
                with conn.transaction():
                    layers = TypeAdapter(list[Layer]).validate_python(build(conn, revision))
                    if not layers or len({layer.name for layer in layers}) != len(layers):
                        raise ValueError("Publish one or more distinct validated layers")
                    conn.execute("""
                        UPDATE dataset_revisions SET published=false
                        WHERE revision_id IN (SELECT revision_id FROM revision_areas WHERE
                            region_id=ANY(%s) AND component=%s AND published)
                    """, (areas, component))
                    conn.execute("""UPDATE revision_areas m SET coverage=r.coverage FROM regions r
                        WHERE m.region_id=r.region_id AND m.revision_id=%s""", (revision,))
                    promoted = conn.execute("""
                        UPDATE dataset_revisions SET state='ready', finished_at=clock_timestamp(),
                            published=true, layers=%s
                        WHERE revision_id=%s AND state='importing'
                    """, (Jsonb([layer.model_dump() for layer in layers]), revision))
                    if promoted.rowcount != 1:
                        raise RuntimeError("Staging revision no longer available")
                    conn.execute("""
                        UPDATE datasets SET freshness='not_checked', checked_at=NULL
                        WHERE region_id=ANY(%s) AND component=%s
                    """, (sorted(locked_areas), component))
                    if component == "dem":
                        conn.execute("""
                            UPDATE datasets d SET freshness='newer_available', checked_at=clock_timestamp()
                            WHERE region_id=ANY(%s) AND component IN ('contours','hillshade')
                              AND EXISTS (SELECT FROM revision_areas a WHERE a.region_id=d.region_id
                                          AND a.component=d.component AND a.published)
                        """, (areas,))
                    elif derived:
                        conn.execute("""
                            UPDATE datasets SET freshness='current', checked_at=clock_timestamp()
                            WHERE region_id=ANY(%s) AND component=%s
                        """, (areas, component))
            except BaseException as exc:
                # Never persist arbitrary exception text (paths, credentials, etc.).
                if not conn.closed:
                    conn.execute("""
                        UPDATE dataset_revisions SET state='failed', finished_at=clock_timestamp(),
                            error=%s
                        WHERE revision_id=%s AND state='importing'
                    """, (str(exc)[:500] if isinstance(exc, PublicationError) else
                          "Import failed or interrupted. Inspect staging and retry.", revision))
                try:
                    if not bootstrap and transaction is None:
                        sync_manifest(settings)
                except Exception:
                    logging.error("Manifest unavailable after failure. Run datasets sync.")
                raise
        if transaction is not None:
            return revision
        # A mirror error after the commit must never imply that the import rolled back.
        try:
            sync_manifest(settings)
        except Exception as exc:
            raise RuntimeError(
                f"Revision {revision} published. Repair the manifest with datasets sync."
            ) from exc
    return revision
