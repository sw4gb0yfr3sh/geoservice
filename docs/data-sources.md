# Mainland coverage and catalog

## Supported region

The single V1 identifier is `europe/portugal/mainland` (PT). The packaged mask defines where geographic requests can be supported. It adds no place names, roads, raster samples or terrain to the catalog.

**Fonte: Direção-Geral do Território (DGT)**, [CAOP2025 Continente, PT1](https://snig.dgterritorio.gov.pt/rndg/srv/api/records/198497815bf647ecaa990c34c42e932e), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Changes include extraction of the single Continente geometry, reprojection, topology-preserving simplification at 50 m and rounding. Retain the source, license link and changes with redistributed coverage. Any future map using this boundary must carry the credit. DGT publishes [the release history](https://www.dgterritorio.gov.pt/atividades/cartografia/cartografia-tematica/caop?language=pt) and [open-data terms](https://www.dgterritorio.gov.pt/dados-abertos).

The [official NUTS I collection](https://ogcapi.dgterritorio.gov.pt/collections/nuts1?f=json) identified CAOP2025 on 2026-12-20. Its [feature 1](https://ogcapi.dgterritorio.gov.pt/collections/nuts1/items/1?f=json) identified Continente, code 1, 278 municipalities and 8,910,214.28 ha. Only this coverage feature was retrieved. The provider URL can change releases. The versioned [definition](../config/regions/portugal-mainland.yaml) records the source response SHA-256 and the exact distributed mask SHA-256. No download is needed at runtime or build time for coverage.

To reproduce the derivation with GDAL 3.10.3, first confirm the collection version and source hash. Take only the GeoJSON geometry, use EPSG:4326 with traditional GIS axis order, transform to EPSG:3763, apply OGR `SimplifyPreserveTopology(50)`, transform back to 4326 and export with `COORDINATE_PRECISION=6`. Serialize using Python `json.dumps(json.loads(s), separators=(",", ":"))` plus one LF. The result is a 148,763-byte MultiPolygon with 327 parts. Retaining mainland coastal features follows the provider's definition. No extra marine buffer was added. Near shorelines, estuaries or the Spanish border the simplified mask may differ from the original. It is unsuitable for legal or survey decisions.

The extent in WGS84 is west −9.517028, south 36.961823, east −6.189159, north 42.154311. The GiST-indexed `regions.coverage` uses [ST_Covers](https://postgis.net/docs/ST_Covers.html) for inclusive point membership with x = longitude and y = latitude. Tests include Lisbon, Porto, Faro, inland Portugal, an exact boundary vertex, Funchal, Ponta Delgada, Badajoz and open water. The latter two fall inside the envelope but outside the polygon. Future layers should specify geometry type and SRID, index geometries with GiST and use EPSG:3763 or geography for metres.

## Extraction versus support

The [Geofabrik Portugal extract](https://download.geofabrik.de/europe/portugal.html) has a much wider [extraction polygon](https://download.geofabrik.de/europe/portugal.poly). On 2026-12-20 its envelope spanned −31.6 to −6.179513 longitude and 29.7 to 42.1639 latitude. Testing the polygon with OGR included Lisbon, Funchal and Ponta Delgada. This proves extraction scope only. The PBF contents and edge completeness await Prompt 03. Future extraction must exclude the archipelagos while allowing context for complete edge geometries. Use the DGT mask independently for support checks.

No OSM or elevation data is installed by these steps. Future OSM data requires separate [© OpenStreetMap contributors, ODbL attribution](https://www.openstreetmap.org/copyright). Terrain provider and license details belong to the imported terrain revision. No provider freshness requests run in this stage.

## Database and files

`002_catalog.sql` creates the region, one dataset slot for each component, and one revision row per attempted import. The ordered SQL ledger and region seed run under one transaction. Repeating the load checks geometry and provenance without overwriting an existing definition. Changing the supported polygon needs a reviewed migration and review of existing imports.

PostgreSQL owns the named `pgdata` volume. The WSL bind mount contains the following geographic files under `DATA_ROOT/global/europe/portugal/mainland/`.

| Path | Purpose |
| --- | --- |
| `raw/osm/`, `raw/elevation/` | Future original inputs |
| `staging/` | Private work for a new revision |
| `derived/elevation/` | Future revision-specific local raster files |
| `manifests/catalog.json` | Regenerable snapshot matching `GET /datasets` |

The [publication helper](../src/local_gis/datasets/publication.py) accepts trusted importer code only. It holds a [session advisory lock](https://www.postgresql.org/docs/17/functions-admin.html#FUNCTIONS-ADVISORY-LOCKS) for each region and component. It commits an importing row before starting the builder. The builder receives a transaction and revision ID, must use separate staging names, validate actual contents, and move completed files to unique immutable paths before returning layer metadata. It must leave the transaction open. The catalog checks typed metadata and distinct layer names. Promotion retires the old pointer, selects the new revision and clears the old freshness check in one commit. Partial unique indexes limit each slot to one writer and one published revision. History retains prior rows.

On failure, transactional changes roll back and a safe error is recorded. A lost session releases its lock. An abandoned attempt may still show importing until the next writer takes the lock and records the interruption. Never delete a published file or assume an abandoned file is safe to remove without checking references. Source-specific content checks, file cleanup and import commands belong to later stages.

PostGIS is authoritative. Migration, load and publication refresh the snapshot after database commits. Writers serialize, flush and fsync a temporary file in the same directory and atomically replace the mirror. Database and filesystem commits are separate. If the mirror is stale or absent, check the bind mount, permissions and free space, then run `docker compose exec -T gis python -m local_gis.cli datasets sync`. A post-commit mirror failure leaves the database revision published. Each deployment needs its own writable root. Do not edit the mirror to change readiness.
