"""Apply ordered SQL files once, transactionally, including on an existing volume."""

import logging

import psycopg

from local_gis.config import Settings
from local_gis.datasets.region import load_region
from local_gis.datasets.storage import sync_manifest
from local_gis.db import SchemaError, applied, check_schema, connect, scripts


def migrate(settings: Settings) -> None:
    with connect(settings) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(71342101)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS public.schema_migrations (
                name text PRIMARY KEY,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        files = scripts()
        history = applied(conn)
        if history != [file.name for file in files[:len(history)]]:
            raise SchemaError("Unexpected migration history")
        for path in files[len(history):]:
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO public.schema_migrations (name) VALUES (%s)", (path.name,))
        check_schema(conn)
        load_region(conn)
    sync_manifest(settings)


if __name__ == "__main__":
    try:
        migrate(Settings().active())
    except (ValueError, psycopg.Error, SchemaError, OSError) as exc:
        logging.error("Migration failed (%s). Check configuration, DB, SQL history and DATA_ROOT.", type(exc).__name__)
        raise SystemExit(1) from None
    print("Schema is current.")
