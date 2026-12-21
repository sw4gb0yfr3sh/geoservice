# Operating the mainland Portugal service

Use the [README import commands](../README.md#import-mainland-elevation-and-contours) from WSL. The [source guide](data-sources.md#copernicus-glo-30) explains tile identity and terms. All file arguments refer to container paths. Keep a single writable Linux filesystem under `/data` for staging and derived files. Publication uses a hard link to a new name and removes the staging link. Keep the PostgreSQL named volume separate.

## Start, stop and inspect

In the WSL Linux checkout, start with the [installation instructions](../README.md#start-in-wsl2). Keep the same Compose project name, host data path, database role and volume between restarts. These examples use the default database name, user and port. The shell function below abbreviates the existing administrative CLI for this guide.

```bash
gis() { docker compose exec -T gis python -m local_gis.cli "$@"; }
region=europe/portugal/mainland
docker compose config -q
docker compose up -d --wait --wait-timeout 120
docker compose ps
docker compose logs --tail 50 gis db
curl -fsS http://127.0.0.1:8000/health
gis datasets status "$region"
gis datasets list --json
curl -fsS http://127.0.0.1:8000/datasets
```

`docker compose stop` pauses services and `docker compose start` resumes them. `docker compose down` removes containers while retaining the named database volume and bind-mounted geography. The `-v` flag destroys the database volume. Keep it off normal restart and recovery commands. Full `docker compose config` output can contain the password. Use `config -q` for validation.

Inventory distinguishes the published revision (`active`, `ready`) from the latest import attempt (`state`, `latest_attempt`). CLI status prints the region-relative source and layer paths, immutable SQL table names, parent DEM revision, contour spacing, license, sizes and dates. Prefix file paths with the region's `storage` under `/data`. SQL tables live in the separate PostgreSQL volume.

## Check for updates

```bash
gis datasets check-updates "$region"
curl -fsS -i 'http://127.0.0.1:8000/health?check_updates=true'
```

The CLI explicitly rechecks even inside the TTL. The optional health request reuses the database cache while every component has a recent check. `FRESHNESS_TTL_SECONDS` defaults to 3600 (0–604800). Zero disables TTL reuse. A cross-process PostgreSQL lock admits one checker. Contending callers get the last committed status immediately, which can still be `not_checked`. The explicit HTTP response has `X-Update-Check: updated`, `cached` or `in_progress`; a backup also holds this maintenance lock. Ordinary health, datasets, rendering, service startup and timestamp enrichment use local data. There is no scheduled check.

| Freshness | Meaning |
| --- | --- |
| `not_checked` | No comparison for this revision yet. `checked_at` is null. Successful source publication resets that source's cache. |
| `current` | Published Geofabrik bytes match the provider MD5 and byte count, or the generated product matches the usable local DEM and generation settings. |
| `newer_available` | A later dated provider snapshot has a different checksum, or a derived product needs regeneration against a changed parent or processing profile. |
| `unknown` | No reliable comparison, including missing inputs, operator-supplied OSM without a provider checksum, unavailable metadata and ambiguous same-day replacements. Read the UTC `checked_at` as the time of the attempt. |

For a comparable OSM import the checker follows bounded HEAD redirects to the dated Portugal PBF, validates its date and length, and requests only its dated checksum sidecar (maximum 512 bytes). The metadata worker permits up to three transport attempts with short backoff. `FRESHNESS_TIMEOUT_SECONDS` bounds the entire provider subprocess including DNS, retries and slow reads (default 8 s, range 1–30). DB connection and statement timeouts apply separately. An offline provider sets OSM to `unknown` and leaves usable geography available. The pinned 2021 AWS GLO-30 distribution has no independent latest-release comparison in this service. DEM therefore returns `unknown` without raster requests. Contours use their published interval, parent ID and GDAL processing profile. A failed request for a different interval leaves the old interval in effect. [Geofabrik Portugal](https://download.geofabrik.de/europe/portugal.html) · [Copernicus DEM registry](https://registry.opendata.aws/copernicus-dem/)

## Check storage and inputs

```bash
docker compose exec -T gis python -m local_gis.cli datasets status europe/portugal/mainland
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component dem --dry-run
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component contours --interval-m 20 --dry-run
docker compose exec -T db df -h /var/lib/postgresql/data
docker compose exec -T gis df -h /data
```

On an empty root, the default plan estimates 2.05 GB for DEM storage, 3.02 GB for a separate contour run and 8.65 GB for contour database work. These are decimal estimates, independent of OSM, old revisions, backups and optional relief. The plan uses projected envelope pixels, 7 bytes each for DEM or 2 for hillshade, missing raw bytes and 128 MiB scratch per run. Contours allow 16 bytes per pixel for staging and 48 for PostGIS, increased proportionally for intervals under 20 m. Actual vector complexity, disk growth and runtime need full-scale measurement. Check both volumes and host free space.

For a measured snapshot on 2026-12-21, the working OSM-only database occupied 2,195,347,123 bytes including its indexes and catalog. The geographic tree used 412 MiB on the host. Nationwide terrain, peak staging space and WAL are additional. Inspect both filesystems before importing, backing up or restoring. A restore needs space for a second database, indexes and geographic root while the original is still present.

```bash
docker compose exec -T gis du -sh /data/global
docker compose exec -T db psql -X -U local_gis -d local_gis -c 'SELECT pg_database_size(current_database()) AS bytes;'
docker compose exec -T db psql -X -U local_gis -d local_gis -c 'SELECT schemaname,relname,pg_size_pretty(pg_total_relation_size(relid)) FROM pg_stat_user_tables ORDER BY pg_total_relation_size(relid) DESC LIMIT 12;'
```

## Refresh safely

Run a plan first. Omitting `--from-local` for OSM authorizes Geofabrik acquisition. The dry run uses only metadata. To stay offline, supply the PBF path reported by `datasets status` to both commands. Review the space plan before running the second command.

```bash
gis datasets import "$region" --component osm --dry-run
gis datasets import "$region" --component osm
gis datasets status "$region"
```

The importer verifies the source, builds a separate revision and switches the OSM views and catalog together. Readers keep the last good revision throughout the build. Identical source and profile are a no-op. Use `--force` when you intend to rebuild. An import of `--component all` advances OSM, DEM and contours sequentially, with one publication transaction per component. Inspect status after a failure and retry the affected component.

- With a full local input set, rerun `--component dem`. Add `--force` to rebuild identical content. The importer hashes the sources, processing profile and previous raster. A missing or damaged published raster can be rebuilt from verified raw files. If a cached source fails validation, preserve the suspect file separately, then restore the exact pinned file or use `--download-dem` with that file absent. Never overwrite an active derived file.
- Treat a new provider release as a deliberate catalog change. Review licensing, sample layout, tile list, exact object keys, sizes and checksums before revising the pinned index and importer version. The current CLI supports the pinned distribution only. A forced rebuild does not check for a new upstream release.
- A single terrain writer lock protects DEM, contours and hillshade. Changing the DEM invalidates older derivatives even if the new pixels are identical. A failed DEM build leaves the old pointers and freshness intact. A failed contour rebuild leaves matching older contours usable at their **previous** interval. Check `ready`, `base_interval_m` and `parent_revision` together. The stable SQL view returns no lines for a superseded DEM.
- Regenerate contours using a positive integer interval from 1 through 1000 m. Omit the interval for 20 m. Changing it creates a revision. Use the same command with `--force` to rebuild at an unchanged interval. Regenerate optional hillshade separately after DEM replacement.

```bash
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component contours --interval-m 20 --force
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component hillshade
docker compose exec -T gis python -m local_gis.cli datasets list --json
```

Input preflight or transfer failures can occur before a catalog attempt exists. Verified tiles from an interrupted transfer can be reused. A later builder failure records a failed attempt. After a hard kill inspect staging and the latest attempt, then retry the affected component. If a post-commit mirror update fails, restore space and permissions and run `docker compose exec -T gis python -m local_gis.cli datasets sync`. A directory or mirror alone cannot restore a database. Preserve the PostgreSQL catalog, revision tables and views together with the matching raw and derived tree and checkout version in backups. Pause writers for a consistent snapshot. Retain prior revision files until their references and backup requirements have been checked.

## Verify persistence

Run after publication and again after a planned `docker compose down` followed by `docker compose up --wait --wait-timeout 120`. This interrupts the service. Keep the same Compose project, named volume and bind mount. Never add `-v` for a restart. SQL assumes default database names and successful contour publication.

```bash
docker compose exec -T gis python -m local_gis.cli datasets list
docker compose exec -T db psql -U local_gis -d local_gis -c 'SELECT count(*),min(elevation_m),max(elevation_m),bool_and(ST_IsValid(geom)) FROM terrain.contours;'
docker compose exec -T gis python - <<'PY'
from local_gis.config import Settings
from local_gis.datasets.raster import sample_elevation
from local_gis.datasets.terrain import components
settings = Settings()
dem = components(settings)["dem"]
print(sample_elevation(settings.data_root, dem, lat=38.7223, lon=-9.1393))
PY
```

Compare revision IDs, counts, validity and the sampled Lisbon result. Repeat with Porto (41.1496, −8.611) and Serra da Estrela (40.32, −7.61). Investigate missing samples against the footprint and nodata before accepting a national import. The small test grid covers a different area. Run the following offline tests for known heights, masking, seam crossing, failed publication and regeneration in disposable databases.

```bash
docker compose exec -T gis python -m pytest -q tests/unit/test_terrain.py tests/integration/test_terrain.py
```

## Backup and restore drill

Run backup while PostgreSQL is available. The CLI acquires the OSM and terrain publication locks and the freshness lock. Ordinary readers can continue. Wait for any manual imports to finish, and keep source files, style edits, migrations and manual maintenance stationary during the copy. The dump includes all schemas, spatial indexes, catalog, views and attempt history in the selected database. The bundle includes the catalog mirror and verified raw/derived files referenced by successful revisions, including superseded revisions. User outputs, unpublished incoming files, logs, database roles, tablespaces, styles and credentials are separate. The standard deployment uses one role and default tablespaces. [PostgreSQL 17 pg_dump](https://www.postgresql.org/docs/17/app-pgdump.html)

```bash
docker compose exec -T gis mkdir -p /data/backups
gis backup /data/backups/before-refresh
docker compose exec -T gis du -sh /data/backups/before-refresh
```

Pick a new bundle name each time. The command writes a custom-format `database.dump`, a `global/` tree and a final `backup.json` containing SHA-256 digests. A missing completion index means the copy is incomplete. Keep the whole completed directory together on a second disk or machine. A copy on the original WSL virtual disk alone cannot recover from loss of that disk. Back up the deployed checkout revision, any edited preset files and private environment settings separately. Keep the same code and styles available for the first restore.

Restore only trusted backups. The CLI checks the completion record, paths and digests before creating targets. Both the database name and final directory must be new. Their parents and the bootstrap DB connection must already exist. The supplied Compose role can create the new DB from `template0` and install the pinned PostGIS extension. The restore runs `pg_restore --single-transaction --exit-on-error --no-owner --no-acl`, then compares the restored inventory and file readiness against the backed-up mirror. It leaves the running service pointed at its original data. Interrupted jobs may leave their own new database or partial directory. Inspect these and use a different new pair for a retry. The command never cleans an existing database or recursively deletes a directory. [PostgreSQL 17 pg_restore](https://www.postgresql.org/docs/17/app-pgrestore.html)

```bash
gis restore /data/backups/before-refresh --new-database gis_recovered --new-data-root /data/recovered
docker compose exec -T -e DB_NAME=gis_recovered -e DATA_ROOT=/data/recovered gis python -m local_gis.cli datasets list --json
docker compose exec -T db psql -X -U local_gis -d gis_recovered -c 'SELECT component, revision_id FROM dataset_revisions WHERE published ORDER BY component;'
```

For the reproducible drill below, pytest creates independent source and target databases, publishes a tiny OSM PBF, DEM, contours and hillshade, forces a failed refresh, verifies source samples, then uses the real backup and restore CLI functions. It checks refusal of an existing DB, an existing directory and a corrupted dump, compares inventories, queries the recovered DEM and contours and renders a topographic PNG through the restored API. The drill runs on an initialized stack without provider access.

```bash
docker compose exec -T gis python -m pytest -q -s tests/integration/test_operations.py::test_restore_drill
```

### Move to another WSL installation or PC

1. Record the deployed commit with `git rev-parse HEAD`. Transfer a clone containing that commit (or use `git bundle create ../geoservice.bundle --all` for local-only commits). Save uncommitted style edits and any external `STYLE_SOURCE_DIR` separately. Move the complete backup over a private channel. Store `.env` privately or provision replacement credentials for the fresh target. Git contains the migration SQL, dependencies, mask, tile index and shipped styles.
2. On the new machine use the same release, set up Docker and a Linux data path writable by UID 1000, and start a fresh Compose project using the README quickstart. Put the copied bundle under its host `DATA_ROOT/backups/`. Run the restore commands above. Keep your original machine and volume until verification finishes.
3. For cutover, stop the target GIS service, record its old settings, and set `POSTGRES_DB=gis_recovered` and `DATA_ROOT` to the **host** path of the new recovered directory in `.env` (for the default layout, `./data/recovered`). Keep the DB role/password and project name associated with that volume. Apply with `docker compose up -d --wait --wait-timeout 120`. Check plain health, dataset IDs, sample elevations and a known GPX export against the original. To switch back, restore the previous DB name and host data root together and rerun Compose. Physical PostgreSQL files stay under Docker throughout.

### Inspect before pruning

The importer retains earlier revision schemas and raster files. Check sizes and all successful revision dependencies before making any space decision. With the default connection:

```bash
docker compose exec -T db psql -X -U local_gis -d local_gis -c "SELECT revision_id, component, published, source->'files' AS source_files, layers FROM dataset_revisions WHERE state='ready' ORDER BY revision_id;"
docker compose exec -T gis du -h --max-depth=2 /data/global/europe/portugal/mainland
```

Start with client-generated exports and independently verified redundant backup copies. Retain the only verified recovery set elsewhere. The backup command checks files referenced by all successful historical revisions. Leave those files, revision tables, stable views and the named DB volume intact. After an interrupted import inspect the latest attempt, running jobs and their staging paths before handling a known abandoned temporary file. No automatic pruning or history-retention migration is installed. To retire an entire historical installation, first restore a fresh target and verify its geographic operations.

## Troubleshooting and upgrades

| Symptom | Operator check |
| --- | --- |
| Docker unavailable from Ubuntu, slow bind mounts, missing data | Check `wsl -l -v` in Windows and `docker version` in the distro. Enable integration for that distro if using Docker Desktop. Keep the checkout and data on the WSL Linux filesystem. Verify the configured host path exists and UID 1000 can write there. [Docker WSL setup](https://docs.docker.com/desktop/features/wsl/) |
| Port busy, unexpected empty catalog, DB authentication failure | Check `docker compose ps`, `API_PORT`, project name, volume, host data path and matching DB credentials. A fresh volume legitimately starts empty. Existing PostgreSQL passwords survive changes to the Compose file. |
| 503, incompatible schema, interrupted upgrade | Inspect GIS and DB logs. Check `public.schema_migrations`, PostgreSQL/PostGIS versions and backup availability. Startup applies pending migrations under a lock. Run `docker compose exec -T gis python -m local_gis.db.migrate` for a deliberate retry. Preserve applied SQL files and their order. |
| DEM absent, partial terrain, contour inconsistency or topographic render fails | Check component readiness, source files, raster size and checksum, DEM parent revision, enabled layers and interval with `gis styles validate topographic`. Repair by importing the verified source and regenerating the affected derivative. Check Qt offscreen with `docker compose exec -T gis python -m local_gis.qgis_smoke`. |
| WSL or Docker disk fills during publication | Check host space and both container mounts. Free space or extend the relevant storage, inspect the published and failed attempts, then retry. Use `gis datasets sync` after repairing a mirror write failure. PostgreSQL manages its own physical files and autovacuum. |

The verified stack uses PostgreSQL 17.12, PostGIS 3.7.0, PostgreSQL client 17.12, QGIS 3.40.6, GDAL 3.10.3, Python 3.13, osmium-tool 1.18.0, osm2pgsql 2.1.1, FastAPI 0.115.11 and psycopg 3.2.6. Source records carry provider, version/date when known, URLs, bytes, checksum, license and credit. Preserve OSM ODbL attribution, the DGT CAOP2025 CC BY 4.0 credit and modification notice, and the Copernicus WorldDEM-30 free licence and exact derived-product credit. The source guide and mapped revisions carry the full notices. [Source provenance and notices](data-sources.md) · [Image and package pins](../Dockerfile) · [PostGIS image pin](../compose.yaml)

Before dependency upgrades, make a verified backup and trial the new image against a restored copy. Review distribution compatibility for GDAL/QGIS/Qt and PostgreSQL/PostGIS. Repeat the full suite, restore drill and a representative lookup and render. Use a fresh target and a tested migration procedure for a PostgreSQL major upgrade. Keep the previous image, database and matching geographic tree until acceptance.

V1 hardcodes mainland Portugal at the CLI, API and catalog boundary. Adding another region requires a code and migration review. Supply versioned licensed coverage and attribution, configure the source selection, metric CRS and storage prefix, parameterize region-specific lookups and import locks, and test borders, spatial indexes, readiness and recovery for both regions. A directory created under `global/` alone cannot register a region.
