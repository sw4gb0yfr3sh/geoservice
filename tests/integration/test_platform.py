import pytest
from fastapi.testclient import TestClient

from local_gis.api import create_app
from local_gis.config import Settings
from local_gis.db import SchemaError, check_schema, connect
from local_gis.db.migrate import migrate

pytestmark = pytest.mark.integration


def test_migrations_and_health():
    settings = Settings()
    with connect(settings) as conn:
        original = conn.execute("SELECT * FROM public.schema_migrations ORDER BY name").fetchall()
        postgis = conn.execute("SELECT postgis_lib_version()").fetchone()[0]
    assert original and postgis
    migrate(settings)
    with connect(settings) as conn:
        assert conn.execute("SELECT * FROM public.schema_migrations ORDER BY name").fetchall() == original
    response = TestClient(create_app(settings)).get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok" and body["database"] == "connected"
    assert body["schema_version"] == original[-1][0] and body["postgis_version"] == postgis
    assert body["ready"] == next(c["ready"] for c in body["components"] if c["component"] == "osm")


def test_incompatible_history_rolls_back():
    settings = Settings()
    with pytest.raises(SchemaError):
        with connect(settings) as conn:
            conn.execute("INSERT INTO public.schema_migrations (name) VALUES ('999_future.sql')")
            check_schema(conn)
            conn.rollback()
    with connect(settings) as conn:
        check_schema(conn)


def test_refused_connection():
    settings = Settings(db_host="127.0.0.1", db_port=1, db_timeout_seconds=2)
    for path in ("/health", "/datasets", "/reverse-geocode?lat=38.72&lon=-9.14"):
        response = TestClient(create_app(settings)).get(path)
        assert response.status_code == 503
        assert response.json()["code"] == "database_unavailable"
