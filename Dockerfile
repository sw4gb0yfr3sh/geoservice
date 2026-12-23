FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979 AS base

FROM base AS docs
ADD --checksum=sha256:aabd128ebe91f4ef352887afe1da5b947c3e4c57bad3b3a8ac9467665323a495 https://registry.npmjs.org/swagger-ui-dist/-/swagger-ui-dist-5.30.2.tgz /swagger.tgz
ADD --checksum=sha256:01ba9840ed89ca7862268d8d21892bcaa54e0fce6a62941faf12021834cd2032 https://registry.npmjs.org/redoc/-/redoc-2.5.1.tgz /redoc.tgz
RUN mkdir /assets /assets/redoc && \
    tar xzf /swagger.tgz -C /assets --strip-components=1 \
      package/swagger-ui-bundle.js package/swagger-ui.css package/favicon-32x32.png \
      package/LICENSE package/NOTICE package/swagger-ui-bundle.js.LICENSE.txt && \
    tar xzf /redoc.tgz -C /assets/redoc --strip-components=1 \
      package/LICENSE package/bundles/redoc.standalone.js package/bundles/redoc.standalone.js.LICENSE.txt

FROM base AS revision
ARG GEOSERVICE_GIT_COMMIT=
RUN --mount=type=bind,target=/checkout set -eu; \
    commit="$GEOSERVICE_GIT_COMMIT"; \
    if [ -z "$commit" ]; then cd /checkout/.git; read -r kind ref < HEAD; \
      if [ "$kind" = ref: ]; then commit=$(cat "$ref" 2>/dev/null || awk -v ref="$ref" '$2==ref {print $1}' packed-refs); \
      else commit=$kind; fi; fi; \
    echo "$commit" | grep -Ex "[0-9a-f]{40,64}" > /git-commit

FROM base AS runtime
# Keep the entire Python/native stack on Debian's ABI. No desktop or pip overlay.
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      python3=3.13.5-1 python-is-python3=3.13.3-1 \
      python3-qgis=3.40.6+dfsg-1 qgis-providers=3.40.6+dfsg-1 \
      python3-pyqt5=5.15.11+dfsg-2 python3-gdal=3.10.3+dfsg-1 \
      python3-fastapi=0.115.11-4 python3-uvicorn=0.32.0-3 \
      python3-yaml=6.0.2-1+b2 python3-pydantic=2.10.6-2 python3-pydantic-settings=2.8.1-2 \
      python3-psycopg=3.2.6-1 python3-pytest=8.3.5-2 python3-httpx=0.28.1-1 \
    && rm -rf /var/lib/apt/lists/*

# Manual OSM and terrain import dependencies. Keep this layer separate from the QGIS runtime.
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      osmium-tool=1.18.0-1 osm2pgsql=2.1.1+ds-1 python3-numpy=1:2.2.4+ds-1 \
    && rm -rf /var/lib/apt/lists/*

# Local multipart decoding and bounded GPX parsing.
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      python3-python-multipart=0.0.20-1.1~deb13u1 python3-defusedxml=0.7.1-3 \
    && rm -rf /var/lib/apt/lists/*

# Matching major-version client for compressed directory-format data packs and recovery drills.
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      postgresql-client-17=17.12-0+deb13u1 \
    && rm -rf /var/lib/apt/lists/*

# Keep every selectable print family installed, including on minimal rebuilds.
RUN apt-get install -y --no-install-recommends \
      fonts-dejavu-core=2.37-8 fonts-dejavu-mono=2.37-8

ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    QT_QPA_PLATFORM=offscreen PROJ_NETWORK=OFF HOME=/home/gis XDG_RUNTIME_DIR=/home/gis/.runtime
RUN useradd --create-home --uid 1000 gis && install -d -o gis -g gis -m 0700 /home/gis/.runtime
WORKDIR /app
COPY --from=revision /git-commit /app/git-commit
COPY --from=docs /assets /app/assets
COPY src/ src/
COPY migrations/ migrations/
COPY config/ config/
COPY styles/ styles/
COPY tests/ tests/
COPY pyproject.toml geoservice.py geoservice.example.yaml geoservice_handoff_API_guide.md ./
COPY geoservice.example.yaml /app/geoservice.yaml
USER gis
CMD ["python", "-m", "local_gis"]
