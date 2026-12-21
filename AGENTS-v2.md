# AGENTS-v2.md — Geoservice V2 | Multi-country Europe and portable data packs

## 0. How this file relates to AGENTS.md

AGENTS.md is the V1 specification (mainland Portugal only, prompts 01–10 in promptlist.md, all completed). V1 files stay unchanged as history.

This file defines V2. Read **both** files before any work. Rules here override AGENTS.md only where they conflict; everything not mentioned here keeps its V1 meaning. That includes the five-route public API, local-only runtime with no network access, honest errors, attribution, YAML style rules, no secrets in Git, the testing discipline and the "skipped test is not a passing test" rule. Execute promptlist-v2.md one prompt at a time, in order.

V2 overrides these V1 statements:
- "Madeira, Azores, other countries as imported V1 datasets" are no longer excluded. Any European country available from the sources below may be imported, up to all of Europe.
- "Do not import an entire Iberian dataset just to cover Portugal" becomes: import only the operator's selection, which may legitimately be all of Europe.
- EPSG:3763 is no longer the system-wide CRS (see §4).
- The V1 backup bundle is extended into the data pack described in §6.

## 1. Mission and scope

Turn geoservice from a Portugal-specific engine into a Europe-capable backend that an operator sets up once and then uses for years without reimporting each time they travel.

The operator workflow V2 must deliver:

1. Clone the repo into WSL, install prerequisites, run `python geoservice.py` from Windows (the existing stdlib launcher).
2. First-time setup, then **choose countries** (any subset up to all of Europe) from a list showing download size, estimated disk use, estimated time and free space.
3. One guided import builds OSM, DEM, contours and hillshade for the selection on the fast live disk.
4. **Export a data pack** to a configurable location (for example another drive or an external disk).
5. On a new or reinstalled system: clone, set up, **restore a data pack**, and be ready without downloading or deriving anything again.

Consumers mostly request small areas (hikes of about 30 km, single coordinates). Large imports and long build times are acceptable; runtime requests must stay fast and local.

### V2 included
- Multi-country region catalog keyed by ISO 3166-1 alpha-2 codes, with the existing Portugal data kept usable.
- OSM import of any selection of Geofabrik extracts, including the whole-Europe extract, merged and deduplicated into one published revision.
- Country-agnostic, tile-based Copernicus GLO-30 DEM store, with contours and hillshade derived per tile and no duplicates at borders.
- Correct maps and lookups anywhere in the supported area: suitable projection per request, country-specific admin hierarchy mapping, multilingual labels with font coverage for Latin, Cyrillic and Greek scripts.
- Country-context maps (a hike shown in the context of a whole country) using generalized small-scale data.
- Operator storage configuration file, storage report, space budgets and free-space checks.
- Portable, versioned, checksummed data packs: export, verify, list, restore, including onto a different machine.
- Launcher actions for country selection, import, pack export, pack restore and storage settings.

### Still excluded
Everything AGENTS.md excludes except other countries, plus:
- Automatic or scheduled updates and OSM replication diffs. Freshness checks remain manual and informational; refreshing means an explicit reimport.
- Running PostgreSQL directly from a Windows filesystem path (`/mnt/<drive>`), network share or exFAT/FAT volume.
- Automatically moving or resizing WSL distributions or Docker Desktop disk images. These may be documented and checked, but never performed without the operator doing it or explicitly confirming each step.
- Non-European regions as tested deliverables. The design must not prevent them, but V2 only verifies Europe.

## 2. Engineering rules (in addition to AGENTS.md §2)

- **Nothing machine-specific in code or tracked config.** No drive letters, user names, absolute host paths, distro names, memory sizes or CPU counts may be hardcoded. Everything machine-specific comes from the operator config (§5), `.env` or detection at runtime, with documented defaults.
- Inspect the actual V1 implementation before changing it. Portugal is currently hardcoded in roughly 25 places, including `datasets/models.py` (`REGION`, `Literal["PT"]`, `srid: Literal[4326, 3763]`), `datasets/region.py` (a fixed Portugal area check), `datasets/osm_source.py` (Portugal URL and filename patterns), `datasets/glo30.py` (a longitude/latitude window and 3600-pixel tiles), `config/glo30.json` (Portugal tiles only), `datasets/raster.py`, `contours.py` and `terrain.py` (EPSG:3763), `osm_layers.py` (Lisbon/Porto checks), `maps/*` (EPSG:3763, Portugal error messages), `enrichment/*` (`lang` default `pt`, `name:pt`), `config/osm-flex.lua` and the four styles (`name:pt` field option). Find all of them (`grep -rniE "portugal|mainland|3763|name:pt|\bPT\b"`) and remove or generalize each one deliberately.
- **Keep the existing installation working.** The operator has a ready Portugal installation (OSM, DEM, contours, hillshade). Migrations must upgrade it in place, or the launcher must offer a clearly explained, non-destructive path. Never drop or overwrite the operator's ready data to make a migration easier. Prove the upgrade path on a copy, not the live database.
- **Preserve API compatibility.** Existing clients may send `region=europe/portugal/mainland`. Keep accepting it as a documented alias, or return an actionable error, never a silent wrong result. Additive response fields are fine; removing or renaming fields requires a documented version change.
- Long operations (downloads, imports, contour generation, pack export and restore) must be resumable or restartable without corrupting published data, show progress, respect bounded parallelism, check free space before starting and keep the previous ready revision until the new one has been validated.
- Never delete source files, published revisions, packs or volumes automatically. Pruning is a separate, explicit, confirmed operator action that lists exactly what will be removed and how much space it frees.
- Tests must not download bulk data. Use small synthetic fixtures, including at least two adjacent synthetic "countries" sharing a border, a tile north of 50°N and a tile north of 60°N with the narrower GLO-30 pixel grid, and non-Latin names.
- Measure, don't guess. Storage and time estimates shown to the operator must be derived from measured ratios (the existing Portugal install and the calibration import in the final prompt) and labelled as estimates with their basis.

## 3. Data sources and region model

### Sources (re-verify URLs, sizes and terms at implementation time)
- **OSM:** Geofabrik extracts, https://download.geofabrik.de/. Use Geofabrik's machine-readable index (verify the current URL and format, e.g. `index-v1.json`) to list extracts, their URLs, parents, ISO codes and `.poly` outlines. Do not scrape HTML if a documented index exists. At planning time whole Europe was 33.3 GB; Russia is published outside `/europe/`. Geofabrik "special regions" (Alps, DACH, Britain and Ireland) overlap normal extracts; treat them as convenience selections, never double-count them.
- **DEM:** Copernicus GLO-30 COGs from the public AWS Open Data bucket already used in V1 (`https://copernicus-dem-30m.s3.amazonaws.com/`, no credentials). Replace the Portugal-only `config/glo30.json` with a complete, verifiable tile index generated from the provider's published tile list (verify its location and format), stored with provenance and a checksum. Handle tiles that do not exist (sea, or tiles not publicly released) explicitly as `absent_at_source`, never as zero elevation.
- **Licences/attribution:** unchanged from V1 (OSM ODbL, Copernicus DEM credit). Attribution on maps must cover every source used in the rendered extent.

### Region IDs and the data tree
- Country area ID: `<continent>/<iso2>` in lowercase, e.g. `europe/pt`, `europe/cz`, `europe/no`, `europe/hr`. Sub-national areas append a slug, e.g. `europe/pt/mainland`. The display name comes from the source (English plus native name).
- Kosovo uses `xk`, which is widely used but not an official ISO 3166-1 code. Document this and any other Geofabrik extract that doesn't map 1:1 to an ISO code (combined or special extracts). Keep a small tracked mapping from area ID to Geofabrik extract ID.
- The on-disk tree under `DATA_ROOT` follows these IDs. Proposed layout (adjust only with a documented reason):

```text
DATA_ROOT/
  sources/osm/<geofabrik-id>/<geofabrik-id>-<yymmdd>.osm.pbf  (+ .md5, .poly)
  sources/dem/glo30/<tile-name>.tif
  work/                                   # staging, merged PBFs, partial files; safe to clear when nothing runs
  derived/dem/<crs>/<tile>.tif + mosaic .vrt
  derived/hillshade/<crs>/<tile>.tif + mosaic .vrt
  manifests/                              # mirrors of the authoritative DB catalog
  exports/
```

- **Coverage:** use each country's OSM `admin_level=2` boundary, available from the import itself, as the supported coverage, and the Geofabrik `.poly` as the extraction outline. Portugal mainland's existing CAOP-based mask may stay as a documented sub-area. Coverage of the published OSM revision is the union of the selected areas.
- **Per-country configuration** (tracked, small, validated by Pydantic): area ID, ISO code, Geofabrik extract ID, default label languages, admin-level → semantic mapping (country, region/state, district/county, municipality, locality/parish), plus two or three well-known sample places used for import validation. Ship verified configs at least for PT, CZ, NO and the Balkan countries (SI, HR, BA, RS, ME, XK, MK, AL, BG, RO, GR), and a documented generic fallback that reports raw admin levels honestly for countries without a curated mapping. Base the admin mappings on the OSM wiki's `admin_level` table and verify against imported data.

## 4. Geometry, CRS and rendering

- Canonical vector storage stays EPSG:4326.
- Derived rasters and contours use one Europe-wide CRS so tiles mosaic seamlessly. Recommended: ETRS89-LAEA Europe (EPSG:3035) with a fixed 30 m grid. Justify the choice in docs/architecture.md, or pick an alternative and document it.
- Each map is rendered in a local conformal projection chosen from the route's centre (UTM zone on ETRS89/WGS84, with deterministic zone selection documented). Country-context maps may use a suitable conic or LAEA projection. Report the actual CRS in the existing response header. Never distort aspect ratio.
- Metric distances use geography or an appropriate local projection, never degrees.
- GLO-30 tiles get narrower in pixels with latitude (3600 columns up to 50°N, then 2400, 1800, 1200, … at higher latitudes; verify the exact bands in the provider's product handbook). Read sizes from each raster's metadata; never assume 3600.
- Hillshade must use metric slope (from reprojected tiles or with correct per-latitude scaling) so it looks the same in Portugal and Norway. Generate with edge context so tile seams are invisible.
- Contours: generate per DEM tile with an overlap buffer and clip to the exact tile footprint, or use another documented seam-free method. Store them once per tile, keyed by tile and generation settings, so adding a neighbouring country never duplicates or regenerates existing tiles. Default base interval stays 20 m and remains operator-configurable at generation time.
- Labels: the `lang` default becomes the area's configured default; the style `field` options generalize to `name` plus `name:<lang>` for a documented allowlist of language codes, falling back to `name`. Install redistributable fonts covering Latin Extended, Cyrillic and Greek (for example Noto) in the image, and test Cyrillic and Greek labels.
- Country-context maps: rendering a whole country from full-detail tables is too slow. Provide generalized small-scale layers (country outline, coastline, major roads, major water, major places) built at import time, selected automatically by map scale. Revisit the V1 maximum route/extent limits with documented values.

## 5. Operator storage configuration

- Add an operator config file, **`geoservice.yaml`** in the repo root, untracked and gitignored, with a tracked, fully commented `geoservice.example.yaml`. It holds operator storage settings only; secrets stay in `.env`, and `.env` stays the single source for `DATA_ROOT` and compose settings, so no value is defined in two places.
- At minimum: named **pack locations** (a default plus optional extras), import parallelism, a disk budget/free-space reserve for the live disk, default contour interval, and the operator's chosen country selection (written by the launcher).
- Paths may be written in Windows form (`L:\geoservice-packs`), WSL form (`/mnt/l/geoservice-packs`) or Linux form. Normalize them at use time, report the resolved path, and give clear errors when a drive is missing, read-only, too small or uses an unsuitable filesystem. Validate with Pydantic; reject unknown keys.
- **Live data location.** The live database (Docker named volume) and `DATA_ROOT` must be on a Linux filesystem: the WSL virtual disk or the Docker Desktop disk image. Running from `/mnt/<drive>` is not supported, because it is slow, breaks PostgreSQL permissions and risks corruption if the drive disappears. If the operator wants the live data on another NTFS drive, document the supported Windows-level procedures (moving the WSL distribution and the Docker Desktop disk image location; verify the current commands and settings in official docs). The launcher may show where these disks live and check free space, but must not move them automatically. State clearly that exFAT/FAT drives can hold packs but not live disks (verify this rather than assume it), and that unplugging a drive that holds live disks stops the service.
- Document that WSL virtual disks don't shrink automatically after data is deleted. Document and test the supported way to reclaim space on the Windows drive (e.g. sparse VHD mode or compaction; verify the current official method).
- The storage report (CLI and launcher) shows live disk use broken down by the database (per table group), sources, derived rasters and work files, plus pack locations with free space and the packs they contain.

## 6. Data packs (portable backup and transfer)

A data pack is a self-describing directory that lets any compatible geoservice install become ready without downloading or deriving data. It extends the existing V1 `backup`/`restore` commands rather than adding a second mechanism.

- **Content:** `manifest.json`; a logical PostgreSQL dump in directory format (`pg_dump -Fd`, parallel, compressed) of the geoservice schemas including the catalog; derived rasters (DEM, hillshade mosaics/tiles and manifests); optionally the raw sources (OSM PBFs and GLO-30 tiles), **off by default**, so contours or hillshade can be regenerated with other settings without downloading.
- **Manifest:** pack format version, geoservice version and Git commit, schema migration level, PostgreSQL and PostGIS versions, areas and published revisions with their source dates and licences, contour settings, CRS choices, file list with sizes and SHA-256, whether raw sources are included, creation time (UTC), the creating host's free-text label (no user names or secrets) and the total size.
- **Export:** check destination free space against an estimate first; write to `<name>.partial` and rename atomically when complete and verified. The service may keep running (consistent snapshot via `pg_dump`). Resumable or cleanly restartable. Works on exFAT and NTFS destinations: no symlinks, no POSIX permissions required, Windows-safe file names, files over 4 GB allowed.
- **Verify:** check the manifest, checksums and completeness without restoring.
- **List:** show packs in all configured pack locations with areas, dates, size, compatibility with this install and raw-source presence.
- **Restore:** onto a fresh install or alongside existing data, never silently destructive. Restore into a new database and new data revision, validate (catalog consistency, record counts, sample lookups per area, raster checksums), then switch atomically; keep the previous data until the operator confirms removal. Compatibility rule: restoring into the same or a newer PostgreSQL/PostGIS major and the same or a newer schema level is supported, with migrations run forward afterwards. Anything older or unknown is refused with an actionable message. Verify the cross-version behaviour you claim.
- **Physical (volume-level) copies** are not the pack format, because they tie a backup to exact versions. They may be documented as an expert option only if tested.
- Packs contain no `.env`, passwords, private GPX tracks or logs. Document what the operator must recreate after a reinstall (`.env` via first-time setup, `geoservice.yaml`).
- Measure and document export and restore times and sizes for the calibration import, and estimate for Europe.

## 7. Import pipeline at scale

- **Selection → plan → import.** A dry-run plan lists extracts to download (with sizes from the index), DEM tiles to fetch or reuse, contour and hillshade tiles to generate or reuse, and estimated peak and final disk use and time, checked against free space and the configured budget. Nothing downloads without explicit confirmation.
- **OSM:** download the selected extracts (resumable, checksum-verified, Geofabrik `.md5`), merge them with osmium into one deduplicated file (or use the whole-Europe extract when that is the selection), and import with osm2pgsql flex into a new staging revision. Publish only after validation. At Europe scale, use osm2pgsql's documented large-import settings (flat-nodes file, slim mode with middle tables dropped after import, suitable cache) and verify the current recommendations in the osm2pgsql manual for the installed version (2.1.1 at planning time). Temporary space for flat nodes and middle tables counts towards the peak-space estimate.
- Adding or removing a country re-runs the OSM import for the new selection as a new revision. This is acceptable because updates are rare. Unchanged extracts already on disk are reused.
- **DEM:** fetch only missing tiles; derived tiles, contours and hillshade are reused per tile when source tile and settings are unchanged.
- **Host resources:** detect WSL memory and CPU count at runtime. The reference machine had 32 GB in Windows but only 15 GB visible in WSL (default 50% limit), and 12 CPUs. Warn when memory is too low for the selection and document `.wslconfig` tuning. Never edit `.wslconfig` automatically.
- Validation before publication: per area, nonempty expected layers, sample places from the area config found inside the right admin hierarchy, geometry validity, SRIDs, indexes, coverage, DEM samples not nodata at sample places, contour and hillshade presence for covered tiles.

## 8. Launcher (geoservice.py)

Extend the existing stdlib-only launcher (it must stay runnable with plain Windows Python). Keep its safety rules: never `down -v`, never delete volumes or data, never overwrite `.env`, never print passwords, warn before stopping while an import or backup runs.

New actions:
- **Choose countries:** list areas grouped by region (Balkans, Nordics, Central Europe, …, plus "All of Europe"), with download size, estimated disk use and time, what is already installed, and free space. Save the selection to `geoservice.yaml`.
- **Import selection:** show the dry-run plan, ask for confirmation, run the full pipeline with progress, and show the final dataset status. Clearly allow long runs; resuming after an interruption must work.
- **Data packs:** export (choose a location from `geoservice.yaml`, raw sources on/off), verify, list and restore (with the compatibility check and confirmation).
- **Storage:** the storage report and the pack location settings.
- First-time setup offers "restore from a data pack" as an alternative to importing.

## 9. Definition of done

- A clean clone on a new machine can: run the launcher, set up, restore a data pack from another drive, and answer reverse geocoding and map requests for every area in the pack, offline, without any download.
- An operator can choose countries, import them, and see measured sizes and times. Adding a neighbouring country reuses existing DEM, contour and hillshade tiles and produces no seam duplicates.
- The existing Portugal installation keeps working through the upgrade; old clients sending the V1 region ID keep working or get an actionable error.
- Maps and lookups are correct in Portugal, the Czech Republic and Norway (including north of 60°N) and in Cyrillic/Greek-script areas; projection, scale, hillshade and labels verified visually.
- No machine-specific value in code or tracked files; `geoservice.yaml` is untracked with a documented example.
- README, docs/architecture.md, docs/data-sources.md, docs/maintenance.md and docs/implementation-status.md describe V2 with measured numbers, and the whole-Europe procedure is documented with honest estimates. If a whole-Europe import has not been run, mark it as pending operator acceptance.
