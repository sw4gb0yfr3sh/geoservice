# Local GIS · European country selections

A self-hosted geographic backend for two independent clients. An EXIF/IPTC/XMP client sends coordinates or capture timestamps and receives GPS, elevation and place suggestions. A map client sends a GPX track and receives a finished PNG, SVG or PDF. The service runs on WSL2 and Docker Compose. Geographic requests use locally published data.

| HTTP route | Client result |
| --- | --- |
| `GET /health` | Liveness, schema, per-component readiness and cached freshness |
| `GET /datasets` | Sources, coverage, revisions, layers, file paths and credits |
| `GET /reverse-geocode` | Administrative areas, nearby named features and local DEM height |
| `POST /geocode/track` | Ordered timestamp matches with GPX heights and independent geographic enrichment |
| `POST /maps/gpx` | A projected map using a preset or a client-supplied YAML style |

```text
Windows client → localhost:8000 → FastAPI (gis)
                                  ├── PostGIS (db) → named volume: vectors, contours and catalog
                                  ├── /data → WSL files: raw inputs, raster revisions and manifests
                                  └── offscreen PyQGIS worker → map bytes returned to client
                                      ↑ local styles, vectors and terrain
```

A clean installation starts with empty dataset slots. The catalog supports shared revisions across areas and point lookups auto-detect installed coverage. OSM, tiled terrain and route maps are verified on mainland Portugal and in Montenegro, Czechia and Slovenia. The release fixture exercises all five routes. On 2026-12-22 the catalog upgrade preserved all four ready mainland components and the Lisbon and Porto elevation samples. The separate nationwide acceptance procedure covers additional geographic and rendering checks. V1 covers mainland Portugal. Photo handling, metadata writing, interactive UI, routing and trail-node numbering belong outside this service. [Architecture](docs/architecture.md) · [API examples](docs/api.md) · [V2 acceptance and capacity](docs/implementation-status.md#prompt-18--calibration-and-europe-acceptance)

Send `extent=country` with a GPX map request to show the route within its installed country or subarea. The four presets follow the area’s preferred label language and can select a translation explicitly. Point and timestamp results identify the country policy used to interpret administrative levels. [Map request and limits](docs/api.md#post-mapsgpx) · [Label languages](docs/map-styles.md#label-languages-and-fonts)

## Start from Windows

`geoservice.py` in the checkout root is an interactive launcher. Run it from PowerShell with Python 3.10 or later. It needs no extra packages and no open WSL terminal. Replace the distro and user name with yours:

```powershell
python \\wsl.localhost\<distro>\home\<you>\projects\geoservice\geoservice.py
```

```text
╭─ Geoservice ─────────────────────────────────╮
│ Docker   ● running                           │
│ Database ● running                           │
│ API      ● running   http://localhost:8000   │
│ Data     OSM ✓  DEM ✓  Contours ✓  Shade ✓   │
╰──────────────────────────────────────────────╯
```

The menu starts, stops, restarts and rebuilds the service, follows logs (Ctrl+C returns to the menu), opens the API docs, shows dataset status, checks for updates, validates map styles and runs the smoke test. On a new machine, install WSL2 and Docker and clone the repository as described in the next section, then choose **First-time setup**. It creates `data/`, `geoservice.yaml` and a private `.env`, then builds and starts the service.

After setup, choose **Restore and activate a pack** to recover a previous installation, or **Choose countries** followed by **Plan and import selection**. First-time setup also offers both paths immediately. Choosing countries saves the selection without starting a download.

The chooser accepts country codes, canonical IDs, group names such as `Balkans` and `Nordics`, or `All of Europe` alone. Its dated offline table shows installed layers, available space, estimated uncached downloads, peak working disk and build minutes. PBF sizes come from provider metadata. OSM estimates scale the measured Czech–Slovenian import by compressed PBF size. Terrain estimates use the calibrated 30 m grid and 20 m contour build. Build minutes exclude transfer. Shared inputs, compression, terrain complexity and the chosen contour interval change the result. The import action checks current OSM metadata and plans terrain from installed masks or provisional extract outlines. It checks the exact footprint after OSM publication. [Geofabrik European extracts](https://download.geofabrik.de/europe.html) · [Calibration measurements](docs/implementation-status.md)

From PowerShell in the checkout:

```powershell
python geoservice.py choose-countries me hr --yes
python geoservice.py import-selection
python geoservice.py import-progress
python geoservice.py storage --json
python geoservice.py pack-location transfer $PackDirectory --default
python geoservice.py pack-export --location transfer --include-sources
python geoservice.py pack-list
python geoservice.py pack-verify $Pack
python geoservice.py pack-restore $Pack
python geoservice.py setup --restore-pack $Pack
```

Set `$PackDirectory` to an operator-owned directory and `$Pack` to a completed pack directory. Absolute Windows drive paths and WSL paths work. Relative paths start at the configured data root. The launcher binds external packs read-only for verification and restore. Export defaults to derived data. Pack restore checks hashes and compatibility before prompting for the exact word `RESTORE`. The current database and geographic files stay available for rollback. Pack-location edits validate against the shared operator schema. Each edit saves a uniquely named sibling backup and preserves unrelated fields and comments. The editor reports a comment inside a selection it must replace. [Storage settings and recovery](docs/maintenance.md#backup-and-restore-drill)

After confirmation, Compose starts the import in a detached container. It imports OSM and then builds DEM, contours and hillshade per selected area, printing the final inventory. Close PowerShell or press Ctrl+C to leave the progress view. `import-progress` reconnects to the latest job for that project. If the **worker** was interrupted, run `import-selection` again. It verifies cached inputs, resumes partial downloads where supported and reuses completed terrain. Docker and the database must remain running for the worker to make progress. [Detached Compose jobs](https://docs.docker.com/reference/cli/docker/compose/run/)

Every menu action has a direct command. Use `--help` for names and exit codes, `--plain` or `NO_COLOR` for simpler output. `--yes` confirms ordinary setup, configuration, import and export prompts. Interrupting active work still requires an explicit answer, and pack activation always requires typing `RESTORE`. Use the explicit `menu` command to drive prompts from scripted PowerShell input. Running with no arguments opens the menu in a terminal.

- To keep a copy on a Windows drive, pass `--distro` and `--project`, or set `GEOSERVICE_DISTRO` and `GEOSERVICE_PROJECT`. The project is the full Linux path of the checkout. The launcher also runs inside WSL with `python3 geoservice.py`.
- Stopping, restarting or rebuilding interrupts imports and backups because they run inside the containers. The launcher looks for them first and asks, with No as the default.
- It keeps an existing `.env`. If `.env` is missing while its database volume exists, it stops, because a new password would not open that database. Restore the original file.
- Imports require an explicit plan and confirmation. Stopping the service preserves the database volume and geographic files.

The manual commands in the next section do the same without the launcher.

## Start in WSL2

From an administrator PowerShell on Windows, install Ubuntu with `wsl --install -d Ubuntu` if needed. Restart when prompted and confirm version 2 with `wsl -l -v`. Enable Docker Desktop's WSL integration for Ubuntu, or use Docker Engine inside the distro. The tested images target Linux x86-64. [Microsoft WSL installation](https://learn.microsoft.com/en-us/windows/wsl/install) · [Docker WSL integration](https://docs.docker.com/desktop/features/wsl/)

In Ubuntu, use Git, curl, OpenSSL, Python 3 and Docker Compose with support for `--wait` and the `!reset` override tag. To clone, substitute your repository URL in `git clone <repository-url> ~/projects/geoservice`, or clone your transferred Git bundle into that directory. Work under the Linux filesystem. The container runs as UID 1000 and needs write access to the chosen host data directory.

```bash
cd ~/projects/geoservice
docker version
docker compose version
mkdir -p data
[ -e geoservice.yaml ] || cp geoservice.example.yaml geoservice.yaml
# Generate a local password once. Preserve .env with its matching database volume.
if [ ! -e .env ]; then
  (umask 077; sed "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$(openssl rand -hex 32)/" .env.example > .env)
fi
docker compose config -q
docker compose up --build --wait --wait-timeout 120
docker compose ps
curl -fsS http://127.0.0.1:8000/health
```

The first build needs internet for images, Debian packages and documentation assets. No geographic downloads run. On later starts use `docker compose up --wait`. Rebuild after source or migration edits.

Open [Swagger UI](http://127.0.0.1:8000/docs), [ReDoc](http://127.0.0.1:8000/redoc) or [OpenAPI JSON](http://127.0.0.1:8000/openapi.json) from Windows. Only IPv4 loopback is published. PostgreSQL stays on the Compose network.

- **HTTP 200** with `status: ok` and `ready: false` means the service and schema work and the mainland OSM slot is unavailable. This is expected on first start. Inspect `area_readiness` for other countries and `/datasets` for their terrain components.
- **HTTP 503** with `database_unavailable` means check the database container and credentials. For `schema_unavailable`, check migration history and PostGIS. Run `docker compose exec gis python -m local_gis.db.migrate` to apply pending files. Health reads the catalog and checks local raster presence and size offline.

## Quickstart with synthetic data

From the checkout, run the disposable fixture drill. It builds the GIS image, starts a new PostGIS volume, imports an invented town and two small elevation tiles, then calls the running API over HTTP. It renders all four styles in all three formats, repeats the checks after restart with external networking blocked, tests a live style edit and runs pytest. Its generated password, database and data root are separate from the operator service. It removes the temporary project and leaves results in the printed `outputs/release-*/` directory. A first image build needs network access. The drill uses the shipped preset defaults. On WSL accounts with a UID other than 1000, install the Ubuntu `acl` package for the disposable mount permissions.

```bash
bash tests/acceptance/fixture.sh
```

Open `after/four-presets.jpg` in that directory for an overview or inspect the original `.png`, `.svg` and `.pdf` files for labels and print credits. This is a fictional landscape near Lisbon. For real geography use the import instructions below. The separate [mainland acceptance procedure](docs/full-data-acceptance.md) includes the dry run, manual or provider download, real location probes, offline rerun and cutover checks.

On the WSL2 x86-64 release run the fixture occupied 180 KiB under `/data/global` and 17,462,963 bytes in PostgreSQL. Individual exports took 1.38–1.80 s. The GIS container reached 267 MiB after restart and rendering, excluding the database, Docker VM and build. For a full import, size the WSL filesystem and Docker virtual disk using the component dry runs below. The implementation status records the measured national terrain builds.

## Inspect coverage and inventory

Startup applies pending migrations, checks the packaged region, creates the geographic directories and refreshes the manifest. The packaged coverage is `europe/pt/mainland`. The previous ID `europe/portugal/mainland` remains an API and CLI alias. Country policies under `config/areas/` do not install geography. No source acquisition runs on startup.

```bash
docker compose exec -T gis python -m local_gis.cli regions validate
docker compose exec -T gis python -m local_gis.cli regions load
docker compose exec -T gis python -m local_gis.cli datasets list
docker compose exec -T gis python -m local_gis.cli datasets list --json
docker compose exec -T gis python -m local_gis.cli datasets status europe/portugal/mainland
curl -fsS http://127.0.0.1:8000/datasets
```

Validation uses local PostGIS. Load is idempotent and accepts only the packaged definition. On an empty system OSM, DEM, contours and optional hillshade show `absent`, `not_checked` and no revision. The **Usable** column reflects the published revision. A failed refresh can leave an earlier revision usable. See the [API contract and examples](docs/api.md).

Under `DATA_ROOT/global/europe/portugal/mainland/`, expect `raw/osm/`, `raw/elevation/`, `staging/`, `derived/elevation/` and `manifests/catalog.json`. PostGIS is authoritative. To regenerate a missing or stale manifest after fixing write permissions or disk space, run `docker compose exec -T gis python -m local_gis.cli datasets sync`. The named PostgreSQL volume remains separate.

**Fonte: Direção-Geral do Território (DGT)**, [CAOP2025 Continente](https://snig.dgterritorio.gov.pt/rndg/srv/api/records/198497815bf647ecaa990c34c42e932e), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The coverage mask was reprojected, simplified at 50 m and rounded. It excludes Madeira and the Azores. See [data sources, limits and recovery](docs/data-sources.md) before interpreting points near the border or coast.

## Import a European OSM selection

Run these in WSL. The first command checks provider metadata, both live filesystems and the operator budget. The second explicitly authorizes bulk acquisition. Omit area arguments to use `selected_areas` in `geoservice.yaml`.

```bash
docker compose exec -T gis python -m local_gis.cli datasets osm-selection europe/me europe/si
docker compose exec -T gis python -m local_gis.cli datasets osm-selection europe/me europe/si --apply
docker compose exec -T gis python -m local_gis.cli datasets status europe/me
```

For a continental installation, follow the [whole-Europe operator procedure](docs/maintenance.md#whole-europe-import) and review the [calibration measurements](docs/implementation-status.md#prompt-18--calibration-and-europe-acceptance) before choosing All of Europe.

A disjoint selection can coexist with mainland Portugal. Point and timestamp clients use the published area masks automatically. Country imports provide OSM and indexed overview tables. Run the terrain selection for those same installed masks to enable topographic maps. See [selection, recovery and planning estimates](docs/data-sources.md#european-osm-selections).

## Import mainland OpenStreetMap

Start the stack above. For an offline test with the tiny synthetic OSM source, run the following command first. It converts the XML to PBF, uses the real importer in disposable databases and leaves your catalog unchanged.

```bash
docker compose exec -T gis python -m pytest -q tests/integration/test_osm.py
```

Plan a real import. The first command requests only Geofabrik headers and a small dated checksum. The next checks free space on the database volume.

```bash
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component osm --dry-run
docker compose exec -T db df -h /var/lib/postgresql/data
```

The 2026-12-19 snapshot was 431,410,688 bytes. Allow roughly 1.4 GiB of extra geographic storage and 27 GiB of extra database space for that snapshot. These are planning estimates. Check available host space as well as Docker's virtual disk. The working OSM-only database measured 2,195,347,123 bytes and the geographic tree 412 MiB. Terrain measurements appear in the implementation status.

**The next command authorizes the full PBF download and local processing.** Run it manually only when ready.

```bash
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component osm
docker compose exec -T gis python -m local_gis.cli datasets status europe/portugal/mainland
```

For offline import, put a trusted Portugal OSM snapshot in `DATA_ROOT/global/europe/portugal/mainland/raw/osm/portugal.osm.pbf`. The path in the command is inside the container.

```bash
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component osm --from-local /data/global/europe/portugal/mainland/raw/osm/portugal.osm.pbf
```

Append `--sha256` followed by the expected 64 hexadecimal digits to verify a local file independently. Matching content and profile skip publication. Use `--force` for an intentional rebuild. Consult [source verification, layer definitions and recovery](docs/data-sources.md#manual-osm-import) before a refresh. Previous revisions consume storage.

**© OpenStreetMap contributors** · [ODbL 1.0 and attribution](https://www.openstreetmap.org/copyright). Data supplied via [Geofabrik Portugal](https://download.geofabrik.de/europe/portugal.html) or a local OSM snapshot. Keep visible credit on maps and include `https://www.openstreetmap.org/copyright` for print. The DGT coverage credit above applies separately.

## Import mainland elevation and contours

[Copernicus GLO-30 Public on AWS](https://registry.opendata.aws/copernicus-dem/) supplies the 2021 surface model under the free WorldDEM-30 licence. The importer accepts the original public COGs. These elevations include vegetation and buildings. Keep GPX heights separate. Read the [source, licence and tile instructions](docs/data-sources.md#copernicus-glo-30) and [maintenance guide](docs/maintenance.md) before importing.

The offline plan lists source URLs, sizes, cache presence, missing provider cells and the projected tile count. Use the same command for any installed area mask. The mainland alias remains accepted. For Portugal, the importer reads matching V1 source TIFFs from their original directory and fetches the extra cells needed around the projected cores when authorized.

```bash
docker compose exec -T gis python -m local_gis.cli datasets terrain-selection europe/pt/mainland europe/me --dry-run
docker compose exec -T gis python -m local_gis.cli datasets terrain-selection europe/pt/mainland europe/me --apply
docker compose exec -T gis python -m local_gis.cli datasets status europe/me
```

With no area arguments, `terrain-selection` uses `selected_areas` in the operator config. Each area publishes its DEM, contours and hillshade together after validation. The same verified tiles and contours can serve neighbouring areas. All source and derived data stay local after import. For a single area, these commands use supplied files and regenerate contours respectively.

```bash
docker compose exec -T gis python -m local_gis.cli datasets import europe/me --component terrain --dem-dir /data/incoming
docker compose exec -T gis python -m local_gis.cli datasets import europe/me --component contours --interval-m 20
```

Use `--component terrain --download-dem` to upgrade an existing installation or acquire missing files for a single area. The default 20 m contour base comes from the operator config. Independent `dem`, `hillshade` and `contours` operations remain available. On a tiled installation an independent DEM refresh can make older derivatives unavailable until regenerated. The grouped terrain command keeps the prior set usable through the switch. [Measured imports and verification](docs/implementation-status.md) · [Tile index, sampling and attribution](docs/data-sources.md#copernicus-glo-30)

Required notice for modified GLO-30 products, in addition to the DGT credit above

> produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.

## Look up a point

With the service running and OSM imported, request a WGS84 point by named latitude and longitude. This example asks for English names and candidates within 200 metres.

```bash
curl -fsS 'http://127.0.0.1:8000/reverse-geocode?lat=38.72&lon=-9.14&lang=en&radius_m=200'
```

The response includes the covering municipality or parish when mapped, nearby named features with distances, and optional Copernicus surface elevation. Independent metadata clients can use the GPS and location suggestions and review candidate keywords. An empty OSM catalog returns HTTP 503 for a mainland point. Missing DEM data leaves the place lookup available. [Response example, field mapping and coverage rules](docs/api.md#get-reverse-geocode)

## Match capture times to a GPX track

Submit the GPX and an ordered list of capture IDs and times. The response retains the matched position, time bracket, GPX height and local place metadata for each capture. An EXIF client can review the suggestions and decide which fields to write.

```bash
curl -fsS http://127.0.0.1:8000/geocode/track \
  -F 'gpx=@tests/fixtures/timestamp-track.xml;type=application/gpx+xml' \
  -F 'options={"timestamps":[{"id":"frame-1","captured_at":"2025-01-02T10:00:02.500Z"}]}'
```

For this synthetic fixture the position falls one quarter of the way between samples ten seconds apart. With an empty OSM catalog the response still includes that position and marks the item `data_unavailable`. [Python client example, timezone rules and resource limits](docs/api.md#post-geocodetrack)

## Edit and validate map styles

Choose an editable YAML preset in [styles/](styles/). Minimalist emphasizes the route, topographic combines terrain and paths, street emphasizes roads and buildings, and monochrome uses grayscale with a dashed route. Each field includes its units, bounds or choices beside the shipped value. Compose mounts the directory so edits take effect on the next style load.

```bash
docker compose exec -T gis python -m local_gis.cli styles validate
docker compose exec -T gis python -m local_gis.cli styles validate topographic --base-interval-m 20
```

The first command checks published contour spacing when available. The second checks a proposed base offline. [Editing examples and the PyQGIS renderer contract](docs/map-styles.md) describe route colors, layer ordering, contour labels, layout and mandatory attribution. Clients can also attach a complete version 1 YAML as `style_file` with `id: custom`. Send it instead of the `style` preset field on each request that uses it. [Standalone client guide and working YAML](geoservice_handoff_API_guide.md#send-a-custom-style)

## Render a GPX map

With OSM published, export the supplied synthetic two-segment route. Times are optional for maps. This curl command writes the returned PNG to the client's ignored output directory.

```bash
mkdir -p outputs
curl -fsS http://127.0.0.1:8000/maps/gpx \
  -F 'gpx=@tests/fixtures/map-track.xml;type=application/gpx+xml' \
  -F 'style=street' -F 'format=png' -F 'title=Lisboa' -o outputs/lisboa.png
```

Choose `format=svg` or `format=pdf` for print and illustration workflows. The topographic defaults require the local DEM, contours and optional hillshade to be imported. The service cleans up each private render directory before returning the bytes. [Map request fields, coverage headers and troubleshooting](docs/api.md#post-mapsgpx) · [Generate four synthetic sample maps](docs/map-styles.md#reading-exports)

## Configuration and operations

Set `API_PORT` in `.env` to change the host port. For external data, set `DATA_ROOT` to an existing absolute WSL path such as `/srv/geoservice-data` outside the checkout. The service sees it at `/data` as UID 1000. Ensure this user has access. A missing directory stops startup. Run `docker compose up --wait` after edits.

Keep `.env` private. Use `config -q` because full Compose output includes credentials. Database name, user and password initialize a **new** volume only. Changing them in `.env` does not update an existing database. Keep the Compose project name stable to reuse its named volume.

```bash
docker compose logs --tail 50 gis db
docker compose stop              # keep containers
docker compose start             # restart stopped containers
docker compose down              # remove containers, retain pgdata and host files
```

Avoid `down -v` as it deletes the database volume. Keep private files in the ignored data tree or outside Git. Store backups separately.

### Operator commands

Run these in the WSL checkout with the stack healthy. The first request always reads cached state. The CLI explicitly checks small provider metadata, and the optional HTTP check honors a one-hour cache and a single-flight lock. An offline provider or incomparable DEM release reports `unknown`.

```bash
curl -fsS http://127.0.0.1:8000/health
docker compose exec -T gis python -m local_gis.cli datasets check-updates europe/portugal/mainland
curl -fsS -i 'http://127.0.0.1:8000/health?check_updates=true'
docker compose exec -T gis df -h /data
docker compose exec -T db df -h /var/lib/postgresql/data
```

Export a portable pack to the configured default location. It includes the catalog, PostGIS dump, contours, DEM and hillshade. Add `--include-sources` for an offline raw-data rebuild. Verification and a restore dry run precede activation of the recovered database and geographic root. The previous installation remains available.

```bash
docker compose exec -T gis python -m local_gis.cli pack export --location local
docker compose exec -T gis python -m local_gis.cli pack list
# PACK is the directory printed by export, using its path inside the GIS container.
docker compose exec -T gis python -m local_gis.cli pack verify "$PACK"
docker compose exec -T gis python -m local_gis.cli pack restore "$PACK" --dry-run
docker compose exec -T gis python -m local_gis.cli pack restore "$PACK"
```

After a Windows reinstall, recreate `.env`, `geoservice.yaml`, external drive mounts and any customized styles from your own copies. [Transfer, recovery and rollback instructions](docs/maintenance.md#backup-and-restore-drill)

For manual reimport, plan the component with `datasets import … --dry-run`, then repeat without that flag. Use `--force` for an intentional rebuild. Refresh contours and hillshade after a DEM change. The maintenance guide covers failed publication, recovery verification, moving machines, storage inspection, dependency upgrades, future regions and WSL troubleshooting. [Operator runbook](docs/maintenance.md) · [Tested restore drill](docs/maintenance.md#backup-and-restore-drill)

## Verify the running platform

```bash
bash tests/smoke.sh
docker compose exec -T gis python -m pytest -q
docker compose exec -T gis python -m local_gis.qgis_smoke
docker compose exec -T db psql -U local_gis -d local_gis -c 'SELECT version(), PostGIS_Full_Version();'
```

The SQL example assumes default names. The smoke script checks the published address, live docs, assets, health and Git exclusions. Pytest runs unit, real database and offscreen subprocess tests. Catalog publication tests create and drop randomly named temporary databases using the Compose bootstrap role. They use separate temporary roots. For unit tests alone after building, use `docker compose run --rm --no-deps gis python -m pytest -q tests/unit`.

See [architecture and dependency sources](docs/architecture.md) and [verification record](docs/implementation-status.md).
