"""Bound incoming multipart GPX requests before handing data to either consumer."""

import asyncio
from io import BytesIO

from python_multipart.exceptions import MultipartParseError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from local_gis.enrichment.point import LookupFailure


class GpxFormParser(MultiPartParser):
    complete = False

    def on_end(self):
        self.complete = True

    def close_uploads(self):
        # Starlette also tracks parts that never reached FormData (disconnect, limit or timeout).
        for upload in self._files_to_close_on_error:
            upload.close()


async def read_upload(request, settings, *, max_fields, field_bytes, timeout):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "multipart/form-data":
        raise LookupFailure(415, "multipart_required", "Send multipart/form-data with a gpx file.")
    limit = settings.gpx_max_bytes + field_bytes + 16384

    async def bounded_stream():
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > limit:
                raise LookupFailure(413, "upload_limit", "Reduce GPX size and multipart overhead.")
            yield chunk

    parser = GpxFormParser(request.headers, bounded_stream(), max_files=1, max_fields=max_fields,
                             max_part_size=field_bytes)
    # Entire body is bounded above. Keep the upload in memory even above Starlette's 1 MiB default.
    parser.spool_max_size = limit
    try:
        try:
            async with asyncio.timeout(timeout):
                form = await parser.parse()
            file = form.get("gpx")
            fields = [(k, v) for k, v in form.multi_items() if k != "gpx"]
            if (not parser.complete or not isinstance(file, UploadFile)
                    or len(fields) + 1 != len(form.multi_items())
                    or len(dict(fields)) != len(fields) or any(not isinstance(v, str) for _, v in fields)):
                raise LookupFailure(422, "invalid_multipart", "Supply one gpx file and distinct text fields.")
            if file.size > settings.gpx_max_bytes:
                raise LookupFailure(413, "upload_limit", "Split the GPX or increase GPX_MAX_BYTES.")
            return BytesIO(await file.read()), dict(fields)
        finally:
            parser.close_uploads()
    except TimeoutError:
        raise LookupFailure(503, "upload_timeout", "Retry with a shorter upload.")
    except (MultiPartException, MultipartParseError, LookupError):
        raise LookupFailure(422, "invalid_multipart", "Check multipart fields, framing and size.") from None
