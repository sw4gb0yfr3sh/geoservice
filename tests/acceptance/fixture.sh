#!/usr/bin/env bash
# A separate database, bind mounts, project name, credentials and internal network per run.
set -euo pipefail
cd "$(dirname "$0")/../.."
mkdir -p outputs
work=$(mktemp -d "$PWD/outputs/fixture-storage-XXXXXXXX")
preview=$(mktemp -d "$PWD/outputs/release-XXXXXXXX")
project="gis-release-${preview##*-}"
project=${project,,}
export OPERATOR_CONFIG_FILE="$PWD/geoservice.example.yaml"
export POSTGRES_DB=release_fixture POSTGRES_USER=local_gis
export POSTGRES_PASSWORD
POSTGRES_PASSWORD=$(openssl rand -hex 32)
export DATA_ROOT="$work/data" STYLE_SOURCE_DIR="$work/styles"
mkdir "$DATA_ROOT"
if [[ $(id -u) != 1000 ]]; then
  # The rootless service writes these two private bind mounts as UID 1000.
  setfacl -m "u:1000:rwx,d:u:$(id -u):rwx" "$DATA_ROOT" "$preview"
fi
cp -r styles "$STYLE_SOURCE_DIR"
cat > "$work/mounts.yaml" <<'YAML'
services:
  gis:
    volumes:
      - type: bind
        source: ${RELEASE_PREVIEWS}
        target: /samples
YAML
export RELEASE_PREVIEWS="$preview"
dc=(docker compose --env-file .env.example -p "$project" -f compose.yaml -f tests/acceptance/offline.yaml -f "$work/mounts.yaml")
cleanup() {
  "${dc[@]}" down -v --rmi local && rm -rf -- "$work"
}
trap cleanup EXIT
trap '"${dc[@]}" logs --tail 20 gis db >&2' ERR
"${dc[@]}" up -d --build --wait --wait-timeout 120
gis=("${dc[@]}" exec -T gis)
"${gis[@]}" python -c "import httpx; h=httpx.get('http://127.0.0.1:8000/health').raise_for_status().json(); assert not h['ready'] and all(i['state']=='absent' for i in h['components']); print(h)"
test "$(docker network inspect --format '{{.Internal}}' "${project}_default")" = true
"${gis[@]}" python -m tests.acceptance.seed_fixture
"${gis[@]}" python -m local_gis.cli storage report --json > "$work/storage.json"
python3 - "$work/storage.json" <<'PYTHON'
import json, sys
r = json.load(open(sys.argv[1]))
assert r["database"]["table_groups_bytes"]["osm"] > 0
assert r["database"]["table_groups_bytes"]["terrain"] > 0
assert r["database"]["filesystem"] and r["data_root"]["free_bytes"] > 0
assert r["allocated_file_bytes"]["sources"] and r["allocated_file_bytes"]["derived_rasters"]
assert r["pack_locations"]["local"]["status"] in ("available", "creatable")
PYTHON
"${gis[@]}" python -m local_gis.cli styles validate
"${gis[@]}" python -m tests.acceptance.check_service fixture /samples/before
"${dc[@]}" restart db gis
"${dc[@]}" up -d --wait --wait-timeout 120
"${gis[@]}" python -m tests.acceptance.check_service fixture /samples/after
cmp "$preview/before/datasets.json" "$preview/after/datasets.json"
# Edit only this disposable project's copy, and restore it before the preset unit tests.
sed -i '/^route:/,$ s/stroke: "#214DA4"/stroke: "#FF00FF"/' "$STYLE_SOURCE_DIR/street.yaml"
"${gis[@]}" python -c "from pathlib import Path; from tests.acceptance.check_service import check_edited_street; check_edited_street(Path('/samples/after'))"
cp styles/street.yaml "$STYLE_SOURCE_DIR/street.yaml"
"${gis[@]}" du -sh /data/global
"${dc[@]}" exec -T db psql -X -U local_gis -d release_fixture -c 'SELECT pg_database_size(current_database()) AS fixture_db_bytes;'
"${gis[@]}" sh -c 'if test -r /sys/fs/cgroup/memory.peak; then cat /sys/fs/cgroup/memory.peak; fi'
"${gis[@]}" python -m pytest -q
echo "Synthetic map exports and both inventories: $preview"
