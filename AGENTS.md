# AGENTS.md — Local GIS backend | Portugal mainland

## 1. Mission and scope

Build a self-hosted, offline-capable geospatial backend for personal applications, initially covering mainland Portugal. The backend owns geographic data acquisition, storage, spatial transformations, place lookup, GPX timestamp enrichment, and publication-quality map rendering. It is not a consumer photo application or trail-planning product.

Two independent future client projects will consume it:
- An EXIF/IPTC/XMP application: submits coordinates or a GPX track plus capture timestamps, receives enrichment data, and decides how to write metadata and preserve originals.
- A GPX daily-route map application: submits a GPX file and selects a map style/output format; receives the finished map.

### V1 included
- Windows host, development and execution through WSL2 (Ubuntu recommended) and Docker Compose.
- PostgreSQL with PostGIS as the principal spatial database.
- Mainland Portugal OpenStreetMap features; downloadable 30 m Copernicus DEM GLO-30 or a documented licensed equivalent; locally generated contours.
- Local source files, a queryable dataset inventory, a manual import command, and an optional read-only freshness check.
- Four polished, thoroughly commented YAML map-style presets: minimalist, topographic, street, monochrome. No code change required to customize a preset within the documented schema.
- HTTP API, command-line administrative tools, Swagger/OpenAPI, comprehensive README and maintenance guide, tests and reproducible Git checkout.

### Deliberately excluded
- Madeira, Azores, other countries as imported V1 datasets (design the catalog to support them later).
- Hiking junction/node numbering, routing, graph analysis, trail-network management.
- Photo or directory uploads; image decoding, EXIF writing, XMP sidecar creation, RAW/HEIC handling, copying or altering original photos; desktop or browser UI for those tasks. These belong to future client projects.
- Public hosting, account system, multi-tenant infrastructure, tile server, satellite/aerial imagery, scheduled downloads or automatic updates, full global Nominatim instance, general-purpose WMS/WFS service, artificial intelligence, Kubernetes.
- No scraping public map tiles, Google Maps or public geocoding APIs. Runtime map and enrichment requests use local data only.

## 2. Engineering rules

- Read this file before implementation; follow promptlist.md in order. Inspect existing work first and do not overwrite unrelated changes.
- Use straightforward, maintainable Python. Prefer a single FastAPI service, a single PostGIS instance, one administrative CLI, and a headless PyQGIS rendering subprocess in the same service container. Reuse shared domain functions rather than implementing a second backend. Do not introduce separate microservices, message queues, or unnecessary abstraction.
- Prefer pinned, mutually compatible releases and reproducible containers. Verify actual official documentation for image tags, data-source URLs, dependency versions, permissions, and CLI syntax; do not invent URLs or assume every system provides PyQGIS through pip.
- Run the repo under WSL's Linux filesystem (e.g. ~/projects/local-gis), not /mnt/c, where practical. Windows clients access http://localhost:8000. Document Docker Desktop WSL integration or an equivalent Docker Engine setup; do not require both.
- If there is no Git repo, initialize one. Commit source, tests, configuration templates, style YAMLs, docs, small synthetic fixtures, manifests and dependency definitions. Never commit large source data, database volumes, generated terrain, outputs, backups, logs, caches, credentials, or personal GPX data. Do not create a remote without explicit instruction.
- Use environment variables for DB connection, data root, limits and service host/port; provide .env.example with no real secrets. Keep database unexposed to the host by default; API bound to host loopback only. No external API keys are needed for map requests. Source download credentials, if required, are local and never logged or committed.
- All dependency and data downloads require manual operator action (build/bootstrap/import/check commands); service boot and regular requests never implicitly acquire geography. A clean clone starts with an empty database; this is a valid, explicit not-ready state.
- Validate input, use parameterized SQL, structured errors, bounded resource usage, temp directories with cleanup, and logs that do not include private GPS tracks or timestamps by default.
- All user-facing errors actionable; never return a misleading empty/successful map or fabricated results. A skipped integration test is not a passing integration test.
- Run relevant tests after every prompt. Keep decisions, commands, limitations, and progress in docs/implementation-status.md. Report failures/unverified functionality honestly and do not mark a feature done based on a mock alone.

## 3. Technology choices

| Area | Preferred V1 approach |
|---|---|
| DB | PostgreSQL + PostGIS; SQL migrations under version control; spatial GiST indexes |
| API | Python, FastAPI, Pydantic, psycopg; OpenAPI automatically generated |
| OSM processing | osmium-tool for inspection/extract if needed; osm2pgsql flex (Lua configuration) for imports |
| Raster processing | GDAL, including contour generation; use GDAL Python bindings from a compatible distribution |
| Map engine | PyQGIS from a supported Linux distribution/QGIS image; headless Qt offscreen, process-isolated rendering |
| GPX/time/geometry | Standard library + safe XML parser, gpxpy where useful, PyProj, Shapely; zoneinfo |
| Admin | Python CLI with argparse or Typer; one documented entry point |
| Tests | pytest, synthetic fixture data, real local PostGIS integration, renderer smoke tests |
| Styles | YAML + explicitly validated Pydantic models; no arbitrary executable YAML, SQL, QGIS expressions or file URLs |
| Deployment | Docker Compose, named database volume and configurable data bind mount |

A full Nominatim installation is intentionally unnecessary for V1; reverse geocoding is a documented best-effort lookup on local PostGIS data. If a dependency must be replaced, document reason, implications, and tests; preserve public API functionality.

## 4. Repository layout

Suggested layout, adjust only if clearly beneficial and document the actual structure:

```text
AGENTS.md
promptlist.md
README.md
.gitignore
.env.example
compose.yaml
Dockerfile
pyproject.toml                    # or equivalent reproducible dependency definitions
src/local_gis/
  api/                            # public request/response models and routes
  db/                             # connections and repositories
  datasets/                       # catalog, import orchestration, update checks
  enrichment/                     # reverse geocode, timestamps, GPX interpolation
  maps/                           # style loader, extent, rendering and export
  cli.py
migrations/
config/
  regions/
    portugal-mainland.yaml        # small region definition / boundary provenance
  sources.yaml                    # source providers; no credentials
  osm-flex.lua                    # explicit feature selection and tag preservation
styles/
  minimalist.yaml
  topographic.yaml
  street.yaml
  monochrome.yaml
tests/
  fixtures/                       # small synthetic non-personal samples only
  unit/
  integration/
docs/
  architecture.md
  api.md
  data-sources.md
  map-styles.md
  maintenance.md
  implementation-status.md
data/
  global/europe/portugal/mainland/
    raw/osm/
    raw/elevation/
    staging/
    derived/elevation/
    manifests/
  backups/
  exports/
```

All of data/ is ignored by Git (optionally keep an empty placeholder). DATA_ROOT can be configured outside the checkout. The filesystem hierarchy is for human-readable source and raster storage, NOT how PostgreSQL physical files are organized; use a named volume and SQL backup/restore. Do not edit database files by hand. Keep generated contour geometries in PostGIS. Use local GeoTIFF/COG for the DEM (no reason to import every raster pixel into PostGIS). Versioned small definitions belong in config/; generated manifests under DATA_ROOT mirror the authoritative DB catalog.

## 5. Geographic data and lifecycle

### Coverage and CRS

- Region ID: europe/portugal/mainland (country code PT). Resolve a trustworthy mainland coverage geometry using the provider's metadata and source data. Verify whether the Portugal extract includes islands and how it treats coastal/border areas. If necessary use a documented, versioned mainland extraction polygon and osmium; exclude Madeira and Azores. If an official open mainland boundary is necessary only to define coverage, document its source, version and license; do not add an extra general geodata ingestion pipeline.
- Preserve complete geometries and enough boundary/context data at extraction edges for valid polygons, labeling and cartography. Do not import an entire Iberian dataset just to cover Portugal. Distinguish extraction coverage (including explicitly defined padding if any) from supported region.
- The API accepts explicitly named lat/lon in WGS84 (EPSG:4326; geometry x=lon, y=lat), and timestamps in ISO 8601. In DB, keep canonical vector geometry with known SRID, preferably 4326. Use geography or an appropriate metric CRS for distance; for mainland Portugal use ETRS89 / Portugal TM06 (EPSG:3763) for accurate local map scale, extent and contours. Set explicit axis order when transforming. Do not measure distance in degrees or stretch the map to an arbitrary aspect ratio. Do not claim survey accuracy.
- Request coverage is judged against the declared coverage geometry and actual loaded dataset statuses, not merely a rectangular bounding box. Points and tracks outside coverage must be explicitly reported; do not silently substitute external services. For coastal water or border margins, render available background and disclose missing land coverage.

### OSM

- Start at the official [Geofabrik Portugal extract](https://download.geofabrik.de/europe/portugal.html). Download the provider's public PBF (roughly 0.4 GB at planning time; verify actual size), checksum if published, and record source URL, data date, bytes and hash.
- Use a flex import configuration that preserves source OSM IDs, geometry, feature class, names (including localized variants where available), actual administrative hierarchy and relevant JSONB tags. Handle OSM relation-based polygons (admin boundaries, land cover, multipolygons) as needed.
- Minimum logical layers: administrative areas, places/localities, named POIs and natural features, roads/paths/tracks, buildings, water (line/polygon), land cover/forest, and other selected relevant context. Support hiking paths as map features, not a routable graph.
- Validate SRIDs, geometry validity, nonempty expected layers, sample known features, indexes, relation completeness and mainland coverage; record warnings and actual counts.
- Do not require direct OSM API access for lookups or render operations. Make queries selective and spatial-index-friendly.

### Elevation and contours

- Use Copernicus DEM GLO-30 through an authorized bulk/download channel (start at https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM). Verify actual access instructions, tile catalog, terms, license and attribution at implementation time. If authentication is required, use user-provided local credentials OR support manual download into raw/elevation/ followed by import. Do not substitute fabricated data or a free endpoint of unknown terms.
- Implement a tile selection/manifest plan for mainland coverage. Read raster CRS, resolution, nodata and vertical reference from provider metadata. Mosaic, crop sensibly and produce a georeferenced, tiled/compressed GeoTIFF in EPSG:3763, with sensible overviews for display. Keep source information and deterministic processing options.
- DEM is a surface model at ~30 m, not a precision ground survey; distinguish GPX-reported elevation and DEM-derived elevation, their units and datum/source caveats. Use explicit nodata treatment; never turn nodata into zero elevation.
- Generate contours at a default base interval of 20 m (operator-configurable at import), with a numeric elevation_m attribute and spatial indexes; avoid duplicate seams by contouring the mosaic or a documented overlapping method. Do not regenerate contours on every request.
- Style presets can select an interval that is a positive integer multiple of the generated base interval, choose major-interval multiples, and style/label minor and major contours independently. Changing the underlying base interval requires explicit regeneration; reject or explain incompatible styles rather than pretending to show unavailable detail.
- Include optional hillshade derived locally. Generate once or render locally on demand with documented lighting/parameters; no online basemap. DEM may contain vegetation/building artifacts; contour detail should not imply more accuracy than input.
- For reverse geocoding, sample local DEM at coordinates with a documented method and nodata status. Missing raster coverage must be distinguishable from no imported raster.

### Dataset inventory and manual operations

Provide a DB catalog keyed by region and dataset/layer (OSM, DEM, contours, optional hillshade), and an import history. Store:
- region ID, human-readable name, supported extent/coverage (small GeoJSON or bbox plus explicit coverage geometry reference), file relative path(s) or database table/layer references;
- provider, URL(s), license/attribution, source date/version, checksum(s), source bytes, imported UTC timestamp, record counts/resolution/base contour interval as applicable;
- state: absent, importing, ready, failed (previous ready revision retained if possible); latest check timestamp and freshness: current, newer_available, unknown, not_checked; operator-readable errors.
- GET /datasets and CLI must show what is really usable, not just files on disk. Include a compact per-region table, storage root hint (not absolute secrets/server internals exposed through API), layer sizes/counts where meaningful, dates and status. A directory existing alone does not mean data is ready.

CLI capabilities (document exact invocation, e.g. docker compose run --rm gis python -m local_gis.cli ...):
- datasets list [--json], datasets status <region>, datasets check-updates <region>
- datasets import <region> --component [osm|dem|contours|all]; optional --from-local, --force/reimport, --dry-run or plan with size/free-space estimates. A single import-all command orchestrates dependencies; don't surprise the user with downloads at service startup.
- backup and restore, with a dry run or explicit confirmation for destructive restoration. Include catalog/database and persistent raster/source dependencies in backup guidance and provide actual tested pg_dump/pg_restore commands or wrapper.
- Manual downloads use safe temp/partial files, retries with limits, checksum validation, disk-space checks and atomic rename. Import should use isolated staging/new revision and only mark ready after validating. Repeated same-source import should be a no-op unless force is requested. Failed import must not replace a usable prior revision; explain and implement a recoverable publication strategy.
- Freshness check: compare provider version/timestamp/checksum/manifest metadata, not necessarily every byte; no automatic download, no automatic schema/data mutation besides check-state metadata. Network/source unavailable means unknown, not current or unhealthy. Cache last result, optionally provide explicit GET /health?check_updates=true to request an operator-initiated bounded check (with a configurable cache TTL, timeout and single-flight guard); plain /health never contacts the network. Avoid downloading large content to check freshness. For DEM release-based data, report unknown if a reliable comparison is not possible. Contour freshness depends on DEM revision and generation settings.

### Attribution

Record licenses and required attribution in the inventory and README. On each rendered map place legible attribution for OSM and any used terrain/boundary data (including OSM copyright URL for print use, per provider requirements). Do not remove attribution by YAML. Derivatives and redistribution must respect the source licenses. Source documents: https://www.openstreetmap.org/copyright and the provider's current DEM license. No third-party copyrighted basemap styles or proprietary imagery.

## 6. Public API contract (five routes plus auto docs)

Keep the API small. Exact detailed JSON examples, schemas, statuses and curl/Python requests must be in docs/api.md and OpenAPI. Do not implement photo processing or per-feature CRUD endpoints.

| Method + path | Purpose |
|---|---|
| GET /health | DB connectivity, schema and service status, readiness/degraded components, cached source freshness; optional explicit check_updates=true |
| GET /datasets | Catalog of supported regions, layers, revisions, availability, extent, freshness and attribution |
| GET /reverse-geocode | Enrich one WGS84 coordinate, including DEM elevation if available |
| POST /geocode/track | Batch enrich capture timestamps against an uploaded GPX track (no photographs) |
| POST /maps/gpx | Return a rendered map directly from an uploaded GPX and chosen YAML preset |

Expose /docs, /redoc, /openapi.json using FastAPI if supported. No HTTP endpoints for importing data, modifying styles, controlling infrastructure or writing arbitrary files.

### General
- Use explicit 4xx responses for invalid inputs and unsupported region/style; 503 for required data/service absent; 500 only for unexpected server errors. Use a consistent documented error envelope (code, message, optional details). Define response status choices in tests.
- Validate coordinates, IANA time zone, file size, XML element/point limits, max timestamps per request, max map dimension/DPI/pixels, radius and time gap bounds, known format/preset; document defaults. Choose reasonable configurable limits (e.g. 10 MB GPX, 100,000 points, 1,000 capture times, 30 s default max interpolation gap, 5,000 m max POI radius, 16 MP raster output, renderer timeout), with clear errors and no indefinite waits.
- Health distinguishes process liveness, DB/schema and dataset readiness. Return success for a working service with an empty catalog but mark readiness false; use 503 for DB/schema unavailable. Optional DEM missing is degraded where operation can still proceed. No network dependence for baseline health. Make Compose startup checks independent of whether the user has imported datasets.
- For every result include source revision(s), units/CRS and relevant quality or warning information. Avoid logging GPX content, query coordinates, capture times, or local filenames.

### GET /reverse-geocode

Parameters: lat, lon, optionally region (default europe/portugal/mainland), radius_m and lang (default Portuguese). Return coordinates, coverage state, administrative hierarchy (country/country code, region with hierarchy kind, district when applicable, municipality, locality/parish when available), nearby named landmarks and natural features with class, name, OSM ID, distance_m, and DEM elevation object or explicit null/no_data. Names must come from source; never invent missing levels or equate nearest named feature with exact location.

Use point-in-polygon for administrative boundaries, including boundary-inclusive semantics; document deterministic tie resolution and Portuguese administrative tag mapping. Distinguish administrative-region semantics (e.g. district or other source hierarchy) from colloquial region. Use correct units and index-backed radius/nearest search for named POIs. Optional localized name falls back to original name; preserve diacritics. Name proximity is not proof of being at a landmark. Return a candidate list and documented selection rule, not false certainty.

Provide a neutral metadata object with suggested EXIF GPS fields (decimal values, optional alt + provenance) and IPTC/XMP-compatible location concepts (country name/code, province/state, city/municipality, sublocation and keywords where supported). Do not claim to write tags. Document mapping recommendations, field ambiguity, and how a client chooses fields; preserve nulls rather than guessing.

### POST /geocode/track

Use multipart form GPX file + JSON options field containing a list of {id, captured_at}, optional IANA camera_timezone for naive local times, clock_offset_seconds, max_gap_seconds, optional lang/radius. Define offset sign unambiguously: corrected instant = interpreted camera instant + clock_offset_seconds. Aware timestamps retain their supplied offset; do not apply the timezone twice. Reject ambiguous/nonexistent DST local times unless an explicit offset/fold policy is provided (simplest reject; document). Preserve input order and IDs.
- Parse GPX track segments and UTC times; use only valid monotonic segments. Exact timestamp matches use exact samples. Interpolate between valid adjacent points only within a single segment and permitted time gap; no extrapolation, no bridging pauses/segments, no silent use of untimed points. Handle duplicate/nonmonotonic samples explicitly (reject or report unusable segments).
- Use a documented geographic interpolation method appropriate to short mainland segments; test time fraction and coordinate ordering. GPX altitude, if present, can be interpolated separately; query DEM independently and label source/datum/uncertainty.
- Enrich every matched position through the same reverse-geocoding implementation. Return per-item status matched, no_match, invalid_timestamp, out_of_coverage or data_unavailable, corrected UTC timestamp, interpolated coordinates, match kind, bracketing time/gap when meaningful, altitude fields and metadata suggestions. Whole-file/invalid option errors are request-level; one missing timestamp must not destroy valid results from a batch. For no time match, provide explicit reason. For position match outside coverage, retain matched GPS coordinate with warning and do not fabricate place details. No image upload, file-system path argument or metadata patching.
- No persistence of user tracks unless explicitly requested in future project. Cleanup uploads; use read-only operations.

### POST /maps/gpx

Multipart GPX file + style preset ID (minimalist, topographic, street, monochrome), format (png/svg/pdf), optional width/height or chosen page dimensions, padding and title; maintain a coherent documented contract with bounded overrides, not an unrestricted design API. Select style file only from trusted configured styles directory by ID. Store nothing permanently by default. Return the actual binary/map media type and safe filename; document response headers for output CRS, bbox/coverage warnings, source revisions and applied style (use compact representations). If an error return JSON, not blank image.

Render any valid track geometry, including untimed GPX tracks. Do not require timestamps for maps. Preserve track segments as separate lines; if one-point/very small track, use minimum metric extent and marker. Choose projected extent from all valid track coordinates, configurable minimum padding and fit to map aspect ratio without distorting geometry. Use local layers clipped/queried by extent; no live tile requests. Render title if supplied, scale bar, north arrow, legend as controlled by style, route overlay on top, optional start/end markers, attribution. Document any missing layer; topographic map cannot silently omit required DEM/contours. Support PDF/SVG as vector output where feasible; explain raster hillshade and font/label rendering exceptions. Avoid blocking API event loop; isolated, bounded renderer subprocess with QT_QPA_PLATFORM=offscreen, timeout, temp files and reliable diagnostics. Limit concurrent renders (start with one); return controlled errors if capacity exceeded.

## 7. YAML visual customization

Every preset is a real, directly editable YAML file with extensive inline comment documentation next to every field (what it does, allowed types/values, units, defaults, examples and constraints). Include complete worked examples plus docs/map-styles.md and a validation command. No undocumented or decorative no-op configuration keys. A changed value must affect output or trigger a clear validation error. Edits take effect on subsequent requests (load/validate safely per render or cache by mtime/hash); no image rebuilding.

One shared versioned schema applied to all four presets; develop at least the following controls:
- Layout/page/background/margins, default dimensions/DPI, metric extent padding/minimum extent, title/legend/scale bar/north arrow visibility, placement, typography, font size/color, attribution styling subject to legibility.
- Ordered layers, each with visibility, opacity, symbol fill/stroke width and color, simple class-specific overrides (water, land cover, buildings, roads/path classes, admin boundaries, places/POIs). Use explicit enumerated feature class keys; no unchecked SQL/expression injection.
- Labels: visibility, field from allowed list, priority, size, color, halo, scale thresholds/declutter controls supported by chosen engine. Font fallback with installed redistributable fonts.
- GPX line width/color/opacity, optional casing, dashed/solid, start/end display, marker size/color, route drawn above basemap. Units consistently specified (e.g. mm for print symbols, pt for labels, m for ground padding, pixels for raster dimensions; document conversions).
- Contours: show/hide, display interval, major interval, minor and major line colors/widths, opacity, label visibility, label spacing/scale controls actually supported, label format in metres.
- Terrain hillshade visibility, opacity, documented lighting/contrast options if implemented. No fake precision or interpolated detail claims.
- Presets meaningfully visually distinct: minimalist clean presentation and high contrast GPX; topographic terrain/contours/path detail; street conventional detailed urban/road labels; monochrome legible grayscale printing with contrast/casing for GPX. All styles support contour controls, even if disabled by default.
- Names, colors, ranges, known class keys, ordering, unknown/duplicate keys rejected. Use safe YAML loading. Clamp/reject layout and request overrides consistent with global limits. No arbitrary file paths, URLs, executable expressions, external fonts or external data requests.

Test actual visual differences with small known fixtures: check route styling, layer visibility, contour interval and changed color or width in rendered output; show representative samples for all styles. Test label/route placement, extent/aspect and attribution. Do not merely compare file existence or schemas. Ensure valid PNG/PDF/SVG bytes; open/rasterize and visually inspect representative outputs.

## 8. Testing, docs, and definition of done

Required tests:
- Unit: configuration validation, coordinate order/CRS/metric distances, dataset state/freshness, GPX exact/interpolated/out-of-range/segment-gap/clock-offset and DST cases, fallback and DEM nodata, contour interval validation, extent and file bounds.
- Integration: real PostGIS migration and restart/persistence with tiny synthetic OSM-like fixture, admin containment/boundary and POI distance, raster sample and contour generation, update check against mocked HTTP (offline failure, not current), transactional import failure and restore, all API endpoints and error paths.
- Renderer: real headless QGIS; generate four distinct styles on fixture, at least PNG/SVG/PDF; inspect outputs and style overrides; enforce no web requests. Verify route not clipped after projection and scale/aspect, attribution and contour labels visible where enabled.
- Full acceptance run (operator-initiated with sufficient storage/network): import real mainland OSM and DEM, then contours; verify catalog, samples from Lisbon, Porto and a rural/mountain region; reject unsupported Azores/Madeira/Spain; test a known non-private/sample mainland GPX with all consumer routes; disconnect network or run with blocked egress and repeat lookups/map render. Check persistence after restart. Measure actual storage/runtime and document rather than guessing. If real imports cannot run in current environment, leave explicit reproducible operator instructions and record that full acceptance is outstanding.
- Keep CI/fast test suite free of bulk data download. Include separate full-data acceptance command/checklist. Test partial degradation and resource limits.

README.md is an essential deliverable, not placeholder text. Include:
1. What the backend does, architecture diagram and scope boundaries.
2. WSL2 installation prerequisites, Docker setup/verification, Git clone, env file/config, recommended hardware and actual measured storage, service start/stop, quickstart with fixture and real Portugal import, dataset inspection and test API calls.
3. All real data sources, current acquisition process incl. manual DEM path/credentials if applicable, licenses/attribution, storage hierarchy, backup locations, disk usage and data readiness.
4. CLI cheat sheet, update checking, manual safe refresh/reimport, contour regeneration, adding a new region in future, freeing data safely.
5. API examples for curl and Python, client contract and metadata mapping, GPX timestamps/timezones, style selection/export formats and response troubleshooting.
6. How to edit and validate YAML styles, all four commented presets, sample outputs, units and schema documentation.
7. Maintenance: ongoing use, logs, database indexes/migrations, backup/restore with DR drill, moving to another WSL/PC, Git versus local data, clean uninstall/warnings, limits, dependency upgrades, known limitations.
8. Tests, debugging procedures and known failure states (empty data, authentication/access, raster nodata, stale/failed import, Qt/offscreen issues, invalid GPX, storage and ports). Use actual tested commands, not invented examples.

Definition of done: clean Git checkout can start services and initialize schema using documented WSL/Docker steps; fixture workflow works without internet after image build; manual full-data import workflow is reproducible and ready status reflects validated data; APIs return useful real local results; all four editable presets produce correct projected maps in requested formats; operator can inspect coverage, check source versions, safely reimport, back up/restore and understand all settings. No photo editing, node-generating feature, or scraping introduced.

## 9. External references for implementation verification

- OSM bulk data: https://download.geofabrik.de/europe/portugal.html
- OSM source license: https://www.openstreetmap.org/copyright
- OSM tile restrictions: https://operations.osmfoundation.org/policies/tiles/
- osm2pgsql flex manual: https://osm2pgsql.org/doc/manual.html
- PostGIS: https://postgis.net/documentation/
- Copernicus DEM: https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM
- QGIS docs: https://docs.qgis.org/
- FastAPI docs: https://fastapi.tiangolo.com/

Use only permissible, documented bulk sources. Re-check current versions, actual download paths, provider terms and availability when implementing; this spec is a design brief, not proof that a particular container/image or data download has already run.
