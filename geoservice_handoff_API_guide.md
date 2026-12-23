# Geoservice API handoff for map and photo-metadata clients

Geoservice answers three questions for a client application: “What is at these coordinates?”, “Where was this track at the capture time?” and “Can I have a finished map of this track?” A client needs an HTTP connection to the service. It can run independently of PostGIS, GDAL, PyQGIS, the style files and the geographic data directory.

This guide describes the **Local GIS API 0.5.0**. Set a base URL in the client. The examples use `GEOSERVICE_BASE_URL` as a **client-side** setting, defaulting to `http://127.0.0.1:8000`. There is no version prefix or API key. The deployed service provides its exact machine-readable contract at `GET /openapi.json` and offline reference pages at `/docs` and `/redoc`.

## Choose the call by the input you have

| Client input or question | HTTP call | What to consume |
| --- | --- | --- |
| Is the service running, and which components are usable? | `GET /health` | HTTP status, `ready`, individual `components` and `degraded` |
| Which geography, revisions and licenses are installed? | `GET /datasets` | Region coverage, active sources, layer metadata, attribution and cached freshness |
| Known GPS position, including GPS already in a photo | `GET /reverse-geocode` | Place hierarchy, nearby candidates, surface elevation, metadata suggestions |
| GPX plus capture times, including photos without GPS | `POST /geocode/track` | Ordered per-capture matches, coordinates, time quality and the same enrichment as a point lookup |
| GPX geometry and a desired map style | `POST /maps/gpx` | PNG, SVG or PDF bytes plus source, frame and warning headers |

**Map creator.** Upload the GPX once per requested export. Display or save the returned bytes, preserve the credits, and surface coverage warnings. The map endpoint accepts untimed tracks. Calling the timestamp endpoint first is unnecessary.

**EXIF/IPTC/XMP client.** Read capture times, offsets, existing GPS and image identifiers locally. Submit timestamps in a batch with opaque IDs. Review the returned matches and suggestions before choosing which tags to write. File selection, image decoding, metadata encoding, sidecars, conflict resolution, backups and preservation of originals belong to the client. Geoservice accepts no photo, image path or directory, and never modifies a photograph.

The service resolves points against installed area masks. The verified installations cover **mainland Portugal and Montenegro** using local OSM features, area masks from the versioned DGT mainland boundary or OSM, and a prepared Copernicus GLO-30 surface model and its derivatives. Madeira, the Azores and Spain are outside this dataset. Query and render requests work offline after import. There is no forward address search, per-feature download endpoint, live tile service, interactive map UI, routing, road snapping or trail-node API. A GPX time match outside mainland coverage can still yield useful GPS.

## Connect and inspect availability

The default deployment publishes the API on host IPv4 loopback for WSL and Windows clients. Inside a client container, `127.0.0.1` addresses that container. Configure a reachable base URL for that deployment, for example `http://gis:8000` for a client explicitly attached to the geoservice Compose network. Separate Compose projects do not share that network by default. Keep database credentials and operator paths out of the client. For a browser app served from another origin, make the calls through its own backend. The shipped API has no cross-origin browser middleware, authentication or public-hosting configuration.

```bash
export GEOSERVICE_BASE_URL="${GEOSERVICE_BASE_URL:-http://127.0.0.1:8000}"
curl -fsS "$GEOSERVICE_BASE_URL/health"
curl -fsS "$GEOSERVICE_BASE_URL/datasets"
```

### GET /health

No arguments are needed. HTTP 200 means the database and schema are usable. The JSON object contains `status`, `database`, `schema_version`, `postgis_version`, `region`, `ready`, `reason`, `components[]` and `degraded[]`. An empty installation returns 200 with `ready: false` and `reason: "no_geographic_data"`. Top-level readiness covers mainland OSM. `area_readiness` gives OSM readiness for each registered area. A working street map can coexist with missing terrain. Each component entry gives `component`, `state`, `ready`, `freshness` and nullable UTC `checked_at`. Missing or failed components can appear in `degraded` while other functions remain available. A database or schema failure returns 503.

Ordinary health reads cached freshness locally. Only an **explicit operator action** should call `GET /health?check_updates=true`. This may contact a provider for small metadata and update the check cache. The success header `X-Update-Check` is `updated`, `cached` or `in_progress`. The latter returns the last committed result. Default cache TTL is one hour and the provider deadline is eight seconds. An unreachable provider can yield `unknown` while local requests keep working. Omit the flag in polling and offline workflows.

### GET /datasets

Takes no parameters. HTTP 200 returns `{"regions":[...]}`. Select the region by canonical ID, e.g. `europe/pt/mainland`, and datasets by `component`, independent of array order.

| Field in a region or dataset | How the client should use it |
| --- | --- |
| Region `name`, `country_code`, `bbox`, `coverage`, `storage` | The bbox is WGS84 west, south, east, north. Actual support follows the mask, including its boundary. Use the lookup's coverage decision near borders. `coverage` carries version, source, license and credit. `storage` is an operator hint. |
| `datasets[].component`, `ready` | `osm`, `dem`, `contours`, `hillshade`. Use the live boolean to enable geography-dependent actions. An in-coverage point needs OSM. Terrain requirements depend on the map style. |
| `state`, `latest_attempt` | Latest import state is `absent`, `importing`, `ready` or `failed`. A failed refresh can leave an older active revision ready. |
| `active` | Null before publication. Otherwise includes the shared revision’s `area_ids`, its artifact `owner_area`, `revision_id`, UTC `imported_at`, `source` and `layers[]`. Source metadata includes provider, version, dates when known, digests, bytes, license and attribution. Layers carry SRIDs, counts or raster resolution, vertical reference and base contour interval as applicable. Table and file references are server-local. |
| `freshness`, `checked_at` | `not_checked`, `unknown`, `current` or `newer_available`. An available newer OSM extract does not invalidate the installed one. Derived contours and hillshade need the active parent DEM. An incomparable DEM provider release can remain `unknown`. |

For reproducible results retain the revision IDs **from the operation**, the coverage version and matching catalog provenance. Revision IDs are local to an installation. A refresh can occur between an inventory call and a subsequent export. If the IDs differ, keep the operation's IDs and avoid attaching provenance from a different revision. Style files are operator-editable, so a preset ID alone cannot identify its exact appearance across time.

## GET /reverse-geocode — an existing coordinate

Supply query parameters. `lat` and `lon` are named WGS84 decimal degrees (EPSG:4326). West and south are negative.

| Parameter | Type and bounds |
| --- | --- |
| `lat`, `lon` | Required finite numbers, inclusive −90…90 and −180…180 respectively |
| `region` | Optional. Omit for automatic detection or supply an installed ID from `/datasets`. The legacy alias `europe/portugal/mainland` selects `europe/pt/mainland`. |
| `radius_m` | Optional metres, inclusive 0…5000, default 500. Zero selects touching nearby features. This controls the candidate search, not administrative containment. |
| `lang` | Optional. Defaults to the area’s configured language (`pt` for Portugal). Two or three lowercase letters, optionally followed by a hyphen and two uppercase letters, e.g. `en`, `pt-PT`. |

```bash
curl -fsS --get "$GEOSERVICE_BASE_URL/reverse-geocode" \
  --data-urlencode lat=38.72 --data-urlencode lon=-9.14 \
  --data-urlencode lang=pt --data-urlencode radius_m=250
```

A point result includes `raw_admin_levels` with source level/ID/name for each selected level. Curated policies map these to the named hierarchy fields, and generic countries only map country level 2. For overlapping masks the service prefers a published OSM membership, then a subarea, then smaller spheroidal area, then canonical ID. An automatic miss across multiple masks yields null region and coverage version. A point result has `region`, `coverage` (`inside` or `outside`), `coverage_version`, nullable `osm_revision`, `hierarchy`, `nearby[]`, nullable `elevation`, `metadata` and `warnings[]`. Read the coordinates from `metadata.gps.latitude` and `metadata.gps.longitude`. HTTP 200 outside the mask retains them, returns empty candidates and null place and elevation values, and includes `outside_coverage`. HTTP 503 `osm_unavailable` means the point is inside and OSM is unavailable. A missing DEM alone allows the point lookup to succeed.

**Place fields.** Both enrichment routes identify the applied policy in `hierarchy.mapping` and preserve covering OSM levels in `raw_admin_levels`. [Country semantics and metadata mapping](docs/api.md#get-reverse-geocode)

In Portugal’s `hierarchy`, OSM administrative levels 2, 6, 7 and 8 supply `country`, `district`, `municipality` and `parish`. `country_code` comes from the mask. `region` prefers a covering level 4, then the district, with `region_kind` equal to `administrative_region`, `district` or null. `locality` requires a covering place polygon or a coincident place point. A returned area has `osm_type` (N/W/R), `osm_id`, nullable `name`, `admin_level` and nullable `border_type`. Localities have the first three fields. Missing levels are null. Shared boundaries count as contained. The smallest covering area at the level wins, then source type and numeric ID break ties. Warnings include `overlapping_admin`, `unnamed_admin` and `missing_municipality`.

**Nearby features.** Up to 20 named POIs and natural features carry `osm_type`, `osm_id`, `feature_class`, `name` and spheroidal `distance_m` to the geometry. Ties use type and ID. A containing polygon can be zero metres away. Name selection tries the requested language, its base language, the original name and then the area’s configured languages. Preserve accents and treat nearby names as candidates for review.

**Height.** `elevation` contains `status`, `revision`, `elevation_m`, `units`, `source`, `method` and `vertical_reference` when inside. Only `status: "ok"` supplies a usable value, including a legitimate zero. The production DEM samples the nearest prepared 30 m pixel, in metres relative to EGM2008. A surface can include trees or buildings. Other states are `not_imported` (no published DEM), `unavailable` (artifact unusable), `outside_raster`, `absent_at_source` (cell omitted from provider index) and `nodata`. These produce a null value and a corresponding `dem_<status>` warning. Outside the regional mask the entire elevation object is null.

## POST /geocode/track — GPX and capture times

Send **multipart/form-data** with exactly one file part named `gpx` and one **text** part named `options` containing serialized JSON. Let the HTTP library set the multipart boundary. The service uses the file bytes. A file path, raw JSON request body, JSON file attachment, or one form field per option will not work.

| JSON option | Contract |
| --- | --- |
| `timestamps` | Required nonempty array of objects with `id` (string, 1–128 characters) and `captured_at` (ISO timestamp). Use opaque IDs that map back to local images. Repeated IDs are allowed and input order is preserved. A bad or missing time only invalidates that item. An invalid ID or unknown option rejects the request. |
| `camera_timezone` | Installed IANA zone, e.g. `Europe/Lisbon`, needed for capture times without an offset. An aware timestamp uses its supplied offset. Ambiguous or nonexistent local times are rejected per item. Obtain the actual offset before retrying. |
| `clock_offset_seconds` | Number −86400…86400, default 0. **Corrected instant = interpreted camera instant + clock_offset_seconds**, applied in UTC. A camera five seconds fast needs `-5`. |
| `max_gap_seconds` | Number greater than 0 and at most 3600, default 30. Maximum interval between adjacent GPX samples used for interpolation. Exact matches remain valid beside long gaps. |
| `lang`, `radius_m` | Same bounds and defaults as the point query. The batch shares one geographic snapshot and detects the area at each position. There is no batch `region` option in this version. |

Use `YYYY-MM-DDTHH:MM:SS` with optional 1–6 fractional digits and optional `Z` or `±HH:MM`. For example, convert camera text `2025:01:02 10:00:02` plus subsecond digits `500` and a known UTC offset to `2025-01-02T10:00:02.500+00:00`. If no offset was recorded, send local wall time and the operator-confirmed camera timezone. Appending `Z` would assert the clock was set to UTC. The corrected instant is for matching. Preserve the original capture time separately.

### Try both uploads with one invented GPX

Run the following examples in a new scratch directory in Bash with the base URL set above. This small, non-personal GPX is the entire test input. It can travel with this guide.

```bash
cat > demo.gpx <<'GPX'
<gpx xmlns="http://www.topografix.com/GPX/1/1" version="1.1" creator="client-demo">
  <trk><trkseg>
    <trkpt lat="38.720" lon="-9.140"><ele>20</ele><time>2025-01-02T10:00:00Z</time></trkpt>
    <trkpt lat="38.722" lon="-9.138"><ele>30</ele><time>2025-01-02T10:00:10Z</time></trkpt>
  </trkseg></trk>
</gpx>
GPX
curl -fsS "$GEOSERVICE_BASE_URL/geocode/track" \
  -F 'gpx=@demo.gpx;type=application/gpx+xml' \
  -F 'options={"timestamps":[{"id":"a","captured_at":"2025-01-02T10:00:07.500Z"},{"id":"b","captured_at":"2025-01-02T09:00:00Z"}],"clock_offset_seconds":-5}'
```

With a working database, item `a` corrects to 10:00:02.500 UTC. It lies 25% of the way along a 10 s gap, near 38.7205, −9.1395, with a GPX height of 22.5 m. Its status is `matched` when OSM is usable or `data_unavailable` when OSM is absent. Item `b` returns `no_match` and `outside_time_range`. Geography and DEM values vary with the installed data.

The `items[0].match` object for this request looks as follows, with coordinates rounded for display. The independently sampled height, when available, lives under `items[0].enrichment.elevation.elevation_m`.

```json
{
  "kind": "interpolated", "segment": 1,
  "start_utc": "2025-01-02T10:00:00Z", "end_utc": "2025-01-02T10:00:10Z",
  "gap_seconds": 10.0, "fraction": 0.25,
  "lat": 38.7205, "lon": -9.1395, "gpx_elevation_m": 22.5
}
```

**What counts as a track.** Both upload endpoints read `gpx/trk/trkseg/trkpt` from GPX 1.0, 1.1 or unqualified XML. Waypoints, planned routes and extensions do not supply track geometry. Timestamp matching requires offset-aware GPX times, strictly increasing within each usable segment. Empty segments and segments missing any point time are skipped in full. A malformed time, invalid coordinate or malformed elevation rejects the upload. Separate segments may arrive out of chronological order but their time ranges must be disjoint, including endpoints. An exact match uses the recorded point. Otherwise the service interpolates latitude and shortest-direction longitude linearly by elapsed UTC fraction within one segment and the allowed gap. It never extrapolates or bridges a break. GPX height interpolates only when both bracket samples have height.

**Read each item even on HTTP 200.** The response includes `crs`, `camera_timezone`, `clock_offset_seconds`, `max_gap_seconds`, `skipped_segments` and ordered `items[]`. Each item has `id`, `status`, `reason`, `corrected_utc`, `match`, `rejected_bracket` and `enrichment`. Treat null fields as unavailable.

| Item status | Client action |
| --- | --- |
| `matched` | Use `match.lat/lon` and review `enrichment.metadata` and `enrichment.warnings`. Enrichment already contains the full point response. A second reverse-geocode request is redundant. |
| `out_of_coverage` | A GPX match exists. Keep its GPS if desired. Nested enrichment reports outside coverage with no place suggestions. |
| `data_unavailable` | Match exists, enrichment is null, reason is `osm_unavailable`. GPS can still be used. Offer a later enrichment retry once data is loaded. |
| `no_match` | Leave this capture's GPS unchanged. Reason is `outside_time_range`, `segment_break` or `gap_exceeded`. The latter two include the rejected bracket's UTC endpoints and gap. |
| `invalid_timestamp` | Leave this capture unchanged and show `invalid_iso_timestamp`, `timezone_required`, `ambiguous_local_time` or `nonexistent_local_time` as appropriate. Other items can succeed. |

`match` carries `kind` (`exact` or `interpolated`), one-based file-order `segment`, `start_utc`, `end_utc`, `gap_seconds`, `fraction`, `lat`, `lon` and nullable `gpx_elevation_m`. Exact matches have equal bracket times and zero gap/fraction. Use gap and match kind when offering a review threshold. The GPX observation has unspecified datum and accuracy. `enrichment.elevation` is sampled independently from the local DEM.

### Mapping suggestions into the photo client

The same `metadata` object is returned by a point lookup and inside a matched item's `enrichment`. These are suggestions about the camera position. They supply neither a street address nor a verified subject location.

| Returned field | Client mapping decision |
| --- | --- |
| `metadata.gps.latitude`, `.longitude`, `.crs` | Signed WGS84 degrees. If the EXIF writer requires degrees/minutes/seconds and separate refs, encode the absolute values, N/S from latitude and E/W from longitude. Coordinate zero is valid. |
| `metadata.gps.altitude_m`, `.altitude_source` | Set only when DEM sampling succeeds. If the client chooses to write altitude, choose explicitly between this surface estimate and `match.gpx_elevation_m`. Retain source, units and available vertical reference. Do not mix the two or write zero for missing height. |
| `metadata.location.country_name`, `.country_code` | Country name and two-letter code when available. Convert in the client if the target metadata profile expects a different code system. |
| `metadata.location.province_state`, `.city_municipality`, `.sublocation` | Suggested province/state is the selected administrative region or district. Municipality can differ from a settlement called “City”. Sublocation prefers a named locality then parish. Choose fields consistent with the client's metadata profile and retain nulls for missing names. |
| `metadata.keyword_candidates[]` | Deduplicated nearby names in search order. Present for review before adding keywords or describing what appears in an image. |

## POST /maps/gpx — render a map

Send **multipart/form-data** with one `gpx` file and distinct plain-text fields. Unlike the batch endpoint there is **no `options` JSON field**. The service uses track geometry in document order, preserves segment breaks, and supports untimed and single-point tracks. Rendering requires an intersection with an installed area mask. A partly covered track retains its full geometry. A wholly outside track returns HTTP 422. Route extent allows 900 km per axis before padding. Every fitted frame has a 4,500 km per-axis limit.

| Form field | Values |
| --- | --- |
| `style` | Required preset ID. `minimalist` emphasizes the route, `street` roads and buildings, `monochrome` grayscale print, `topographic` relief and contours. |
| `format` | Required: `png` → `image/png`, `svg` → `image/svg+xml`, `pdf` → `application/pdf`. |
| `width_px`, `height_px`, `dpi` | Optional integers, each side 256–8192 px and 72–600 DPI. Product ≤16 million pixels or the lower operator limit. Leave at least 90 × 90 mm within preset margins and enough space for title, credits and furniture. |
| `projection` | Optional `local` (default WGS84 UTM by route centre) or `country` (EPSG:3035). Applies to route extents. Read the actual EPSG code from the response. |
| `extent` | Optional `route` (default) or `country`. Country fits the installed mask and route together in EPSG:3035. |
| `padding_m` | Optional 10…50000 metres per side in the selected map CRS. The extent expands further to preserve aspect and minimum extent. |
| `title` | Optional single printable line, at most 120 characters. It must fit the page and the preset can hide it. |

Omitting layout overrides uses the current preset. The server loads the selected operator-managed YAML for each render. Requests cannot upload styles, pick data paths or alter layers individually. Every render needs OSM. The topographic preset always needs a ready DEM and, with shipped settings, matching contours and hillshade. Other presets enabling those layers acquire the corresponding requirements. Offer a different preset explicitly when terrain is unavailable.

```bash
curl -fsS "$GEOSERVICE_BASE_URL/maps/gpx" \
  -F 'gpx=@demo.gpx;type=application/gpx+xml' -F style=street -F format=pdf \
  -F 'title=Lisboa' -D demo-map.headers -o demo-map.pdf
```

On HTTP 200 the body is the finished file, with `Cache-Control: no-store` and a safe `Content-Disposition` filename such as `route-street.pdf`. The client chooses whether and where to save it. On failure the body is JSON. Check status and media type before treating bytes as a map.

| Success header | Meaning |
| --- | --- |
| `X-Map-Style`, `X-Map-Sources` | Applied preset and a compact JSON object of revision IDs for the used components plus the string `coverage` version. Parse sources as JSON. |
| `X-Map-CRS`, `X-Map-Bbox` | The actual EPSG code and comma-separated west,south,east,north in **projected metres**. Do not interpret these as GPS coordinates. |
| `X-Map-Detail` | `detailed` or `overview`. Country extents and small-scale route views use generalized local layers. |
| `X-Map-Frame` | Comma-separated left,top,width,height in nominal page pixels from the top left. The bbox covers this map rectangle, excluding page furniture outside it. |
| `X-Map-Warnings` | Empty string or comma-separated codes. `partial_track_coverage` or `partial_frame_coverage` means geometry or frame extends beyond the mask. `partial_terrain` means partial raster coverage. `missing_<layer>` and `no_visible_context` flag missing local basemap context. |

PNG fixes layout and fonts into pixels. SVG/PDF can retain vector paths and text, while hillshade, transparency and label effects can rasterize. SVG text may shift with viewer fonts. Keep the readable OSM, DGT and applicable terrain attribution on exported or embedded pages. Use the installed catalog for source licenses and credits.

## Python client example

Run this script beside `demo.gpx` in the scratch directory. It uses Python 3 and the client-side `httpx` package. The same calls work from a GUI, command-line tool or background job. This example prints statuses and available metadata field names and saves a PNG locally. It uses a generic upload filename and keeps private inputs out of error messages.

```python
import json
import os
from pathlib import Path

import httpx

base = os.environ.get("GEOSERVICE_BASE_URL", "http://127.0.0.1:8000")
options = {
    "timestamps": [
        {"id": "a", "captured_at": "2025-01-02T10:00:07.500"},
        {"id": "b", "captured_at": "2025-01-02T09:00:00Z"},
    ],
    "camera_timezone": "Europe/Lisbon",
    "clock_offset_seconds": -5,
    "max_gap_seconds": 30,
}

def check(response):
    if response.status_code != 200:
        try:
            error = response.json()
        except ValueError:
            raise RuntimeError(f"HTTP {response.status_code}: unexpected response") from None
        raise RuntimeError(f"HTTP {response.status_code}: {error['code']} — {error['message']}")
    return response

with httpx.Client(base_url=base, timeout=httpx.Timeout(90, connect=5), trust_env=False) as api:
    health = check(api.get("/health")).json()
    print("Geography ready:", health["ready"], "degraded:", health["degraded"])

    with Path("demo.gpx").open("rb") as track:
        response = api.post("/geocode/track",
                            files={"gpx": ("route.gpx", track, "application/gpx+xml")},
                            data={"options": json.dumps(options)})
    for item in check(response).json()["items"]:
        print(item["id"], item["status"], item["reason"])
        if item["match"] is not None:
            gps = (item["match"]["lat"], item["match"]["lon"])
            # Offer gps and match quality for review in the client.
        if item["enrichment"] is not None:
            suggestions = item["enrichment"]["metadata"]
            print("Available location fields:",
                  [key for key, value in suggestions["location"].items() if value is not None])

    if health["ready"]:
        with Path("demo.gpx").open("rb") as track:
            response = check(api.post("/maps/gpx",
                                      files={"gpx": ("route.gpx", track, "application/gpx+xml")},
                                      data={"style": "street", "format": "png"}))
        if response.headers["Content-Type"].split(";")[0] != "image/png":
            raise RuntimeError("Unexpected map media type")
        Path("demo-map.png").write_bytes(response.content)
        warnings = list(filter(None, response.headers["X-Map-Warnings"].split(",")))
        sources = json.loads(response.headers["X-Map-Sources"])
        print("Map sources:", sources, "warnings:", warnings)
```

## Error handling, limits and client tests

Request-level errors include a stable `code` and a readable `message`. For example, an inside point on an empty installation returns HTTP 503 with the following JSON. A health or inventory 503 can include additional database and schema fields. Branch on HTTP status and code. Per-item timestamp outcomes travel in a successful batch response.

```json
{"code":"osm_unavailable","message":"Import the mainland OSM component and retry."}
```

| HTTP | Codes and recovery |
| --- | --- |
| 404 / 405 | `not_found`, `method_not_allowed`. Check the base URL, path and HTTP method. |
| 413 | `upload_limit`, `xml_limit`, `point_limit`, `timestamp_limit`, `map_pixel_limit`, `map_feature_limit`. Reduce the specified input. For timestamp count, split captures into batches and send the track with each. For excess map features, shorten the route or reduce geographic extent/detail. |
| 415 | `multipart_required`. Use multipart and let the library generate the boundary. |
| 422 | `invalid_input`, `unsupported_region`, `invalid_options`, `invalid_map_options`, `invalid_multipart` or `invalid_gpx`. Correct the request. Timed input errors include `no_timed_segments`, `nonmonotonic_segment`, `overlapping_segments`. Map errors include `empty_track`, `outside_coverage`, `route_extent`, `layout_too_small` and `title_too_long`. An invalid combination of otherwise bounded layout settings can still fail validation. |
| 429 | `renderer_busy`. The service admits one render at a time. Queue in the client or retry with bounded backoff and jitter. There is no server job ID or polling route. |
| 503 | `database_unavailable`, `schema_unavailable`, `map_database_unavailable` or a named component such as `dem_unavailable`, `contours_unavailable`, `hillshade_unavailable` or `osm_unavailable`. Inspect readiness. Operator action may be needed. For `invalid_style` or `incompatible_contours`, repair the preset/data combination. For `terrain_nodata` or `terrain_outside_raster`, change extent or choose a suitable preset. |
| 503 / 500 | `track_timeout`, `upload_timeout`, `render_timeout` (503) call for a smaller request or a reviewed deadline. `renderer_failed`, `font_unavailable`, `layer_failed`, `export_failed` (503) or `internal_error` (500) warrant operator diagnostics. Avoid continuous retries. |

**Default budgets.** Both endpoints allow a 10 MiB GPX file, 100,000 track points, 500,000 XML elements and nesting depth 64. DTDs/entities are rejected. The batch allows 1,000 captures, a 1 MiB options field and a 60 s processing/upload budget. Map uploads allow 4 KiB per text field. The default map budget is 16 million pixels and 50,000 source features, with separate 60 s upload and render deadlines. Operators can adjust applicable limits. Give the client separate connection and read timeouts and allow time for the configured render budget. There is no upload token or stored track to reuse. Reopen or rewind the GPX stream for each request.

**Privacy.** An ordinary integration needs only local HTTP. Keep original photos, absolute paths and camera filenames on the client. Use opaque request IDs. Treat query URLs, timestamps, GPX contents, returned metadata, rendered maps and bbox headers as private when choosing logs or caches. The service releases uploads and temporary render files after each request. Preserve a result on the client only as intended.

**Checks to run when integrating a new client:**

1. Verify the configured host via `/health`, then list active components via `/datasets`. Support the healthy-but-empty response and an unreachable service separately. Clients can run timestamp matching on an empty geographic catalog when the database is working.
2. Run the two-capture example. Assert input order, corrected instant, fraction, approximate coordinates, separate GPX height and the unmatched reason. Try a naive time without a zone and check that other captures still succeed.
3. Look up Madeira at `lat=32.65&lon=-16.91`. Expect HTTP 200, `coverage: "outside"`, retained GPS and no elevation. For an inside point with no DEM, retain place results and null altitude. Keep existing photo tags unchanged for missing suggestions.
4. Render the sample with a shipped street preset and ready OSM. Verify HTTP status, media type, nonempty image or PDF, headers and credits. Try an untimed track, malformed XML and unavailable topographic terrain. Show errors separately from saved files.
5. For a reproducible backend fixture, an operator with the geoservice checkout can run `bash tests/acceptance/fixture.sh` there. It builds an isolated synthetic installation, checks all presets and formats across restart, and tears it down. It does not populate the normal service. For a connected client always inspect the actual installation. Full nationwide terrain acceptance was pending at the 0.2.0 release handoff.
