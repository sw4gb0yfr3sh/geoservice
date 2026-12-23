# Local GIS API · 0.5.0

Ordinary health and inventory requests read the local catalog. Health also accepts an explicit metadata check. The [OpenAPI document](http://127.0.0.1:8000/openapi.json) describes the full response schemas, nullable fields and enumerations. [Swagger UI](http://127.0.0.1:8000/docs) is available offline.

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/datasets
```

```python
import json
from urllib.request import urlopen

with urlopen("http://127.0.0.1:8000/datasets", timeout=15) as response:
    for region in json.load(response)["regions"]:
        for item in region["datasets"]:
            print(region["id"], item["component"], item["ready"], item["state"])
```

## GET /datasets

HTTP 200 returns the same JSON object as `datasets list --json` and the generated manifest. `regions[]` holds `id`, `country_code`, `name`, `bbox` (WGS84 west, south, east, north), `coverage` (packaged mask filename, SRID, version, provenance, source and file hashes, attribution and license), `storage` relative to DATA_ROOT and `datasets[]`. See [coverage and limitations](data-sources.md). Example of one full dataset entry in an empty installation follows.

```json
{
  "component": "osm",
  "state": "absent",
  "ready": false,
  "freshness": "not_checked",
  "checked_at": null,
  "active": null,
  "latest_attempt": null
}
```

- `state` describes the latest attempt. It can be `absent`, `importing`, `ready` or `failed`. `latest_attempt` includes the revision ID, state, start, optional finish and optional safe error.
- `ready` indicates a usable published revision. A terrain product can retain an active reference while unavailable. A failed or ongoing refresh can coexist with `ready: true`. `active` contains the published revision ID, UTC import time, source and layers. Source fields include provider, public URLs, version, optional date, SHA-256, bytes, optional parent revision, files, license and attribution. For OSM, `data_timestamp` is the PBF replication time or latest object time when known, `provider_md5` is the dated download checksum (null for local inputs) and `import_profile` identifies the processing settings. Each layer has a name, SRID, warnings and either a logical table or a file. Published OSM layers are validated together. A missing cataloged OSM table makes the component unavailable. Reimport a verified source to repair it. The table references point to the immutable revision. Counts, bytes, resolution and base interval in metres are supplied where applicable. A revision lists its `area_ids` and `owner_area`. Area VRTs are relative to the owner’s `storage` directory. Shared `sources/dem/…` and `raster.tiles[].file` paths are relative to DATA_ROOT. Multiple areas may share a revision ID. Tables are identifiers, never SQL fragments.
- Freshness is independent of readiness. Values are `not_checked`, `unknown`, `current` or `newer_available`. The latter three carry a cached UTC `checked_at`. An unknown result cannot establish currency. No provider check runs here.

For terrain, `source.tile_sha256` maps original TIFF names to digests on the DEM revision. Derived products name the DEM via `source.parent_revision`. Layers carry `processing`, `vertical_reference` and optional `raster` metadata including projected bounds, dimensions, nodata, overview factors, valid pixel count and checksum. See [terrain processing](data-sources.md#processing-and-sampling). Raster readiness checks presence and size. Contours require the revision relation and, on mainland Portugal, the compatibility view. Derived products require the matching usable DEM. Their `current` describes local generation against that DEM. Publishing a new DEM marks old derivatives `newer_available` and unusable until regenerated. A missing file can change live readiness before the next manifest sync.

## GET /health

`check_updates` is an optional boolean, default `false`. A plain request always uses the cached source statuses. To request a check, use:

```bash
curl -fsS -i 'http://127.0.0.1:8000/health?check_updates=true'
```

The explicit request returns the same JSON schema and the header `X-Update-Check` with `updated`, `cached` (inside the TTL) or `in_progress` (another checker or backup holds the lock). In the latter case the response shows the last committed cache. An unreachable provider returns `unknown` with a fresh `checked_at` on a completed check. It leaves local availability and HTTP health status unchanged. The request updates freshness metadata and its mirror. The provider deadline defaults to 8 seconds, and TTL defaults to one hour. [Configuration and comparison rules](maintenance.md#check-for-updates)

HTTP 200 indicates that PostGIS and the schema are available. Example after initial startup follows.

```json
{
  "status": "ok",
  "database": "connected",
  "schema_version": "007_terrain_tiles.sql",
  "postgis_version": "3.7.0",
  "ready": false,
  "reason": "no_geographic_data",
  "region": "europe/pt/mainland",
  "area_readiness": {"europe/pt/mainland":false},
  "components": [
    {"component":"osm","state":"absent","ready":false,"freshness":"not_checked","checked_at":null},
    {"component":"dem","state":"absent","ready":false,"freshness":"not_checked","checked_at":null},
    {"component":"contours","state":"absent","ready":false,"freshness":"not_checked","checked_at":null},
    {"component":"hillshade","state":"absent","ready":false,"freshness":"not_checked","checked_at":null}
  ],
  "degraded": ["osm","dem","contours","hillshade"]
}
```

Top-level readiness and component details retain their mainland scope. `area_readiness` gives OSM readiness for each registered area. Use `/datasets` for component detail by area. Check individual components before terrain-dependent operations. With only terrain available the reason is `osm_unavailable`. With OSM available the reason is null. Degraded lists unavailable components (including optional hillshade) and those with a pending or failed attempt. These flags describe inventory availability.

Health and inventory return HTTP 503 for connectivity or schema failure, including an incomplete catalog. Example for lost connectivity follows.

```json
{"code":"database_unavailable","message":"Check the db service, credentials and connection settings.","status":"unavailable","database":"unavailable","schema_version":null,"ready":false}
```

For `schema_unavailable`, the database is connected. Check migrations and the packaged definition. Unexpected HTTP 500 responses carry `code: internal_error` and a safe message. HTTP 404 and 405 use `not_found` and `method_not_allowed`.

## GET /reverse-geocode

Supply named WGS84 decimal degrees `lat` (−90 to 90) and `lon` (−180 to 180). Omit `region` to select the covering installed area. Supply a canonical ID from `/datasets` to restrict the search. The V1 spelling `europe/portugal/mainland` is an alias for `europe/pt/mainland`. Replies use canonical IDs. The inclusive POI search radius `radius_m` accepts 0 to 5000 metres and defaults to 500. Zero selects only features touching the point. The optional `lang` defaults to the area’s first configured language (Portuguese on the mainland) and accepts a lowercase two- or three-letter language with an optional uppercase country suffix, such as `pt-PT`.

```bash
curl -fsS 'http://127.0.0.1:8000/reverse-geocode?lat=38.72&lon=-9.14&lang=en&radius_m=200'
```

```python
import json
from urllib.parse import urlencode
from urllib.request import urlopen

query = urlencode(dict(lat=38.72, lon=-9.14, lang="en", radius_m=200))
with urlopen(f"http://127.0.0.1:8000/reverse-geocode?{query}", timeout=15) as response:
    point = json.load(response)
print(point["metadata"]["location"])
```

Response from the repository's synthetic OSM fixture with an empty terrain catalog:

```json
{
  "region": "europe/pt/mainland", "coverage": "inside",
  "coverage_version": "CAOP2025-50m-v1", "osm_revision": 1,
  "raw_admin_levels": [{"osm_type":"R","osm_id":201,"name":"Município Teste","admin_level":"7","border_type":null}],
  "hierarchy": {
    "mapping": "europe/pt", "covering_place": {"osm_type":"N","osm_id":1,"name":"Lisbon"},
    "country": null, "country_code": "PT", "region": null, "region_kind": null, "district": null,
    "municipality": {"osm_type":"R","osm_id":201,"name":"Município Teste","admin_level":"7","border_type":null},
    "parish": null, "locality": {"osm_type":"N","osm_id":1,"name":"Lisbon"}
  },
  "nearby": [{"osm_type":"N","osm_id":4,"name":"Test Cafe","feature_class":"cafe","distance_m":141.01904334}],
  "elevation": {"status":"not_imported","revision":null,"elevation_m":null,"source":"Copernicus DEM GLO-30 DSM","units":"m","method":"nearest pixel of the projected 30 m surface model","vertical_reference":"EGM2008 height (EPSG:3855), metres"},
  "metadata": {
    "gps":{"latitude":38.72,"longitude":-9.14,"crs":"EPSG:4326","altitude_m":null,"altitude_source":null},
    "location":{"country_name":null,"country_code":"PT","province_state":null,"city_municipality":"Município Teste","sublocation":"Lisbon"},
    "keyword_candidates":["Test Cafe"]
  },
  "warnings":["dem_not_imported"]
}
```

**Area selection.** Detection uses boundary-inclusive PostGIS coverage. When several masks cover the point, areas with a published OSM membership take precedence. Within that group, a subarea wins over a country, followed by smaller spheroidal area and bytewise canonical ID. This lets a newly installed country serve a point inside an empty packaged subarea. An explicit registered area can return outside even if another area covers the point. An unregistered area returns 422 `unsupported_region`. On an automatic miss with several registered masks, `region` and `coverage_version` are null. With a sole mask, outside responses still identify it. Each timestamp match follows the same selection rules.

`raw_admin_levels` contains the selected source object at each covering numeric level, including unmapped levels. Curated country definitions map these to the existing nullable hierarchy fields. Without a curated policy only the country level is interpreted; place geometry and named nearby features still apply. The actual covered countries depend on installed masks. Adding a configuration file alone registers no geographic data. [Country definitions](../config/areas/)

**Country policies used for points and timestamp matches**

The mapping ID in `hierarchy.mapping` identifies the policy. Each curated policy assigns level 2 to country. The table shows the remaining OSM levels and the language preference order. A dash leaves the semantic slot empty. When the region is absent, a mapped district can supply `region` with `region_kind=district`.

| Area | Languages | Region | District | Municipality | Parish | Locality |
|---|---|---:|---:|---:|---:|---:|
| Albania | sq | — | 4 | 7 | — | — |
| Bosnia and Herzegovina | bs, hr, sr | 4 | 5 | 7 | — | 9 |
| Bulgaria | bg | 4 | — | 5 | — | 8 |
| Czechia | cs | 4 | 5 | 8 (Prague exception below) | — | — |
| Greece | el | 5 | 6 | 7 | — | — |
| Croatia | hr | — | 4 | 7 | — | 8 |
| Montenegro | cnr, sr | — | — | 6 | — | 8 |
| North Macedonia | mk, sq | — | — | 7 | — | 8 |
| Norway | nb, nn, no | — | 4 | 7 | — | — |
| Portugal | pt | 4 | 6 | 7 | 8 | — |
| Romania | ro | — | 4 | 8 | — | 9 |
| Serbia | sr | 4 | 6 | 8 | — | 9 |
| Slovenia | sl | — | 7 | 8 | — | — |
| Kosovo | sq, sr | — | 4 | 6 | — | — |
| Generic | native name | — | — | — | — | — |

Prague's OSM relation 435514 serves as both region and municipality. When there is no covering level-8 municipality, both fields reference that level-4 relation and preserve its OSM ID and raw level. The same rule supplies the track result and IPTC/XMP city suggestion. [Praha relation](https://www.openstreetmap.org/relation/435514)

A generic area returns `mapping="generic"` and the selected raw levels. A missing municipality warning applies only to policies that map a municipal level. Outside coverage, the mapping is null. The Portugal, Montenegro, Czechia and Slovenia rows have live point and track checks. At the public Prague probe, `region` and `municipality` both return Praha, level 4. In Ljubljana the municipality retains level 8. Other rows describe the packaged policies. [Versioned policy sources and sample places](../config/areas/)

**Place selection.** The selected coverage supplies the country code. The following mapping describes Portugal. Inside that mask, the service tests OSM boundaries with boundary-inclusive `ST_Covers`. Level 2 supplies the country name if available. Level 6 supplies distrito, 7 município/concelho and 8 freguesia. The region slot prefers a covering level 4 administrative area and otherwise uses the district, with its kind explicit. Each selected area retains its source level, border type when tagged, and typed OSM ID (N node, W way, R relation). Missing areas return null. An area with a missing name retains its ID. Municipality, parish and locality are distinct concepts. [OSM Portugal administrative divisions](https://wiki.openstreetmap.org/wiki/Portugal/Divis%C3%B5es_Administrativas)

For each level the smallest covering area by spheroidal area wins, then OSM type and numeric ID break ties. `overlapping_admin` flags multiple candidates at a level, including shared edges. A mapped administrative locality takes precedence. Otherwise a covering settlement polygon or an exactly coincident place point supplies locality, with the same size and ID rule. `covering_place` retains that settlement independently. Names prefer `name:<lang>`, its base language, `name`, then the area’s configured language tags in order. Candidates with no usable name are omitted from the nearby list. This list contains up to 20 named POIs and natural features, ordered by unrounded WGS84 spheroidal distance to the source geometry, then OSM type and ID. A containing polygon can have distance zero. The lookup uses the GiST geometry indexes on admin/places and the geography expression index on POIs.

**Elevation and client mapping.** The nearest prepared 30 m pixel gives a Copernicus surface height in metres relative to EGM2008. Buildings and vegetation can affect it. Use the elevation revision to find its source and attribution in `/datasets`. Treat GPS latitude and longitude as signed decimal suggestions. A client choosing EXIF GPS fields handles hemisphere, encoding and altitude reference, and decides whether a DSM estimate is appropriate. Keep the datum and provenance when using a height. A point request carries no camera or GPX altitude observation. When a DEM revision exists, the elevation source names its catalog provider. For IPTC/XMP, the country concept comes from the level 2 name and coverage country code, province/state from the selected administrative region, city/municipality from the municipality and sublocation from the locality or parish. A client can omit a municipality if its City field requires a settlement, retain nulls for unavailable names, and review nearby keyword candidates before applying them. Proximity alone cannot establish what a photograph depicts.

| HTTP | Result and action |
| --- | --- |
| 200 inside | Inspect `missing_municipality`, `unnamed_admin` and `overlapping_admin` before using place suggestions. A DEM status other than `ok` gives null height and a `dem_` warning with the same suffix. `not_imported` means no published raster, `unavailable` means its artifact cannot be used, `outside_raster` means the pixel falls outside the raster bounds, `absent_at_source` means the published tile index omits the cell, and `nodata` means a pixel in a listed cell has no value. |
| 200 outside | `coverage: "outside"`, warning `outside_coverage`. GPS coordinates are retained. Elevation, OSM revision and place fields are null and candidate lists empty. This also applies before any OSM import. |
| 422 | `invalid_input` for invalid, missing or extra parameters, or `unsupported_region`. Correct the query using the documented parameters. |
| 503 | `osm_unavailable` for an inside point without published OSM. Import OSM and retry. For `schema_unavailable` check migrations and published layers. For `database_unavailable` check connectivity and query timeout. |
| 500 | `internal_error`. Check service logs. |

For example, before the first OSM import an inside point returns HTTP 503 with this body.

```json
{"code":"osm_unavailable","message":"Import the OSM component for this area and retry."}
```

Requests are read-only and use local PostGIS and the local raster. The service disables HTTP access logging and omits input values from validation errors. The query URL still contains the supplied coordinates, so clients should treat it as private.

## POST /geocode/track

Send exactly two multipart parts. The `gpx` file contains GPX XML. The `options` text field contains one JSON object. The service uses the file content and ignores its name. From the repository root, this example uses the small synthetic track supplied with the tests.

```bash
curl -fsS http://127.0.0.1:8000/geocode/track \
  -F 'gpx=@tests/fixtures/timestamp-track.xml;type=application/gpx+xml' \
  -F 'options={"timestamps":[{"id":"frame-1","captured_at":"2025-01-02T10:00:02.500Z"},{"id":"frame-2","captured_at":"2025-01-02T09:00:00Z"}],"lang":"en"}'
```

An independent client can supply the capture times it already knows. This example uses Python and HTTPX, which is included in the GIS image.

```python
import json
import httpx

options = {
    "timestamps": [{"id": "frame-1", "captured_at": "2025-01-02T10:00:02.500"}],
    "camera_timezone": "Europe/Lisbon",
    "clock_offset_seconds": 0,
    "max_gap_seconds": 30,
    "lang": "en",
    "radius_m": 500
}
with open("tests/fixtures/timestamp-track.xml", "rb") as track:
    response = httpx.post(
        "http://127.0.0.1:8000/geocode/track",
        files={"gpx": ("route.gpx", track, "application/gpx+xml")},
        data={"options": json.dumps(options)}, timeout=75,
    )
response.raise_for_status()
for item in response.json()["items"]:
    if item["status"] == "matched":
        suggested = item["enrichment"]["metadata"]
        print(item["id"], suggested["gps"], suggested["location"]["city_municipality"])
    else:
        print(item["id"], item["status"], item["reason"])
```

### Time and position rules

| Option | Meaning |
| --- | --- |
| `timestamps` | Required nonempty array. Each object needs a string `id` of 1–128 characters. Repeated IDs are allowed. The output preserves every input position. A missing, non-string or invalid `captured_at` produces an individual `invalid_timestamp`. An invalid ID or unsupported field gives HTTP 422 for the request. |
| `camera_timezone` | Optional installed IANA zone such as `Europe/Lisbon`. Required to interpret a naive capture time. Ambiguous and nonexistent local times have individual reasons `ambiguous_local_time` and `nonexistent_local_time`. Supply an explicit offset to resolve them. Aware times always use their own offset. |
| `clock_offset_seconds` | Finite number from −86400 to +86400, default 0. **Corrected instant = interpreted camera instant + clock_offset_seconds.** A camera running five seconds fast needs −5. The addition takes place in UTC. |
| `max_gap_seconds` | Positive number up to 3600, default 30. The time between adjacent GPX samples may equal this limit. Exact matches are available regardless of neighboring gaps. |
| `lang`, `radius_m` | Same bounds and defaults as the single-point endpoint. All geographic lookups in the batch share one catalog snapshot, with area and default language resolved per matched point. |

Use an ISO date and time with seconds (`YYYY-MM-DDTHH:MM:SS`), optional fractional seconds up to six digits, and `Z` or a numeric `±HH:MM` offset for aware instants. GPX times must carry an offset. A space or lowercase `t` can also separate date and time. Invalid calendar values and instants outside the supported datetime range produce `invalid_iso_timestamp` for a capture. A naive capture without a zone produces `timezone_required`.

The parser reads direct `gpx/trk/trkseg/trkpt` children in GPX 1.0, 1.1 or unqualified XML. It ignores waypoints, routes and extensions. Invalid coordinates, invalid elevation and malformed point times reject the upload. A missing point time makes its **entire segment** unusable. `skipped_segments` counts these and empty segments. At least one fully timed segment is required. Times in each accepted segment must strictly increase after UTC normalization. Separate segments can arrive out of chronological order, but their time ranges must be disjoint, including their endpoints.

Interpolation uses elapsed UTC time as a fraction of the interval between adjacent samples. Latitude and shortest-direction longitude interpolate linearly in WGS84. This approximates motion on short tracks. GPX height interpolates linearly only if both endpoints have a height. `match.gpx_elevation_m` is the track author's observation in metres, with unknown vertical datum and accuracy. `enrichment.elevation` is the independent local DSM sample with source, method, datum and revision. Metadata suggestions retain the reverse lookup's altitude policy. A client can choose its own altitude source and preserve its provenance.

### Batch results

HTTP 200 returns `crs`, `camera_timezone`, `clock_offset_seconds`, `max_gap_seconds`, `skipped_segments` and ordered `items`. For the first curl item the match object is equivalent to the following (coordinates rounded here).

```json
{"start_utc":"2025-01-02T10:00:00Z","end_utc":"2025-01-02T10:00:10Z","gap_seconds":10.0,
 "kind":"interpolated","segment":1,"fraction":0.25,"lat":38.7205,"lon":-9.1395,"gpx_elevation_m":22.5}
```

| Item status | Returned information |
| --- | --- |
| `matched` | Corrected UTC instant, exact or interpolated GPX match, and the complete single-point enrichment response including source revisions, metadata and warnings. Segment numbers start at 1 in file order across tracks. Exact samples have equal bracket times and zero gap and fraction. |
| `no_match` | Corrected instant and reason `outside_time_range`, `segment_break` or `gap_exceeded`. The latter two include the rejected bracket's start, end and gap. |
| `invalid_timestamp` | ID and reason. Corrected instant, match and enrichment are null. Other captures continue. |
| `out_of_coverage` | Corrected instant and GPX match are retained. The nested point result reports outside coverage and contains GPS suggestions. |
| `data_unavailable` | A mainland GPX match was found with no usable published OSM. The match is retained, enrichment is null and reason is `osm_unavailable`. Import OSM and retry. A missing DEM instead leaves the OSM result available with a terrain warning. |

The second curl item is returned as follows.

```json
{"id":"frame-2","status":"no_match","reason":"outside_time_range","corrected_utc":"2025-01-02T09:00:00Z","match":null,"rejected_bracket":null,"enrichment":null}
```

### Upload limits and errors

Set these variables in the Compose environment file and recreate the GIS service to apply changes.

| Variable | Default | Allowed range |
| --- | ---: | ---: |
| `GPX_MAX_BYTES` | 10485760 | 1–67108864 |
| `GPX_MAX_ELEMENTS` | 500000 | 1–2000000 |
| `GPX_MAX_POINTS` | 100000 | 1–500000 |
| `TRACK_MAX_TIMESTAMPS` | 1000 | 1–5000 |
| `TRACK_TIMEOUT_SECONDS` | 60 | 1–300 |

The server counts streamed body bytes, including chunked uploads. The total body cap is the file limit plus 1 MiB for options and 16 KiB for multipart overhead. XML depth is capped at 64. DTDs and entity declarations are rejected. Uploads stay in bounded memory and are released after processing. Track content, filenames, capture IDs and timestamps are excluded from application access logs and errors.

| HTTP | Codes and action |
| --- | --- |
| 413 | `upload_limit`, `xml_limit`, `point_limit` or `timestamp_limit`. Reduce the indicated input or adjust its configured limit. |
| 415 | `multipart_required`. Send a multipart file and JSON options field. |
| 422 | `invalid_multipart` for incorrect framing, unexpected parts or an options part over 1 MiB. `invalid_options` for invalid JSON, fields, option bounds or unknown zone. `invalid_gpx`, `no_timed_segments`, `nonmonotonic_segment` and `overlapping_segments` describe file-level errors. Correct the indicated input and retry. |
| 503 | `track_timeout` when the processing/upload budget expires. Split the work and retry. Database or schema failure during geographic enrichment uses the single-point service error codes. Batches without position matches do not require a database lookup. |

## POST /maps/gpx

Send multipart/form-data with the `gpx` file, the `format` text field and exactly one of `style` and `style_file`. Send a client style with every request that uses it. On success the body is the finished map. On failure it is a JSON object with `code` and `message`. A filename or URL cannot substitute for the uploaded XML. Coordinates come from GPX track points, in document order. The map uses only their geometry. Untimed points, multiple segments and single-point tracks are supported. Waypoints and planned routes are ignored.

| Multipart field | Accepted values and defaults |
| --- | --- |
| `gpx` | Required GPX file part. |
| `style_file` | File part in place of `style`. Complete UTF-8 version 1 style, `id: custom`, at most 65,536 bytes. The service ignores the filename and MIME type. |
| `style` | Preset ID in place of `style_file`. `minimalist`, `topographic`, `street`, `monochrome`. |
| `format` | Required. `png`, `svg`, `pdf`. |
| `width_px`, `height_px`, `dpi` | Optional integer overrides. Each side 256–8192 px, 72–600 DPI, at most 16 million pixels. Leave 90 × 90 mm within the style’s margins and enough space for the actual title, labels and source credits. Defaults come from the style. |
| `projection` | Optional `local` (default WGS84 UTM by route centre) or `country` (EPSG:3035). Applies to the default route extent. Read the actual EPSG code from the response. |
| `extent` | Optional `route` (default) or `country`. Country fits the selected installed country or subarea and the entire route in EPSG:3035, including mainland-only coverage when appropriate. |
| `padding_m` | Optional 10–50000 m on each side in the selected map CRS. The extent is further expanded to preserve aspect and keep markers within the map frame. |
| `title` | Optional, at most 120 printable characters on one line. Styles can suppress it. Oversized text returns a layout error. |

```bash
mkdir -p outputs
curl -fsS -D outputs/map.headers http://127.0.0.1:8000/maps/gpx \
  -F 'gpx=@tests/fixtures/map-track.xml;type=application/gpx+xml' \
  -F 'style=street' -F 'format=pdf' -F 'title=Lisboa' -o outputs/route.pdf
```

Save the complete style from the handoff guide as `custom.yaml` in your working directory. Form text fields override individual `page` values, and the service validates the resulting page. [Working style file](../geoservice_handoff_API_guide.md#working-style-file)

```bash
curl -fsS -D outputs/custom.headers http://127.0.0.1:8000/maps/gpx \
  -F 'gpx=@tests/fixtures/map-track.xml' -F 'style_file=@custom.yaml' \
  -F 'format=svg' -F 'padding_m=300' -o outputs/custom.svg
```

```python
from pathlib import Path
import httpx

with open("tests/fixtures/map-track.xml", "rb") as track, open("custom.yaml", "rb") as style:
    response = httpx.post(
        "http://127.0.0.1:8000/maps/gpx",
        files={"gpx": ("route.gpx", track, "application/gpx+xml"),
               "style_file": ("style.yaml", style, "application/yaml")},
        data={"format": "svg", "padding_m": "300"},
        timeout=75,
    )
response.raise_for_status()
Path("outputs").mkdir(exist_ok=True)
Path("outputs/route.svg").write_bytes(response.content)
print(response.headers["X-Map-Sources"], response.headers["X-Map-Warnings"])
```

**Success headers.** HTTP 200 has `Content-Type` of `image/png`, `image/svg+xml` or `application/pdf`, a fixed safe attachment filename such as `route-street.pdf` or `route-custom.svg`, and `Cache-Control: no-store`. The client controls retention of the resulting map and its geographic metadata.

| Header | Meaning |
| --- | --- |
| `X-Map-CRS`, `X-Map-Bbox` | The actual EPSG code and comma-separated west,south,east,north in projected metres, rounded to the millimetre. |
| `X-Map-Detail` | `detailed` or `overview`. Country extents and nominal scales of 1:250,000 or smaller use generalized layers. |
| `X-Map-Frame` | Comma-separated left,top,width,height of the map rectangle in nominal output pixels from the top left of the page. Bbox applies to this rectangle. |
| `X-Map-Style`, `X-Map-Sources` | Applied preset ID or `custom`, and compact JSON of component revision IDs and the selected coverage version. Use `/datasets` for provenance. |
| `X-Map-Warnings` | Empty, or comma-separated codes. `partial_track_coverage` and `partial_frame_coverage` indicate geometry or page extent beyond the supported mask. `partial_terrain` means the raster footprint or sampled valid pixels only partly cover the frame. `missing_<layer>` indicates an absent optional OSM layer reference. `no_visible_context` identifies an extent with no drawable local basemap features. |

To render the fixture route in mainland context, add `-F extent=country` to the curl example above. For a wider local view keep `extent=route` and increase `padding_m`. When several installed masks intersect the route, published OSM takes precedence, then full route coverage, start point coverage, smaller area and canonical ID. The response can report `partial_frame_coverage` for the sea or neighboring countries on a whole-country page. Enabled contours produce `contours_hidden_at_overview_scale` when generalized detail is active. The legend lists the layers drawn. A legacy OSM revision without overview tables returns HTTP 503 `overview_unavailable`. The operator can add the indexed layers locally with `docker compose exec -T gis python -m local_gis.cli datasets build-overview europe/pt/mainland`. [Overview symbols, labels and terrain](map-styles.md#country-overviews)

A track must intersect an installed area mask. A partially covered track retains its full geometry. Route extents accept at most 900 km of unpadded route span per axis. All final frames, including padding and aspect fitting, must fit within 4,500 km per axis. Country extents use this larger limit for the route and mask together. An oversized frame returns HTTP 422 `map_extent`. Basemap queries use an indexed extent, a small drawing buffer and quarter-pixel geometry simplification. Maximum source features per job default to 50000, configurable with `MAP_FEATURE_LIMIT` (1–200000). Reduce the extent or hide detailed layers if the limit is reached. The optional operator setting `MAP_MAX_PIXELS` (65536–16000000) can impose a smaller budget. A visible contour or hillshade layer requires the DEM and the matching derived component. Both can be hidden for an OSM-only custom map. In `GET /datasets`, find the region and its ready `contours` dataset, then read `active.layers[0].base_interval_m`. The displayed interval must be a whole multiple of that value. Terrain nodata stays transparent; a window entirely outside the raster or an all-nodata mask sample returns an error.

One render is admitted at a time in the single API process. GPX byte, XML element, nesting and point limits match the track endpoint. The streaming multipart cap is `GPX_MAX_BYTES` plus 64 KiB for the independently limited style file and 20 KiB for fields and framing. Each text part is limited to 4 KiB. Upload and renderer each have a deadline of `RENDER_TIMEOUT_SECONDS` (default 60, range 1–300). The offscreen subprocess uses a private temporary directory, local Qt resources, a 4 GiB virtual memory ceiling and a 64 MiB per-file ceiling. The parent terminates overdue workers and cleans up request data and output. Service logs identify error types and code locations without logging GPX, YAML, validation messages, title, bbox or uploaded filenames.

| HTTP | Action |
| --- | --- |
| 413 | For `style_limit`, reduce the YAML to at most 64 KiB. For `upload_limit`, `xml_limit` or `point_limit`, reduce the input. For `map_pixel_limit` or `map_feature_limit`, reduce dimensions or map detail as indicated. |
| 415 | `multipart_required`. Send multipart/form-data. |
| 422 | `invalid_multipart` includes duplicate or text-only `style_file`. `invalid_map_options` includes both or neither style source and invalid page overrides. For `invalid_custom_style`, fix the indicated field or YAML line (one-line message, at most 300 characters). For `incompatible_contours`, correct the upload’s contour interval. |
| 422 | Check `invalid_gpx`, `empty_track`, `outside_coverage`, `route_extent`, `title_too_long` or `layout_too_small` for the required correction. |
| 429 | `renderer_busy`. Retry after the active job. |
| 503 | Check the named missing component with `datasets status`. For `dem_unavailable`, `contours_unavailable` or `hillshade_unavailable`, hide the affected upload layers or ask the operator to install the component. For `invalid_style` or `incompatible_contours` with HTTP 503, the operator repairs the preset or its data. Check raster coverage for `terrain_outside_raster` or `terrain_nodata`. On `render_timeout` or `upload_timeout`, submit a smaller job. For `renderer_failed`, `layer_failed`, `export_failed`, `font_unavailable` or `map_database_unavailable`, check service logs, local resources and published layers. |
| 500 | `internal_error`. Report the unexpected failure to the operator. |
