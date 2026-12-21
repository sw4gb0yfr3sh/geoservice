"""Bound the complete incoming stream, including multipart framing and options."""

import asyncio
from io import BytesIO
from time import monotonic

from fastapi import Request
from pydantic import ValidationError
from python_multipart.exceptions import MultipartParseError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from local_gis.enrichment.point import LookupFailure
from local_gis.enrichment.track import Batch, TrackOptions, enrich_track

OPTIONS_BYTES = 1024 * 1024


class TrackFormParser(MultiPartParser):
    complete = False

    def on_end(self):
        self.complete = True

    def close_uploads(self):
        # Starlette also tracks parts that never reached FormData (disconnect, limit or timeout).
        for upload in self._files_to_close_on_error:
            upload.close()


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

    @app.post("/geocode/track", openapi_extra={"requestBody": body},
              responses={s: {"model": error_model} for s in (413, 415, 422, 500, 503)})
    async def geocode_track(request: Request) -> Batch:
        """Match independent capture times to adjacent GPX samples and enrich positions locally."""
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "multipart/form-data":
            raise LookupFailure(415, "multipart_required", "Send multipart/form-data with gpx and options.")
        limit = settings.gpx_max_bytes + OPTIONS_BYTES + 16384
        deadline = monotonic() + settings.track_timeout_seconds

        async def bounded_stream():
            total = 0
            async for chunk in request.stream():
                total += len(chunk)
                if total > limit:
                    raise LookupFailure(413, "upload_limit", "Reduce GPX size and multipart overhead.")
                yield chunk

        parser = TrackFormParser(request.headers, bounded_stream(), max_files=1, max_fields=1,
                                 max_part_size=OPTIONS_BYTES)
        # Entire body is bounded above. Keep the upload in memory even above Starlette's 1 MiB default.
        parser.spool_max_size = limit
        try:
            try:
                async with asyncio.timeout(settings.track_timeout_seconds):
                    form = await parser.parse()
                file, raw = form.get("gpx"), form.get("options")
                if not parser.complete or not isinstance(file, UploadFile) or not isinstance(raw, str):
                    raise LookupFailure(422, "invalid_multipart", "Supply one gpx file and one options text field.")
                if file.size > settings.gpx_max_bytes:
                    raise LookupFailure(413, "upload_limit", "Split the GPX or increase GPX_MAX_BYTES.")
                try:
                    options = TrackOptions.model_validate_json(raw)
                except ValidationError:
                    raise LookupFailure(422, "invalid_options", "Check timestamp IDs, zone, bounds and JSON fields in /docs.") from None
                if len(options.timestamps) > settings.track_max_timestamps:
                    raise LookupFailure(413, "timestamp_limit", "Submit fewer timestamps per batch.")
                payload = BytesIO(await file.read())
            finally:
                parser.close_uploads()
            # The worker owns its bounded input even if the caller times out during a DB call.
            async with asyncio.timeout(max(0, deadline - monotonic())):
                return await run_in_threadpool(enrich_track, payload, options, settings, deadline)
        except TimeoutError:
            raise LookupFailure(503, "track_timeout", "Retry with a shorter upload or smaller batch.") from None
        except (MultiPartException, MultipartParseError, LookupError):
            raise LookupFailure(422, "invalid_multipart", "Check multipart fields, framing and options size.") from None
