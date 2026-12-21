#!/usr/bin/env bash
# Run from the checkout root with both services healthy. No writes or restarts.
set -euo pipefail

docker compose config -q
endpoint=$(docker compose port gis 8000)
[[ "$endpoint" == 127.0.0.1:* ]]
db_ports=$(docker inspect --format '{{len .HostConfig.PortBindings}}' "$(docker compose ps -q db)")
[[ "$db_ports" == 0 ]]
echo "API on $endpoint, database unpublished"

python3 - "$endpoint" <<'PY'
import json
import sys
from urllib.request import urlopen


def get(path):
    with urlopen(f"http://{sys.argv[1]}{path}", timeout=15) as response:
        assert response.status == 200
        return response.read()


health = json.loads(get("/health"))
print(health)
assert health["status"] == "ok"
region = next(r for r in json.loads(get("/datasets"))["regions"] if r["id"] == health["region"])
assert region["id"] == health["region"] == "europe/pt/mainland"
assert health["ready"] == next(d["ready"] for d in region["datasets"] if d["component"] == "osm")
assert "/datasets" in json.loads(get("/openapi.json"))["paths"]
assert health["postgis_version"] and health["schema_version"]
assert "/health" in json.loads(get("/openapi.json"))["paths"]
for page, script in [("/docs", "/assets/swagger-ui-bundle.js"),
                     ("/redoc", "/assets/redoc/bundles/redoc.standalone.js")]:
    assert script in get(page).decode()
    assert get(script)
assert get("/assets/swagger-ui.css")
PY

for path in .env credentials.json data/raw/x pgdata/base/x private.gpx backups/db.dump exports/map.png logs/app.log; do
    git check-ignore -q "$path" || { echo "Unprotected path $path"; exit 1; }
done
