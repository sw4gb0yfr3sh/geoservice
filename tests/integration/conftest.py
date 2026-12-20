from uuid import uuid4

import pytest
from psycopg import sql

from local_gis.config import Settings
from local_gis.db import connect
from local_gis.db.migrate import migrate


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    # No synthetic publications, manifest replacements or table drops in the operator DB.
    settings = Settings()
    name = "test_catalog_" + uuid4().hex
    with connect(settings) as admin:
        admin.autocommit = True
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            monkeypatch.setenv("DB_NAME", name)
            monkeypatch.setenv("DATA_ROOT", str(tmp_path))
            migrate(Settings())
            yield Settings()
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
