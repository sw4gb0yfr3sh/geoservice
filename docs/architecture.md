# Platform architecture

```text
Windows / WSL client
  └─ 127.0.0.1:8000 → gis:8000     FastAPI / Uvicorn, one process
                        ├─ db:5432 → PostgreSQL 17 + PostGIS → pgdata volume
                        ├─ /data   → WSL DATA_ROOT bind mount
                        └─ bounded offscreen PyQGIS worker → PNG, SVG or PDF
```

[Compose waits for database health](https://docs.docker.com/compose/how-tos/startup-order/) via TCP so the temporary Unix-socket-only database during initialization does not trigger migration. The API listens on all interfaces inside the container. [Host publication](https://docs.docker.com/engine/network/port-publishing/) is fixed to IPv4 loopback. The database has no published ports. The service uses the database bootstrap role for migrations and health on this local platform. Treat access to the Docker daemon and containers as privileged.

## Startup and failure handling

`python -m local_gis` validates environment settings, runs the SQL entrypoint, then starts Uvicorn with request access logs disabled. Startup loads the packaged mainland region through PostGIS and synchronizes its local manifest. The API process does no QGIS initialization. Each synchronous health or inventory call runs in FastAPI's worker pool, opens a short-lived psycopg connection, checks the exact ordered migration filenames and calls `postgis_lib_version()`. Connection and statement timeouts each use `DB_TIMEOUT_SECONDS` (2–10, default 5). A failed startup migration is logged by exception type. The process can still expose a failing health check and docs for diagnosis. Database recovery is detected on the next request. Ordinary health reads cached freshness. An explicit check shares a cross-process lock with the operator CLI and contacts the metadata provider only when a comparable revision is due for a check.

Add immutable, lexically ordered `NNN_description.sql` files in `migrations/`. Rebuild before applying. The runner holds a transaction-scoped advisory lock, verifies that applied names are a prefix of packaged names, then records pending SQL and its application time atomically. Use transactional SQL without explicit commits. Unknown history fails closed. The ledger checks names, not edits to applied files. Independently back up a populated database before future upgrades.

## Compatibility and provenance

- [PostGIS image matrix and volume paths](https://github.com/postgis/docker-postgis) specify `17-3.7` and `/var/lib/postgresql/data` for PG17. Compose pins the registry digest. Never change database major versions against a populated volume without a migration plan.
- The [official Debian image](https://github.com/docker-library/official-images/blob/master/library/debian) pins Trixie slim by digest. Debian's [Python 3.13](https://packages.debian.org/trixie/python3), [PyQGIS](https://packages.debian.org/trixie/python3-qgis), [providers](https://packages.debian.org/trixie/qgis-providers), [PyQt5](https://packages.debian.org/trixie/python3-pyqt5) and [GDAL](https://packages.debian.org/trixie/python3-gdal) share the distribution interpreter and native libraries. `python-is-python3` points `python` at that interpreter. There is no pip overlay or desktop application. Qt libraries are required even offscreen.
- The [standalone PyQGIS lifecycle](https://docs.qgis.org/3.40/en/docs/pyqgis_developer_cookbook/intro.html) runs with prefix `/usr`, GUI disabled and `QT_QPA_PLATFORM=offscreen`. Each map request runs in a short-lived worker with this lifecycle. It reads local layers in a catalog snapshot, exports the map and calls `exitQgis()`. The API enforces the deadline and a one-render concurrency limit. PROJ networking is disabled.
- The Dockerfile also pins Debian packages for [FastAPI](https://packages.debian.org/trixie/python3-fastapi), [Uvicorn](https://packages.debian.org/trixie/python3-uvicorn), [psycopg](https://packages.debian.org/trixie/python3-psycopg), [PyYAML](https://packages.debian.org/trixie/python3-yaml), Pydantic and tests. The live Debian suite supplies transitive dependencies. If direct revisions leave the suite, review pins together, rebuild and rerun acceptance. Builds are not byte-for-byte snapshots.
- [FastAPI's self-hosted documentation pattern](https://fastapi.tiangolo.com/how-to/custom-docs-ui-assets/) uses checksum-verified [Swagger UI 5.30.2](https://github.com/swagger-api/swagger-ui/releases/tag/v5.30.2) and [ReDoc 2.5.1](https://github.com/Redocly/redoc/releases/tag/v2.5.1) assets from npm. License files stay with the assets. The schema remains automatically generated.
