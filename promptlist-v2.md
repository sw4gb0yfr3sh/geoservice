# Implementation prompts V2 — Geoservice | Multi-country Europe and portable data packs

This is a sequence of **8 implementation prompts (11–18)** continuing promptlist.md (prompts 01–10, V1, completed). The authoritative requirements are in **AGENTS-v2.md**, read together with AGENTS.md. Execute one prompt at a time in the same repository and Compose project; inspect and verify each result before continuing.

## Before you start

- The repo lives in WSL (Linux filesystem); the operator runs `python geoservice.py` from Windows. A ready mainland Portugal installation exists in the live database: never damage it. Try risky changes on a disposable Compose project or a copy first.
- Commit the open V1 launcher work, or review it, before starting prompt 11 so the V2 changes have a clean base.
- Tests use small synthetic fixtures only. Real downloads happen only in prompt 18, and only after the operator explicitly authorizes them.
- Re-verify every external URL, index format, tool flag and version against official documentation at implementation time. Do not invent them.
- After each prompt: review changed files, tests and docs/implementation-status.md; commit the verified work if appropriate.

## Prompt 11 — Generalize the region model and remove Portugal hardcoding

```text
Read AGENTS.md, AGENTS-v2.md and the current code. Implement the multi-country region model; do not add new importers yet.

Find every Portugal-specific assumption (grep -rniE "portugal|mainland|3763|name:pt|\bPT\b" over src, config, migrations, styles, tests, geoservice.py) and list it in docs/implementation-status.md with the planned change. Then:
- Introduce area IDs <continent>/<iso2>[/<slug>] (AGENTS-v2 §3), a tracked, Pydantic-validated per-area config (ISO code, Geofabrik extract ID, names, default languages, admin-level semantic mapping, sample places), and a generic fallback for countries without a curated mapping. Ship verified configs for PT, CZ, NO, SI, HR, BA, RS, ME, XK, MK, AL, BG, RO, GR, with admin-level mappings checked against the OSM wiki admin_level table; cite the source revision in each file.
- Extend the catalog schema with a forward migration: multiple areas, a published dataset revision covering a set of areas, per-area status and coverage. Upgrade the existing ready Portugal data in place: it becomes area europe/pt/mainland (or a documented equivalent) without reimport, and the V1 ID europe/portugal/mainland stays accepted as a documented API alias.
- Replace the fixed Portugal area/coverage checks with per-area validation; generalize enrichment language defaults and the admin hierarchy lookup to use the area mapping; region parameter becomes optional with documented auto-detection by point-in-coverage and deterministic tie-breaking.
- Keep EPSG:3763 behaviour for now where rendering depends on it, but route every CRS choice through one function so prompt 14 can replace it.

Acceptance:
- Migration tested on a copy of a database in the V1 schema (create one from the V1 migrations plus fixture data) and on a fixture with two adjacent synthetic countries; the existing live Portugal installation still reports ready and answers the same lookups afterwards (verify on the live service only after the copy test passes, and report the before/after results).
- Unit tests for area config validation, ID parsing, aliases, admin mapping and fallback, auto-detection at shared borders.
- All existing tests still pass; API docs and OpenAPI updated for additive changes.

Update docs/implementation-status.md and stop.
```

## Prompt 12 — Operator storage configuration and storage report

```text
Read AGENTS-v2.md §2 and §5 and the existing settings, CLI and launcher code. Implement the operator config and storage visibility.

- Add geoservice.yaml (gitignored) and a tracked, fully commented geoservice.example.yaml: named pack locations with a default, import parallelism, live-disk budget and free-space reserve, default contour interval, selected areas. Pydantic validation, unknown keys rejected, no value duplicated from .env.
- Path handling: accept Windows (L:\x), WSL (/mnt/l/x) and Linux paths; normalize at use time in both the launcher (Windows Python) and the container/CLI; clear errors for missing drives, read-only targets, insufficient space. Detect the filesystem type of pack locations and of DATA_ROOT; refuse DATA_ROOT or database storage on /mnt/<drive>, network or FAT/exFAT filesystems with an actionable message.
- Storage report command (CLI, plus JSON output): database size per table group, sources, derived rasters, work files, free space on the live disk, each pack location's free space and filesystem. Show where the WSL distro disk and the Docker Desktop disk image live, when this can be detected without elevated rights.
- Document in docs/maintenance.md the supported procedures for moving the WSL distribution and the Docker Desktop disk image to another NTFS drive, and for reclaiming Windows disk space after deleting data (verify current official commands/settings; do not automate them). Record whether exFAT can host these disks, based on official docs or a harmless test, not assumption.
- Remove any machine-specific value from code and tracked files; add a test that scans tracked files for drive letters, home paths and the reference machine's user/distro names.

Acceptance: config and path unit tests (Windows, WSL and Linux forms, missing drive, exFAT pack target, refused live target); storage report verified against the real installation; launcher can display it. Update status and stop.
```

## Prompt 13 — Multi-extract OSM import at country-to-Europe scale

```text
Read AGENTS-v2.md §3 and §7 and the existing OSM import, flex Lua, publication and validation code. Implement OSM import for any selection.

- Read Geofabrik's machine-readable index (verify URL and format) with caching and provenance; map extracts to area IDs; handle special/overlapping regions and extracts outside /europe/ (e.g. Russia) explicitly.
- Plan command (dry run): extracts to download or reuse, sizes, estimated temporary and final DB size, time, free-space check against geoservice.yaml budget. Base the estimate ratios on the measured Portugal install (OSM tables about 5x the PBF size; record the actual numbers you measure) and label them as estimates.
- Download: resumable, .md5-verified, atomic rename, reuse of unchanged files. Merge selections with osmium into one deduplicated file; use the single extract directly for a single area or for whole Europe.
- Import with osm2pgsql flex into a new staging revision; use the documented large-import options (flat-nodes, slim with dropped middle, cache sized from detected memory) where the selection is large, and verify the recommendations for the installed osm2pgsql version. Publish atomically after per-area validation (AGENTS-v2 §7); keep the previous revision until then.
- Coverage from each area's admin_level=2 boundary; extraction outline from the .poly. Build the generalized small-scale layers needed for country-context maps at import time.
- Generalize the flex config: languages and name keys from the area configs; preserve all name:* tags in JSONB.

Acceptance: fixture tests with two overlapping synthetic extracts (dedup by OSM type+id, border features counted once, coverage union correct), interruption/resume of a download, failed validation keeps the previous revision, plan output with space refusal. Real-data check: import one small real country (Montenegro or Slovenia, the operator's explicit OK required for the download) next to the existing Portugal data and validate its sample places; record measured sizes and times. Update status and stop.
```

## Prompt 14 — Tile-based DEM store, contours, hillshade and Europe-wide CRS

```text
Read AGENTS-v2.md §3 and §4 and the existing glo30, raster, terrain and contour code. Replace the Portugal-only terrain pipeline with a country-agnostic tile store.

- Generate a complete, checksummed GLO-30 tile index from the provider's published tile list (verify location/format); mark tiles absent at source explicitly. Select tiles by intersecting the selected areas' coverage.
- Read pixel grids from each tile's metadata (latitude-dependent widths; verify bands in the product handbook); never assume 3600.
- Reproject per tile to the chosen Europe-wide CRS (EPSG:3035 recommended; justify in docs/architecture.md) on a fixed 30 m grid, with edge context; build VRT mosaics with overviews.
- Hillshade with metric slope, seam-free across tiles; contours per tile with overlap-and-clip (or another documented seam-free method), stored once per tile keyed by tile and generation settings; base interval operator-configurable, default 20 m. Reuse tiles whose source and settings are unchanged.
- Replace EPSG:3763 as the system-wide CRS: route rendering through a per-request local projection (UTM by route centre, documented deterministic zone choice) and a country-context projection; update the X-Map-CRS header and docs. Point DEM sampling works for any covered location, with nodata and absent-at-source distinguished.
- Migrate the existing Portugal terrain data: either convert/reuse it or regenerate it as new revisions while keeping the old ready revisions until the new ones validate. Explain the choice and measure the time.

Acceptance: fixture tiles south of 50°N, between 50–60°N and north of 60°N; seam tests (no duplicate contours, no visible hillshade seam on a rendered fixture map), nodata never becomes 0, rendered maps in UTM with correct scale bar at different latitudes. Real data: the DEM for the small country from prompt 13 plus the existing Portugal coverage, with measured sizes/times. Visually inspect maps near Lisbon and in the new country. Update status and stop.
```

## Prompt 15 — Labels, fonts, admin semantics and country-context maps

```text
Read AGENTS-v2.md §3 and §4 and the maps, styles and enrichment code. Make output correct and legible across Europe.

- Generalize the style label field options to name plus name:<lang> for a documented language allowlist, with fallback to name; update all four presets' comments and docs/map-styles.md; keep the shared schema strict.
- Install redistributable fonts covering Latin Extended, Cyrillic and Greek in the image; verify glyph rendering in PNG/SVG/PDF.
- Reverse geocoding and track enrichment return the admin hierarchy using each area's semantic mapping (generic fallback reports raw levels honestly); metadata suggestions (IPTC/XMP concepts) follow the same mapping; document per-country notes.
- Country-context maps: a documented, bounded way to request a map showing the route within its whole country (or a larger extent) using the generalized small-scale layers; review and document the extent/size limits.

Acceptance: renderer tests with Cyrillic and Greek fixture names in all three formats; reverse geocoding tests for the synthetic countries and for a real point in each imported real area; a country-context map of the imported real country visually inspected; all four styles still visibly distinct. Update docs/api.md, OpenAPI, status; stop.
```

## Prompt 16 — Portable data packs

```text
Read AGENTS-v2.md §6 and the existing backup/restore code and docs. Turn the V1 backup bundle into the data pack format; keep one mechanism.

- Commands: pack export [--location NAME|PATH] [--include-sources], pack verify PATH, pack list, pack restore PATH (with dry run). Manifest exactly as AGENTS-v2 §6; pg_dump -Fd with parallel jobs and compression; derived rasters and manifests; raw sources only with --include-sources.
- Export: free-space estimate check, .partial directory and atomic rename, resumable or cleanly restartable, consistent while the service runs; works on exFAT and NTFS (no symlinks or permission bits, Windows-safe names, large files).
- Restore: compatibility check (pack format, schema level, PostgreSQL/PostGIS versions), restore into a new database and data revision, run migrations forward, validate per area, switch atomically, keep the previous data until the operator confirms removal. Refuse incompatible packs with actionable messages.
- Never include .env, passwords, GPX tracks or logs. Document what to recreate after a Windows reinstall.

Acceptance: fixture round trip into a fresh disposable Compose project (catalog, lookups and a rendered map identical before/after); corrupted file detected by verify; interrupted export leaves no pack that looks complete; restore refuses an incompatible manifest; export to a real exFAT location (the operator's configured pack location, after asking) of a small real pack with measured size and time; restore of that pack into a disposable project. Update docs/maintenance.md (backup, DR drill, moving to a new PC), README and status; stop.
```

## Prompt 17 — Launcher: choose countries, import, packs, storage

```text
Read AGENTS-v2.md §8 and the existing geoservice.py and its tests. Extend the launcher; keep it stdlib-only, runnable from Windows Python, and keep every existing safety rule.

- Choose countries: grouped list (Balkans, Nordics, Central Europe, Western Europe, …, All of Europe), showing download size, estimated disk use and time, installed state and free space; saves the selection in geoservice.yaml.
- Import selection: shows the plan, asks for confirmation, runs OSM → DEM → contours → hillshade with readable progress, supports resume after interruption or a closed window (the import must not die with the launcher; verify how), shows final status.
- Data packs: export (location from geoservice.yaml, raw sources on/off), verify, list, restore with compatibility check and confirmation.
- Storage: report and pack location settings (edit with validation; never silently rewrite unrelated keys or comments; if comments can't be preserved, say so and keep a backup).
- First-time setup offers "restore from a data pack" as an alternative to importing.
- Direct commands for every new action, with --yes where safe; destructive steps never auto-confirm.

Acceptance: unit tests with the fake runner for every new action and guard; an interactive scripted run of the new menus from Windows PowerShell; first-time setup with restore from a pack in a disposable project. Update README "Start from Windows" and status; stop.
```

## Prompt 18 — Calibration import, Europe procedure and V2 acceptance

```text
Read AGENTS-v2.md and all status/docs. Final quality pass and measured acceptance; no major new features.

- With explicit operator authorization, run a calibration import of a mid-size, mountainous real selection (recommended: Czech Republic plus Slovenia, or Norway) next to the existing Portugal data. Measure download, peak and final disk use per component, run times, memory peak, pack export/restore size and time.
- Replace estimate ratios with the measured ones; produce a whole-Europe estimate table (disk peak/final, time, recommended WSL memory) with its basis, and document the operator procedure for a whole-Europe import step by step, including when to export a pack and how to reclaim Windows disk space afterwards.
- End-to-end on a fresh disposable install: setup → restore the calibration pack from the configured pack location → offline lookups, track enrichment and maps in every imported area (including Cyrillic/Greek if imported, north of 60°N if Norway) → restart persistence. Network blocked during the runtime checks.
- Review every V2 requirement against the implementation; fix gaps; README, architecture, data sources (all sources, licences, attribution), maintenance, api.md and OpenAPI consistent with the real behaviour. No machine-specific values in tracked files.

Acceptance: measured numbers recorded in docs/implementation-status.md; whole-Europe import either run (only if the operator authorizes it and storage allows) or marked pending operator acceptance with exact commands; all tests pass; clear list of verified vs unverified items. Summarize and stop.
```

## Completion checklist (not an additional prompt)

- [ ] Portugal installation survived the upgrade; V1 clients still work.
- [ ] Any European country (or all of Europe) can be selected, planned, imported and validated from the launcher.
- [ ] Adding a neighbouring country reuses DEM, contour and hillshade tiles; no border duplicates.
- [ ] Maps use a suitable projection everywhere; hillshade and contours correct north of 60°N; Cyrillic and Greek labels render.
- [ ] geoservice.yaml holds all machine-specific storage settings; nothing machine-specific in Git.
- [ ] Data packs export to another drive, verify, and restore on a fresh install without any download.
- [ ] Storage report and Windows disk-space reclamation documented and tested.
- [ ] Measured sizes/times documented; whole-Europe estimate and procedure documented, import run or marked pending.
