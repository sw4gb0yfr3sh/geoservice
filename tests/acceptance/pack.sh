#!/usr/bin/env bash
# Two independent databases and data roots, joined only by a read-only pack on restore.
set -euo pipefail
cd "$(dirname "$0")/../.."
mkdir -p outputs
work=$(mktemp -d "$PWD/outputs/pack-drill-XXXXXXXX")
project="pack-${work##*-}"
project=${project,,}
mkdir "$work/source" "$work/target" "$work/packs"
export POSTGRES_DB=release_fixture POSTGRES_USER=local_gis
export POSTGRES_PASSWORD
POSTGRES_PASSWORD=$(openssl rand -hex 32)
export OPERATOR_CONFIG_FILE="$PWD/geoservice.example.yaml"
export DATA_ROOT="$work/source"
cat > "$work/shared.yaml" <<EOF
services:
  gis:
    image: geoservice-gis
    volumes:
      - $work/packs:/packs
EOF
cat > "$work/recovery.yaml" <<EOF
services:
  gis:
    volumes:
      - $work/packs:/packs:ro
EOF
source_dc=(docker compose --env-file .env.example -p "$project-src" -f compose.yaml -f tests/acceptance/offline.yaml -f "$work/shared.yaml")
target_dc=(docker compose --env-file .env.example -p "$project-dst" -f compose.yaml -f tests/acceptance/offline.yaml -f "$work/shared.yaml" -f "$work/recovery.yaml")
if [[ -n ${PACK_TEST_DB_IMAGE:-} ]]; then
  cat > "$work/database.yaml" <<EOF
services:
  db:
    image: ${PACK_TEST_DB_IMAGE}
    volumes: !override
      - ./config/live-storage.sh:/opt/live-storage.sh:ro
      - pgdata:/var/lib/postgresql
EOF
  target_dc+=(-f "$work/database.yaml")
fi
trap ' "${source_dc[@]}" down -v; "${target_dc[@]}" down -v' EXIT
"${source_dc[@]}" up -d --no-build --wait
gis=("${source_dc[@]}" exec -T gis python -m)
"${gis[@]}" tests.acceptance.seed_fixture
"${gis[@]}" tests.acceptance.pack_probe > "$work/before.json"
"${gis[@]}" local_gis.cli pack export --location /packs
packs=("$work"/packs/geoservice-*)
pack=/packs/${packs[0]##*/}
export DATA_ROOT="$work/target"
"${target_dc[@]}" up -d --no-build --wait
gis=("${target_dc[@]}" exec -T gis python -m)
"${gis[@]}" local_gis.cli pack verify "$pack"
"${gis[@]}" local_gis.cli pack restore "$pack" --dry-run
"${gis[@]}" local_gis.cli pack restore "$pack"
"${target_dc[@]}" restart gis
"${target_dc[@]}" up -d --no-build --wait
"${gis[@]}" tests.acceptance.pack_probe > "$work/after.json"
cmp "$work/before.json" "$work/after.json"
echo "Identical catalogs, reverse lookups and rendered PNGs in $work"
