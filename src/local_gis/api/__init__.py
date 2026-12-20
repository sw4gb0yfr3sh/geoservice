"""HTTP surface of the platform. Keep native GIS initialization out of this process."""

import logging
from pathlib import Path
from typing import Literal

import psycopg
from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from local_gis.config import Settings
from local_gis.db import SchemaError, check_schema, connect

log = logging.getLogger(__name__)
ASSETS = Path(__file__).resolve().parents[3] / "assets"
ICON = "/assets/favicon-32x32.png"


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    database: Literal["connected"] = "connected"
    schema_version: str
    postgis_version: str
    ready: Literal[False] = False
    reason: Literal["no_geographic_data"] = "no_geographic_data"


class Error(BaseModel):
    code: str
    message: str


class Unavailable(Error):
    status: Literal["unavailable"] = "unavailable"
    database: Literal["connected", "unavailable"]
    schema_version: None = None
    ready: Literal[False] = False


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Local GIS", version="0.1.0", docs_url=None, redoc_url=None)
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

    @app.get("/health", responses={503: {"model": Unavailable}, 500: {"model": Error}})
    def health() -> Health:
        """Check local PostGIS and migration history. Geographic readiness is separate."""
        try:
            with connect(settings) as conn:
                revision, version = check_schema(conn)
        except (SchemaError, psycopg.ProgrammingError) as exc:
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
        else:
            return Health(schema_version=revision, postgis_version=version)
        return JSONResponse(failure.model_dump(), status_code=503)

    return app
