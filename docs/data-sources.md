# Mainland coverage and catalog

## Supported region

The single V1 identifier is `europe/portugal/mainland` (PT). The packaged mask defines where geographic requests can be supported. It adds no place names, roads, raster samples or terrain to the catalog.

**Fonte: Direção-Geral do Território (DGT)**, [CAOP2025 Continente, PT1](https://snig.dgterritorio.gov.pt/rndg/srv/api/records/198497815bf647ecaa990c34c42e932e), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Changes include extraction of the single Continente geometry, reprojection, topology-preserving simplification at 50 m and rounding. Retain the source, license link and changes with redistributed coverage. Map exports carry the coverage credit. DGT publishes [the release history](https://www.dgterritorio.gov.pt/atividades/cartografia/cartografia-tematica/caop?language=pt) and [open-data terms](https://www.dgterritorio.gov.pt/dados-abertos).

The [official NUTS I collection](https://ogcapi.dgterritorio.gov.pt/collections/nuts1?f=json) identified CAOP2025 on 2026-12-20. Its [feature 1](https://ogcapi.dgterritorio.gov.pt/collections/nuts1/items/1?f=json) identified Continente, code 1, 278 municipalities and 8,910,214.28 ha. Only this coverage feature was retrieved. The provider URL can change releases. The versioned [definition](../config/regions/portugal-mainland.yaml) records the source response SHA-256 and the exact distributed mask SHA-256. No download is needed at runtime or build time for coverage.

To reproduce the derivation with GDAL 3.10.3, first confirm the collection version and source hash. Take only the GeoJSON geometry, use EPSG:4326 with traditional GIS axis order, transform to EPSG:3763, apply OGR `SimplifyPreserveTopology(50)`, transform back to 4326 and export with `COORDINATE_PRECISION=6`. Serialize using Python `json.dumps(json.loads(s), separators=(",", ":"))` plus one LF. The result is a 148,763-byte MultiPolygon with 327 parts. Retaining mainland coastal features follows the provider's definition. No extra marine buffer was added. Near shorelines, estuaries or the Spanish border the simplified mask may differ from the original. It is unsuitable for legal or survey decisions.

The extent in WGS84 is west −9.517028, south 36.961823, east −6.189159, north 42.154311. The GiST-indexed `regions.coverage` uses [ST_Covers](https://postgis.net/docs/ST_Covers.html) for inclusive point membership with x = longitude and y = latitude. Tests include Lisbon, Porto, Faro, inland Portugal, an exact boundary vertex, Funchal, Ponta Delgada, Badajoz and open water. The latter two fall inside the envelope but outside the polygon. Future layers should specify geometry type and SRID, index geometries with GiST and use EPSG:3763 or geography for metres.

## Extraction versus support

The [Geofabrik Portugal extract](https://download.geofabrik.de/europe/portugal.html) has a much wider [extraction polygon](https://download.geofabrik.de/europe/portugal.poly). On 2026-12-20 its envelope spanned −31.6 to −6.179513 longitude and 29.7 to 42.1639 latitude. Testing the polygon with OGR included Lisbon, Funchal and Ponta Delgada. The checksum of that polygon was unchanged during Prompt 03. The importer excludes the archipelagos and keeps edge context as described below. The unbuffered DGT mask remains the support check. The working 2026-12-19 PBF passed publication checks. Layer warnings record relation omissions. Combined national OSM and terrain acceptance remains pending.

The mask installs no OSM or elevation data. Imported OSM data requires separate [© OpenStreetMap contributors, ODbL attribution](https://www.openstreetmap.org/copyright). Terrain provider and license details belong to the imported terrain revision. Provider checks are explicit operator actions.

## Database and files

`002_catalog.sql` creates the region, one dataset slot for each component, and one revision row per attempted import. The ordered SQL ledger and region seed run under one transaction. Repeating the load checks geometry and provenance without overwriting an existing definition. Changing the supported polygon needs a reviewed migration and review of existing imports.

PostgreSQL owns the named `pgdata` volume. The WSL bind mount contains the following geographic files under `DATA_ROOT/global/europe/portugal/mainland/`.

| Path | Purpose |
| --- | --- |
| `raw/osm/`, `raw/elevation/` | Original inputs and verified snapshots |
| `staging/` | Private work for a new revision |
| `derived/elevation/` | Revision-specific DEM and hillshade TIFFs |
| `manifests/catalog.json` | Regenerable snapshot matching `GET /datasets` |

The [publication helper](../src/local_gis/datasets/publication.py) accepts trusted importer code only. It holds a [session advisory lock](https://www.postgresql.org/docs/17/functions-admin.html#FUNCTIONS-ADVISORY-LOCKS) per region for OSM and a shared lock for the three terrain components. It commits an importing row before starting the builder. The builder receives a transaction and revision ID, must use separate staging names, validate actual contents, and move completed files to unique immutable paths before returning layer metadata. It must leave the transaction open. The catalog checks typed metadata and distinct layer names. Promotion retires the old pointer, selects the new revision and clears the old freshness check in one commit. Partial unique indexes limit each slot to one writer and one published revision. History retains prior rows.

On failure, transactional changes roll back and a safe error is recorded. A lost session releases its lock. An abandoned attempt may still show importing until the next writer takes the lock and records the interruption. Never delete a published file or assume an abandoned file is safe to remove without checking references. The OSM workflow below implements these steps for vector data.

PostGIS is authoritative. Migration, load and publication refresh the snapshot after database commits. Writers serialize, flush and fsync a temporary file in the same directory and atomically replace the mirror. Database and filesystem commits are separate. If the mirror is stale or absent, check the bind mount, permissions and free space, then run `docker compose exec -T gis python -m local_gis.cli datasets sync`. A post-commit mirror failure leaves the database revision published. Each deployment needs its own writable root. Do not edit the mirror to change readiness.

## Manual OSM import

Follow the [README commands](../README.md#import-mainland-openstreetmap) from WSL. Both `--component osm` and `--component all` request a PBF download unless given a local snapshot or dry run. With `--dry-run` it reads headers and a tiny checksum. With `--from-local PATH` it never contacts the provider. The API has no import route. No tile, Overpass or external geocoding service is used.

### Provider and terms

On 2026-12-20 the [official Geofabrik page](https://download.geofabrik.de/europe/portugal.html) reported 411 MB, OSM data through 2026-12-19 21:20:56 UTC. A HEAD request to the latest link ended at `portugal-261219.osm.pbf`, 431,410,688 bytes. The [dated MD5 sidecar](https://download.geofabrik.de/europe/portugal/portugal-261219.osm.pbf.md5) reported `c143700ea52c7ebc6c4d483a5b251b11`. Dated files rotate. Use the live plan to resolve the current date and length. The working installation cataloged the full file at SHA-256 `a061e1d3077578425fd3fbf583e0d9c5565131f6ef507b73dbfb07f8be0f4386`.

Credit **© OpenStreetMap contributors** and make the [ODbL 1.0 license](https://opendatacommons.org/licenses/odbl/1-0/) clear. Include [the copyright link](https://www.openstreetmap.org/copyright) visibly with digital maps and spell out `https://www.openstreetmap.org/copyright` on printed maps. Consult the [OSMF attribution guidelines](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines) and the license's share-alike and database availability obligations before public use or redistribution of adapted databases or produced works. The DGT credit and modifications above are independent. Local mode assumes an OSM snapshot under ODbL.

### Planning and verification

- The plan checks DATA_ROOT free space against three times the source bytes plus 128 MiB for the verified copy, extract and scratch. A separate conservative database allowance is 64 times the source plus 1 GiB for slim tables, final features, spatial indexes, temporary work and WAL. The container cannot measure the DB volume directly. Inspect it using the README command. Existing revisions and backup space are additional. Provision several GiB of RAM for Osmium's node ID tracking and the database. The importer defaults to two osm2pgsql workers (set `import_parallelism` in `geoservice.yaml`) and a 512 MB node cache. These are settings, not measured peak requirements.
- The downloader resolves the latest HEAD to a dated Portugal URL and uses its matching sidecar. It requires a positive size up to 2 GiB and an exact filename and MD5 match. MD5 checks transfer integrity against the provider over HTTPS. The catalog also records a locally computed SHA-256. Network errors get up to three attempts with one- and two-second backoff, 30-second HTTP timeouts and a 30-minute transfer budget per attempt. Mismatches fail closed. Local mode accepts an optional expected SHA-256. Without it, a computed digest identifies the bytes but cannot confirm their origin.
- A temporary sibling file is flushed, fsynced, inspected with `osmium fileinfo -e -j --no-crc` and renamed atomically to `raw/osm/<sha256>.osm.pbf`. Sorted, single-version nodes, ways and relations are required. The source date comes from the embedded replication timestamp, falling back to the last object timestamp and then null. No filesystem time is substituted. Public URLs, when applicable, reference the latest and actual dated artifact. The service never publishes the supplied local pathname.
- Download, disk or input inspection errors before staging leave the catalog unchanged. A matching SHA-256 and profile under the publication lock skip a new attempt unless `--force` is supplied. The profile hashes the Lua file, coverage digest, extraction settings and processing version. Verified matching raw bytes can be reused. A forced refresh creates a new revision. Cached freshness resets on successful publication.

### Extent and relation handling

[Geofabrik describes](https://download.geofabrik.de/technical.html) buffered extract boundaries and complete crossing ways and multipolygons. The importer uses [Osmium smart extraction](https://docs.osmcode.org/osmium/latest/osmium-extract.html) with the coarse WGS84 envelope `-9.8,36.7,-5.95,42.4` around PT1 and `-S types=multipolygon,boundary`. It checks way-node references with `osmium check-refs`. A way needs a selected node or relation reference to be included. No extract can recover objects absent upstream.

The [flex profile](../config/osm-flex.lua) compares member way counts with available lines before assembling selected relation rings, including inner holes. Unassemblable selected geometry is recorded in the revision's `rejected` table and summarized as layer warnings. Nested subrelations are not recursively polygonized. Missing a required layer, invalid output geometries or a failed city/municipality probe blocks promotion. Review warnings before relying on administrative completeness. This is sample validation, not proof of complete coverage.

PostGIS uses the mainland mask buffered by 2,000 m in EPSG:3763 and subdivided for indexed intersection checks. It discards outside features and detached, nonintersecting polygon parts, retaining whole intersecting lines and rings. Context can extend into water or Spain. The supported region never expands. National-scale boundaries may include coastal waters. No routing graph is created.

### Published layers and recovery

The [osm2pgsql flex output](https://osm2pgsql.org/doc/manual.html) runs with `--create --slim --drop` in a new `osm_stage_N` schema. The catalog transaction renames it to `osm_rN`, validates each layer and switches the following stable views and catalog pointer together. Views first appear after a successful import. Revision tables carry GiST geometry indexes and a unique index on `(osm_type, osm_id)`. POIs also have a geography GiST index. Every layer exposes `osm_type` (N/W/R), native `osm_id`, `class`, original nullable `name`, source `admin_level`, full JSONB `tags` including `name:*`, and EPSG:4326 `geom`. One object can serve multiple layers.

| View | Selection |
| --- | --- |
| `osm.admin` | Administrative polygons and multipolygons with a source level. [Portuguese conventions](https://wiki.openstreetmap.org/wiki/WikiProject_Portugal/Divis%C3%B5es_Administrativas/Lista_de_Divis%C3%B5es_Administrativas) include district 6, municipality 7 and parish 8. |
| `osm.places` | Place-tagged nodes and selected way/relation geometries |
| `osm.pois` | Named amenities, natural features, landmarks and other selected points, lines and areas |
| `osm.roads` | Highway lines including paths, tracks and streets |
| `osm.buildings` | Building footprints |
| `osm.water` | Waterway lines and water, reservoir or riverbank areas |
| `osm.landcover` | Other land use, parks and selected natural cover such as woodland |

Validation checks nonempty tables, IDs, nonempty valid geometries, SRIDs, spatial indexes and named city/town features within 10 km of Lisbon, Porto and Faro probes. Each probe must be covered by a named level 7 relation. Local inputs must cover all three. Row counts and total table bytes including indexes come from PostGIS. Inspect the active municipalities after import using the default database names.

```bash
docker compose exec -T db psql -U local_gis -d local_gis -c 'SELECT osm_type,osm_id,name,admin_level,ST_SRID(geom) FROM osm.admin ORDER BY osm_id LIMIT 10;'
```

Each native process has a four-hour limit. Validation statements have a two-hour limit and promotion waits up to 15 seconds for locks. A normal failure or Ctrl+C rolls back promotion and attempts to remove the new staging schema. A hard kill or DB outage may leave temporary files, a staging schema and an importing row. Confirm no writer is running and retry the command. The lock holder records abandoned attempts as failed. Check `datasets status`, database logs, available disk and memory and the source with `osmium fileinfo` before retrying. Completed revision schemas and verified sources are retained. Cleanup of old or orphaned artifacts is a separate operator decision. Never remove the active revision. Use `datasets sync` after a mirror failure.

## Copernicus GLO-30

### Distribution and rights

[Copernicus Data Space](https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM) documents GLO-30 DGED, 1 arcsecond spacing, WGS84 EPSG:4326, Float32 point samples and EGM2008 heights (EPSG:3855) in metres. It lists releases through 2024_1 and supports registered Browser downloads and temporary credentials for bulk S3/OData access. The [AWS Open Data registry](https://registry.opendata.aws/copernicus-dem/) identifies the public Sinergise COG distribution as the **2021 release**. This implementation pins that distribution. Do not mix in other releases or the original 3601-sample DGED files. There is no reliable per-tile acquisition day here. The catalog records the release and leaves `source_date` null. Neither the storage modification date nor import time is a sensing date.

Read the [licence delivered with the product](https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_N38_00_W010_00_DEM/INFO/eula_F.pdf) and the official citation guidance linked above before redistribution. The research DOI is [10.5270/ESA-c5d3d65](https://doi.org/10.5270/ESA-c5d3d65). Preserve the applicable free WorldDEM-30 licence and notices. For original data, use the provider's original-data notice from the licensing section. The catalog and [README](../README.md#import-mainland-elevation-and-contours) carry the required adapted-data notice for the reprojected DEM and derivatives. Retain the independent DGT mask credit. Exports using terrain display the adapted notice.

### Obtain the tiles

The [public bucket documentation](https://copernicus-dem-30m.s3.amazonaws.com/readme.html) describes the one-degree grid, naming and removal of the shared south and east sample edges. Mainland cells have 3600 × 3600 samples. The northwest pixel centre is at the integer west and north coordinates. The outer corner is half an arcsecond west and north of that centre. The importer checks this alignment explicitly.

1. Run the [README dry run](../README.md#import-mainland-elevation-and-contours). PostGIS intersects the registered CAOP mask with the degree grid. On 2026-12-20 all 19 selected names occurred in [tileList.txt](https://copernicus-dem-30m.s3.amazonaws.com/tileList.txt). The pinned [size and ETag index](../config/glo30.json) comes from individual S3 ListObjectsV2 responses, for example [N38 W010](https://copernicus-dem-30m.s3.amazonaws.com/?list-type=2&prefix=Copernicus_DSM_COG_10_N38_00_W010_00_DEM). Each selected object key is exactly `<name>/<name>.tif`. Ignore AUXFILES, previews and quality masks. The plan reads only local metadata and checks file size. It does not certify local bytes.
2. Open each printed HTTPS URL in a browser and save the unchanged TIFF basename directly under `raw/elevation/` in the region directory. A separate input directory also works with `--from-local` for DEM or `--dem-dir` for all. No AWS login or CDSE token is needed. Example [N36 W009 source TIFF](https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_N36_00_W009_00_DEM/Copernicus_DSM_COG_10_N36_00_W009_00_DEM.tif). Alternatively, explicitly request `--download-dem` to stream missing files using HTTPS with 30-second HTTP timeouts, three attempts for HTTP errors and a five-minute transfer budget per attempt.
3. Run import without `--dry-run`. Every selected file is required. The importer checks length and compares MD5 with the pinned single-part ETag. [AWS explains the limitations of this comparison](https://docs.aws.amazon.com/AmazonS3/latest/userguide/checking-object-integrity-upload.html). A changed or multipart object requires review. This transfer check is separate from the per-file SHA-256 values recorded in the catalog. The aggregate SHA-256 covers the sorted filename-to-digest dictionary serialized with Python's default `json.dumps(..., sort_keys=True)`. Newly copied and downloaded inputs are verified in temporary files, flushed and renamed atomically. An existing mismatched file blocks import. No file is silently substituted.

### Processing and sampling

GDAL validates each single-band GeoTIFF, verifies the grid, checks finite heights and honors declared nodata. The [VRT and warp](https://gdal.org/en/stable/api/python/utilities.html) use a single mosaic, bilinear resampling at full source resolution and the projected CAOP cutline on a 30 m aligned EPSG:3763 grid. Vertical values remain EGM2008 metres. Zero is valid. Missing cells use −9999 in the DEM. The importer reopens the 256 × 256 tiled DEFLATE TIFF, checks its average overviews (2 through 64 by powers of two where possible), counts valid pixels and requires their area to reach 95% of the mask area. This guards against gross processing failures. All source tiles are still mandatory. Smaller holes remain nodata.

The catalog stores the projected outer bounds (xmin, ymin, xmax, ymax), pixel dimensions, resolution, nodata, valid pixel count, overview factors, artifact checksum, bytes and path. The exact logical footprint is the registered mask subject to raster nodata and edge pixel rounding. The [sampler](../src/local_gis/datasets/raster.py) accepts named WGS84 latitude and longitude and uses traditional x/y order with the nearest pixel on the projected grid. Check supported polygon coverage separately. Results distinguish `ok`, `not_imported`, `unavailable`, `outside_raster` and `nodata`. Heights describe a surface including buildings and vegetation. Keep them separate from a GPX receiver observation, which can use another vertical reference.

[Contour generation](https://gdal.org/en/stable/programs/gdal_contour.html) runs once across the prepared grid at zero offset, ignoring the DEM nodata sentinel. GDAL writes temporary GeoPackage lines. Psycopg streams them into `terrain.contours_rN` using COPY. PostGIS checks nonempty, valid, positive-length LineStrings in 3763 and indexes geometry with GiST and integer `elevation_m` with B-tree. A stable `terrain.contours` view exposes only the published DEM's result. The [optional hillshade](https://gdal.org/en/stable/programs/gdaldem.html#hillshade) uses Horn gradients, 315° azimuth, 45° altitude and unit vertical exaggeration. Its byte values are illumination with zero reserved for nodata. It shares the DEM grid and requires valid neighbouring cells. Consumers must check component readiness before using immutable table or file references.
