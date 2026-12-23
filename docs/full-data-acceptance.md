# Mainland Portugal acceptance

The nationwide terrain migration and mainland probes are recorded in [implementation status](implementation-status.md). Use this procedure to repeat mainland acceptance on a dedicated installation. For country selections, use the [Europe procedure](maintenance.md#whole-europe-import). The synthetic fixture command in the README is a separate release test. Complete this procedure before declaring national geographic readiness. Keep the results and measured storage/timing with the source revisions. No step is scheduled.

## Prepare a separate project and plan

Start in the WSL checkout with the private `.env` from the README and enough space on both Docker's virtual disk and the WSL filesystem. The following shell variables select a new project and a new data directory for this run. Keep this shell open and record the paths for later sessions. Choose an available loopback port if 18090 is occupied.

```bash
[ -e geoservice.yaml ] || cp geoservice.example.yaml geoservice.yaml
export DATA_ROOT
DATA_ROOT=$(mktemp -d "$HOME/portugal-acceptance-XXXXXXXX")
if [ "$(id -u)" != 1000 ]; then
  # Install Ubuntu's acl package if setfacl is unavailable.
  setfacl -m "u:1000:rwx,d:u:$(id -u):rwx" "$DATA_ROOT"
fi
export COMPOSE_PROJECT_NAME="gis-mainland-${DATA_ROOT##*-}"
COMPOSE_PROJECT_NAME=${COMPOSE_PROJECT_NAME,,}
export API_PORT=18090
dc() { docker compose -f compose.yaml "$@"; }
gis() { dc exec -T gis python -m local_gis.cli "$@"; }
region=europe/portugal/mainland
dc up -d --build --wait --wait-timeout 120
gis datasets status "$region"
gis datasets import "$region" --component all --download-dem --dry-run
dc exec -T db df -h /var/lib/postgresql/data
dc exec -T gis df -h /data
df -h "$DATA_ROOT"
```

The bind mount must be writable by container UID 1000. The dry run resolves current Geofabrik headers and a checksum and lists the required GLO-30 tile keys. Inspect the estimate for both OSM and terrain, plus space for previous revisions, WAL, hillshade and backup. A previous 431 MB PBF plan allowed roughly 27 GiB of database headroom for OSM alone. Measured final storage and scratch estimates are separate in the [README](../README.md#import-mainland-openstreetmap). Review the [source terms, original notices and processing details](data-sources.md).

## Manually authorize one acquisition path

**Provider path.** The next import requests the full Geofabrik Portugal PBF and the missing pinned Copernicus tiles. Run it only when you have accepted the terms, reviewed the plan and chosen to spend the storage and bandwidth. The importer clips mainland context, prepares the DEM and generates the default 20 m contours. Generate relief explicitly for the shipped topographic preset.

```bash
time gis datasets import "$region" --component all --download-dem
time gis datasets import "$region" --component hillshade
```

**Local-input path.** Alternatively, obtain the licensed PBF and all listed original AWS-layout GeoTIFFs using the [manual workflow](data-sources.md#copernicus-glo-30). Put the PBF at `$DATA_ROOT/incoming/portugal.osm.pbf` and the TIFFs with the listed basenames in `$DATA_ROOT/incoming/tiles/`. The following commands use container paths. Supply `--sha256` with the trusted digest for the PBF when available.

```bash
gis datasets import "$region" --component all --from-local /data/incoming/portugal.osm.pbf --dem-dir /data/incoming/tiles --dry-run
time gis datasets import "$region" --component all --from-local /data/incoming/portugal.osm.pbf --dem-dir /data/incoming/tiles
time gis datasets import "$region" --component hillshade
```

## Inspect sources and exercise the clients

```bash
gis datasets status "$region"
gis styles validate
dc exec -T gis du -sh /data/global
dc exec -T db psql -X -U local_gis -d local_gis -c 'SELECT pg_size_pretty(pg_database_size(current_database()));'
dc exec -T db psql -X -U local_gis -d local_gis -c 'SELECT count(*),min(elevation_m),max(elevation_m),bool_and(ST_IsValid(geom)) FROM terrain.contours;'
time dc exec -T gis python -m tests.acceptance.check_service mainland /data/acceptance/online
```

The SQL examples use the default DB name and role. Use the shipped styles. Each client run writes to a new directory and checks the five documented HTTP paths. It requires the complete pinned DEM tile-name set, all four catalog components, source revisions and usable samples in Lisbon, Porto, rural Alentejo and Serra da Estrela. The reference OSM import returned the municipalities Lisboa, Porto, Reguengos de Monsaraz and Covilhã respectively. Compare the printed names and heights with the cataloged sources and investigate changes. Madeira, the Azores and Spain must be outside. The timestamp fixture covers an interpolated position, a time outside the track and an island match. The map uses only the invented, two-segment mainland route; neither file contains a personal track.

Review the real PBF version/date, hash, byte size, seven layer counts and relation warnings. Check the DEM's 30 m grid, EGM2008 datum, tile digests, EPSG:3035 footprint and nodata. Check the contour base and DEM parent IDs for contours and hillshade. Inspect the four PNGs, a topographic SVG and a PDF at print size. Look for uninterrupted labels, separate track segments, correctly placed endpoints, dimensional scale, visible index contours and legible credits. The client also checks format signatures, SVG attribution, map-frame aspect, warnings and source IDs. A failed gate needs investigation before sign-off. [OSM and terrain attribution](data-sources.md) · [Print behavior](map-styles.md#reading-exports)

## Repeat with external networking blocked

Take down **only the acceptance project** in the shell above. The named database volume and bind mount must stay in place. The versioned override recreates its sole network as internal and removes the host port. Use the in-container HTTP client so loopback and local PostGIS remain available. No provider check is needed.

```bash
dc down
offline() { docker compose -f compose.yaml -f tests/acceptance/offline.yaml "$@"; }
offline up -d --no-build --wait --wait-timeout 120
test "$(docker network inspect --format '{{.Internal}}' "${COMPOSE_PROJECT_NAME}_default")" = true
offline exec -T gis python -m tests.acceptance.check_service mainland /data/acceptance/offline
cmp "$DATA_ROOT/acceptance/online/datasets.json" "$DATA_ROOT/acceptance/offline/datasets.json"
offline down
```

Retain the two inventories and exports, source dates, import timings, database size, raw/derived space and any unresolved warnings. To resume this installation with its configured loopback port, run `dc up -d --no-build --wait` in the same project and environment. Keep the source installation intact while testing transfer or cutover. [Backup, restore and recovery verification](maintenance.md#backup-and-restore-drill)
