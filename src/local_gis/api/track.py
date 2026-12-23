"""Batch timestamp enrichment over an uploaded GPX track."""

import asyncio
from time import monotonic

from fastapi import Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from local_gis.api.uploads import read_upload
from local_gis.enrichment.point import LookupFailure
from local_gis.enrichment.track import Batch, TrackOptions, enrich_track

OPTIONS_BYTES = 1024 * 1024


def register_track(app, settings, error_model):
    options_schema = TrackOptions.model_json_schema()
    options_schema["properties"]["timestamps"]["items"] = options_schema.pop("$defs")["Capture"]
    options_schema["properties"]["timestamps"]["maxItems"] = settings.track_max_timestamps
    body = {"required": True, "content": {"multipart/form-data": {"schema": {
        "type": "object", "required": ["gpx", "options"], "additionalProperties": False,
        "properties": {"gpx": {"type": "string", "format": "binary"},
                       "options": {"type": "string", "contentMediaType": "application/json",
                                   "contentSchema": options_schema,
                                   "example": '{"timestamps":[{"id":"a","captured_at":"2025-01-02T10:00:00Z"}]}'}}}}}}

    installation = settings

    @app.post("/geocode/track", openapi_extra={"requestBody": body},
              responses={s: {"model": error_model} for s in (413, 415, 422, 500, 503)})
    async def geocode_track(request: Request) -> Batch:
        """Match independent capture times to adjacent GPX samples and enrich positions locally."""
        settings = installation.active()
        deadline = monotonic() + settings.track_timeout_seconds
        try:
            payload, fields = await read_upload(request, settings, max_fields=1, field_bytes=OPTIONS_BYTES,
                                                timeout=settings.track_timeout_seconds)
        except LookupFailure as exc:
            if exc.code == "upload_timeout":
                raise LookupFailure(503, "track_timeout", "Retry with a shorter upload.") from None
            raise
        if set(fields) != {"options"}:
            raise LookupFailure(422, "invalid_multipart", "Supply one gpx file and one options text field.")
        try:
            options = TrackOptions.model_validate_json(fields["options"])
        except ValidationError:
            raise LookupFailure(422, "invalid_options", "Check timestamp IDs, zone, bounds and JSON fields in /docs.") from None
        if len(options.timestamps) > settings.track_max_timestamps:
            raise LookupFailure(413, "timestamp_limit", "Submit fewer timestamps per batch.")
        try:
            async with asyncio.timeout(max(0, deadline - monotonic())):
                return await run_in_threadpool(enrich_track, payload, options, settings, deadline)
        except TimeoutError:
            raise LookupFailure(503, "track_timeout", "Retry with a smaller batch.") from None
