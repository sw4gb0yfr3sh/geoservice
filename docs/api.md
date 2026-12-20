# Inventory API · 0.2.0

Run these read-only requests against the local service. Both endpoints take no parameters. The [OpenAPI document](http://127.0.0.1:8000/openapi.json) describes the full response schemas, nullable fields and enumerations. [Swagger UI](http://127.0.0.1:8000/docs) is available offline.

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

Top-level readiness requires published OSM for basic geographic use. Check individual components before terrain-dependent operations. With only terrain available the reason is `osm_unavailable`. With OSM available the reason is null. Degraded lists unavailable components (including optional hillshade) and those with a pending or failed attempt. These flags describe inventory availability. Consumer endpoints are still pending.

Both endpoints return HTTP 503 for connectivity or schema failure, including an incomplete catalog. Example for lost connectivity follows.

```json
{"code":"database_unavailable","message":"Check the db service, credentials and connection settings.","status":"unavailable","database":"unavailable","schema_version":null,"ready":false}
```

For `schema_unavailable`, the database is connected. Check migrations and the packaged definition. Unexpected HTTP 500 responses carry `code: internal_error` and a safe message. HTTP 404 and 405 use `not_found` and `method_not_allowed`.
