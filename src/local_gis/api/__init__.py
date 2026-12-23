"""HTTP surface of the platform. Keep native GIS initialization out of this process."""

import logging
from pathlib import Path
from typing import Annotated, Literal

import psycopg
from fastapi import FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import http_exception_handler
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.exceptions import HTTPException

from local_gis import __version__
from local_gis.api.maps import register_maps
from local_gis.api.track import register_track
from local_gis.config import Settings
from local_gis.datasets.catalog import inventory
from local_gis.datasets.freshness import check_updates as refresh_sources
from local_gis.datasets.models import REGION, Component, ComponentStatus, Inventory
from local_gis.db import SchemaError, check_schema, connect

from local_gis.enrichment.models import GPS, Hierarchy, Location, PointQuery, PointResult, Suggestions
from local_gis.enrichment.point import LookupFailure, enrich_coordinate

log = logging.getLogger(__name__)
ASSETS = Path(__file__).resolve().parents[3] / "assets"
ICON = "/assets/favicon-32x32.png"


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    database: Literal["connected"] = "connected"
    schema_version: str
    postgis_version: str
    ready: bool = Field(description="OSM readiness for the legacy mainland scope. See area_readiness for all areas.")
    reason: Literal["no_geographic_data", "osm_unavailable"] | None
    region: str
    area_readiness: dict[str, bool] = Field(description="Basic OSM readiness by installed canonical area ID.")
    components: list[ComponentStatus]
    degraded: list[Component]


class Error(BaseModel):
    code: str
    message: str


class Unavailable(Error):
    status: Literal["unavailable"] = "unavailable"
    database: Literal["connected", "unavailable"]
    schema_version: None = None
    ready: Literal[False] = False


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Local GIS", version=__version__, docs_url=None, redoc_url=None)
    app.mount("/assets", StaticFiles(directory=ASSETS, check_dir=False), name="assets")

    @app.get("/docs", include_in_schema=False)
    def swagger():
        return get_swagger_ui_html(
            openapi_url=app.openapi_url, title="Local GIS · Swagger UI",
            swagger_js_url="/assets/swagger-ui-bundle.js",
            swagger_css_url="/assets/swagger-ui.css",
            swagger_favicon_url=ICON,
            swagger_ui_parameters={"validatorUrl": None},
        )

    @app.get("/redoc", include_in_schema=False)
    def redoc():
        return get_redoc_html(
            openapi_url=app.openapi_url, title="Local GIS · ReDoc",
            redoc_js_url="/assets/redoc/bundles/redoc.standalone.js",
            redoc_favicon_url=ICON, with_google_fonts=False,
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        if exc.status_code in (404, 405):
            error = Error(code="not_found" if exc.status_code == 404 else "method_not_allowed",
                          message="Check the path and method in /docs.")
            return JSONResponse(error.model_dump(), status_code=exc.status_code, headers=exc.headers)
        return await http_exception_handler(request, exc)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        log.error("Unhandled service failure (%s)", type(exc).__name__)
        error = Error(code="internal_error", message="Check the service logs and retry.")
        return JSONResponse(error.model_dump(), status_code=500)

    def read_catalog(check_response: Response | None = None) -> tuple[str, str, Inventory] | JSONResponse:
        try:
            active = settings.active()
            with connect(active) as conn:
                if check_response is None:
                    conn.execute("SET TRANSACTION READ ONLY")
                revision, version = check_schema(conn)
                if check_response is not None:
                    check_response.headers["X-Update-Check"] = refresh_sources(conn, active, use_cache=True)
                    check_response.headers["Cache-Control"] = "no-store"
                return revision, version, inventory(conn, active.data_root)
        except (SchemaError, ValidationError, psycopg.ProgrammingError) as exc:
            log.warning("Schema check failed (%s)", type(exc).__name__)
            failure = Unavailable(
                code="schema_unavailable", database="connected",
                message="Check PostGIS and run the SQL migration entrypoint.",
            )
        except psycopg.Error as exc:
            log.warning("Database check failed (%s)", type(exc).__name__)
            failure = Unavailable(
                code="database_unavailable", database="unavailable",
                message="Check the db service, credentials and connection settings.",
            )
        return JSONResponse(failure.model_dump(), status_code=503)

    errors = {503: {"model": Unavailable}, 500: {"model": Error}}

    @app.get("/health", responses={
        **errors, 422: {"model": Error},
        200: {"headers": {"X-Update-Check": {"description": "Present on an explicit check.",
              "schema": {"type": "string", "enum": ["updated", "cached", "in_progress"]}}}},
    })
    def health(response: Response, check_updates: bool = False) -> Health:
        """Local health with cached freshness. Explicit check_updates applies a TTL and single-flight guard."""
        result = read_catalog(response if check_updates else None)
        if isinstance(result, JSONResponse):
            return result
        revision, version, catalog = result
        region = next(r for r in catalog.regions if r.id == REGION)
        available = {d.component for d in region.datasets if d.ready}
        ready = "osm" in available
        reason = None
        if not ready:
            reason = "osm_unavailable" if available else "no_geographic_data"
        return Health(
            schema_version=revision, postgis_version=version, region=region.id,
            area_readiness={r.id: any(d.component == "osm" and d.ready for d in r.datasets) for r in catalog.regions},
            ready=ready, reason=reason, components=region.datasets,
            degraded=[d.component for d in region.datasets if not d.ready or d.state != "ready"],
        )

    @app.get("/datasets", responses=errors)
    def datasets() -> Inventory:
        """Configured coverage and components. State describes the latest attempt.
        Ready requires usable artifacts and a matching DEM for derived terrain.
        A shared revision is listed for each member area with the same revision ID.
        Storage paths are relative to the data root. Bounding boxes use WGS84 west/south/east/north.
        """
        result = read_catalog()
        if isinstance(result, JSONResponse):
            return result
        return result[2]

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, exc: RequestValidationError):
        fields = ", ".join(sorted({str(e["loc"][-1]) for e in exc.errors()
                                   if e["loc"][-1] in PointQuery.model_fields}))
        message = f"Check {fields or 'query parameters'} against the bounds in /docs."
        return JSONResponse(Error(code="invalid_input", message=message).model_dump(), status_code=422)

    outside_example = PointResult(
        region=REGION, coverage="outside", coverage_version="CAOP2025-50m-v1",
        osm_revision=None, hierarchy=Hierarchy(), nearby=[], elevation=None,
        metadata=Suggestions(gps=GPS(latitude=32.65, longitude=-16.91),
                             location=Location(), keyword_candidates=[]),
        warnings=["outside_coverage"],
    )
    point_responses = {s: {"model": Error} for s in (422, 503, 500)}
    point_responses[200] = {"content": {"application/json": {"examples": {
        "madeira": {"summary": "Point outside mainland coverage", "value": outside_example.model_dump()}
    }}}}

    @app.get("/reverse-geocode", responses=point_responses)
    def reverse_geocode(query: Annotated[PointQuery, Query()]) -> PointResult:
        """Resolve a WGS84 point against installed coverage, then use that area’s language and admin policy."""
        return enrich_coordinate(settings.active(), query)

    @app.exception_handler(LookupFailure)
    async def lookup_failure(request: Request, exc: LookupFailure):
        return JSONResponse(Error(code=exc.code, message=str(exc)).model_dump(), status_code=exc.status)

    register_track(app, settings, Error)
    register_maps(app, settings, Error)

    return app
