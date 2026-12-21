# Inventory API · 0.2.0

Run these read-only requests against the local service. The health and inventory endpoints take no parameters. The [OpenAPI document](http://127.0.0.1:8000/openapi.json) describes the full response schemas, nullable fields and enumerations. [Swagger UI](http://127.0.0.1:8000/docs) is available offline.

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
- `ready` indicates a usable published revision. A terrain product can retain an active reference while unavailable. A failed or ongoing refresh can coexist with `ready: true`. `active` contains the published revision ID, UTC import time, source and layers. Source fields include provider, public URLs, version, optional date, SHA-256, bytes, optional parent revision, files, license and attribution. For OSM, `data_timestamp` is the PBF replication time or latest object time when known, `provider_md5` is the dated download checksum (null for local inputs) and `import_profile` identifies the processing settings. Each layer has a name, SRID, warnings and either a logical table or a file. Published OSM layers are validated together. The table references point to the immutable revision. Counts, bytes, resolution and base interval in metres are supplied where applicable. Paths within revisions are relative to the region storage directory. Tables are identifiers, never SQL fragments.
- Freshness is independent of readiness. Values are `not_checked`, `unknown`, `current` or `newer_available`. The latter three carry a cached UTC `checked_at`. An unknown result cannot establish currency. No provider check runs here.

For terrain, `source.tile_sha256` maps original TIFF names to digests on the DEM revision. Derived products name the DEM via `source.parent_revision`. Layers carry `processing`, `vertical_reference` and optional `raster` metadata including projected bounds, dimensions, nodata, overview factors, valid pixel count and checksum. See [terrain processing](data-sources.md#processing-and-sampling). Raster readiness checks presence and size. Contours require both the revision table and stable view. Derived products require the matching usable DEM. Their `current` describes local generation against that DEM. Publishing a new DEM marks old derivatives `newer_available` and unusable until regenerated. A missing file can change live readiness before the next manifest sync.

## GET /health

HTTP 200 indicates that PostGIS and the schema are available. Example after initial startup follows.

```json
{
  "status": "ok",
  "database": "connected",
  "schema_version": "004_terrain.sql",
  "postgis_version": "3.7.0",
  "ready": false,
  "reason": "no_geographic_data",
  "region": "europe/portugal/mainland",
  "components": [
    {"component":"osm","state":"absent","ready":false,"freshness":"not_checked","checked_at":null},
    {"component":"dem","state":"absent","ready":false,"freshness":"not_checked","checked_at":null},
    {"component":"contours","state":"absent","ready":false,"freshness":"not_checked","checked_at":null},
    {"component":"hillshade","state":"absent","ready":false,"freshness":"not_checked","checked_at":null}
  ],
  "degraded": ["osm","dem","contours","hillshade"]
}
```

Top-level readiness requires published OSM for basic geographic use. Check individual components before terrain-dependent operations. With only terrain available the reason is `osm_unavailable`. With OSM available the reason is null. Degraded lists unavailable components (including optional hillshade) and those with a pending or failed attempt. These flags describe inventory availability.

Health and inventory return HTTP 503 for connectivity or schema failure, including an incomplete catalog. Example for lost connectivity follows.

```json
{"code":"database_unavailable","message":"Check the db service, credentials and connection settings.","status":"unavailable","database":"unavailable","schema_version":null,"ready":false}
```

For `schema_unavailable`, the database is connected. Check migrations and the packaged definition. Unexpected HTTP 500 responses carry `code: internal_error` and a safe message. HTTP 404 and 405 use `not_found` and `method_not_allowed`.

## GET /reverse-geocode

Supply named WGS84 decimal degrees `lat` (−90 to 90) and `lon` (−180 to 180). The optional `region` defaults to `europe/portugal/mainland`. The inclusive POI search radius `radius_m` accepts 0 to 5000 metres and defaults to 500. Zero selects only features touching the point. The optional `lang` defaults to `pt` and accepts a lowercase two- or three-letter language with an optional uppercase country suffix, such as `pt-PT`.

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
  "region": "europe/portugal/mainland", "coverage": "inside",
  "coverage_version": "CAOP2025-50m-v1", "osm_revision": 1,
  "hierarchy": {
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

**Place selection.** The configured DGT coverage mask supplies the country code. Inside that mask, the service tests OSM boundaries with boundary-inclusive `ST_Covers`. Level 2 supplies the country name if available. Level 6 supplies distrito, 7 município/concelho and 8 freguesia. The region slot prefers a covering level 4 administrative area and otherwise uses the district, with its kind explicit. Each selected area retains its source level, border type when tagged, and typed OSM ID (N node, W way, R relation). Missing areas return null. An area with a missing name retains its ID. Municipality, parish and locality are distinct concepts. [OSM Portugal administrative divisions](https://wiki.openstreetmap.org/wiki/Portugal/Divis%C3%B5es_Administrativas)

For each level the smallest covering area in EPSG:3763 wins, then OSM type and numeric ID break ties. `overlapping_admin` flags multiple candidates at a level, including shared edges. A locality requires a covering place polygon or an exactly coincident place point, with the same size and ID rule. Names prefer `name:<lang>`, its base language, `name`, then `name:pt`. Candidates with no usable name are omitted from the nearby list. This list contains up to 20 named POIs and natural features, ordered by unrounded WGS84 spheroidal distance to the source geometry, then OSM type and ID. A containing polygon can have distance zero. The lookup uses the GiST geometry indexes on admin/places and the geography expression index on POIs.

**Elevation and client mapping.** The nearest prepared 30 m pixel gives a Copernicus surface height in metres relative to EGM2008. Buildings and vegetation can affect it. Use the elevation revision to find its source and attribution in `/datasets`. Treat GPS latitude and longitude as signed decimal suggestions. A client choosing EXIF GPS fields handles hemisphere, encoding and altitude reference, and decides whether a DSM estimate is appropriate. Keep the datum and provenance when using a height. The service has no camera or GPX altitude observation. For IPTC/XMP, the country concept comes from the level 2 name and coverage country code, province/state from the selected administrative region, city/municipality from the municipality and sublocation from the locality or parish. A client can omit a municipality if its City field requires a settlement, retain nulls for unavailable names, and review nearby keyword candidates before applying them. Proximity alone cannot establish what a photograph depicts.

| HTTP | Result and action |
| --- | --- |
| 200 inside | Inspect `missing_municipality`, `unnamed_admin` and `overlapping_admin` before using place suggestions. A DEM status other than `ok` gives null height and a `dem_` warning with the same suffix. `not_imported` means no published raster, `unavailable` means its artifact cannot be used, `outside_raster` means the pixel falls outside the raster bounds, and `nodata` means the pixel has no value. |
| 200 outside | `coverage: "outside"`, warning `outside_coverage`. GPS coordinates are retained. Elevation, OSM revision and place fields are null and candidate lists empty. This also applies before any OSM import. |
| 422 | `invalid_input` for invalid, missing or extra parameters, or `unsupported_region`. Correct the query using the documented parameters. |
| 503 | `osm_unavailable` for an inside point without published OSM. Import OSM and retry. For `schema_unavailable` check migrations and published layers. For `database_unavailable` check connectivity and query timeout. |
| 500 | `internal_error`. Check service logs. |

For example, before the first OSM import an inside point returns HTTP 503 with this body.

```json
{"code":"osm_unavailable","message":"Import the mainland OSM component and retry."}
```

Requests are read-only and use local PostGIS and the local raster. The service disables HTTP access logging and omits input values from validation errors. The query URL still contains the supplied coordinates, so clients should treat it as private.
