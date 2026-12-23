"""Private, one-job-at-a-time render subprocess. No native QGIS imports in the API."""

import asyncio
import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool

from local_gis.api.uploads import read_upload
from local_gis.enrichment.point import LookupFailure
from local_gis.maps.schema import PRESETS, ExtentPadding, PageDpi, PagePixels, Preset
from local_gis.maps.styles import MAX_BYTES, StyleError, load_style, parse_style

MIME = {"png": "image/png", "svg": "image/svg+xml", "pdf": "application/pdf"}
log = logging.getLogger(__name__)


class MapOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    style: Preset | None = None
    format: Literal["png", "svg", "pdf"]
    projection: Literal["local", "country"] = Field(default="local", description="Route-centred UTM or Europe LAEA country-context projection. Applies to route extents. Whole-country extents use EPSG:3035.")
    extent: Literal["route", "country"] = Field(default="route", description="Fit the route, or fit the route and selected installed country/subarea in EPSG:3035. Country frames span at most 4500 km per axis.")
    width_px: PagePixels | None = Field(default=None, examples=[1800], description="Omit to use page.width_px from the selected style.")
    height_px: PagePixels | None = Field(default=None, examples=[1100], description="Omit to use page.height_px from the selected style.")
    dpi: PageDpi | None = Field(default=None, examples=[150], description="Omit to use page.dpi from the selected style.")
    padding_m: ExtentPadding | None = Field(default=None, examples=[100], description="Omit to use page.padding_m from the selected style.")
    title: str = Field(default="", max_length=120)

    @field_validator("title")
    @classmethod
    def plain_title(cls, value):
        if value and not value.isprintable():
            raise ValueError("Use a single printable line.")
        return value


async def run_worker(root, settings):
    env = os.environ.copy()
    env.update({k.upper(): str(getattr(settings, k)) for k in (
        "db_host", "db_port", "db_name", "db_user", "db_timeout_seconds", "data_root",
        "gpx_max_elements", "gpx_max_points", "render_timeout_seconds", "map_feature_limit")})
    env.update(DB_PASSWORD=settings.db_password.get_secret_value(), HOME=str(root), TMPDIR=str(root),
               XDG_CACHE_HOME=str(root), XDG_CONFIG_HOME=str(root), QT_QPA_PLATFORM="offscreen",
               QGIS_CUSTOM_CONFIG_PATH=str(root), PROJ_NETWORK="OFF", OPENBLAS_NUM_THREADS="1")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "local_gis.maps.worker", cwd=root, env=env,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    try:
        async with asyncio.timeout(settings.render_timeout_seconds):
            await proc.wait()
    except TimeoutError:
        raise LookupFailure(503, "render_timeout", "Reduce map size or detail and retry.") from None
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode or not (root / "result.json").is_file():
        log.error("Map worker exit status %s", proc.returncode)
        raise LookupFailure(503, "renderer_failed", "Check worker resources and the offscreen QGIS installation.")
    result = json.loads((root / "result.json").read_text())
    if "error" in result:
        if "diagnostic" in result:
            log.error("Map worker failure %s", result["diagnostic"])
        raise LookupFailure(result["status"], result["error"], result["message"])
    return result


def register_maps(app, settings, error_model):
    busy = asyncio.Lock()
    schema = MapOptions.model_json_schema()
    schema["properties"]["gpx"] = {"type": "string", "format": "binary"}
    schema["properties"]["style"] = {"type": "string", "enum": list(PRESETS),
        "description": "Installed preset ID. Supply exactly one of style and style_file."}
    schema["properties"]["style_file"] = {"type": "string", "format": "binary",
        "description": "Complete UTF-8 version 1 style YAML with id: custom (64 KiB maximum). Supply exactly one of style and style_file. In Swagger UI, clear the preset selector (--) for an upload."}
    schema["required"].append("gpx")
    schema["oneOf"] = [{"required": ["style"]}, {"required": ["style_file"]}]
    responses = {s: {"model": error_model} for s in (413, 415, 422, 429, 500, 503)}
    responses[200] = {"content": {v: {"schema": {"type": "string", "format": "binary"}} for v in MIME.values()},
                      "headers": {name: {"schema": {"type": "string"}} for name in
                                  ("X-Map-CRS", "X-Map-Detail", "X-Map-Bbox", "X-Map-Frame", "X-Map-Style", "X-Map-Sources", "X-Map-Warnings")}}

    responses[200]["headers"]["X-Map-CRS"]["description"] = (
        "Actual output EPSG code. Local maps use route-centred WGS84 UTM, country projection uses EPSG:3035."
    )
    responses[200]["headers"]["X-Map-Detail"]["description"] = "overview for country extents or scale 1:250000 and smaller, otherwise detailed."
    responses[200]["headers"]["X-Map-Bbox"]["description"] = (
        "West,south,east,north in projected metres in X-Map-CRS."
    )

    responses[200]["headers"]["X-Map-Sources"]["description"] = (
        "JSON object identifying the local dataset revisions used to render the map."
    )

    responses[200]["headers"]["X-Map-Style"]["description"] = "Selected preset ID or custom for an uploaded style."
    responses[413]["description"] = "GPX, style_file (style_limit), pixel or feature limit exceeded."
    responses[422]["description"] = "invalid_multipart for incorrect parts, invalid_map_options for conflicting or missing style sources or invalid overrides, invalid_custom_style for YAML validation, incompatible_contours for an uploaded interval. GPX and extent errors also use 422."
    responses[503]["description"] = "Required local data or renderer unavailable. invalid_style identifies a broken preset. incompatible_contours on a preset requires operator repair."

    installation = settings

    @app.post("/maps/gpx", response_class=Response, responses=responses, openapi_extra={
        "requestBody": {"required": True, "content": {"multipart/form-data": {"schema": schema}}}})
    async def map_gpx(request: Request):
        """Render GPX with exactly one style source, an installed preset or a request-local style_file."""
        settings = installation.active()
        if busy.locked():
            raise LookupFailure(429, "renderer_busy", "One map is in progress. Retry after it completes.")
        async with busy:
            data, fields, uploaded = await read_upload(
                request, settings, max_fields=9, field_bytes=4096,
                timeout=settings.render_timeout_seconds, style_limit=MAX_BYTES,
            )
            if ("style" in fields) == (uploaded is not None):
                raise LookupFailure(422, "invalid_map_options", "Supply exactly one of style and style_file.")
            try:
                opts = MapOptions.model_validate(fields)
                if uploaded is None:
                    style = await run_in_threadpool(load_style, opts.style)
                else:
                    style = await run_in_threadpool(parse_style, uploaded, "custom")
                page = style.output_page(**opts.model_dump(include={"width_px", "height_px", "dpi", "padding_m"}))
            except StyleError as exc:
                if uploaded is not None:
                    raise LookupFailure(422, "invalid_custom_style", str(exc)) from None
                raise LookupFailure(503, "invalid_style", "Run styles validate and repair the installed preset.") from None
            except ValidationError as exc:
                error = exc.errors(include_input=False)[0]
                field = str(error["loc"][0]) if error["loc"] else "page"
                if field not in MapOptions.model_fields and field != "page":
                    field = "map options"
                raise LookupFailure(422, "invalid_map_options", f"{field}: {error['msg']}"[:300]) from None
            if page.width_px * page.height_px > settings.map_max_pixels:
                raise LookupFailure(413, "map_pixel_limit", "Reduce width_px or height_px.")
            style.page = page
            with tempfile.TemporaryDirectory(prefix="local-gis-map-") as work:
                root = Path(work)
                await run_in_threadpool((root / "input.gpx").write_bytes, data.getbuffer())
                (root / "job.json").write_text(json.dumps({"style": style.model_dump(exclude_unset=True), "format": opts.format,
                                                          "title": opts.title, "projection": opts.projection, "extent": opts.extent}))
                result = await run_worker(root, settings)
                output = await run_in_threadpool((root / "map").read_bytes)
            return Response(output, media_type=MIME[opts.format], headers={
                "Content-Disposition": f'attachment; filename="route-{style.id}.{opts.format}"',
                "Cache-Control": "no-store", "X-Map-Style": style.id, "X-Map-CRS": result["crs"],
                "X-Map-Detail": result["detail"], "X-Map-Frame": ",".join(map(str, result["frame"])),
                "X-Map-Bbox": ",".join(f"{n:.3f}" for n in result["bbox"]),
                "X-Map-Sources": json.dumps(result["sources"], separators=(",", ":")),
                "X-Map-Warnings": ",".join(result["warnings"])})
