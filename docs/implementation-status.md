# Implementation status

## Prompt 01 · 2026-12-20

Implemented and locally verified the platform only. Existing Git repository, branch and instructions were preserved. No geographic data was acquired. No domain routes or catalog tables exist.

### Decisions

- WSL2 Ubuntu, Docker Desktop Linux/amd64, Docker Engine 29.10.2, Compose 5.8.1. The native WSL CLI was used because the Windows sandbox could not start a helper for the UNC checkout.
- Two services, one private database volume, one operator-managed data directory. The FastAPI process migrates on start. Empty geographic readiness is explicitly false. Credentials are generated locally in the ignored `.env`.
- Image digests and direct Debian package revisions are pinned in Compose and Dockerfile. The [architecture](architecture.md) links to the official package, image and runtime references. No pip environment, separate rendering service or desktop installation. Tests ship in the same image to exercise the exact bindings.
- FastAPI generates OpenAPI. Locally packaged Swagger UI and ReDoc replace default CDN dependencies. Scope is limited to health and documentation.

### Local verification

From the checkout root, after the [quickstart](../README.md):

| Command or check | Observed result |
| --- | --- |
| `docker compose config -q`, `docker compose up --build --wait --wait-timeout 120` | Passed. New `geoservice_pgdata` initialized successfully. Both services healthy. |
| `docker compose images` and `docker compose ps` | Reported image sizes 2.19 GB for GIS and 1 GB for DB. No data-storage estimate implied. Only `127.0.0.1:8000` published. |
| `docker compose exec -T db psql -U local_gis -d local_gis -c 'SELECT version(), PostGIS_Full_Version();'` | PostgreSQL 17.12, PostGIS 3.7.0, GEOS 3.15.1, PROJ 9.9.0. |
| `docker compose exec -T gis python -m local_gis.qgis_smoke` | Python 3.13.5, QGIS 3.40.6-Bratislava, GDAL 3.10.3, Qt 5.15.15, PyQt 5.15.11. Offscreen init and shutdown succeeded with GeoTIFF and gdal/ogr/postgres providers. |
| `bash tests/smoke.sh` | Host health, schema, OpenAPI, both docs pages and local JS/CSS passed. Docker reported no DB bindings. Git ignored private and generated samples. Windows curl also reached /health and /docs with HTTP 200. |
| `docker compose exec -T gis python -m pytest -q` | 11 passed, zero skipped. Includes real PostGIS history and rollback, refused connection, and isolated QGIS. Unit-only run passed 7 tests. |
| `docker compose exec -T gis python -m local_gis.db.migrate` | Rerun succeeded without replacing the schema ledger. |
| `docker compose stop db` then `curl -i http://127.0.0.1:8000/health` | HTTP 503 with database_unavailable. A synthetic query marker was absent from GIS logs. |
| `docker compose down` then `docker compose up --wait --wait-timeout 120` | Reused the named volume. Original migration timestamp unchanged. Smoke and all 11 tests passed again. |

A second Compose project built from a clean `git checkout-index` export using Docker's dependency cache. A fresh volume, external writable `DATA_ROOT`, generated password and `API_PORT=18000` worked. All 11 tests passed there, and `docker run --rm --network none <gis-image> python -m local_gis.qgis_smoke` succeeded. The disposable project was removed. The main stack remains running.

To repeat the persistence check, compare this output before and after the down/up pair. Never use `-v` on the working project.

```bash
docker compose exec -T db psql -U local_gis -d local_gis -Atc 'SELECT min(applied_at) FROM public.schema_migrations'
```

The first preliminary build lacked source files. Building after adding the source resolved it. Initial pytest collection collided on duplicate test module names. Importlib mode fixed collection. A private Qt runtime directory removed the offscreen startup warning.

### Limits and next dependency

The GitHub Actions workflow has only been exercised via its local commands. HTTP checks fetched HTML, schema and assets without automating a browser. The image is built from live Debian repositories with pinned direct packages. Future rebuilds may require refreshing unavailable revisions. The database role is privileged for migration. The Linux service runs as UID 1000 and the host directory needs suitable permissions.

Prompt 02 can add versioned migrations for supported regions, real coverage geometry, dataset inventory and readiness. It will need verified boundary provenance. Data acquisition, full-data acceptance and map output remain out of scope here.
