# Geographic sources, coverage and catalog

## European country coverage

The country selector uses the public Geofabrik index, dated OSM extracts and their extraction outlines. An installed country's supported mask is the intersection of its complete OSM administrative country relation and the provider outline. Boundaries, places, roads, water and generalized context derive from OSM. Mainland Portugal retains its separately licensed CAOP mask. Terrain uses the public Copernicus GLO-30 COG distribution. Each revision records its inputs, date or index checksum, licence and attribution. [European selection workflow](#european-osm-selections) · [Terrain terms](#distribution-and-rights)

The map image installs the DejaVu Sans, Serif and Sans Mono families from Debian. These include Latin Extended, Greek and Cyrillic. Redistributors should retain the packaged copyright and licence notices, including the Bitstream Vera terms. [DejaVu licences](https://dejavu-fonts.github.io/License.html)

## Packaged mainland subarea

The single V1 identifier is `europe/portugal/mainland` (PT). The packaged mask defines where geographic requests can be supported. It adds no place names, roads, raster samples or terrain to the catalog.

**Fonte: Direção-Geral do Território (DGT)**, [CAOP2025 Continente, PT1](https://snig.dgterritorio.gov.pt/rndg/srv/api/records/198497815bf647ecaa990c34c42e932e), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Changes include extraction of the single Continente geometry, reprojection, topology-preserving simplification at 50 m and rounding. Retain the source, license link and changes with redistributed coverage. Map exports carry the coverage credit. DGT publishes [the release history](https://www.dgterritorio.gov.pt/atividades/cartografia/cartografia-tematica/caop?language=pt) and [open-data terms](https://www.dgterritorio.gov.pt/dados-abertos).

The [official NUTS I collection](https://ogcapi.dgterritorio.gov.pt/collections/nuts1?f=json) identified CAOP2025 on 2026-12-20. Its [feature 1](https://ogcapi.dgterritorio.gov.pt/collections/nuts1/items/1?f=json) identified Continente, code 1, 278 municipalities and 8,910,214.28 ha. Only this coverage feature was retrieved. The provider URL can change releases. The versioned [definition](../config/regions/portugal-mainland.yaml) records the source response SHA-256 and the exact distributed mask SHA-256. No download is needed at runtime or build time for coverage.

To reproduce the derivation with GDAL 3.10.3, first confirm the collection version and source hash. Take only the GeoJSON geometry, use EPSG:4326 with traditional GIS axis order, transform to EPSG:3763, apply OGR `SimplifyPreserveTopology(50)`, transform back to 4326 and export with `COORDINATE_PRECISION=6`. Serialize using Python `json.dumps(json.loads(s), separators=(",", ":"))` plus one LF. The result is a 148,763-byte MultiPolygon with 327 parts. Retaining mainland coastal features follows the provider's definition. No extra marine buffer was added. Near shorelines, estuaries or the Spanish border the simplified mask may differ from the original. It is unsuitable for legal or survey decisions.

The extent in WGS84 is west −9.517028, south 36.961823, east −6.189159, north 42.154311. The GiST-indexed `regions.coverage` uses [ST_Covers](https://postgis.net/docs/ST_Covers.html) for inclusive point membership with x = longitude and y = latitude. Tests include Lisbon, Porto, Faro, inland Portugal, an exact boundary vertex, Funchal, Ponta Delgada, Badajoz and open water. The latter two fall inside the envelope but outside the polygon. Future layers should specify geometry type and SRID, index geometries with GiST and use EPSG:3763 or geography for metres.

## Extraction versus support

The [Geofabrik Portugal extract](https://download.geofabrik.de/europe/portugal.html) has a much wider [extraction polygon](https://download.geofabrik.de/europe/portugal.poly). On 2026-12-20 its envelope spanned −31.6 to −6.179513 longitude and 29.7 to 42.1639 latitude. Testing the polygon with OGR included Lisbon, Funchal and Ponta Delgada. The checksum of that polygon was unchanged during Prompt 03. The importer excludes the archipelagos and keeps edge context as described below. The unbuffered DGT mask remains the support check. The working 2026-12-19 PBF passed publication checks. Layer warnings record relation omissions. The subsequent tiled mainland migration preserved usable data throughout publication. [Nationwide samples and measurements](implementation-status.md#prompt-14--european-tiled-terrain-and-map-projections)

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

## Manual mainland OSM import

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

The packaged index contains all 26,450 names in the provider's 2026-12-22 snapshot. Each line in the original ASCII list names one degree cell by its southwest corner. Each published TIFF has the object key `<name>/<name>.tif`. The generator joins the complete list to the bucket's paginated object inventory and records content length and single-part ETag. The SHA-256 of the original CRLF list is `10604e3052c98a09e9216f1a8f0a555a04148419757575f783d4937fd44316dc`. The importer checks the uncompressed index against `13c1a83ea4ed274be977f86052bf5e0ed80d0a4d3faf8e8082489fcdfc351c4f`. An unlisted cell in the selected footprint has status `absent_at_source`. A timeout, missing local file or bad checksum for a listed cell fails acquisition. [Provider tile list](https://copernicus-dem-30m.s3.amazonaws.com/tileList.txt) · [Packaged index](../config/glo30.json.gz)

To review a future release manually, run `python3 scripts/glo30_index.py /tmp/glo30-review.json.gz`. Compare the generated count, hashes, objects and terms before replacing the packaged index and its digest. Ordinary requests and imports read the packaged copy. Source COGs under `sources/dem/glo30/<etag>/` are shared across areas. Imports verify length and MD5 against the object metadata, then record SHA-256. Existing V1 TIFFs can be supplied from their original directory. Passing `--download-dem` explicitly allows fetching the missing files, with bounded retries, temporary files and verification before rename.

### Processing and sampling

Read the actual width, height, geotransform, horizontal CRS, band type, scale and nodata for each COG. GDAL exposes the outer corner half a pixel west and north of the northwest sample centre. Latitude spacing is one arcsecond. Longitude spacing changes with absolute latitude. The product handbook describes the DGED grid, and the COG provider removes the shared eastern column and southern row. [Product handbook §1.2.2–3, Table 3](https://dataspace.copernicus.eu/sites/default/files/media/files/2026-10/geo1988-copernicusdem-spe-002_producthandbook_i6.1.pdf) · [AWS COG conversion and dimensions](https://copernicus-dem-30m.s3.amazonaws.com/readme.html)

| Absolute latitude of cell centre | Longitude arcseconds | COG width |
|---|---:|---:|
| Below 50° | 1 | 3600 |
| 50° to below 60° | 1.5 | 2400 |
| 60° to below 70° | 2 | 1800 |
| 70° to below 80° | 3 | 1200 |
| 80° to below 85° | 5 | 720 |
| 85° and above | 10 | 360 |

The importer selects EPSG:3035 grid cores intersecting the actual area mask, and reads all listed degree cells in each core's buffered geographic envelope. Context extends across administrative borders. Area VRTs expose disjoint cores and relative file references. Per-tile GeoTIFFs have internal average overviews, and each VRT exposes virtual overview levels. The catalog records the VRT checksum and byte length separately from each tile's checksum, size, valid pixel count and grid position. Logical API coverage still follows the area mask. See the [projection and seam policy](architecture.md#terrain-grid-and-map-projections).

Point sampling uses the nearest pixel after transforming the named WGS84 coordinate to the published raster CRS. EGM2008 surface heights include vegetation and buildings. A valid zero remains zero. A missing provider cell returns `absent_at_source`, a missing pixel in a published source cell returns `nodata`, and an unavailable local artifact returns `unavailable`. The compatibility sampler also understands original mainland TIFF revisions.

## European OSM selections

From WSL, define `gis() { docker compose exec -T gis python -m local_gis.cli "$@"; }`. Planning contacts public provider metadata endpoints and may write a metadata cache. Regular API requests stay offline.

| Operator command | Effect |
|---|---|
| `gis datasets osm-selection europe/me` | Read index, resolve dated PBF and MD5, report input bytes, reuse, space, worker/cache settings, estimated build seconds and refusal reasons. |
| `gis datasets osm-selection europe/me --apply` | Accept the download and build. A single extract goes straight to osm2pgsql after validation. |
| `gis datasets osm-selection europe/hr europe/si --apply` | Merge matching dated snapshots, check membership, publish one shared OSM revision. |
| `gis datasets osm-selection` | Plan the operator's selected areas. Add `--refresh-index` to bypass the 24-hour index cache. |
| `gis datasets osm-selection europe` | Plan a single continental PBF covering mapped European children. Confirm all country validations before claiming geographic readiness. |
| `gis datasets osm-selection europe/ru` | Plan the provider's separate Russia extract, which extends into Asia. |
| `gis datasets osm-selection europe/si --replace-shared` | Preview retiring omitted members of a previously shared selection. Review `retire_on_publication` and add `--apply` to proceed. Previously published tables remain on disk. Disjoint revisions remain active. |
| `gis datasets osm-selection europe/me --apply --force` | Explicitly rebuild from verified contents even if the same source and import profile are already active. |

**Provider identity.** Geofabrik's GeoJSON FeatureCollection gives extract IDs, parents, ISO arrays and public PBF and polygon URLs. The index has no PBF length field. When HEAD points to a dated snapshot, the plan uses that file's Content-Length and bounded MD5 sidecar. The continental latest URL can instead redirect to a moving GWDG mirror. In that case the planner compares Geofabrik's latest checksum with up to eight days of dated sidecars and requires a successful HEAD on the matching dated file. If it cannot pin the snapshot, the command stops before acquisition. The plan reports index URL, fetch time and SHA-256. A publication records the selected index identity, source date, source bytes, input URLs, PBF checksums, and the precise outline used. Provider outlines are currently published under undated URLs and are preserved by content hash. [Geofabrik index](https://download.geofabrik.de/index-v1.json) · [Geofabrik technical details](https://download.geofabrik.de/technical.html)

**Selection.** Use lowercase country IDs. The packaged Kosovo mapping resolves `europe/xk` to `kosovo`, and the Ireland extract contains Northern Ireland. Guernsey and Jersey share one source file. The convenience names `alps`, `dach`, `great-britain` and `britain-and-ireland` expand to full member countries. For example, `dach europe/ch` fetches Germany, Austria and Switzerland once each. The plan prints every resulting area and actual source. The continental shortcut excludes the separate top-level Russia extract. To request Russia alongside specific European countries, list their area IDs. Political and overseas boundaries can differ between provider outlines and OSM relations. A country must have usable ISO-tagged level-2 coverage in the supplied extract. A missing relation or failed sample blocks publication. [Geofabrik Europe directory](https://download.geofabrik.de/europe.html)

**Storage and restart.** `DATA_ROOT/sources/osm/` stores the index, dated PBFs, checksum sidecars, original polygon files and pending selection records. A successful transfer is verified against the dated MD5 before an atomic rename. Interrupted transfers retain a partial file and resume with HTTP Range. If the server ignores Range, the partial restarts from byte zero. Rerun the same selection to use its pinned PBFs, including across provider rollover. If that snapshot has expired, stop the command, inspect the printed `pinned_plan` path and move that pending JSON aside to plan a new date. Scratch merges and flat-node files are private to the attempt under `DATA_ROOT/work/`. An interrupted process can leave scratch files or an unpromoted `osm_stage_*` schema for manual inspection. The immutable input manifest is under the revision owner's `global/.../raw/osm/`. In catalog `source.files`, paths starting with `sources/osm/` are relative to DATA_ROOT. Other paths are relative to the revision owner. The backup command checks these dependencies.

**Capacity.** The selection planner scales the measured Czech–Slovenian OSM build by compressed PBF bytes, including validated overview layers and indexes. Its database peak allowance adds 25% to the observed peak growth and 256 MiB for variability. DATA_ROOT allowances include remaining transfers, a merged PBF for multiple inputs, 128 MiB scratch and a 128 GiB flat-node allowance for large imports. The flat-node requirement is refined from the actual maximum node ID before import. The live budget includes current database and artifact bytes. The free-space reserve applies to both live filesystems, with a combined check on shared storage. PostgreSQL's operator role needs server-program privilege for the fixed, local DB filesystem probe. [Calibration and whole-Europe estimates](implementation-status.md#prompt-18--calibration-and-europe-acceptance)

**Build and validation.** osmium merge expects sorted snapshots from the same time and emits duplicate objects once. The importer refuses differing snapshot dates and checks the resulting PBF's ordering, multiplicity and way references. osm2pgsql 2.1.1 uses flex, slim storage and dropped middle tables. With a continental extract or at least 8 GiB of compressed input, it uses an attempt-specific flat-node file and zero node cache. For smaller imports it bounds the cache by visible memory and input size. Worker count respects the configured limit, CPU affinity and cgroup quota. Check `wsl --status`, the storage report and available memory before a large run. Windows operators can adjust the WSL2 memory and processor limits in their own `.wslconfig` during planned downtime. [osmium merge manual](https://docs.osmcode.org/osmium/latest/osmium-merge.html) · [osm2pgsql middle storage and tuning](https://osm2pgsql.org/doc/manual.html#middle) · [Microsoft WSL configuration](https://learn.microsoft.com/en-us/windows/wsl/wsl-config)

Each area needs nonempty expected layers inside its supported mask. Curated sample places must match a source name at the configured point's locality distance, inside the country and its mapped municipality where available. Flex retains every original tag including all localized names. A missing primary name can use a language configured for the selection. Validation checks SRIDs, geometry validity, typed OSM IDs, spatial indexes and uniqueness. Geofabrik extraction outlines can extend beyond borders. Point coverage uses the supported administrative mask, with the established CAOP exception for mainland Portugal. Indexed overview tables named `context_countries`, `context_coastline`, `context_major_roads`, `context_major_water` and `context_major_places` are exposed in the revision inventory. They use topology-preserving simplification at 0.002 degrees for small-scale cartography. Full-resolution masks and layers serve lookups. Individual overview classes can legitimately be empty, for example coastlines in a landlocked selection.
