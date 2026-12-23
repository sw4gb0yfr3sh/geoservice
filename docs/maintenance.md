# Operating the European GIS service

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

Inventory distinguishes the published revision (`active`, `ready`) from the latest import attempt (`state`, `latest_attempt`). CLI status prints the region-relative source and layer paths, immutable SQL table names, parent DEM revision, contour spacing, license, sizes and dates. Resolve area VRTs under the region's `storage`. Resolve source paths starting with `sources/` and the shared `raster.tiles[].file` paths directly under DATA_ROOT. SQL tables live in the separate PostgreSQL volume.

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

For a legacy mainland OSM import the checker follows bounded HEAD redirects to the dated Portugal PBF, validates its date and length, and requests only its dated checksum sidecar (maximum 512 bytes). The metadata worker permits up to three transport attempts with short backoff. `FRESHNESS_TIMEOUT_SECONDS` bounds the entire provider subprocess including DNS, retries and slow reads (default 8 s, range 1–30). DB connection and statement timeouts apply separately. An offline provider sets OSM to `unknown` and leaves usable geography available. The pinned 2021 AWS GLO-30 distribution has no independent latest-release comparison in this service. DEM therefore returns `unknown` without raster requests. Contours use their published interval, parent ID and GDAL processing profile. A failed request for a different interval leaves the old interval in effect. [Geofabrik Portugal](https://download.geofabrik.de/europe/portugal.html) · [Copernicus DEM registry](https://registry.opendata.aws/copernicus-dem/)

## Check storage and inputs

```bash
docker compose exec -T gis python -m local_gis.cli datasets status europe/portugal/mainland
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component dem --dry-run
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component contours --interval-m 20 --dry-run
docker compose exec -T db df -h /var/lib/postgresql/data
docker compose exec -T gis df -h /data
```

The OSM plan reports remaining acquisition, final and additional peak database usage, staging, flat-node allowance and visible resources. The terrain plan uses intersecting EPSG:3035 cores, pinned source bytes and the chosen interval. Exact country masks become available after OSM publication. Keep the prior revisions, WAL, pack destination and a second database and data root for a recovery drill in the capacity budget. [Calibration and whole-Europe estimates](implementation-status.md)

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

The importer verifies the source, builds a separate revision and switches the OSM views and catalog together. Readers keep the last good revision throughout the build. Identical source and profile are a no-op. Use `--force` when you intend to rebuild. An import of `--component all` publishes mainland OSM first and then switches DEM, contours and hillshade as one terrain bundle. Inspect status after a failure and retry the affected component.

- With a full local input set, rerun `--component dem`. Add `--force` to rebuild identical content. The importer hashes the sources, processing profile and previous raster. A missing or damaged published raster can be rebuilt from verified raw files. If a cached source fails validation, preserve the suspect file separately, then restore the exact pinned file or use `--download-dem` with that file absent. Never overwrite an active derived file.
- Treat a new provider release as a deliberate catalog change. Review licensing, sample layout, tile list, exact object keys, sizes and checksums before revising the pinned index and importer version. The current CLI supports the pinned distribution only. A forced rebuild does not check for a new upstream release.
- A terrain writer lock per area protects DEM, contours and hillshade. Changing the DEM invalidates older derivatives even if the new pixels are identical. A failed DEM build leaves the old pointers and freshness intact. A failed contour rebuild leaves matching older contours usable at their **previous** interval. Check `ready`, `base_interval_m` and `parent_revision` together. The stable SQL view returns no lines for a superseded DEM.
- Regenerate contours using a positive integer interval from 1 through 1000 m. Omit the interval for 20 m. Changing it creates a revision. Use the same command with `--force` to rebuild at an unchanged interval. Use the grouped terrain command to upgrade a V1 installation with the previous products continuously available.

```bash
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component contours --interval-m 20 --force
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component hillshade
docker compose exec -T gis python -m local_gis.cli datasets list --json
```

Input preflight or transfer failures can occur before a catalog attempt exists. Verified tiles from an interrupted transfer can be reused. Independent component builds record failed attempts. A failed grouped terrain transaction rolls back its revisions together. Its diagnostic appears in the CLI output, and completed tile caches remain available for retry. After a hard kill inspect staging and the latest attempt, then retry the affected component. If a post-commit mirror update fails, restore space and permissions and run `docker compose exec -T gis python -m local_gis.cli datasets sync`. A directory or mirror alone cannot restore a database. Preserve the PostgreSQL catalog, revision tables and views together with the matching raw and derived tree and checkout version in backups. Pack export coordinates with geographic writers while the API serves readers. Retain prior revision files until their references and backup requirements have been checked.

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

A pack transfers the dedicated geoservice database and its geographic files. The default contains the catalog mirror, OSM selection provenance, revision-owned DEM and hillshade files, shared raster tiles and the contour tables in the PostgreSQL dump. Ready historical revisions travel with their dependencies. Add `--include-sources` to take the original PBFs, provider sidecars and GLO-30 tiles for rebuilding offline. With a derived-only pack, lookups, rendering and contour generation from the restored DEM work immediately. Rebuilding the DEM from provider pixels requires those raw tiles.

```bash
gis pack export
gis pack export --location local --include-sources
gis pack list
# Set PACK to the complete directory printed by export, as mounted inside gis.
gis pack verify "$PACK"
gis pack restore "$PACK" --dry-run
gis pack restore "$PACK"
```

**Storage and consistency.** The default parent comes from `default_pack_location` in `geoservice.yaml`. A named location or explicit mounted path can override it. Relative paths start at the configured installation root, including after a restore. Bind an external drive into the container at its normalized path. The Windows launcher can supply the bind for a configured location. From WSL, set `PACK_DIR` to the normalized host directory and run `docker compose run --rm --no-deps -v "$PACK_DIR:$PACK_DIR" gis python -m local_gis.cli pack export --location transfer` for a location named `transfer`. Mount the pack read-only during recovery. Use the Linux data disk and Docker volume for the live geographic root and database.

The preflight estimates destination space from the current database size plus referenced file lengths and a 16 MiB margin. Export holds the ordinary publication and freshness locks, and passes its repeatable-read snapshot to `pg_dump -Fd`. The directory dump uses `import_parallelism` workers and gzip level 6. Readers can continue. Export streams regular files into a unique sibling ending in `.partial`, checks each file, then renames that directory. A failed transfer can be restarted with another export. Inspect partial directories before explicitly removing one. The portable names and copies require neither symlinks nor Unix ownership on the destination. Select a filesystem supporting large files, such as exFAT or NTFS. [PostgreSQL directory archives and snapshots](https://www.postgresql.org/docs/17/app-pgdump.html)

**Manifest and trust.** Format 1 uses `manifest.json`. It records UTC creation time, a free-text `PACK_HOST_LABEL` (defaults to `local-gis`), release and Git commit, database versions and migration level, area IDs and active revisions, source dates, licences, contour intervals, CRS, source inclusion, file sizes and SHA-256 digests. Total bytes include the manifest itself. To supply a neutral label use `docker compose exec -e PACK_HOST_LABEL=field-station gis python -m local_gis.cli pack export`. Verification checks exact payload membership, sizes, digests and catalog consistency offline. Accept only packs from a trusted source. Hashes detect copy damage, and a PostgreSQL archive can execute database code on restore. The pack omits DB roles, environment files, private tracks, maps, logs and local settings. Build from a Git checkout. For a build from a source archive or linked worktree pass the matching `--build-arg GEOSERVICE_GIT_COMMIT=<commit>` when building the GIS image.

**Restore and rollback.** Dry run verifies the payload and target compatibility without creating a database or revision. The migration level must appear in this installation’s ordered migration history. Target PostgreSQL and PostGIS majors must each be at least the source major. Install a matching or newer geoservice release and compatible database image if refused. The restore creates a fresh database and geographic directory, checks copied rasters, restores in a single transaction, migrates forward, compares the catalog, checks published table counts and exercises a point lookup in each OSM-ready area. Readers switch as a pair through an atomic replacement of `DATA_ROOT/.geoservice-active`. Each request resolves the pair once. Requests already running finish on their starting revision. Failed validation leaves the current pair active. Restore reports the previous pair for rollback. Administrative writers must finish before activation. [PostgreSQL restore behavior](https://www.postgresql.org/docs/17/app-pgrestore.html)

Record the previous selector before recovery. To roll back, stop the GIS service and administrative commands, restore that selector by atomic rename on the Linux data disk, and start GIS again. For the original bootstrap pair, move the selector aside under a distinct filename. A token selects database `pack_<token>` and `installations/<token>/` together. Keep the paired database and geographic directory until the operator explicitly decides to retire them. The old `backup DEST` spelling exports the same format and accepts the same explicit `--include-sources` option. The old `restore PATH --new-database NAME --new-data-root DIR` spelling stages and validates without activating. It also reads historical `backup.json` bundles.

Run `docker compose build gis` followed by `bash tests/acceptance/pack.sh` for the two-project recovery drill. It compares catalogs and reverse lookups and requires identical PNG bytes after restarting the restored service. Set `PACK_TEST_DB_IMAGE=postgis/postgis:18-3.7` to exercise the newer PostgreSQL layout. The shipped image uses PostgreSQL 17 client tools. To create new exports after upgrading the server to 18, also upgrade the client in the GIS image to the matching major. Interruption, tampering and incompatible-manifest tests run in `tests/integration/test_operations.py`.

### Move to another WSL installation or PC

1. Keep the complete verified pack on independent storage. Save the matching Git revision, any private style edits and operator configuration separately. Record the previous revision pair for rollback.
2. Install WSL2 and Docker, clone the checkout and recreate `.env` with the desired database role, a new password, ports and Linux data root. Recreate `geoservice.yaml` with the new machine’s drive mappings, capacity settings and selections. Restore edited styles separately. Do not copy PostgreSQL data files.
3. Start the new Compose project, bind the pack read-only and run the dry run and restore commands above. Check `/health`, per-area revision IDs, sample points and a known GPX map. Keep the source installation and the recovery copy until these checks pass.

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

## Operator storage

Run the host report from the Windows launcher or from the WSL checkout. Both use the same validated config and measure the running Compose project. The WSL command also works on native Linux. Use the container command to see mounts as the service user sees them.

```powershell
python geoservice.py storage
python geoservice.py storage --json
```

```bash
python3 geoservice.py storage --required-bytes 10737418240
docker compose exec -T gis python -m local_gis.cli storage report --json
```

Copy `geoservice.example.yaml` to `geoservice.yaml` once. The launcher creates the copy on setup/start if absent. Keep a private copy for recovery with your styles and environment file. Compose mounts the file read-only into the GIS container. Each storage command/import reads it again. If your editor saves by replacing the file, finish any running import, then run `docker compose up -d --force-recreate --no-deps --wait gis` so the bind mount sees the replacement. Invalid fields identify the config error. The service validates it at startup. The existing `.env` remains the authority for DATA_ROOT, database credentials and Compose settings.

* **Pack directories.** Add a name under `pack_locations` and set `default_pack_location` to one of the names. Relative paths start at DATA_ROOT, for example `local: ./backups`. Use a single-quoted absolute Windows drive path or its WSL equivalent under `/mnt/<letter>/` for removable media. Linux absolute paths are also accepted. Drive-relative paths, UNC shares and parent traversal are rejected. The launcher resolves paths in the selected WSL distribution. It reports the Windows filesystem (including exFAT) when Windows interop supplies it. With interop disabled the Linux mount type may be all that is visible. A new child directory on a mounted writable parent is shown as creatable. A disconnected drive is unavailable. The report never creates directories. The container only sees pack locations under its own mounts. For an external pack directory, consult the host report or bind that directory at its normalized path in a private Compose override.
* **Space and packs.** Free bytes come from the mounted filesystem. Specify `--required-bytes` to test a proposed pack size. Read the status of each location in the report, including missing mounts, read-only permissions and insufficient space. The command can still describe healthy locations if another is unavailable. Immediate subdirectories containing a V1 `backup.json` or a pack `manifest.json` are listed as candidates. Listing a name does not verify its checksums.
* **Live footprint.** Database groups include table, index and TOAST bytes for the catalog, OSM, terrain and other user schemas. The residual includes system objects and other database files. Database totals exclude cluster-wide WAL, other databases and Docker images. DATA_ROOT figures count allocated regular-file blocks, skip symlinks and other mounted devices, and count hard links once. Sources include V1 raw inputs, derived rasters include hillshade, and work includes staging. The other total includes manifests, backups and exports kept under DATA_ROOT. Measure between imports for a stable snapshot. Linux free bytes describe capacity inside the virtual disk. Check free space on the Windows drive holding the VHDX before a large import. [PostgreSQL database size functions](https://www.postgresql.org/docs/17/functions-admin.html#FUNCTIONS-ADMIN-DBSIZE)
* **Import settings.** `live_budget_gib` caps the sum of measured database and DATA_ROOT files plus the stage's estimated additional filesystem/database bytes. `free_space_reserve_gib` leaves space on DATA_ROOT. These are preflight checks per import stage. Check the separate DB volume's free bytes in the host report and allow space for WAL and concurrent writes. `import_parallelism` sets the osm2pgsql worker limit. `default_contour_interval_m` applies to a new contour build unless the operator passes `--interval-m`. `selected_areas` records the intended selection. Changing the list leaves published revisions intact. Run `datasets osm-selection` for the OSM plan and add `--apply` to import. Pack export records the selection manifest and includes the raw extract dependencies with `--include-sources`. Use `datasets terrain-selection` for the offline terrain plan and add `--apply` to acquire missing COGs and publish the terrain bundle for each area.

### Move live storage to another Windows drive

Use a permanently attached NTFS volume with space for the whole virtual disk and room for growth. Geoservice checks the actual mounted filesystem before PostgreSQL initialization and GIS startup/import. Direct Windows, network and FAT-family mounts are refused for live geography and database files. Pack directories may use exFAT or FAT32, subject to FAT32's individual file limit of less than 4 GiB. Keep every drive hosting a live disk connected while WSL or Docker runs. Unplugging it interrupts I/O and risks data loss. [Microsoft filesystem capabilities and limits](https://learn.microsoft.com/en-us/windows/win32/fileio/filesystem-functionality-comparison)

A disposable test on this workstation successfully imported and booted a small WSL2 distribution with its ext4 VHDX **file on exFAT**. Windows exFAT lacks sparse-file support and NTFS access controls. This proves WSL can host that small disk on the tested system. The supported production procedure here uses NTFS. Docker Desktop's support for an exFAT-backed production disk is unverified. A Linux filesystem inside a VHDX and the Windows filesystem holding the VHDX are separate choices. [Microsoft filesystem comparison](https://learn.microsoft.com/en-us/windows/win32/fileio/filesystem-functionality-comparison)

1. Run the host storage report and record its detected paths and revision IDs from `datasets list`. It reads the current user's WSL registration and checks Docker Desktop settings and standard existing WSL disk files. An undetected or ambiguous path is reported as null. Check the actual Docker settings when customizing disk locations. Make and independently verify a geographic backup. Stop Geoservice, quit Docker Desktop and close terminals or jobs using the distribution. [WSL disk path lookup](https://learn.microsoft.com/en-us/windows/wsl/disk-space#how-to-locate-the-vhdx-file-and-disk-path-for-any-installed-linux-distributions) · [Docker Desktop backup](https://docs.docker.com/desktop/settings-and-maintenance/backup-and-restore/)
2. For the **WSL distribution** containing the checkout and DATA_ROOT, run the following in PowerShell. Use the exact name from the list and an unused destination directory on NTFS. Check that the local help advertises `--manage` and `--move`. If missing, update WSL and recheck. The move is performed by WSL. [Microsoft WSL command definitions](https://github.com/microsoft/WSL/blob/master/localization/strings/en-US/Resources.resw) · [WSL command reference](https://learn.microsoft.com/en-us/windows/wsl/basic-commands)

   ```powershell
   wsl --list --verbose
   wsl --help
   $distro = Read-Host "Registered distribution name"
   $destination = Read-Host "Full destination folder on NTFS"
   wsl --terminate $distro
   wsl --manage $distro --move "$destination"
   wsl -d $distro -- df -h /
   ```

3. For the **Docker Desktop WSL disk** holding the named database volume, open Docker Desktop **Settings → Resources → Advanced → Disk image location**, choose the destination on NTFS, apply and allow Desktop to complete its relocation/restart. The WSL distribution move and this setting move different disks. If using a native Docker Engine inside the moved distribution, inspect its Docker data root and mounts instead. [Docker Desktop WSL backend](https://docs.docker.com/desktop/features/wsl/)
4. Start Geoservice again from the same checkout and Compose project. Check the storage report, `/health`, catalog revision IDs and a known lookup. Keep the independent backup until all checks pass.

### Reclaim physical Windows disk space

Removing unneeded files or completing PostgreSQL maintenance can increase Linux free space while the dynamically growing Windows VHDX remains large. Inventory the actual VHDX and host-drive free space before and after maintenance. Keep a verified backup. Stop the service and quit Docker Desktop. In PowerShell, `wsl --shutdown` stops **all** WSL distributions. On WSL builds advertising the option in `wsl --help`, an operator may compact the selected user distribution with `wsl --manage "$distro" --compact`. In a disposable WSL2 drill, this command reduced a stopped test VHDX from 113,246,208 to 63,963,136 bytes after deleting a test file. The distribution booted successfully afterward. Check command availability before use. [Microsoft WSL command definitions](https://github.com/microsoft/WSL/blob/master/localization/strings/en-US/Resources.resw)

For a detached, dynamically expanding VHDX, Microsoft's Windows fallback is an elevated DiskPart session. Select **only** the exact backed-up disk path you verified, inspect `detail vdisk` and continue only if it matches and is detached. For a Docker disk, fully exit Desktop and follow its offline backup instructions first. Do not mount, move or compact an active database disk. Restart and recheck the application as above. Savings depend on reclaimable blocks. [Microsoft compact vdisk](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/compact-vdisk) · [Docker disk backup](https://docs.docker.com/desktop/settings-and-maintenance/backup-and-restore/)

```text
diskpart
select vdisk file="<verified full path to detached VHDX>"
detail vdisk
compact vdisk
exit
```

## Whole-Europe import

**Pending operator acceptance.** The Europe choice uses Geofabrik's Europe extract and the country IDs that the cached index maps to it. Russia is a separate choice. The supported mainland Portugal subarea and a country-wide Portugal selection have different IDs. An existing mainland revision remains usable. A whole-Europe OSM revision shares one set of tables across its member countries. Terrain publishes per area, so other areas can serve requests while a later area's terrain is building.

1. Review the [calibration table and sizing assumptions](implementation-status.md#prompt-18--calibration-and-europe-acceptance). Budget for the existing installation, staging, WAL, the new ready data, a separate pack destination and a second Linux installation for recovery. Check free space on the physical Windows drives as well as inside WSL and Docker. Set the operator's disk budget, reserve, parallelism and contour interval in `geoservice.yaml`. For a larger WSL memory limit, edit the Windows user's `.wslconfig` under `[wsl2]`, save work, run `wsl --shutdown`, restart Docker and recheck the import plan's visible memory. [Microsoft WSL configuration](https://learn.microsoft.com/en-us/windows/wsl/wsl-config)
2. From PowerShell in the checkout, choose an external pack directory and save a recovery point for the current installation. Set `$PackDirectory` to an existing or creatable directory on the intended mounted disk. Set `$PreviousPack` to the complete directory printed by export.

   ```powershell
   python geoservice.py storage --json
   python geoservice.py pack-location transfer $PackDirectory
   python geoservice.py pack-export --location transfer
   python geoservice.py pack-verify $PreviousPack
   python geoservice.py choose-countries "All of Europe"
   ```

3. Inspect the preflight before authorizing bulk acquisition. From WSL, these commands read provider metadata, plan source and derived tiles, and leave published data intact. Inspect the individual area estimates alongside the continental total. Areas share boundary tiles. Do not add independent country peaks to size a sequential installation.

   ```bash
   gis() { docker compose exec -T gis python -m local_gis.cli "$@"; }
   gis datasets osm-selection europe --dry-run
   gis datasets terrain-selection europe --interval-m 20 --dry-run
   ```

4. Once the operator accepts the footprint, run `python geoservice.py import-selection` in PowerShell and confirm. The worker verifies the dated PBF and uses osm2pgsql slim mode, zero node cache and a flat-node file for the continental import. It refines the scratch allowance from the maximum actual node ID. Publication validates area masks, expected layers, sample places and indexes. Terrain acquisition verifies source tiles and builds DEM, contours and hillshade against the published masks. To reconnect after closing the launcher, run `python geoservice.py import-progress`. If the worker exits unsuccessfully, correct its reported problem, inspect `datasets list` and rerun the plan. [osm2pgsql large imports](https://osm2pgsql.org/doc/manual.html)
5. Inspect `gis datasets list --json` and `python geoservice.py storage --json`. Require all four components ready for every intended area. Exercise each country's public sample points, interpolated tracks, local maps and country extents, including northern latitudes and native-script labels. An OSM revision alone does not establish terrain readiness.
6. Export a **new** pack after validation. Run `python geoservice.py pack-export --location transfer`, then `python geoservice.py pack-verify $NewPack`. Raw sources are optional. On a separate project with empty Linux storage, run `python geoservice.py setup --restore-pack $NewPack`, compare inventories, point and track responses and rendered maps with outbound networking blocked, then restart and repeat. Keep the prior pack until the recovery drill is accepted.
7. Reclaim unused staging, source copies or superseded data only after identifying their owners, checking revision references and confirming removal. Deleting a file inside WSL can leave its Windows disk image at its previous size. Follow the [tested offline compaction procedure](#reclaim-physical-windows-disk-space) for the correct disk, then recheck the service and host free space.
