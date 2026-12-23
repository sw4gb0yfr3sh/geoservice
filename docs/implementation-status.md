# Implementation status

## Prompt 20 · Client handoff and 0.5.0 release checks

The standalone handoff includes a complete style, a two-point invented Lisbon track, a field and symbol reference, and curl and Python requests. The example uses OSM alone. The style test extracts its YAML directly from the guide and validates the bytes with the same loader used for uploads. The Docker build includes the guide so the test also runs inside the GIS image. OpenAPI now names the custom style errors and identifies who can fix an incompatible contour interval. [Send a custom style](../geoservice_handoff_API_guide.md#send-a-custom-style)

| Check | Result |
| --- | --- |
| Full suite | `python -m pytest -q` in a fresh disposable Compose project with its own PostgreSQL volume, DATA_ROOT and internal network. **258 passed, zero skipped**, 173.46 s. |
| Fixture and portability | `bash tests/acceptance/fixture.sh` built a second disposable project, rendered all four presets in three formats, restarted both services, compared the catalog and exercised a preset edit. Its full pytest run had **258 passed, zero skipped**, 172.70 s. `python3 tests/portability.py` passed. |
| Normal installation | `docker compose up -d --no-deps --build --force-recreate --wait --wait-timeout 120 gis` deployed revision `33c3be0`. `bash tests/smoke.sh` passed. The database container ID and start time matched their pre-build values. Byte comparison of `GET /datasets` before and after the rebuild matched, including all 16 ready components across mainland Portugal, Montenegro, Czechia and Slovenia. |
| Public contract | The running `GET /openapi.json` reported 0.5.0. Compared the multipart field names, required fields, binary style part, exactly-one rule, four page override bounds, success headers, statuses and style error codes with both client documents. The normal Lisbon contour dataset reported `active.layers[0].base_interval_m = 20`. |
| Handoff requests | Ran all five Bash blocks and the Python block from the guide using its own `demo.gpx` and `custom.yaml`. Health, catalog and point lookup succeeded. Capture `a` matched at fraction 0.25 and `b` returned `no_match`. The street preset returned PDF and PNG. The curl and Python custom PNGs had identical pixels. The two custom map examples in `docs/api.md` also ran successfully and produced byte-identical SVGs with their 300 m padding override. |
| Custom exports | HTTP 200 in all three formats, `X-Map-Style: custom`, `route-custom.<format>`, EPSG:32629 and an empty warnings header. PNG **1,150,611 B**, SVG **864,111 B**, PDF **282,213 B**. Visually inspected the PNG and rasterizations of the SVG and PDF at the 1400 × 1000 design size. Each showed the plum route with a white casing, green start circle, square endpoint, street labels, 200 m scale and readable OSM/DGT credits. |
| Preset equivalence | For each of minimalist, topographic, street and monochrome, sent the same track and title twice. Changing only the installed file’s ID to `custom` and uploading it reproduced the preset PNG pixel for pixel in all four cases. |
| Failure and isolation checks | The disposable suite covered the §2 error table, terrain requirements, preset requests following valid and invalid uploads, the track endpoint’s one-file rule, and the other public routes. Prompt 19 also verified the Swagger forms and restored a 0.4.0 pack. |

To repeat the live handoff exercise, run the Bash blocks in guide order in a fresh scratch directory, copy the YAML block to `custom.yaml`, then save the Python block as `client.py` and run `python3 client.py` with HTTPX installed. The release check used the image’s HTTPX as a client. All AGENTS-v3 §6 items were verified.

## Prompt 19 · Request-local map styles (0.5.0)

`POST /maps/gpx` accepts exactly one style source. The four preset IDs select regular files from the configured styles directory. A `style_file` upload supplies a complete version 1 YAML document with `id: custom` and an independent 65,536-byte limit. Both sources use the same parser, schema, page override validation and QGIS worker. Uploaded YAML stays in memory. The worker receives the validated settings for that request in its temporary job directory. YAML errors identify a field or line in the client response, capped at 300 printable characters. A visible contour interval incompatible with the installed base returns 422 for an upload and 503 for a preset.

### Acceptance

- Run `bash tests/acceptance/fixture.sh` from the WSL checkout. This builds an independent Compose project, checks a synthetic installation over HTTP before and after restart, then runs `python -m pytest -q` with PostGIS and headless QGIS on its internal network. The final run completed in **177.16 seconds with 257 passed and zero skipped**. The pre- and post-restart HTTP checks and `python3 tests/portability.py` also passed.
- All four presets validated after changing only their ID. The uploaded street copy produced the same PNG pixels as the preset. The distinct custom style produced a 1200 × 900 map with a 3 mm magenta route and hidden buildings. Checks examined PNG pixels, SVG geometry and attribution, and rasterized PDF pixels. Tests also cover all four page overrides, multipart and YAML errors, missing terrain, incompatible contours, and an unaffected preset render after a custom request.
- Opened the disposable service's local `/docs` in Chromium on Windows and submitted both requests through **Try it out**. Selecting `street` returned `route-street.png`. Clearing the preset selector to `--` and choosing the YAML returned `route-custom.png`. Both returned HTTP 200, the expected PNG signature and their respective `X-Map-Style` values. The OpenAPI form supplies valid example dimensions. Clearing the four page overrides uses the style's own page.
- Verified and restored a retained **0.4.0** synthetic pack with **67 payload files, 889,612 bytes**. The second disposable Compose project used a fresh database and data root and mounted the old pack read-only at `/prior-pack`. The commands below ran inside its GIS container. After restarting the container, `python -m tests.acceptance.pack_probe` reproduced the archived pre-export catalog, reverse lookup and topographic PNG SHA-256 exactly (`cmp` on the JSON results).

```sh
python -m local_gis.cli pack verify /prior-pack
python -m local_gis.cli pack restore /prior-pack --dry-run
python -m local_gis.cli pack restore /prior-pack
```

All validation used synthetic data. The live country installation was outside this release check. Client documentation and handoff examples are scheduled for prompt 20.

## Prompt 18 · Calibration and Europe acceptance

The operator authorized Czechia and Slovenia alongside the existing mainland Portugal and Montenegro installation. The dated Geofabrik extracts (2026-12-22) shared OSM revision 13. Czechia published DEM/contours/hillshade revisions 14/15/16, Slovenia 17/18/19. Both pre-existing area inventory objects matched their pre-import snapshots in full, including ready revisions 1/9/10/11 and 5/6/7/8 respectively. The calibration used the 30 m grid and 20 m contours.

### Measured import

The first attempt verified both downloads and then refused publication. Prague's municipal and regional boundary is the **same** level-4 relation, 435514. Brno and both Slovenian probes had distinct level-8 municipal boundaries. A country-specific fallback now preserves Prague's original level in both roles. Retrying verified both cached PBFs in 2.81 s. The successful apply took 944.99 s with cached PBFs and uncached DEM inputs. Adding the first acquisition and subtracting repeat verification gives about **18 min 27 s** of productive cold work. The two measured apply attempts, including the rejected build, took **28 min 10 s** combined. Operator and diagnostic time between attempts is excluded.

| Stage | Czechia | Slovenia | Persistent addition / transient peak |
|---|---:|---:|---|
| OSM download, hash and provenance | 956,690,633 B / 116.59 s | 315,517,445 B / 47.69 s | 1.272 GB of retained PBFs |
| OSM merge, import, validation and overview indexes | 563.65 s shared | same revision | DB +6.757 GB final, +20.051 GB sampled peak. Merge scratch peaked at 1.277 GB |
| GLO-30 acquisition and verification | 25 tiles, 940,469,519 B / 86.14 s | 10 tiles, 421,939,456 B / 38.71 s | 1.362 GB of retained source COGs |
| DEM build | 115 cores / 68.97 s | 37 cores / 22.35 s | Raster growth 412.60 / 136.11 MB, also the sampled file peaks |
| Contour generation and indexing | 99.44 s | 48.46 s | DB +447.82 / +253.98 MB final, +450.34 / +253.98 MB peak. Separate scratch peaked at 7.32 / 22.36 MB |
| Hillshade build | 9.81 s | 3.03 s | Raster growth 112.67 / 40.93 MB, also the sampled file peaks |
| Complete terrain stage | 265.05 s | 113.01 s | Includes validation, publication and catalog work |

The probes sampled at stage boundaries and approximately every three seconds. File columns count allocated blocks, database measurements use `pg_database_size` and WAL is measured separately. Relative to the pre-download installation, combined DB, WAL and geographic files grew **11.122 GB final** and **22.920 GB at the largest simultaneous sample**. Cluster WAL peaked at 1.091 GB. The completed four-area DB was 10.935 GB. Peak combined worker and database cgroup usage was **10.940 GB including cache**, or **2.230 GB** counting anonymous memory, shared memory and kernel allocations. The selection ran with two import workers and 15.58 GiB of visible memory. Peaks between samples, host OS memory, Docker images and host VHDX allocation are outside these measurements. The final Slovenian contour stage briefly overlapped a read-only footprint calculation using temporary geometry in PostGIS.

### Portable pack and offline recovery

The sources-off four-area pack measured **6,900,274,792 bytes**, including 696 payload files and its manifest. The compressed PostgreSQL directory accounted for 5,078,079,647 bytes. Commit `9e30e99`, PostgreSQL 17.12, PostGIS 3.7.0 and schema `007_terrain_tiles.sql` are recorded in the manifest. Export to the configured exFAT directory took **453.65 s**, including checksum verification and final rename. Restore from the read-only pack into a fresh Linux database and data revision took **363.69 s**, including verification, migration checks, row counts, per-area lookups and activation. A separate verified dry run preceded that measurement. The timings cover all four areas and retained revision history.

First-time launcher setup created new credentials in a fresh local Git clone with its own project, volume and empty geographic root. The configured pack location listed the four-area pack as compatible. The empty project was then run on a Docker internal network without published ports. Both containers had exactly one network attachment. The complete HTTP catalog, four public point responses, exact and interpolated track results and eight rendered PNG digests were identical to the live baseline, both after restore and after a database/service restart. The previous database and root were retained and the disposable project was stopped. Repeat the HTTP checks with `docker compose exec -T gis python -m tests.acceptance.calibration` on an installation containing these areas. Add `--previews /data/exports/calibration` to retain the public maps.

| Real probe | Municipal level | DEM height | Route output |
|---|---:|---:|---|
| Lisboa | 7 | 69.43 m | EPSG:32629 |
| Podgorica | 6 | 45.51 m | EPSG:32634 |
| Praha | 4 | 219.70 m | EPSG:32633 |
| Ljubljana | 8 | 309.93 m | EPSG:32633 |

All country views used EPSG:3035. With `lang=sr`, both the point and track returned Главни град Подгорица. A separate disposable preset check using `field: name:sr` visibly rendered Жабљак, Никшић and Цетиње from the real Montenegro extract.

### Whole-Europe estimate

**Pending operator acceptance.** No continental PBF was downloaded. The dated PBF header measured 35,798,172,074 bytes. For the 49 mapped area IDs, 48 provider outlines intersected **10,950 unique projected cores** and **1,413 unique published source COGs** totalling **33,481,333,944 bytes**. These are provisional footprints including edge context and some water. Exact ISO-clipped masks and the installed base can reduce the work. Russia is outside this selection. The calculation uses decimal GB, a fresh install and one active generation. Both documented CLI dry runs completed. The terrain preflight printed all 49 areas, using 46 provisional outlines and three installed country masks. The separate Czech–Slovenian repeat plan found all 152 DEM, contour and hillshade keys reusable and zero additional source bytes.

| Component | Estimated final | Peak / allowance | Estimated elapsed |
|---|---:|---:|---:|
| OSM input and database | 35.8 GB source + 190.1 GB DB | 705.5 GB additional DB including margin, 137.4 GB flat nodes plus scratch | 1.28 h transfer + 4.41 h build |
| GLO-30 sources | 33.5 GB | Included in retained files | 0.85 h transfer |
| Projected DEM and overviews | 39.5 GB | Built one core at a time | 1.83 h |
| 20 m indexed contours | 50.6 GB | Per-core transient work also needs free space | 2.96 h |
| Hillshade and overviews | 11.1 GB | Built one core at a time | 0.26 h |
| **Live total** | **360.6 GB** | **878.9 GB additional working allowance** during OSM, plus existing revisions, reserve and host overhead | **9.45 h build + 2.14 h transfer**, about **11.6 h** |
| Separate sources-off pack | **162 GB** on the pack disk | For a recovery drill allow approximately **291 GB** for another database and derived files, plus restore/index working space | **3.0 h export, 2.4 h restore** |
| WSL memory | **32 GiB visible recommended as a starting point** | Allow room for Windows and Docker in addition | Two-worker calibration. Continental throughput unverified |

The pack estimate applies the observed 0.464 compressed-dump/database ratio to the projected OSM and contour DB bytes, then adds derived raster bytes at their existing compression. Export and restore times scale from the four-area exFAT pack by that projected size. This assumes one ready generation and comparable storage throughput.

OSM scales by 28.14× compressed input. The planner uses 5.31 bytes final DB per PBF byte and 15.76 bytes sampled peak per PBF byte, then adds a 25% peak margin and 256 MiB allowance. Terrain scales the measured product totals by 10,950 / 152 cores. The chooser uses the provisional per-extract counts when available. Transfer time scales by bytes at the observed throughputs. Mountains, urban density, hardware, provider throughput, index builds and old revisions affect these numbers. The continental flat-node path changes the balance between RAM, disk cache and database I/O. The 32 GiB recommendation leaves room above the measured 10.2 GiB cache-inclusive country peak. It is an engineering allowance, not a measured continental minimum. Inspect the physical disks behind both virtual filesystems. [Whole-Europe procedure and exact commands](maintenance.md#whole-europe-import) · [osm2pgsql memory and flat nodes](https://osm2pgsql.org/doc/manual.html)

### Release verification

On final implementation commit `15694ec`, `bash tests/acceptance/fixture.sh` passed **237 tests, zero skipped**, in 156.62 s of pytest time. The release also rendered all four fixture styles in PNG, SVG and PDF before and after restart. An earlier run exposed a drawing-order dependency on optional OSM identity columns. The final renderer sorts its bounded results by rendered category, caption and geometry, which also works with minimal layers. The final CLI accepts `europe` for terrain planning as well as OSM planning. With the final image on both the live service and the recovered pair, all four real areas again matched byte for byte before and after restart. The separate `PACK_TEST_DB_IMAGE=postgis/postgis:18-3.7 bash tests/acceptance/pack.sh` drill reproduced its PostgreSQL 17 fixture catalog, lookup and PNG on PostgreSQL 18. The live smoke test and tracked-file portability scan passed.

### V2 requirement review

| Requirement | Evidence and scope |
|---|---|
| §§1–3. Existing data, region catalog and acquisition | Upgrade-on-copy and legacy alias tests in Prompt 11. The calibration preserved both existing real inventories, published both new countries in one deduplicated revision, and rejected the faulty city mapping before publication. Geofabrik index, dated checksums, ISO masks and generic raw administrative levels are covered by the selection suite. Only four real areas have been exercised end to end. |
| §4. Terrain and cartography | Prompt 14 fixtures cover all three latitude bands, source absence versus nodata, contour ownership, hillshade boundaries and metric scale. Prompt 15 exercised Greek and Cyrillic labels in PNG, SVG and PDF and all four distinct presets. This run checked UTM zones 29N, 33N and 34N and country overviews in EPSG:3035. The Czech overview showed legible České Budějovice and Ústí nad Labem. The Ljubljana route, markers, 500 m bar and attribution were visible despite dense city-centre POIs. Montenegro's Cyrillic title rendered correctly. |
| §5. Storage | Host report checks live filesystems and configured pack locations. The release includes the previously tested disposable WSL compaction drill. This calibration measured logical database and allocated geographic storage. |
| §6. Packs | Prompt 16 covered checksums, interrupted export, incompatible targets, schema-forward migration and PostgreSQL 17 → 18 / PostGIS 3.7 recovery. The calibration export is a sources-off recovery point for the complete four-area installation, including retained ready history. |
| §§7–8. Planning and launcher | New-country plans use provisional provider masks before OSM and exact masks afterwards. The planner identifies matching core and settings keys. Apply verifies the cached rasters. The sizing snapshot includes deduplicated continental inputs. Prompt 17 verified the Windows PowerShell menus, safe settings edits, detached imports surviving launcher exit and first-time restore. |
| §9. Outstanding real-data coverage | Whole-Europe acquisition, continental performance, real Norway above 60°N and real Greek-area acceptance remain pending operator authorization. Northern and Greek fixtures do not establish national readiness. A new Windows OS installation, sudden power loss, a newer PostGIS major and different host hardware were outside the calibration drill. The external filesystem exercised here was exFAT. |

## Prompt 17 · Windows launcher

The standard-library launcher offers grouped country selection, a confirmed detached import, progress reconnection, four pack operations and validated pack-location editing. First-time setup can restore a completed pack or continue with a country import. The chooser has 52 entries, including the mainland Portugal subarea and the continental extract. Its 2026-12-23 PBF sizes came from HEAD requests to the URLs in Geofabrik’s machine-readable index. Country estimates use provider extract area and the measured mainland build. An OSM dry run rechecks the actual selection, caches and available storage before bulk acquisition. [Windows commands and planning assumptions](../README.md#start-from-windows)

| Operator exercise | Observed result |
|---|---|
| Scripted Windows PowerShell menu against a new disposable WSL checkout, DB volume and geographic root | Setup created the operator files and restored the 372,182,298-byte Montenegro pack. Menu actions selected Montenegro, saved a named external location as default, exported a 372,182,148-byte pack without raw sources, listed compatible packs, verified all 88 input payloads, and reported exFAT free space. Cancelling a second activation retained the selected installation. |
| Windows launcher process terminated during import, then a fresh Windows process ran `import-progress` | Compose job `8a6907e245da` survived and exited 0. The initially empty disposable database published Montenegro OSM 1, DEM 2, contours 3 and hillshade 4. The worker verified the cached 34,874,780-byte PBF and seven GLO-30 tiles (265,595,695 bytes), processed 30 terrain cores and printed all four ready statuses. |
| Configuration and safety | Settings edits kept the original comments on unrelated fields, left a unique backup and remained visible through the running read-only bind. Restore required typing `RESTORE`. Service-control actions refused to interrupt active work with `--yes` alone. |

On implementation commit `4180852`, the complete offline fixture suite passed all 236 tests, zero skipped, in 148.39 s of pytest time. This included actual PostGIS, GDAL, QGIS exports and restart checks. All 60 launcher tests also passed independently. The rebuilt live service passed its smoke checks with mainland Portugal and Montenegro ready. The final compact preflight on Windows reported the remaining OSM download, peak additional database bytes, work space, build time and free space. Declining it started no new job. Reconnecting displayed the previous job’s four ready revisions.

The retained Windows menu pack is `geoservice-20261223T172918Z-7b59e33c` in the operator’s exFAT test directory. An earlier drill wrapper misquoted its export directory. The misplaced directory was moved inside the authorized test directory and Windows confirmed it there. The final PowerShell drill checked the destination against the pack’s parent before writing.

To repeat the scripted menu check, prepare a separate checkout with a unique Compose project and unused API port, an empty geographic root, no private environment file, and a `.launcher-drill` marker. From PowerShell run `tests/acceptance/launcher_windows.ps1 -Launcher $Launcher -Pack $Pack -ExportDirectory $ExportDirectory`. Supply the disposable launcher's UNC path, a verified Montenegro pack, and a new subdirectory of its parent. Setup builds the image. OSM planning reads provider metadata. For a live detachment check, initiate the import there, close the launcher during progress and run `import-progress` in a new PowerShell. A stopped worker is recoverable by rerunning the import plan. The OSM stage can select a newer provider release if its preceding revision was already published. A whole-Europe import and a host power-loss drill were outside this run.

## Prompt 16 · Portable data packs

`pack export`, `verify`, `list` and `restore [--dry-run]` use a format 1 manifest and a parallel, compressed PostgreSQL directory dump. A completed export contains the hashes and byte lengths of all payload files. The portable copy contains source data only when requested. A restore validates the new database and geographic root before activating both through a single selector. The previous database and files remain available. The [maintenance guide](maintenance.md#backup-and-restore-drill) covers external mounts, recovery after reinstall, rollback, and the original CLI spellings.

**Real exFAT drill, 2026-12-23.** The calibration installation used Montenegro’s real OSM, DEM, 20 m contours and hillshade. Mainland Portugal was registered with no published revisions in this isolated installation. All external writes went inside the authorized test directory. Windows identified the volume as exFAT. Both the source and recovery services used Linux storage for the live database and geographic root. The pack omitted raw sources.

| Final pack from commit `828d0fe` | Measured result |
|---|---:|
| `geoservice-20261223T164556Z-a17f5ec5` | 372,182,298 bytes, 88 payload files plus manifest |
| Export, including verification and rename on exFAT | 33.922 s |
| Restore from read-only exFAT, including validation and activation | 22.289 s |
| Podgorica elevation before and after | 45.51 m |

The complete catalog and point response matched. The topographic PNG SHA-256 matched byte for byte (`31fce4118b4241d4c87d5d5e88cd397a4a6c5795453a68db54d29bf25fd965d3`). A prior successful restore into the empty recovery project took 23.188 s. The final restore ran alongside that revision and retained it. The external test folder also retains the earlier verified pack and a diagnostic `.partial` directory from the first trial, which exposed an unused topology extension dependency. The exporter now omits that extension from the service dump. Pack listing skips the partial directory.

**Recovery checks.** The full offline suite passed all 220 tests in 151.16 s of pytest time. It covered a damaged dump file, interruption before publication, refusal of an incompatible PostgreSQL major, raw-source inclusion, and restoring an actual migration-006 database through migration 007. The fixture restore into a separate Compose project also exercised PostgreSQL 17 → 18 with PostGIS 3.7, restarted the restored API, and compared its complete catalog, point response and rendered topographic PNG with the originals. The operator’s running service passed its smoke checks with mainland Portugal and Montenegro ready.

**Historical Europe estimate, superseded by Prompt 18.** The Prompt 13 provider sizes give a Europe-to-Montenegro PBF ratio of 1,026. Multiplying the measured 372 MB pack and first drill times (34.87 s export, 23.19 s restore) by that ratio gives approximately 382 GB, 10 hours to export and 6.6 hours to restore. This extrapolation assumes the same compression, terrain-to-vector ratio, revision history and throughput. Land area, contour density and retained revisions vary independently of PBF size. Run the export’s free-space check on the assembled installation for its actual requirement. Whole-Europe transfer, physical NTFS media and a change of PostGIS major remain unmeasured.

## Prompt 15 · European labels, administrative meanings and country maps

The deployed API 0.4.0 accepts `extent=country` on `POST /maps/gpx`. It fits the installed area and the route in EPSG:3035. Local route maps retain their UTM default. Country views and route views at 1:250,000 or smaller scales read the indexed overview layers. The fitted frame limit is 4,500 km per axis. The ordinary route span limit remains 900 km. Mainland Portugal’s OSM revision 1 gained the overview tables from its local data. The same operation completed on the retained upgrade-drill copy. Montenegro reused the overview tables already present in revision 5.

| Live check, 2026-12-23 | Mainland Portugal | Montenegro |
|---|---|---|
| Point and exact timestamp match | Lisboa, municipality level 7 | Glavni grad Podgorica, municipality level 6 |
| Suggested province/state | Lisboa (district) | null |
| Street country PNG | 311,541 bytes in 2.77 s | 244,160 bytes in 1.98 s |

The live probes matched every field of the direct enrichment and timestamp result. The public OpenAPI included the extent selector and detail header. Visual inspection covered both street maps and all four Montenegro styles. The minimalist route has a red stroke, street has a blue route and road hierarchy, topographic has serif labels and relief clipped to the coverage, and monochrome uses a dashed route with a white casing. The topographic export took 2.58 s and occupied 554,460 bytes. Offshore nodata stays transparent. At overview scale the service reports suppression of detailed contours in the warning header.

Reproduce the live checks on an installation with these two areas using `docker compose exec -T gis python -m tests.acceptance.europe_maps`. The probes use public coordinates and write PNG exports under `DATA_ROOT/exports/prompt15/`. The final offline run of `bash tests/acceptance/fixture.sh` passed all 219 pytest tests in 147.53 s and verified the four styles in three formats before and after a database/service restart. The live smoke checks also passed. Its multilingual check compares glyph ink in decoded PNG, SVG and PDF exports, checks the SVG captions and checks native DejaVu glyph outlines. Adjacent synthetic areas exercise Greek and Bulgarian mappings, a coincident settlement node, and the generic raw-level fallback. The other curated country configurations have documented mappings and do not have live acceptance observations here. [API and country notes](api.md#get-reverse-geocode) · [Preset languages and overview behavior](map-styles.md#label-languages-and-fonts)

## Prompt 14 · European tiled terrain and map projections

On 2026-12-22 both installed areas published a 30 m EPSG:3035 DEM, 20 m contours and metric hillshade. Mainland Portugal retained OSM revision 1 and published terrain revisions 9/10/11 (DEM/contours/hillshade). Montenegro retained OSM revision 5 and published 6/7/8. The original mainland terrain revisions 2/3/4, TIFFs and contour table remain available in history. New revision views reference shared contour fragments and new area VRTs reference shared raster tiles.

| Live measurement | Mainland Portugal | Montenegro |
|---|---:|---:|
| Source COGs including edge context | 22 | 7 |
| Source bytes | 779,467,024 | 265,595,695 |
| Projected 1024 × 1024 cores | 133 | 30 |
| Unlisted source cells in buffered envelopes | 4 | 1 |
| DEM TIFFs plus area VRT, bytes | 430,145,250 | 90,471,110 |
| Hillshade TIFFs plus area VRT, bytes | 115,982,987 | 30,131,060 |
| Contour fragments | 257,667 | 86,134 |
| Increase in PostgreSQL terrain table/index bytes | 454,131,712 | 214,360,064 |
| Source acquisition and verification | 17.27 s | 26.05 s |
| Live terrain build and atomic publication from cached COGs | 180.56 s | 53.77 s |
| Verified repeat with unchanged revision IDs | 2.79 s | 1.04 s |

Acquisition reused the 19 original mainland COGs and fetched three additional source cells. Montenegro fetched all seven. The raster figures are logical file sizes including overviews. The database delta excludes WAL. The input envelopes include margin outside the country. Absent cells are listed explicitly in the revision source and plan. Measurements apply to these builds on this host.

**Migration drill.** A separate database cloned from the existing installation and a separate geographic root exercised the migration before live publication. The copied Montenegro build took 53.21 s and mainland build took 179.42 s with verified inputs. Regenerating from original source samples avoided a second interpolation of the V1 mosaic. The live checks confirmed the three superseded mainland revisions still had state `ready` after cutover, with `published=false`. The drill database `p14_upgrade_drill` and ignored `outputs/p14-upgrade/` root were retained separately. The drill database measured 3,435,607,731 bytes. Original inputs in that root are hard-linked.

**Real lookups and inspection.** Lisbon returned 69.43 m, Porto 83.84 m and the Serra da Estrela probe 1949.87 m (previous grid 69.55, 82.55, 1945.75 m respectively). Podgorica returned 45.51 m and Nikšić 635.17 m. Regeneration changes the nearest 30 m pixel, particularly on slopes. The inspected 1800 × 1260 topographic PNGs under `DATA_ROOT/exports/prompt14/` used synthetic short routes over real geography. Lisbon used EPSG:32629 and Podgorica EPSG:32634. Both showed the route, endpoints, scale bar, attribution and relief without a visible tile seam. Dense city-centre POI labels compete with terrain detail. After recreating the service, both areas rendered topographic maps in their local UTM CRS and in EPSG:3035. The final two-area selection reused the published revisions in 3.63 s.

**Offline acceptance.** `bash tests/acceptance/fixture.sh` completed on a fresh internal-only Compose network. All **217 tests passed, zero skipped**, in 131.96 s of pytest time. Cropped source fixtures at 39.5°, 55.5° and 64.5°N used their respective 1, 1.5 and 2 arcsecond longitude grids. Tiled hillshade pixels and rendered topographic PNGs matched a continuous-mosaic reference exactly. Summed contour length matched the dissolved geometry length, and the SVG scale bars matched ellipsoidal ground distance within 0.2%. Tests distinguished valid zero, nodata and an absent provider cell, reused tiles across area owners, and injected a hillshade failure before cutover to verify the previous three revisions stayed usable. The drill also exercised backup/restore, service restart and all four presets in PNG, SVG and PDF. `bash tests/smoke.sh` passed against the live service on migration 007.

**Reproduce.** The offline plan and explicit acquisition commands are in the [README](../README.md#import-mainland-elevation-and-contours). The [data source guide](data-sources.md#copernicus-glo-30) records the verified 26,450-cell provider index, its checksums and the latitude bands. The [architecture](architecture.md#terrain-grid-and-map-projections) describes projected tile ownership, halo clipping and scale calibration. Whole-country framing and generalized-layer selection are scoped to Prompt 15.

## Prompt 13 · European OSM selections

**Live acceptance, 2026-12-22.** The authorized Montenegro import published OSM revision 5 alongside the existing mainland Portugal installation. Its dated 2026-12-21 extract was 34,874,780 bytes and matched Geofabrik's published MD5 `7fc299a31625e28c18a3267ac61deaeb`. Download, import, validation and publication took 67.82 seconds end to end. The published OSM tables including indexes and TOAST occupied 193,060,864 bytes at the final live check, against the planner's estimate of 176,001,543 bytes. The plan's 17-second build estimate excludes acquisition. The observed Portugal calibration was 2,177,187,840 table bytes from 431,410,688 PBF bytes (5.05×), with 205.165 seconds recorded for the import attempt.

| Live check | Result |
|---|---|
| Podgorica (42.44, 19.26) | Auto-selected `europe/me`, country Crna Gora, municipality Glavni grad Podgorica |
| Nikšić (42.77, 18.95) | Auto-selected `europe/me`, country Crna Gora, municipality Opština Nikšić |
| Montenegro inventory | 352 administrative features, 6,683 places, 18,879 POIs, 87,968 roads, 240,895 buildings, 7,323 water and 47,736 land-cover features |
| Generalized layers | 1 country, 263 coastline features, 6,440 major roads, 1,194 major water features and 56 major places |
| Terrain | Montenegro elevation reported `not_imported` at both samples. Country terrain and rendering remain later V2 work. |
| Portugal continuity | The saved mainland inventory and the Lisbon and Porto lookup responses matched before and after the migration and Montenegro publication. Ready revisions remained OSM 1, DEM 2, contours 3 and hillshade 4. |
| Explicit freshness check | Montenegro OSM returned `current` against provider metadata on the day of verification. |

**Historical whole-Europe preflight, superseded by Prompt 18.** The live metadata-only dry run mapped 49 areas to a single dated Europe PBF of 35,792,796,920 bytes. Estimates were 180,634,472,862 bytes for the final tables, 542,171,854,042 bytes of additional peak DB space, and 137,573,171,200 bytes of work space including a 128 GiB flat-nodes allowance. Estimated build time was 17,022 seconds excluding download. The guest free-space checks passed and the planner warned about visible RAM. No continental PBF was downloaded. Continental build time, usable coverage and peak disk consumption remain unverified. Inspect the host backing disks as well as the guest preflight before authorizing a large import.

**Reproduce from WSL.** The first command only reads metadata. The second explicitly authorizes a Montenegro acquisition or verified reuse. The check-updates command reads provider metadata. Ordinary API lookups use local data.

```bash
docker compose exec -T gis python -m local_gis.cli datasets osm-selection europe --dry-run
docker compose exec -T gis python -m local_gis.cli datasets osm-selection europe/me --apply
docker compose exec -T gis python -m local_gis.cli datasets status europe/me
docker compose exec -T gis python -m local_gis.cli datasets check-updates europe/me
curl -fsS 'http://127.0.0.1:8000/reverse-geocode?lat=42.77&lon=18.95'
```

**Isolated verification.** `bash tests/acceptance/fixture.sh` completed on an internal Docker network with real osmium, osm2pgsql, PostGIS and headless QGIS. All 210 pytest tests passed in 81.99 seconds. The suite exercised overlapping PBFs with a shared road, union coverage, per-area lookups, a failed refresh preserving the previous revision, flat-nodes import on tiny IDs, backup/restore, all four render styles in PNG/SVG/PDF and restart persistence. The provider tests simulated interrupted Range transfers, moving-mirror snapshot selection and space refusal. After adding a combined-space check for shared filesystems, the five provider and planning tests passed again with container networking disabled. See the [operator selection and recovery procedures](data-sources.md#european-osm-selections).

## Prompt 12 · Operator storage

Run `python geoservice.py storage` in Windows or `python3 geoservice.py storage --json` in the WSL checkout. The container command is `docker compose exec -T gis python -m local_gis.cli storage report --json`. All three read the operator settings. The host launcher can also inspect Windows disks, the active DB volume and external pack locations. See the [commented defaults](../geoservice.example.yaml) and [maintenance procedures](maintenance.md#operator-storage).

**Live installation, 2026-12-22 (local time).** A read-only baseline showed four ready mainland Portugal components. After the disposable storage checks, the launcher recreated the live containers on their existing mounts. Health returned ready and the published IDs remained OSM 1, DEM 2, contours 3 and hillshade 4. Windows Python, WSL Python and the direct CLI agreed on file and table sizes. Both registered WSL and Docker Desktop VHDX locations were detected without elevation. Private paths are omitted here.

| Live measurement | Bytes |
|---|---:|
| PostgreSQL database | 2,569,434,803 |
| OSM tables including indexes and TOAST | 2,177,187,840 |
| Terrain tables including indexes and TOAST | 373,874,688 |
| Catalog tables | 475,136 |
| DATA_ROOT source files | 1,080,872,960 |
| DATA_ROOT derived rasters | 454,463,488 |
| DATA_ROOT work / other allocated files | 0 / 28,672 |
| DATA_ROOT ext4 free at check | 1,021,568,786,432 |
| Database ext4 volume free at check | 1,014,220,025,856 |

A separate `psql` query of `pg_database_size(current_database())` matched the database total. A device/inode-deduplicated count of allocated blocks from `find /data -xdev -type f` matched the sum of all file groups. Free space is the guest filesystem's available capacity at that instant. The default pack directory was creatable. A real exFAT drive was available to the pack probe and refused by the live-storage guard.

**Isolated verification.** `bash tests/acceptance/fixture.sh` passed with a fresh project on the checkout filesystem, an internal Docker network, four synthetic published components, JSON storage assertions, all four render styles in PNG/SVG/PDF before and after restart, and **200 pytest tests passed in 77.77 seconds**. The fixture identified the physical OSM revision schemas used for table accounting and caught a test directory on volatile tmpfs. The final drill uses durable Linux storage. `python3 tests/portability.py` checks the Git index for host paths and workstation identifiers. CI runs it outside the service container. The private config is ignored by Git.

**Windows maintenance verification.** The installed WSL help and Microsoft's command definitions list the documented move and compact options. A tiny disposable WSL2 distribution created its 79,691,776-byte ext4 VHDX on exFAT and executed a guest binary. A separate disposable distribution on a Windows temporary volume was terminated and compacted after deleting a 16 MiB test file. Its disk shrank from 113,246,208 to 63,963,136 bytes and booted afterward. Both disposable distributions were unregistered. Production disk relocation was verified against Microsoft and Docker documentation only. Docker Desktop production operation on exFAT and the elevated DiskPart fallback were not exercised. Use NTFS for the documented production move.

## Prompt 11 · Region model

### Portugal-specific assumption audit (V1 baseline)

Searched `src config migrations styles tests geoservice.py` for `portugal|mainland|3763|name:pt|\bPT\b` case-insensitively. Line numbers refer to commit `b83f198`. The launcher reads area IDs from the catalog and has no literal match. Historical SQL has no literal matches; migration 002 already keys regions and datasets by region but assigns each revision to one owner.

| File and matching lines | Disposition |
| --- | --- |
| `config/osm-flex.lua` (41, 48, 61) | Accept any localized source name on future imports. Preserve original administrative levels. |
| `config/regions/portugal-mainland.geojson` (1) | Preserve the checksummed CAOP subarea and its provenance. |
| `config/regions/portugal-mainland.yaml` (1, 2, 3, 7, 12) | Preserve the checksummed CAOP subarea and its provenance. |
| `src/local_gis/api/__init__.py` (161, 169, 174) | Use catalogued coverage, per-area defaults and source admin semantics. |
| `src/local_gis/api/maps.py` (113) | Centralize projected CRS. Keep renderer mainland-scoped through prompt 11; generalize map coverage and language in prompt 14. |
| `src/local_gis/cli.py` (85) | Separate area identifiers, legacy provider/storage paths and per-area catalog semantics. |
| `src/local_gis/datasets/contours.py` (14, 36, 71) | Centralize metric CRS, preserve existing PT products. Multi-area terrain ingestion is deferred. |
| `src/local_gis/datasets/glo30.py` (67) | Scope existing import to mainland. Replace provider selection in the subsequent importer prompts. |
| `src/local_gis/datasets/models.py` (7, 28, 36, 83) | Separate area identifiers, legacy provider/storage paths and per-area catalog semantics. |
| `src/local_gis/datasets/osm.py` (67) | Separate area identifiers, legacy provider/storage paths and per-area catalog semantics. |
| `src/local_gis/datasets/osm_layers.py` (74, 91) | Use configured validation places and the shared projection policy; retain V1 importer scope. |
| `src/local_gis/datasets/osm_source.py` (18, 19, 46, 67, 81, 84) | Scope existing import to mainland. Replace provider selection in the subsequent importer prompts. |
| `src/local_gis/datasets/raster.py` (20, 59, 73, 74, 101, 125, 157) | Centralize metric CRS, preserve existing PT products. Multi-area terrain ingestion is deferred. |
| `src/local_gis/datasets/region.py` (1, 19, 36, 43) | Separate area identifiers, legacy provider/storage paths and per-area catalog semantics. |
| `src/local_gis/datasets/terrain.py` (71) | Centralize metric CRS, preserve existing PT products. Multi-area terrain ingestion is deferred. |
| `src/local_gis/enrichment/models.py` (17) | Use catalogued coverage, per-area defaults and source admin semantics. |
| `src/local_gis/enrichment/point.py` (35, 43, 50, 115) | Use catalogued coverage, per-area defaults and source admin semantics. |
| `src/local_gis/enrichment/track.py` (33) | Use catalogued coverage, per-area defaults and source admin semantics. |
| `src/local_gis/maps/layers.py` (30, 85, 91, 120) | Centralize projected CRS. Keep renderer mainland-scoped through prompt 11; generalize map coverage and language in prompt 14. |
| `src/local_gis/maps/page.py` (22, 246, 250, 252) | Mainland extent limit belongs to prompt 14. The other hits are a painter point variable, independent of country. |
| `src/local_gis/maps/schema.py` (108) | Retain V1 preset/tag compatibility. Extend renderer label selection and styles in prompt 14. |
| `src/local_gis/maps/worker.py` (47, 60, 66, 69) | Centralize projected CRS. Keep renderer mainland-scoped through prompt 11; generalize map coverage and language in prompt 14. |
| `styles/minimalist.yaml` (19, 23, 35, 39, 40) | Retain V1 preset/tag compatibility. Extend renderer label selection and styles in prompt 14. |
| `styles/monochrome.yaml` (19, 23, 35, 39, 40) | Retain V1 preset/tag compatibility. Extend renderer label selection and styles in prompt 14. |
| `styles/street.yaml` (19, 23, 35, 39, 40) | Retain V1 preset/tag compatibility. Extend renderer label selection and styles in prompt 14. |
| `styles/topographic.yaml` (19, 23, 35, 39, 40) | Retain V1 preset/tag compatibility. Extend renderer label selection and styles in prompt 14. |
| `tests/acceptance/check_service.py` (17, 19, 26, 30, 52, 59, 63, 66, 95, 121, 132, 134, 140, 141, 146) | Keep as PT compatibility and fixture coverage; extend with adjacent areas. |
| `tests/integration/check_map_symbols.py` (23) | Keep as PT compatibility and fixture coverage; extend with adjacent areas. |
| `tests/integration/test_maps.py` (46, 89, 120, 130, 134, 135) | Keep as PT compatibility and fixture coverage; extend with adjacent areas. |
| `tests/integration/test_operations.py` (29, 70, 90) | Keep as PT compatibility and fixture coverage; extend with adjacent areas. |
| `tests/integration/test_osm.py` (21, 160) | Keep as PT compatibility and fixture coverage; extend with adjacent areas. |
| `tests/integration/test_reverse.py` (43, 59, 80, 88) | Keep as PT compatibility and fixture coverage; extend with adjacent areas. |
| `tests/integration/test_terrain.py` (38, 81, 98, 99, 117) | Keep as PT compatibility and fixture coverage; extend with adjacent areas. |
| `tests/integration/test_track.py` (36) | Keep as PT compatibility and fixture coverage; extend with adjacent areas. |
| `tests/smoke.sh` (28) | Keep as PT compatibility and fixture coverage; extend with adjacent areas. |
| `tests/unit/test_catalog.py` (47, 49) | Keep as PT compatibility and fixture coverage; extend with adjacent areas. |
| `tests/unit/test_launcher.py` (16) | Keep as PT compatibility and fixture coverage; extend with adjacent areas. |
| `tests/unit/test_osm_source.py` (14, 23, 104, 109) | Keep as PT compatibility and fixture coverage; extend with adjacent areas. |

Indirect dependencies also needed review. The V1 publisher and CLI assumed one region; the catalog, health and point reader used the first region. Freshness, storage, backup, the terrain planner and map worker implicitly treated that region as both area and file owner. The pinned GLO-30 manifest contains 19 mainland tiles even though the file has no literal ID. The V1 OSM importer still selects a fixed extraction window and provider. Those inputs stay PT-only until their importer prompts. The optional online check still checks only the existing mainland provider.

### Decisions and verification

- Preserved the open V1 launcher at `4ffe92e` after 36 launcher tests passed in the cached GIS image with networking disabled. Committed the supplied V2 requirements separately at `b83f198`.
- Verified the 14 country IDs against Geofabrik’s geometry-free feature index and checked each administrative mapping against the OSM wiki table (page revision 3109234, transcluded table revision 3125069). Each country config cites that table. The `xk` assignment is explicit for the provider's Kosovo extract, which omits ISO metadata. The extraction outlines can extend outside an area's supported coverage. See [source index](https://download.geofabrik.de/index-v1-nogeom.json), [provider description](https://download.geofabrik.de/technical.html) and [OSM table revision](https://wiki.openstreetmap.org/w/index.php?oldid=3125069).
- Registered coverage and country policy are independent. Migration 005 upgrades the existing catalog in place, associates each existing revision with its canonical area and supports one shared revision across registered areas. The V1 raster tree, source files, stable SQL views and revision IDs survive the migration. Publication keeps previous ready versions through failures. The new `revision_coverage` view exposes the union. One function supplies the existing mainland metric SRID. [Architecture](architecture.md#installed-areas-and-shared-revisions)
- The five routes remain. API 0.3.0 adds raw administrative levels, revision membership and per-area readiness. An explicit V1 region still selects the mainland mask. Point and batch lookup resolve area and language within a single snapshot. The import CLI and map renderer continue to serve mainland Portugal. Working data for the other 13 countries has not been acquired or validated. Shipped definitions and known locations alone establish no geographic readiness. [Point lookup and borders](api.md#get-reverse-geocode) · [Client handoff](../geoservice_handoff_API_guide.md)
- To repeat the isolated suite from WSL, run `bash tests/acceptance/fixture.sh`. The migration-specific tests run with `python -m pytest -q tests/integration/test_areas.py tests/unit/test_areas.py` inside the test GIS container. They include a V1-schema PostgreSQL template copy, disjoint and shared-edge lookups across two invented countries, language fallback, preservation of Greek names, generic raw levels, shared publication, coverage union and failed refresh.

### Observed migration results · 2026-12-22

| Target | Before | After |
| --- | --- | --- |
| Offline V1 → V2 Compose drill | Built `4ffe92e` with the original four migrations, imported a fictional town, two synthetic TIFFs, contours and hillshade, then created a V1 backup. | Switched the GIS image on the same disposable database and mount. All four ready revisions (1, 2, 3, 4), source hashes, relative storage and both reference lookups matched. Restored the original V1 bundle into a second fresh database and directory and verified its migrated inventory. |
| Automated suite | The 178 previous tests passed on an isolated fresh installation. The same fixture produced the 12 style/format combinations before and after restart. | Final full suite on the upgraded test installation: **193 passed, zero skipped, in 80.68 s**. This includes the fresh V1 template-copy upgrade and adjacent-country regression tests. |
| Existing operator Compose project | Schema `004_terrain.sql`, area `europe/portugal/mainland`, four ready components. Local reference lookups returned Lisboa **69.55310821533203 m** and Porto **92.98050689697266 m**. Publication, backup and freshness locks were idle. | Recreated GIS with `docker compose up -d --no-build --wait --wait-timeout 120 gis`. The database container and volume stayed in place. Schema `005_areas.sql`, area `europe/pt/mainland`. OSM **1**, DEM **2**, contours **3**, hillshade **4** remained ready with the same source hashes. Existing hierarchy, nearby features, warnings, metadata, heights and provenance for both points matched the before snapshot. |
| Live API | Captured both V1 lookups using the legacy alias. | Automatic selection, canonical ID and legacy alias gave identical responses for both cities. OpenAPI reported 0.3.0 with five operations. `bash tests/smoke.sh` passed and health reported zero degraded components. No geography was downloaded or reimported. |

From WSL, inspect the upgraded service with `docker compose exec -T gis python -m local_gis.cli datasets status europe/pt/mainland` and `curl -fsS 'http://127.0.0.1:8000/reverse-geocode?lat=38.72&lon=-9.14'`. The stored raster paths continue to use `global/europe/portugal/mainland/`. The live probes cover two cities. Real non-Portuguese boundaries, names, imports, map projections and terrain remain for later prompts and operator acceptance.

## Windows launcher · 2026-12-21

[`geoservice.py`](../geoservice.py) is a standard-library menu around Docker Compose and the existing CLI. It adds no backend logic, import or restore entry, or automatic start. `compose.yaml` is unchanged. The image now also copies `geoservice.py`, and pytest adds the checkout root to its path, so the container suite covers the launcher.

- **Suite:** 178 passed on a fresh disposable installation, run as three parallel parts. 36 of these are launcher tests for path detection, command building, status parsing, `.env` protection and the running-import guard.
- **From Windows PowerShell through `\\wsl.localhost`:** start, stop, restart, rebuild, status, logs, docs, dataset status, update check, style validation and smoke test ran against the working service. All four datasets stayed usable. Unknown distro and project paths gave clear errors.
- **Interactive menu:** driven with scripted keys in a real console. Ctrl+C in the logs returned to the menu, and a process that looked like an import blocked Stop by default. The first run showed that an interrupted `wsl.exe` leaves the console in raw mode, where Enter stops working. The launcher now sets the input mode before every prompt. The rerun passed in the same affected tab.
- **First-time setup:** passed in a separate checkout with its own project name, port and data folder. The password did not appear in the output, `.env` had mode 600, a second setup kept it, and a missing `.env` beside an existing volume was refused.
- **Not tested:** a real Docker Desktop start from the launcher. The outage was simulated with an unreachable `DOCKER_HOST`. Docker Engine without Docker Desktop and the older Windows console window were not tried either.

## Independent client handoff · 2026-12-21

The [standalone API guide](../geoservice_handoff_API_guide.md) includes a synthetic GPX, curl calls for all five routes and a Python client for timestamp enrichment and map export. All four shell examples and the Python example ran against the local service. The batch returned the expected interpolated and unmatched items, and the renderer returned a PDF and a PNG. The route and request field lists matched deployed OpenAPI. The Madeira exclusion, invalid-coordinate error and wrong-content-type errors also passed. This documentation change required no service or data changes.

## V1 release handoff

**2026-12-21 · Prompt 10.** All five public routes passed on a fresh synthetic installation using release code `e0f5f26`. The working installation has real mainland OSM revision 1. **Nationwide DEM, contour and hillshade acceptance is pending.** Basic OSM readiness alone does not establish topographic readiness. Earlier entries below describe what existed at each stage.

| Release check | Verification outcome |
| --- | --- |
| Clean checkout and migrations | Cloned the committed tree with no private environment, geography or volume. The fixture built with cached Docker dependencies, applied migrations through `004_terrain.sql` and returned healthy with all four components absent. PostgreSQL 17.12 and PostGIS 3.7.0 served the fixture on an internal-only Compose network. |
| Real import and five API routes | Passed. Osmium, osm2pgsql, GDAL and PostGIS published synthetic OSM, two elevation tiles, 20 m contours and hillshade. Inventory and health agreed. One reverse lookup returned Município Teste and 161 m from the DEM. A batch retained capture order, the unmatched item and the island coordinates. Its interpolated GPX height was independently reported as 22.5 m. |
| Style and print output | All four YAML presets validated against the published base interval. PyQGIS exported each to PNG, SVG and PDF before and after restart (24 exports). Distinct PNGs, map-frame aspect, source IDs, credits and binary formats passed. Inspection included four preset previews, rasterized street PDF and topographic SVG, separate route segments, contour labels and readable print credits. The padded fixture map extended beyond the tiny raster and correctly warned `partial_terrain`. A mounted street route color edit changed over 1,000 pixels to the requested color on the next render. |
| Persistence, failure and recovery | The inventories were byte-identical across the DB and service restart. Lookups and all export formats succeeded again with egress blocked. The suite exercised failed refresh retaining the published revision and restored a real database dump, manifest and raster dependencies into a fresh target. The recovered service sampled the DEM, queried contours and rendered a topographic map. |
| Suite and client documentation | **142 passed, zero skipped, in 70.95 s** on the clean checkout. All five shell/curl example blocks and all four Python example blocks in the API guide ran against the working service. Regression coverage includes an unavailable published OSM table, same-input repair, map override bounds in OpenAPI and structured validation errors. The service now identifies a sampled DEM using its cataloged provider. |
| Resources | Synthetic geographic files occupied 180 KiB, the database 17,462,963 bytes, and observed exports took 1.38–1.80 s apiece. The GIS container's measured memory peak after restart and rendering was 280,084,480 bytes, excluding PostgreSQL and the host VM. The working OSM-only deployment measured 412 MiB of geographic files and 2,195,347,123 database bytes. National terrain storage and peak import RAM/time remain unmeasured. |
| Real geography | Read-only checks on the existing deployment returned Lisboa, Porto, Reguengos de Monsaraz and Covilhã with DEM `not_imported`. Funchal, Ponta Delgada and Badajoz were outside. The installed PBF was `portugal-261219.osm.pbf`, 431,410,688 bytes, SHA-256 `a061e1d3077578425fd3fbf583e0d9c5565131f6ef507b73dbfb07f8be0f4386`. The December 21 metadata-only plan selected 19 terrain tiles totaling 649,419,096 bytes. No bulk acquisition was authorized or executed in the release pass. |
| Deployment and remaining external checks | The working installation kept its previous image throughout the drill. Rebuild it to apply the release fixes. Hosted CI, a clean-cache image build, transfer to another PC and full-data recovery were not exercised in this pass. Image digests and direct packages are pinned. Future availability of direct Debian revisions and transitive packages depends on the distribution archive. |
| Final checkout | Compose configuration validation and the live smoke script passed. Local documentation links, anchors and JSON examples validated. Git tracked no ignored files. The largest tracked file was the 148,763-byte mainland boundary. Private environment, GPX, backup, raster and preview paths were ignored. |

### Start and check in WSL

Run these commands in the WSL Linux checkout with Docker available. Preserve the existing environment file and database volume on an installed system.

```bash
cd ~/projects/geoservice
mkdir -p data
if [ ! -e .env ]; then
  (umask 077; sed "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$(openssl rand -hex 32)/" .env.example > .env)
fi
docker compose config -q
docker compose up -d --build --wait --wait-timeout 120
curl -fsS http://127.0.0.1:8000/health
docker compose exec -T gis python -m local_gis.cli datasets status europe/portugal/mainland
bash tests/acceptance/fixture.sh
```

The fixture uses its own database, styles and data root and leaves an ignored preview directory. For real terrain, first run the plan below. Complete the [operator-controlled mainland acceptance](full-data-acceptance.md) on a dedicated target. It gives exact provider and local-file import commands, hillshade generation, real location checks, a network-isolated rerun and storage measurements. Record the source dates, samples, warnings and measured resources before signing off full coverage.

```bash
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component all --download-dem --dry-run
```

Photo access or modification, EXIF writing, trail-node generation and routing are outside V1. Independent clients consume the five HTTP routes and retain responsibility for their own files. [Client examples](api.md) · [Backup, restore and transfer](maintenance.md) · [Style reference](map-styles.md)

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

## Prompt 03 · 2026-12-20

Implemented manual OSM acquisition and publication. The working service remains healthy on loopback port 8000, schema `003_osm.sql`, with zero dataset revisions and geographic readiness false. Only the isolated verification project held synthetic geography. **Full Portugal download and import are outstanding.**

### Implementation

- Added pinned [osmium-tool 1.18.0-1](https://packages.debian.org/trixie/osmium-tool) and [osm2pgsql 2.1.1+ds-1](https://packages.debian.org/trixie/osm2pgsql) to the service image. Verified Osmium 1.18.0, osm2pgsql 2.1.1, libosmium 2.22.0, Lua 5.3.6, PostgreSQL 17.12 and PostGIS 3.7.0. Docker packaging and Git exclusions allow the small synthetic XML fixture.
- Added `config/osm-flex.lua`, `migrations/003_osm.sql`, CLI options and `src/local_gis/datasets/osm*.py`. The catalog models and publication lock now support processing fingerprints, matching-revision skips, provider checksums, timestamps, layer warnings and safe failure messages. Updated the README, source and API guides. Tests share a disposable database fixture in `tests/integration/conftest.py`.
- Used the [Geofabrik Portugal page](https://download.geofabrik.de/europe/portugal.html), dated PBF headers and MD5 sidecar. Verified the provider polygon SHA-256 remained `b6eac12ed0d04d87c0371289d2f9b95365cafce0ee94fefd01b5ecc33a52e5bb`. The extraction includes Madeira and the Azores. Smart extraction plus the DGT mainland mask with 2 km of rendering context retains intersecting geometry. Supported coverage remains unbuffered. [Data-source notes](data-sources.md#manual-osm-import) document attribution, the seven layers, validation gates, staging, rollback and limits.

### Local verification

| Command or exercise | Result |
| --- | --- |
| `docker compose exec -T gis python -m pytest -q` before edits | 37 passed. |
| `docker compose config -q`, `docker compose up --build --wait --wait-timeout 120`, `bash tests/smoke.sh` | Passed. Existing 001 and 002 timestamps unchanged. The OSM schema is initially empty. |
| `docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component osm --dry-run` | Live metadata only. Dated 2026-12-19, 431,410,688 bytes, provider MD5 `c143700ea52c7ebc6c4d483a5b251b11`. Estimated 1,362 MiB additional files and 27,355 MiB additional PostGIS space. `docker compose exec -T db df -h /var/lib/postgresql/data` checked the separate volume. |
| `docker compose exec -T gis python -m pytest -q` after rebuild | 50 passed, zero skipped. Separate `tests/unit` run passed 38 tests. HTTP body, failure and retry tests used local mock transport. Osmium, osm2pgsql, Lua, PostGIS and API comparisons used actual service software. |
| `docker compose exec -T gis python -m pytest -q tests/integration/test_osm.py` | All three OSM integration tests passed with external egress blocked. Covered XML-to-PBF conversion, synthetic provider transfer, local import, IDs, diacritics, language tags, polygon holes, detached island exclusion, complete crossing way, out-of-mask mainland bbox point, geometry/index checks, missing outer member, malformed PBF, checksum, repeat/force, rollback after view replacement, manifest, inventory and health. |
| Separate Compose project with an internal-only network, fresh named volume and temporary bind mount | `osmium cat tests/fixtures/mainland.osm.xml -o /data/fixture.osm.pbf`, then `python -m local_gis.cli datasets import europe/portugal/mainland --component osm --from-local /data/fixture.osm.pbf` inside GIS. 1,028-byte fixture, 4.408 s elapsed for the first CLI import. Published 3 administrative areas, 3 places, 2 POIs, 2 roads, 1 building, 2 water features and 1 land-cover feature. Repeat skipped revision creation. |
| Disposable project `docker compose down` and `docker compose up --no-build --wait --wait-timeout 90` | Complete API inventory digest persisted, manifest matched, health stayed ready, and SQL returned the three level 7 relations with SRID 4326. Removed only this test project, volume and temporary files. |

An initial development bind-mount test used the old migrations and failed to find schema `osm`. Including the new migration resolved this. The packaged rebuild and fresh-volume checks passed. Hosted CI was not run.

### Operator handoff

The [README](../README.md#import-mainland-openstreetmap) includes the dry run, storage check, offline option, refresh flags and the manual bulk command. Once storage and memory are available, the operator can run `docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component osm` and inspect `datasets status europe/portugal/mainland`. Record full-country storage, runtime, counts, warnings and geographic checks separately. The actual bulk transfer, real relation completeness, country-scale resource requirements and full-data acceptance remain unverified. A hard kill can leave staging artifacts. No terrain, freshness fetch, reverse-geocoding or rendering work was started.

## Prompt 04 · 2026-12-20

Implemented manual and explicit HTTPS GLO-30 acquisition, a projected local DEM, point sampling, indexed contours and optional hillshade. `--component all` plans terrain first and executes OSM, DEM, then contours. Each component publishes independently. The [README](../README.md#import-mainland-elevation-and-contours), [source guide](data-sources.md#copernicus-glo-30), [maintenance guide](maintenance.md) and [inventory API](api.md) cover acquisition, attribution, validation, recovery, technical limits and commands.

### Decisions and verification

- The [public AWS catalog](https://registry.opendata.aws/copernicus-dem/) offers 2021 COGs without credentials. Reviewed CDSE specifications and notices, checked the bucket tile list and the individual S3 listings for all 19 CAOP-intersecting objects. Stored the 649,419,096-byte selection's metadata in `config/glo30.json`. Two **individual** real tile probes used temporary storage. No bulk acquisition ran in tests or on startup.
- Verified Debian [NumPy 2.2.4](https://packages.debian.org/trixie/python3-numpy) and explicitly pinned the package already installed with GDAL 3.10.3. Verified the grid, clipping, internal overviews, checksums and GDAL bindings in the service image. Terrain builds share a session lock. Immutable file links and transactional contour tables keep previous revisions intact. Local derivative freshness compares the parent and generation settings. DEM upstream freshness stays unchecked.
- The Windows sandbox and patch tool failed on the UNC working directory. Changes and verification used WSL. The initial test expected only positive lines. A valid zero-height patch produced a zero contour. The test now verifies this and the separate masked hole. Rollback is exercised by raising an error after the SQL view replacement.
- `docker compose exec -T gis python -m pytest -q` passed 50 baseline tests. After changes, **68 passed, zero skipped** in the isolated project with blocked external egress and again in the rebuilt service. `docker compose exec -T gis python -m pytest -q tests/unit/test_terrain.py tests/integration/test_terrain.py` passed all 18 targeted cases. Hosted CI was not run.
- Two generated 120 × 120 sloped TIFFs replace the production index and crop with a small test extent. The offline test uses actual CLI dispatch, osmium, osm2pgsql, GDAL, PostGIS and the API. Verified local input and repeat all, checksum and transfer failures, missing/partial/invalid/incompatible sources, nodata vs zero, nearest pixels within 1.5 m, continuous seam crossing, known levels, GiST, interval changes, forced rebuilds, failed refresh, dependency invalidation, missing raster and missing view recovery.
- In an isolated Compose project with its own named volume, temporary root and internal network, published the two-tile fixture, 20 m contours and hillshade. Ran `docker compose down` and `docker compose up -d --no-build --wait --wait-timeout 90`. The test's `assert_queryable` checks passed before and after recreation. Revisions 1/2/3 persisted, all 20 lines were valid from 0 to 220 m and CLI inventory SHA-256 stayed `162b1cb532bbaddc402d0844ce6874ffa2ad43910f3294dbf66a797db982d6c0`. Removed only that disposable project, volume and temporary files.
- N36 W009 (93,775 bytes) matched its pinned ETag and processed to 272 valid pixels over the intersecting mainland fragment. N38 W010 (8,966,215 bytes, SHA-256 `5679589263f12d21ece43c475fd7fe17fb69854b41e513cb9aee25c9441d1c9f`) produced a 1,458 × 2,196 raster with 1,922,139 valid pixels, 7,460,269 bytes and 4,833 validated 20 m contour lines (6,914,048 table/index bytes) in a disposable database. Both used the acquisition and raster functions with a single cell and intersected mask. Neither was published as national coverage.
- `docker compose build gis`, `docker compose config -q`, `docker compose up -d --no-build --wait --wait-timeout 120` and `bash tests/smoke.sh` passed. The working service is healthy on port 8000, migration `004_terrain.sql`. Existing OSM revision 1 retained its 2026-12-20 22:08:41.781367 UTC timestamp. Terrain remains absent there.
- `docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component all --download-dem --dry-run` resolved OSM metadata and estimated 4,929,070,413 bytes of additional terrain files plus 8,651,339,664 bytes of separate DB capacity at 20 m. Add OSM estimates independently. See the [operator checks](maintenance.md#verify-persistence).

**Pending full-data validation.** The complete 19-tile mosaic, nationwide contour volume and runtime, full OSM plus terrain import and real three-location acceptance have not run. Use the README plan and operator checks with adequate capacity. The current CLI accepts the pinned AWS COG layout only. No consumer route or provider freshness fetch was added.

## Prompt 05 · 2026-12-21

Verified Prompt 04 in commit `77fbce8` and implemented single-point offline reverse geocoding in `local_gis.enrichment`. The FastAPI route calls the same validated coordinate lookup available to future batch clients. It uses a read-only repeatable-read transaction, revision-specific OSM tables, the packaged mainland coverage version and the existing GDAL sampler. No migration or source reimport was needed. The [API contract](api.md#get-reverse-geocode) records the hierarchy, radius and name rules, field provenance, nulls and warnings. Default radius is 500 m, maximum 5000 m and maximum returned candidates 20.

| Verification | Observed result |
| --- | --- |
| `docker compose build gis` and `docker compose up -d --no-build --wait --wait-timeout 90 gis` | Rebuilt and started the service on the existing database volume. Health check passed. |
| `python -m pytest -q` inside the final image on a separate Compose project with `networks.default.internal: true`, its own volume and temporary data mount | **70 passed, zero skipped**, 22.50 seconds. An initial run before service startup initialized this database had three baseline failures for missing tables. The successful run followed startup and migration. |
| Real fixture OSM import, PostGIS and GDAL tests | Compared shared lookup and HTTP output. Verified accented and localized names, exact locality, containment, polygon hole, shared boundary and nested-area selection, equal-area and equal-distance ties, missing names, metric radius, outside mask (Spain, Azores, Madeira), absent data, zero elevation, known slope, nodata and request bounds. |
| Fixture HTTP request `/reverse-geocode?lat=38.72&lon=-9.14&lang=en&radius_m=200` on the isolated API | Returned Município Teste, Lisbon and Test Cafe at 141.01904334 m. The complete response is in the API guide. |
| Same request on the working service, then at (41.15, −8.61), (40.32, −7.61) and (32.65, −16.91) | Municipalities Lisbon, Porto and Covilhã. The mountain sample returned Unhais da Serra as sublocation. Madeira returned outside coverage. All four were HTTP 200. Mainland responses indicated DEM not imported. |
| Read-only `EXPLAIN (COSTS OFF)` for the two spatial predicates with the Lisbon probe | PostGIS selected `admin_geom_idx` for covering geometry and `pois_geom_idx1` for the 200 m geography search on the working import. |
| Live invalid latitude request followed by `docker compose logs --since 1m gis` | HTTP 422. The synthetic input marker was absent from the response and API logs. |

To repeat the full suite on a running, initialized stack, use `docker compose exec -T gis python -m pytest -q`. For the new fixture cases alone, run `docker compose exec -T gis python -m pytest -q tests/integration/test_reverse.py tests/integration/test_terrain.py::test_manual_all_and_refresh`. The integration fixtures create their own temporary databases.

Nationwide terrain acceptance remains outstanding. The working catalog had OSM available and terrain absent. Successful DEM sampling through this endpoint was verified on the generated projected raster fixture. Place labels depend on actual OSM coverage and tagging. Hosted CI was not run.

## Prompt 06 · 2026-12-21

Implemented `POST /geocode/track` with bounded multipart input, local GPX parsing and an ordered result for each capture ID. The API and batch worker share one coordinate lookup implementation. Each batch opens its read-only catalog snapshot on the first position match and reuses results for repeated coordinates. The [API guide](api.md#post-geocodetrack) defines UTC correction, interpolation, partial results, limits and client mapping. The [README](../README.md#match-capture-times-to-a-gpx-track) includes a runnable GPX fixture request.

**Decisions.** Reject duplicate or decreasing sample times within a timed segment and overlapping time ranges across segments. Skip whole segments with missing sample times and report their count. A missing capture time affects only its item. A matched mainland position with missing OSM retains the GPX coordinates and receives `data_unavailable`; an outside position receives the point API's explicit coverage result. The API reports GPX and DEM heights independently. Uploads remain in bounded memory, with explicit cleanup on malformed, oversized or interrupted multipart requests. The image pins Debian's multipart and defused XML packages. [Debian python3-python-multipart](https://packages.debian.org/trixie/python3-python-multipart), [Debian python3-defusedxml](https://packages.debian.org/trixie/python3-defusedxml)

| Verification | Observed result |
| --- | --- |
| `docker compose build gis` and `docker compose up -d --no-build --wait --wait-timeout 90 gis` | Installed python3-python-multipart 0.0.20-1.1~deb13u1 and python3-defusedxml 0.7.1-3. Updated the working API with its existing PostGIS volume. |
| Disposable initialized Compose project with its own database and data mount, `networks.default.internal: true`, then `run --rm gis python -m pytest -q` using the rebuilt image | **94 passed, zero skipped**, 26.81 s. Included UTC/DST and offset cases, fractional positions, segment and gap boundaries, malformed/untimed GPX, mixed item outcomes, XML/point/file/timestamp limits, chunked-body rejection without Content-Length, stalled upload timeout, real PostGIS enrichment and independent GDAL sample/nodata alongside a GPX height of 123 m. Removed the disposable stack and its volume. |
| Curl and Python requests in the API guide against the working localhost service | Interpolated 25% of a 10 s gap to (38.7205, −9.1395), returned 22.5 m GPX height and Lisbon municipality. Out-of-range item retained its ID. Naive Europe/Lisbon capture matched the equivalent UTC input. |
| `bash tests/smoke.sh` and live request with a synthetic marker in the uploaded filename and malformed capture time | Smoke checks passed. The item returned `invalid_timestamp`. The marker was absent from the response and GIS container logs. |

Repeat the full suite with `docker compose exec -T gis python -m pytest -q` after the service becomes healthy. For targeted verification run `docker compose exec -T gis python -m pytest -q tests/unit/test_gpx.py tests/integration/test_track.py tests/integration/test_terrain.py::test_manual_all_and_refresh`. The working database has OSM available and terrain absent. Nationwide DEM validation and hosted CI remain unverified.

## Prompt 07 · 2026-12-21

Added one strict version 1 style model and four complete, commented operator presets. The shipped YAML supplies every default. The loader accepts a preset ID, rereads its local file on each call and checks typed, geometry-specific symbols and known OSM classes. Ordered layers include contours and the optional precomputed hillshade. Mandatory credits have independent opaque colors, a minimum 8 pt size and a 4.5:1 contrast floor. The page override helper revalidates the combined dimensions, DPI, margin and pixel budget. The [style guide](map-styles.md) gives editing examples and maps each field to the next renderer's behavior.

| Exercise | Result |
| --- | --- |
| `docker compose config -q`, `docker compose build gis`, `docker compose up -d --no-build --wait --wait-timeout 90 gis` | Compose validated, packaged all four YAMLs and started the healthy service with the read-only styles directory mount. |
| `docker compose exec -T gis python -m local_gis.cli styles validate` | All four mounted presets passed. Working catalog has no ready contours, and CLI explicitly identified schema-only validation. |
| `docker run --rm --network none geoservice-gis python -m local_gis.cli styles validate --base-interval-m 20` | All four packaged presets passed without DB credentials or networking. |
| `docker compose run --rm gis python -m pytest -q` | **133 passed, zero skipped**, 28.00 s. Tested fresh reads after edits, output overrides, annotated defaults, invalid layouts and fields, unsupported class symbols, duplicate IDs and keys, file confinement and YAML limits. An initial duplicate-ID test serialized a shared dictionary as a YAML alias and triggered the alias check first. Independently copying that fixture exercised the intended ID check. |
| Real fixture terrain publication in `tests/integration/test_terrain.py` | Topographic validated against the published 20 m base and failed after explicit 40 m regeneration. Minimalist passed with dormant contours. |
| Inspected the installed Qt font database and PyQGIS bindings in the GIS container | QGIS 3.40.6-Bratislava, all three allowlisted DejaVu families, PAL repeat-distance units, scale thresholds and priority present. See the [version-specific API mappings](map-styles.md#renderer-contract). |

Prompt 08 owns actual map rendering, label placement, credit fit, distinct appearance and PNG/PDF/SVG visual inspection. Hosted CI was not run.

## Prompt 08 · 2026-12-21

`POST /maps/gpx` renders timed or untimed GPX track geometry using the four version 1 presets. Each request runs one offscreen PyQGIS worker with a private temporary directory and a deadline. An indexed window in a read-only PostGIS snapshot supplies vector features and actual contour heights. The catalog identifies the local terrain files and source revisions. The worker fits the projected route to the map frame and reserves space for the title, key, scale, grid north and mandatory credits. The street preset starts with POIs hidden to keep road names legible in dense urban areas. Operators can enable them in YAML. [API and request examples](api.md#post-mapsgpx) · [Style mapping and preview command](map-styles.md#reading-exports)

| Verification | Observed result |
| --- | --- |
| Full suite, `python -m pytest -q` on an initialized disposable Compose stack with an internal-only network | **138 passed, zero skipped**, 66.05 s. Real PostGIS, GDAL and QGIS rendered the four default PNGs, a topographic SVG and a street PDF from synthetic local geography. |
| Native symbol tests, pixel comparisons and inspection of all four maps | Confirmed projected scale and equal resolution on both axes, endpoint placement, the gap between segments, road classes, translated labels, halos, contour tiers, grayscale output, hillshade and source credits. Route color and width edits, hiding hillshade, and changing contour visibility and interval changed the next export. Rasterizing the SVG and PDF preserved map furniture and attribution. |
| Empty, singleton, repeated-point, coastal and outside tracks, absent data, invalid fields, busy worker, upload size, subprocess failure and timeout | Verified structured errors and successful recovery. A PostGIS lock forced a real worker over its deadline. A subsequent job completed after releasing the lock. |
| Rebuilt local service, README curl PNG, API guide curl PDF and Python SVG request against published Lisbon OSM | All returned HTTP 200. The street PNG was 1800 × 1100 px. The street PDF was 1,987,809 bytes. The SVG parsed successfully. The responses identified OSM revision 1 and coverage CAOP2025-50m-v1. The worker left no request directory after completion. `bash tests/smoke.sh` passed. |

Reproduce the full suite with `docker compose exec -T gis python -m pytest -q` after startup. For map checks alone, run `docker compose exec -T gis python -m pytest -q tests/integration/test_maps.py tests/unit/test_map_worker.py`. The style guide shows how to retain synthetic previews under ignored `outputs/`.

The working service has mainland OSM. Nationwide DEM, hillshade and contour rendering remain unverified there. The terrain acceptance above used a synthetic two-tile DEM processed and published through the real import pipeline. SVG font metrics can vary by viewer, and hillshade and composited effects may be rasterized in vector exports. Hosted CI was not run.

## Prompt 09 · 2026-12-21

Added explicit metadata checking, cached health responses, and a fresh-target backup and restore workflow. The CLI uses the same freshness comparisons as the API. A PostgreSQL advisory lock covers both entry points. Publication and backup share locks so a backup captures matching database revisions and files. The [operator runbook](maintenance.md) gives commands for ordinary operation, refresh, troubleshooting, storage inspection, recovery, upgrades and machine transfer.

| Verification | Observed result |
| --- | --- |
| `docker compose exec -T gis python -m local_gis.cli datasets check-updates europe/portugal/mainland` against the working Geofabrik import | The live HEAD and dated MD5 sidecar identified `portugal-261220.osm.pbf`, 431,470,319 bytes. Published revision 1 used `portugal-261219.osm.pbf`, 431,410,688 bytes. OSM became `newer_available` at 15:55:15 UTC. The check transferred no PBF or raster. DEM and absent derivatives returned `unknown`. |
| `curl -fsS -i 'http://127.0.0.1:8000/health?check_updates=true'` followed by ordinary health | HTTP 200, `X-Update-Check: cached`, identical timestamp, OSM ready. The working snapshot stayed published. |
| Full final suite on an initialized disposable Compose project with an internal-only network | **142 passed, zero skipped**, 75.03 s. Included a real subprocess deadline, backup refusal during publication, native QGIS rendering and the fresh-target restore drill. |
| Mocked HTTP with real database cache, concurrent requests and a CLI recheck | Verified initial `not_checked`, identical checksum and length, newer dated checksum, expired TTL, offline/timeout handling, cache hits for `unknown`, last committed response during a concurrent check, and matching inventory/mirror. Ambiguous source identity stays unknown. |
| Real fixture recovery in `tests/integration/test_operations.py::test_restore_drill` | Imported local OSM, a two-tile DEM, 20 m contours and hillshade. A failed 10 m rebuild retained the usable 20 m revision. A measured run wrote a 219,255-byte bundle including a 170,798-byte custom PostgreSQL dump. The restored catalog matched, SQL contours and known DEM heights remained queryable, and the recovered API produced a 94,205-byte topographic PNG. An existing target and a damaged backup were refused. A later source DEM replacement and regeneration left the recovered copy independent. |
| Working deployment and Git boundaries | The database measured 2,195,347,123 bytes and the geographic tree 412 MiB with OSM only. Compose build/start and `bash tests/smoke.sh` passed. `git ls-files -ci --exclude-standard` was empty. Git ignored the private environment file, geographic rasters, volume contents and backup dumps. |

Repeat the entire suite with `docker compose exec -T gis python -m pytest -q`. For the recovery drill and its byte counts, run `docker compose exec -T gis python -m pytest -q -s tests/integration/test_operations.py::test_restore_drill`. The real provider check is separate from tests and can be repeated with the CLI command above. Full national terrain recovery, physical transfer to another PC and hosted CI remain unverified. The runbook gives the transfer and cutover sequence.
