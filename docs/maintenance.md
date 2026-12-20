# Terrain maintenance

Use the [README import commands](../README.md#import-mainland-elevation-and-contours) from WSL. The [source guide](data-sources.md#copernicus-glo-30) explains tile identity and terms. All file arguments refer to container paths. Keep a single writable Linux filesystem under `/data` for staging and derived files. Publication uses a hard link to a new name and removes the staging link. Keep the PostgreSQL named volume separate.

## Check storage and inputs

```bash
docker compose exec -T gis python -m local_gis.cli datasets status europe/portugal/mainland
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component dem --dry-run
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component contours --interval-m 20 --dry-run
docker compose exec -T db df -h /var/lib/postgresql/data
docker compose exec -T gis df -h /data
```

On an empty root, the default plan estimates 2.05 GB for DEM storage, 3.02 GB for a separate contour run and 8.65 GB for contour database work. These are decimal estimates, independent of OSM, old revisions, backups and optional relief. The plan uses projected envelope pixels, 7 bytes each for DEM or 2 for hillshade, missing raw bytes and 128 MiB scratch per run. Contours allow 16 bytes per pixel for staging and 48 for PostGIS, increased proportionally for intervals under 20 m. Actual vector complexity, disk growth and runtime need full-scale measurement. Check both volumes and host free space.

## Refresh safely

- With a full local input set, rerun `--component dem`. Add `--force` to rebuild identical content. The importer hashes the sources, processing profile and previous raster. A missing or damaged published raster can be rebuilt from verified raw files. If a cached source fails validation, preserve the suspect file separately, then restore the exact pinned file or use `--download-dem` with that file absent. Never overwrite an active derived file.
- Treat a new provider release as a deliberate catalog change. Review licensing, sample layout, tile list, exact object keys, sizes and checksums before revising the pinned index and importer version. The current CLI supports the pinned distribution only. A forced rebuild does not check for a new upstream release.
- A single terrain writer lock protects DEM, contours and hillshade. Changing the DEM invalidates older derivatives even if the new pixels are identical. A failed DEM build leaves the old pointers and freshness intact. A failed contour rebuild leaves matching older contours usable at their **previous** interval. Check `ready`, `base_interval_m` and `parent_revision` together. The stable SQL view returns no lines for a superseded DEM.
- Regenerate contours using a positive integer interval from 1 through 1000 m. Omit the interval for 20 m. Changing it creates a revision. Use the same command with `--force` to rebuild at an unchanged interval. Regenerate optional hillshade separately after DEM replacement.

```bash
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component contours --interval-m 20 --force
docker compose exec -T gis python -m local_gis.cli datasets import europe/portugal/mainland --component hillshade
docker compose exec -T gis python -m local_gis.cli datasets list --json
```

Input preflight or transfer failures can occur before a catalog attempt exists. Verified tiles from an interrupted transfer can be reused. A later builder failure records a failed attempt. After a hard kill inspect staging and the latest attempt, then retry the affected component. If a post-commit mirror update fails, restore space and permissions and run `docker compose exec -T gis python -m local_gis.cli datasets sync`. A directory or mirror alone cannot restore a database. Preserve the PostgreSQL catalog, revision tables and views together with the matching raw and derived tree and checkout version in backups. Pause writers for a consistent snapshot. Retain prior revision files until their references and backup requirements have been checked. Recovery automation and a complete restore drill remain pending.

## Verify persistence

Run after publication and again after a planned `docker compose down` followed by `docker compose up --wait --wait-timeout 120`. This interrupts the service. Keep the same Compose project, named volume and bind mount. Never add `-v` for a restart. SQL assumes default database names and successful contour publication.

```bash
docker compose exec -T gis python -m local_gis.cli datasets list
docker compose exec -T db psql -U local_gis -d local_gis -c 'SELECT count(*),min(elevation_m),max(elevation_m),bool_and(ST_IsValid(geom)) FROM terrain.contours;'
docker compose exec -T gis python - <<'PY'
from local_gis.config import Settings
from local_gis.datasets.raster import sample_elevation
from local_gis.datasets.terrain import components
settings = Settings()
dem = components(settings)["dem"]
print(sample_elevation(settings.data_root, dem, lat=38.7223, lon=-9.1393))
PY
```

Compare revision IDs, counts, validity and the sampled Lisbon result. Repeat with Porto (41.1496, −8.611) and Serra da Estrela (40.32, −7.61). Investigate missing samples against the footprint and nodata before accepting a national import. The small test grid covers a different area. Run the following offline tests for known heights, masking, seam crossing, failed publication and regeneration in disposable databases.

```bash
docker compose exec -T gis python -m pytest -q tests/unit/test_terrain.py tests/integration/test_terrain.py
```
