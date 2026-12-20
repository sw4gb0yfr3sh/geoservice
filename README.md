# Local GIS · mainland Portugal

Prompt 01 provides the platform. FastAPI checks a local PostgreSQL/PostGIS database and serves interactive documentation. There are no geographic datasets, imports, lookups or map endpoints yet.

## Start in WSL2

Use Ubuntu on WSL2 with Git, OpenSSL, Python 3 and a current Docker Compose plugin. Enable [Docker Desktop WSL integration](https://docs.docker.com/desktop/features/wsl/) for Ubuntu, or use Docker Engine inside Ubuntu. Run these commands in the Linux checkout under `~/projects/geoservice`. For another checkout use `git clone <repository-url> ~/projects/geoservice` first. The pinned images target Linux x86-64.

```bash
cd ~/projects/geoservice
docker version
docker compose version
mkdir -p data
# Generate a local password once. Preserve .env with its matching database volume.
if [ ! -e .env ]; then
  (umask 077; sed "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$(openssl rand -hex 32)/" .env.example > .env)
fi
docker compose config -q
docker compose up --build --wait --wait-timeout 120
docker compose ps
curl -fsS http://127.0.0.1:8000/health
```

The first build needs internet for images, Debian packages and documentation assets. No geographic downloads run. On later starts use `docker compose up --wait`. Rebuild after source or migration edits.

Open [Swagger UI](http://127.0.0.1:8000/docs), [ReDoc](http://127.0.0.1:8000/redoc) or [OpenAPI JSON](http://127.0.0.1:8000/openapi.json) from Windows. Only IPv4 loopback is published. PostgreSQL stays on the Compose network.

- **HTTP 200** with `status: ok` and `ready: false` means the platform works and geographic data is unavailable. This is expected throughout Prompt 01.
- **HTTP 503** with `database_unavailable` means check the database container and credentials. For `schema_unavailable`, check migration history and PostGIS. Run `docker compose exec gis python -m local_gis.db.migrate` to apply pending files. Health only reads the database.

## Configuration and operations

Set `API_PORT` in `.env` to change the host port. For external data, set `DATA_ROOT` to an existing absolute WSL path such as `/home/rich/gis-data` outside the checkout. The service sees it at `/data` as UID 1000. Ensure this user has access. A missing directory stops startup. Run `docker compose up --wait` after edits.

Keep `.env` private. Use `config -q` because full Compose output includes credentials. Database name, user and password initialize a **new** volume only. Changing them in `.env` does not update an existing database. Keep the Compose project name stable to reuse its named volume.

```bash
docker compose logs --tail 50 gis db
docker compose stop              # keep containers
docker compose start             # restart stopped containers
docker compose down              # remove containers, retain pgdata and host files
```

Avoid `down -v` as it deletes the database volume. Keep private files in the ignored data tree or outside Git. Store backups separately.

## Verify the running platform

```bash
bash tests/smoke.sh
docker compose exec -T gis python -m pytest -q
docker compose exec -T gis python -m local_gis.qgis_smoke
docker compose exec -T db psql -U local_gis -d local_gis -c 'SELECT version(), PostGIS_Full_Version();'
```

The SQL example assumes default names. The smoke script checks the published address, live docs, assets, health and Git exclusions. Pytest runs unit and real database and offscreen subprocess tests. For unit tests alone after building, use `docker compose run --rm --no-deps gis python -m pytest -q tests/unit`.

See [architecture and dependency sources](docs/architecture.md) and [verification record](docs/implementation-status.md).
