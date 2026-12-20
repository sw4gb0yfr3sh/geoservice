# Implementation prompts — Local GIS backend | Portugal mainland

This is a sequence of **10 implementation prompts** for Codex. The project is backend-only and the authoritative requirements are in AGENTS.md. Copy both files into the root of a single Git repo in WSL2. Execute only one numbered prompt at a time in the same repository; inspect and verify the result before continuing. Use the same Compose project and database across prompts.

## Before you start

- On your Windows machine, create/open a repository within the WSL2 Linux filesystem (e.g. ~/projects/local-gis). Keep the two Markdown files in the root. Start your Codex session in that directory. Use Docker Desktop with WSL integration or a working Docker Engine in WSL, whichever is appropriate; no Windows-native PyQGIS install required.
- These prompts instruct the coding agent to create a repo and real software, not just another planning document. They are ordered so each stage builds on the previous and leaves it testable. Do not copy all ten prompts into one coding turn.
- Development should use tiny synthetic fixtures. You will explicitly run the real bulk-data import after implementation; do not make automated tests download Portugal data on every run. When network, Docker or operator credentials prevent a check, the agent must record exactly what was not verified and how you can run it.
- Treat official documentation and current provider capabilities as the source of truth for dependencies and source URLs. Do not invent file paths, dataset versions, credentials, or data.
- After each stage, review the changed files, tests, current status and any blocker. Commit the completed, verified work if appropriate; do not commit secrets, big data, private tracks or generated outputs.

## Prompt 01 — Scaffold a portable, runnable backend

```text
Read AGENTS.md and the current repository. Implement only the initial platform, not the domain functionality yet.

Initialize a Git repo if necessary; preserve existing files. Create a sensible Python package, Docker Compose configuration, a PostGIS-enabled PostgreSQL service, a FastAPI service, version-controlled SQL migration entrypoint, .gitignore, .env.example, and test structure. Use WSL2/Linux-compatible paths, a configurable external DATA_ROOT bind mount and persistent named PostgreSQL volume. Bind the HTTP service to host loopback only; do not expose PostgreSQL by default. Keep all source data, database storage, backups, generated output, credentials and logs out of Git.

Select pinned, mutually compatible PostGIS/PostgreSQL and Linux Python/QGIS/GDAL packages/images based on actual official docs. Ensure the application container can import qgis.core and GDAL and start headless QGIS without installing a GUI or assuming pip provides PyQGIS. Use a simple process model that will support an isolated render subprocess later. Document why the chosen image and Python compatibility work.

Implement a real GET /health endpoint and auto-generated OpenAPI docs. Add structured configuration and error handling. Health checks DB connectivity and schema without depending on external network access or requiring imported GIS data. A fresh empty database is explicitly not ready for geographic requests but is a working service. Add basic logging without sensitive input data.

Add a concise working README quickstart for WSL2, build/start/stop, environment setup, service logs and tests, plus architecture and implementation-status documents. Include initial CI/pytest setup suitable for local testing, not any bulk downloads.

Acceptance:
- A clean checkout can build and start both Compose services, persist the DB and invoke /health and /docs.
- Verify PostGIS extension/version and actual Python, GDAL, PyQGIS/Qt availability in the running container; a simple offscreen QGIS initialization must work.
- Validate docker compose config and run smoke tests. Verify the API is locally accessible on the intended port, the database isn't published, and Git excludes local/private/generated data.
- If Docker or build access is unavailable, state exactly what was run and what remains unverified, with commands for the operator. Do not claim a successful deployment based on static review.

Update docs/implementation-status.md with decisions, commands, results, deviations and next-stage dependencies. Summarize changed files and how to verify this stage; then stop.
```

## Prompt 02 — Spatial schema, region configuration and dataset inventory

```text
Read AGENTS.md, promptlist.md and docs/implementation-status.md. Inspect and run the existing baseline before making changes.

Implement the mainland Portugal region configuration and a reusable but simple region/dataset catalog. Define the versioned schema/migrations for regions, supported coverage geometry in EPSG:4326, dataset revisions, import history, source metadata, timestamps, state, checksums, storage/layer references, record counts, freshness and errors. Keep files organized beneath DATA_ROOT/global/europe/portugal/mainland/ as specified; this hierarchy is for geographic artifacts, not physical PostgreSQL databases. Set up safe manifest writing and metadata synchronization.

Settle a documented mainland coverage definition using a trustworthy versioned boundary/extraction source and verify how it excludes Madeira/Azores. Implement genuine coverage checking, not only a bounding box. Keep provider metadata and license separate; a minimal official boundary may be used solely for coverage if needed and licensed. Do not implement arbitrary region importing yet.

Create the admin CLI skeleton with datasets list [--json], datasets status <region>, and a stable region definition load/validation command. Add GET /datasets and integrate per-component readiness and cached freshness into /health, including meaningful absent/importing/ready/failed/unknown states. Do not imply data has been imported just because directories exist. Source freshness fetching will be implemented in prompt 09.

Add spatial query/connection utilities, parameterized SQL, explicit geometry SRID and index conventions, a safe staging/publication mechanism for later imports, and sample fixtures for catalog tests. Keep migrations rerunnable where appropriate and test DB persistence after restart.

Acceptance:
- An empty system shows mainland Portugal configured, OSM/DEM/contours absent, readiness false, and no fabricated metadata.
- Synthetic catalog insertion exercises revision promotion, failed revision retaining the earlier ready revision, status/CLI/API agreement, and validation of coverage and metadata.
- A restart preserves catalog and database; schema recreation works from an empty volume without touching existing user data.
- CLI output is easy for an operator to understand; JSON and OpenAPI contracts are documented.
- Relevant unit and real PostGIS integration tests pass or are explicitly marked unverified with cause.

Update the README, docs/data-sources.md and docs/implementation-status.md. Report decisions, tests, changed files and remaining work; then stop.
```

## Prompt 03 — OpenStreetMap acquisition and PostGIS import

```text
Read AGENTS.md and the current project/status. Build the first real spatial data ingestion pipeline for mainland Portugal.

Verify the official Geofabrik Portugal PBF download page, published metadata/checksums, download size and extract extent. Implement a manual CLI import command with dry-run/plan, disk-space checking, source URL/date/checksum recording, bounded retries, atomic verified downloads, and support for a local PBF. Do not silently download or process all Portugal during automated tests or at service startup; produce the command for the operator.

Inspect/clip the source to the configured mainland region as necessary, preserving complete ways and needed relations/polygons at coverage edges. Build a documented osm2pgsql flex Lua profile (not deprecated defaults) for the required map and geocoding layers, retaining OSM IDs, original names/language tags, relevant tag attributes and geometries. Include administrative multipolygons, municipalities, places, POIs/natural features, roads/paths, buildings, water and land cover; no routable graph.

Implement indexed, validated logical tables/views and import with a recoverable staging/revision promotion approach. Record provenance, geometry SRIDs, counts, source date, layer readiness and byte sizes. Import is idempotent for a matching dataset revision unless explicitly forced. Handle interruption/failure without promoting partial data or losing a good prior revision. Integrate with inventory/health and manifest files.

Add a tiny synthetic OSM source fixture with representative nodes, ways, relations, source tags, boundaries and multiple feature classes. Process it through the real import mechanism and assert geographic/content correctness, not just nonempty files. Document manual real-data import and storage layout. Include OSM license/attribution requirements and never contact public tile/Overpass/geocoding servers.

Acceptance:
- Real osm2pgsql import of the small source succeeds in the service environment; expected map/geocoding layers, names, IDs, geometries and indexes can be queried from PostGIS.
- Validate relation polygons and mainland coverage behavior; test invalid source, interrupted/failed staging, duplicate/no-op import, manifest and catalog agreement.
- A real-data dry run reports the actual source, scope, known size and sensible disk estimate without downloading the bulk file.
- Full real source import can be run manually with documented commands; if not run in this stage, mark it as outstanding.
- No large file or generated data is committed.

Update data-source docs, README and implementation-status.md with actual versions, commands, verified results and limitations. Then stop.
```

## Prompt 04 — Elevation, local raster storage and contours

```text
Read AGENTS.md and the existing import/currency model. Implement the DEM and contour ingestion components and a sequential import-all command.

Verify an authorized Copernicus DEM GLO-30 bulk/download workflow, actual current catalog/access method, tile selection, license/attribution and metadata. Support manual placement/import of locally downloaded GeoTIFFs even if provider access requires operator login or credentials. Do not invent asset URLs, embed credentials, scrape imagery or automatically download all tiles in tests. Provide a dry-run tile/coverage and disk-space plan. If direct automatic acquisition is unavailable, the documented manual-input workflow still must work with actual files.

Implement GDAL-based validation, mosaic/reprojection to EPSG:3763, mainland coverage-aware crop, nodata handling, tiled/compressed GeoTIFF and suitable overviews. Keep metadata for resolution, raster CRS, vertical reference, source revision/date and geospatial footprint. Store raster artifacts in the configured data directory; catalog them in PostGIS. Implement a reusable elevation sampler with explicit nodata/missing-data output and source/units. GPX elevation is a different observation; do not conflate it with DEM height.

Generate contours from the prepared DEM with numeric elevation_m at a default base interval of 20 m, configurable by operator. Avoid tile-boundary seam duplication; create valid indexed vector layers in PostGIS. Optionally create hillshade from the local DEM and expose its artifact/metadata to the renderer. Record contour settings and dependency revision. A stale contour derived from a different DEM revision must not be reported as current. Support explicit regeneration, safe refresh and idempotent repeated imports.

Extend CLI import <region> --component osm|dem|contours|all (or the documented equivalent) with dependency ordering, local files and dry run; maintain catalog readiness and prior good versions consistently.

Acceptance:
- Create tiny synthetic georeferenced raster fixtures with known heights, slopes and nodata; run through actual GDAL pipeline. Assert sampled values/tolerance, projected CRS, valid output, known contour elevations and no invalid nodata contours.
- Test missing, incompatible, invalid and partially available DEM tiles; test repeat and failed import, contour regeneration and readiness.
- Verify the local DEM and contours remain queryable after container restart.
- Document and test the manual import path. If access credentials or full downloads are not available, show the real provider workflow and clearly mark full-data validation pending.

Update data-sources, maintenance preliminaries, README and status with exact commands, source provenance and tests. Then stop.
```

## Prompt 05 — Offline reverse geocoding and metadata suggestions

```text
Read AGENTS.md and inspect logical OSM/DEM schemas. Implement GET /reverse-geocode and a shared internal coordinate-enrichment function; do not install a global Nominatim instance or call public reverse-geocoding services.

Implement coverage-aware, index-backed point-in-polygon administrative lookups and nearby named landmark/natural feature candidate search using correct metric distances. Determine and document Portugal-specific administrative hierarchy and source-tag mappings; retain source hierarchy labels and missing levels rather than inventing a region label. Use deterministic behavior on borders, nested areas, equal distances and multilingual name fallbacks. Country, country code, region/district as available, municipality/locality/parish and nearby named features must be returned where source data supports them.

Sample the prepared DEM if available. Return explicit elevation source, value in metres, method/reference caveats and nodata state. Distinguish out of coverage versus data not loaded and name missing. Return a neutral metadata suggestions object containing GPS, IPTC/XMP-compatible location concepts, and candidates for place keywords. No file I/O with photographs, no direct tag writing, no image processing or directory manipulation.

Define precise Pydantic response models, input bounds, source revisions, warning/error codes and docs/api.md examples for a single point. Use parameterized SQL/GiST-aware queries and do not request external services. Enforce privacy-conscious logging.

Acceptance:
- Real PostGIS integration fixture demonstrates point in municipality, boundary tie behavior, appropriate multilingual name/fallback, accented name preservation, nearby named features with correct metric distance and DEM sample/nodata.
- Verify invalid inputs, radius bounds, out-of-coverage mainland exclusion (including Azores/Madeira/Spain), missing OSM and DEM, and no invented names.
- Confirm API and shared lookup produce same result and make no external requests.
- Explain metadata mapping and limitations to independent EXIF client with valid JSON examples.

Update README, API docs, and implementation-status.md with tested requests and limitations. Then stop.
```

## Prompt 06 — GPX timestamp enrichment for independent EXIF clients

```text
Read AGENTS.md, especially public API and scope. Implement POST /geocode/track using the shared coordinate-enrichment function. This is a batch data transformation API, NOT an EXIF application.

Define multipart input with GPX upload and validated JSON options (timestamp items with IDs, camera_timezone, clock_offset_seconds, max_gap_seconds, optional lang/radius); define correction sign exactly as corrected instant = interpreted camera instant + clock_offset_seconds. Interpret timezone-aware timestamps correctly. For naive capture times require an IANA zone; detect/reject ambiguous or nonexistent DST local times rather than guessing. GPX track time normalization, ordering, duplicates, malformed or untimed segments must be explicit.

Implement safe bounded GPX parsing and interpolation using valid adjacent timed points within one segment, exact sample match, no extrapolation or crossing segment breaks/time gaps. Keep each timestamp item ordered and return per-item outcome, time correction, interpolation quality (including gap), coordinates, GPX elevation if available, independently sampled DEM elevation, coverage, reverse-geocoding output, metadata suggestions and source provenance. A partial batch can still succeed. Preserve interpolated coordinates but report missing geographic enrichment outside the dataset. Do not store user tracks or accept image paths; delete temporary inputs.

Enforce configurable upload/XML/point/timestamp/processing limits. Avoid redundant database calls when practical; do not overcomplicate the API or split it into more services. Add curl and Python examples showing how an external EXIF client could send capture timestamps and map returned metadata.

Acceptance:
- Unit tests for exact times, fractional interpolation on known coordinates, time offset sign, naive timezone, DST ambiguity/nonexistence, aware timestamps, duplicate/nonmonotonic samples, missing times, large gaps, segment changes, before/after range and altitude behavior.
- Real API integration test includes matched and unmatched timestamps in one batch, out-of-coverage match and local reverse enrichment; original input IDs/order preserved.
- Invalid XML, oversized uploads, invalid/unsupported options and no-data cases produce documented statuses and errors, not server crashes. No network usage or image upload functionality.
- All existing tests still pass; document any unverified environmental checks.

Update API/README and implementation-status.md. Then stop.
```

## Prompt 07 — YAML style schema and four fully documented presets

```text
Read AGENTS.md style requirements. Design and implement one safe versioned YAML style schema shared by minimalist, topographic, street and monochrome. Create all four actual preset files under styles/ and a style validation command. This is the contract for the renderer in the next prompt, not a second style engine.

Define typed settings, units, defaults, supported values, bounds and override rules for layout, page dimensions/DPI, metric extent padding, title/legend/north arrow/scale bar, typography, background, ordered layer visibility/opacity, class-specific fill and stroke, labels, GPX route/casing/start/end markers, contour visibility and major/minor intervals/styles/labels, terrain/hillshade, attribution. Scope settings to features that can actually be faithfully implemented with PyQGIS; plan a documented mapping from each config field to renderer behavior. Presets must look clearly different and be fully editable. No required hard-coded color values hidden in render code.

Every YAML field must have extensive adjacent comments explaining meaning, units, valid values or examples, dependencies/constraints and what changing the setting does. Include enough comments that an operator can discover the configuration without reading code. All four files share the same schema; include contour configuration even in presets disabling contours by default. Include a documented font fallback and safe, legible, mandatory source attribution.

Use safe loading, reject unknown/duplicate keys, unsupported classes, invalid ranges, malicious tags and paths, contour interval incompatibility (including base interval), and invalid layout. Reject unsupported setting semantics rather than advertising no-op options. Style names resolved only by whitelisted ID inside configured styles dir; no arbitrary URLs or code. Validate edits immediately on reload (file change must take effect on next render). Document in docs/map-styles.md how to validate and tweak styles with examples.

Acceptance:
- All four complete YAML presets validate against the shared schema; tests demonstrate that inappropriate values and keys fail intelligibly, including unavailable contour intervals.
- Document every key/units in comments and cross-reference renderer behavior. Test YAML edits are reloaded without rebuilding.
- Include concrete samples of user changes to route color/width, layers, minor/major contour visibility/spacing and layout. Reserve visual output tests for the real renderer in prompt 08.
- No arbitrary expression/path/injection capability, no duplicated independent styling schemas.

Update README and implementation-status.md. Then stop.
```

## Prompt 08 — Headless GPX map rendering and export API

```text
Read AGENTS.md, existing map style schema and dataset catalog. Implement POST /maps/gpx and a real headless PyQGIS render pipeline. Use the local PostGIS layers and local DEM/hillshade only; never fetch live tiles. Do not implement an interactive map UI.

Accept multipart GPX, known style preset ID and format png/svg/pdf; add only bounded documented layout overrides (dimensions, padding, title as defined in the API contract). Support untimed tracks, multiple segments, single-point/short tracks where feasible, and validate empty/invalid GPX. Reproject to EPSG:3763 and compute a metric, padded extent covering valid route geometry; fit map aspect ratio without distortion. Preserve segments rather than drawing nonexistent connections. Use spatially scoped database layer queries and local terrain. Clearly warn about partially unavailable regions or optional layers; fail explicitly if required topo components are missing.

Implement the actual shared YAML-to-QGIS style mapping: colors, fills, line widths, opacity, layer order, class overrides, label visibility/typography/halos, scale thresholds, route/casing and starts/ends, minor/major contours and labels, hillshade, background, page layout, title, scale bar, north arrow, legend and mandatory readable data attribution. For every advertised key, verify renderer effect; if an option cannot be supported, revise schema/comments/docs/tests consistently and explain the limitation instead of retaining a no-op key. Contour intervals must be consistent with derived base interval and labels must match real elevation values.

Run the renderer in a bounded subprocess (headless Qt offscreen), with timeouts, small concurrency limit, secure temporary working directories and cleanup. Return actual PNG, SVG and PDF bytes with proper media type, safe filename and documented compact metadata/warning headers. Limit pixel/page sizes and excessive inputs. Do not store private GPX or generated maps by default; ensure useful error diagnostics without GPS information in logs.

Acceptance:
- Render all four presets using real QGIS and local synthetic OSM/raster fixture; produce meaningful distinct maps, not blank placeholder outputs.
- Export/validate PNG, SVG and PDF; inspect or rasterize representative outputs. Verify route not clipped, aspect scale correct, readable labels/attribution, hillshade and major/minor contour treatment as configured.
- Change a YAML color/width, toggle layer/contour visibility and interval, and show that subsequent render changes appropriately without rebuild. Verify supported key effects via unit/symbol configuration tests and representative pixel/layout comparisons.
- Check empty/small/multi-segment/out-of-coverage track, missing data/style, unsupported format, oversized dimensions, renderer failure and timeout, and no outbound network requests.
- Include real sample output previews only in ignored outputs or small synthetic permitted test artifacts; no user tracks committed. Document SVG/PDF vector/raster and font caveats.

Update docs/map-styles.md, docs/api.md, README quickstart, and implementation-status.md. Then stop.
```

## Prompt 09 — Operator tools: freshness, manual refresh, backup and maintenance

```text
Read AGENTS.md and existing CLI/health/catalog code. Finish the operational aspects without adding a scheduler or automatic data updates.

Implement datasets check-updates <region> using small provider metadata requests where possible (timestamp/version/checksum/manifest), with bounded timeout and retry, cached checked_at/result, explicit current/newer_available/unknown/not_checked status. Never download the actual PBF or raster to check freshness. For DEM release-based data where the provider doesn't offer a trustworthy comparable version, report unknown, not current. Report derived contour staleness based on source DEM revision/settings. Ordinary /health remains local-only; support optional explicit /health?check_updates=true with TTL and a concurrency guard, bounded response time, and cache update; network failure is unknown and does not make an otherwise working geographic service unhealthy. Inventory shows cached source state and timestamps. Do not start a background scheduler.

Exercise existing manual import/force/refresh and contour regeneration workflow; ensure new revision becomes visible atomically/recoverably and old ready revision remains available if a refresh fails. Implement or document tested backup/restore commands for PostGIS (including catalog) and persistent DEM/manifests/source dependencies. Restore must be clearly destructive only on explicit operator confirmation or into a fresh target and never delete unrelated data. Include storage inspection/pruning guidance, no unsafe automatic deletion. Document transferring the repo, styles, env settings, backup and geographic data to a new machine without Git-tracking database or big files.

Write a comprehensive docs/maintenance.md and extend README with actual operational command references: startup/shutdown, logs, inventory, free disk and measurements, health, update checks, backup/restore, safe manual refresh, add region later, upgrades, WSL troubleshooting and recovery. Document license metadata and dependency versions.

Acceptance:
- Tests of current/newer/unknown/not_checked with mocked HTTP metadata and no large downloads, offline/timeout conditions, cached vs explicit online checks, derived staleness, /health behaves as documented.
- Run backup and restore drill with small real PostGIS/raster fixture into a fresh target; restored catalog and local query/render still work. Demonstrate failure of manual refresh without losing working revision.
- Inventory and paths are easy to inspect via CLI and API; confirm no implicit network downloads and no secrets/data files in Git.
- If genuine backup or source metadata network operations cannot be exercised, record unverified items and exact operator steps instead of marking them passed.

Update README/status with operational commands and test results. Then stop.
```

## Prompt 10 — Integrated validation, documentation and release handoff

```text
Read AGENTS.md and all status/docs. Treat this as a final engineering and quality pass; do not add major new features. Check the actual implementation against every V1 requirement and fix gaps, bugs, drift and misleading docs.

Start from a fresh Compose/DB instance (safe isolated test target; do not delete user data), run migrations, synthetic dataset import, inventory/health, reverse-geocoding, batch timestamp enrichment and all four map styles with PNG/SVG/PDF. Verify real PostGIS and renderer functionality, not only unit mocks. Run all tests, inspect representative map outputs for correct projected extent, line/label/legend/readability and attribution, and test a user-edited YAML style. Repeat geographic queries/render with outbound network disabled and test service persistence after restart. Perform backup/restore test if not already verified. Record results including resource use and known limitations.

Provide a separate reproducible, operator-controlled mainland Portugal full-data acceptance procedure or script: dry-run plan, download/import OSM and elevation, generate contours, inspect catalog and disk usage, look up samples in Lisbon/Porto/rural/mountain areas, check Madeira/Azores/Spain exclusions, exercise map/enrichment APIs on sample non-private mainland GPX, verify source attributions and direct no-network runtime behavior. Only run full bulk acquisition if operator has explicitly authorized and storage/network/provider access are suitable; otherwise leave a plainly marked pending acceptance step with exact commands. Never mistake synthetic fixtures for installed Portugal data.

Polish README into a comprehensive, coherent product manual with prerequisites (Windows + WSL2 + Docker), quickstart (fixture and real import paths), installation/clean clone, architecture, data paths/coverage/catalog, all CLI/API examples, YAML style discovery and editing, storage/hardware (measured where available, estimates clearly labeled), maintenance guide and backup/restore, migrations/updates, sources/credits, known limitations, troubleshooting and project portability. Ensure docs/api.md and OpenAPI match the actual implemented contracts. Validate all four commented presets: every documented key actually works or is explicitly rejected; no stale code or no-op config. Include useful synthetic map previews if appropriate.

Final check: no massive files, private tracks, credentials or generated artifacts in Git; reproducible pinned versions; final status report listing verified/not-verified tests, coverage data status, exact startup/import/check commands, any remaining operator actions and explicit V1 exclusions (photo manipulation and trail node/routing projects). The application must be usable by independent EXIF and GPX map clients through the five minimal routes.

Acceptance:
- Fresh fixture end-to-end workflow works, with all output formats and distinct styles; demonstrate result from actual software.
- Full-data acceptance passes if executed; otherwise distinguish implementation/fixture success from as-yet-unimported real Portugal data and give actionable operator handoff. No claim of full geographic readiness before validation.
- README commands and API examples are checked against actual CLI/API; documented path and style files exist; tests and container checks pass or blockers are explicit.
- No unfinished placeholder endpoints, misleading dummy data or undocumented critical assumptions.

Update docs/implementation-status.md with a final readiness checklist, remaining external steps and verification outcomes. Summarize what is complete, what was tested, limitations and the exact first commands the operator should run in WSL. Then stop.
```

## Completion checklist (not an additional prompt)

- [ ] Backend starts from Git checkout in WSL2/Docker.
- [ ] PostGIS schema and catalog survive restart; data folder is ignored by Git.
- [ ] Portugal mainland OSM, elevation and contour import workflow is documented and validated.
- [ ] Geographic coverage is inspectable via CLI and GET /datasets.
- [ ] Single-coordinate and batch GPX/time APIs return usable metadata, with honest missing-data/error statuses.
- [ ] All four commented YAML presets change actual map rendering; PNG, SVG and PDF export works.
- [ ] Runtime lookup and rendering work without internet.
- [ ] Operator can check freshness, safely refresh manually, back up and restore.
- [ ] README contains extensive quickstart, configuration, style, API and maintenance guidance.
- [ ] No EXIF manipulation application, node-map generator, global dataset or unrelated infrastructure was introduced.
- [ ] Actual full-country acceptance is performed by the operator (or explicitly marked pending until data is downloaded and tested).
