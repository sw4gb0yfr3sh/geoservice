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

## Prompt 02 · 2026-12-20

Implemented the coverage and inventory stage. The working Compose project remains healthy on port 8000, with its original database volume and zero dataset revisions.

### Decisions and changed files

- `config/regions/portugal-mainland.{yaml,geojson}` packages a versioned coverage definition. **Fonte: Direção-Geral do Território (DGT)**, [CAOP2025 Continente](https://snig.dgterritorio.gov.pt/rndg/srv/api/records/198497815bf647ecaa990c34c42e932e), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Simplified in EPSG:3763 at 50 m, transformed to EPSG:4326 and rounded. PostGIS measured 327 parts, 6,767 vertices and about 89,104 km² in the distributed mask. See [derivation, verification and licensing](data-sources.md). The Geofabrik extraction polygon also covers the archipelagos and cannot serve as the mainland support mask.
- `migrations/002_catalog.sql`, `src/local_gis/db/` and `src/local_gis/datasets/` implement region registration, inclusive spatial checks, typed source/layer metadata, import history, cached freshness, per-component locking, atomic revision promotion and manifest repair. The latest attempt and active revision are separate. A failed refresh preserves usable data.
- `src/local_gis/cli.py`, service startup and API, Docker packaging, tests, synthetic fixture, smoke checks, CI, README, architecture, [API](api.md) and data source docs were updated. Basic readiness requires published OSM. Optional hillshade is tracked from the start. Only cached freshness is returned.
- Native WSL was used after the Windows sandbox helper and patch tool failed on the UNC path. Debian python3-yaml 6.0.2-1+b2 was already installed transitively and is now explicitly pinned. PostgreSQL 17.12 and PostGIS 3.7.0 were verified on the working volume.

### Verification

| Command or exercise | Result |
| --- | --- |
| Before edits, `docker compose config -q`, `bash tests/smoke.sh`, `docker compose exec -T gis python -m pytest -q` | Baseline passed, 11 tests. |
| `docker compose up --build --wait --wait-timeout 120` and `docker compose exec -T gis python -m local_gis.db.migrate` | Applied 002 on the existing volume. Rerun succeeded. The 001 timestamp stayed at 2026-12-20 20:47:13.812936 UTC. |
| [README commands](../README.md#inspect-coverage-and-inventory) and `datasets sync` | Validation and repeated load passed. CLI JSON matched the manifest byte for byte. `/datasets` and `/health` returned HTTP 200 with all four components absent, freshness not checked and readiness false. |
| `bash tests/smoke.sh` and `docker compose exec -T gis python -m pytest -q` | Passed on both the working project and a populated disposable project. 37 passed, zero skipped, including 28 unit tests and 9 integration tests. |
| Real database tests in fresh, uniquely named temporary databases | Covered geometry, boundary inclusion, island/Spain/water exclusions, invalid metadata, drift, synthetic point tables, live staging visibility, writer exclusion, interruption rollback, abandoned attempts, promotion, failed refresh, unknown freshness, CLI/API agreement and atomic manifest failure/repair. The working catalog remained empty. |
| Isolated Compose project on port 18002 with its own data root and new named volume | Initialized from empty. Published a synthetic EPSG:4326 point through the catalog builder. Ran `docker compose down` followed by `docker compose up --wait --wait-timeout 90` with that project selected, repeated with the rebuilt image. Migration times, revision 1, import timestamp, point and complete HTTP inventory survived. CLI JSON still matched the manifest. Removed only the disposable project and temporary working files. |

### Limits and next stage

CI was edited and its checks exercised locally. No hosted Actions run was observed. A killed writer can leave an importing row until the next writer takes the lock. The database and mirror recover independently. A real importer must validate content and stage immutable artifacts before publication. No OSM PBF, DEM or contour acquisition, source freshness fetch or consumer endpoint was implemented here. Prompt 03 is pending. Full-data acceptance remains outstanding.
