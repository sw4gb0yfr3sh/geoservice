"""PostgreSQL connections and platform schema checks."""

from pathlib import Path

import psycopg

from local_gis.config import Settings

MIGRATIONS = Path(__file__).resolve().parents[3] / "migrations"


class SchemaError(Exception):
    """The database schema is incompatible with this service."""


def connect(settings: Settings) -> psycopg.Connection:
    timeout = settings.db_timeout_seconds
    return psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        dbname=settings.db_name,
        user=settings.db_user,
        password=settings.db_password.get_secret_value(),
        connect_timeout=timeout,
        options=f"-c statement_timeout={timeout * 1000} -c timezone=UTC",
    )


def scripts() -> list[Path]:
    files = sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"))
    if not files:
        raise SchemaError("No SQL migrations packaged")
    return files


def applied(conn: psycopg.Connection) -> list[str]:
    rows = conn.execute("SELECT name FROM public.schema_migrations ORDER BY name")
    return [row[0] for row in rows]


def check_schema(conn: psycopg.Connection) -> tuple[str, str]:
    expected = [path.name for path in scripts()]
    if applied(conn) != expected:
        raise SchemaError("Unexpected migration history")
    version = conn.execute(
        "SELECT postgis_lib_version() FROM pg_extension WHERE extname = 'postgis'"
    ).fetchone()
    if not version:
        raise SchemaError("PostGIS unavailable")
    return expected[-1], version[0]
