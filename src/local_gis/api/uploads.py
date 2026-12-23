"""Bound incoming multipart GPX requests before handing data to either consumer."""

import asyncio
from io import BytesIO

from python_multipart.exceptions import MultipartParseError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from local_gis.enrichment.point import LookupFailure


class GpxFormParser(MultiPartParser):
    complete = False

    def __init__(self, *args, gpx_limit, style_limit, **kwargs):
        super().__init__(*args, max_files=2 if style_limit else 1, **kwargs)
        self.gpx_limit = gpx_limit
        self.style_limit = style_limit
        self.file_fields = set()
        self.part_bytes = 0

    def on_headers_finished(self):
        super().on_headers_finished()
        part = self._current_part
        name = part.field_name
        if part.file is None:
            if name == "style_file" and self.style_limit:
                raise LookupFailure(422, "invalid_multipart", "Send style_file as a file part.")
            return
        if name in self.file_fields or not (name == "gpx" or (name == "style_file" and self.style_limit)):
            message = "Supply at most one style_file and one gpx file." if self.style_limit else "Supply one gpx file."
            raise LookupFailure(422, "invalid_multipart", message)
        self.file_fields.add(name)
        self.part_bytes = 0

    def on_part_data(self, data, start, end):
        part = self._current_part
        if part.file is not None:
            self.part_bytes += end - start
            if part.field_name == "style_file" and self.part_bytes > self.style_limit:
                raise LookupFailure(413, "style_limit", "Reduce style_file to at most 64 KiB.")
            if part.field_name == "gpx" and self.part_bytes > self.gpx_limit:
                raise LookupFailure(413, "upload_limit", "Split the GPX or increase GPX_MAX_BYTES.")
        super().on_part_data(data, start, end)

    def on_end(self):
        self.complete = True

    def close_uploads(self):
        # Starlette also tracks parts that never reached FormData (disconnect, limit or timeout).
        for upload in self._files_to_close_on_error:
            upload.close()


async def read_upload(request, settings, *, max_fields, field_bytes, timeout, style_limit=0):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "multipart/form-data":
        raise LookupFailure(415, "multipart_required", "Send multipart/form-data with a gpx file.")
    limit = settings.gpx_max_bytes + field_bytes + 16384 + style_limit

    async def bounded_stream():
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > limit:
                # Give file limits precedence for a large ASGI chunk containing a valid part.
                remaining = limit - (total - len(chunk))
                if style_limit and remaining:
                    yield chunk[:remaining]
                raise LookupFailure(413, "upload_limit", "Reduce GPX size and multipart overhead.")
            yield chunk

    parser = GpxFormParser(request.headers, bounded_stream(), gpx_limit=settings.gpx_max_bytes,
                           style_limit=style_limit, max_fields=max_fields, max_part_size=field_bytes)
    # Entire body is bounded above. Keep the upload in memory even above Starlette's 1 MiB default.
    parser.spool_max_size = limit
    try:
        async with asyncio.timeout(timeout):
            form = await parser.parse()
        file = form.get("gpx")
        style_file = form.get("style_file") if style_limit else None
        fields = [(k, v) for k, v in form.multi_items() if k not in parser.file_fields]
        if (not parser.complete or not isinstance(file, UploadFile)
                or len(fields) + len(parser.file_fields) != len(form.multi_items())
                or len(dict(fields)) != len(fields) or any(not isinstance(v, str) for _, v in fields)):
            raise LookupFailure(422, "invalid_multipart", "Supply one gpx file and distinct text fields.")
        return BytesIO(await file.read()), dict(fields), await style_file.read() if style_file else None
    except TimeoutError:
        raise LookupFailure(503, "upload_timeout", "Retry with a shorter upload.")
    except (MultiPartException, MultipartParseError, LookupError):
        message = "Check gpx, style_file and multipart framing." if style_limit else "Check multipart fields, framing and size."
        raise LookupFailure(422, "invalid_multipart", message) from None
    finally:
        parser.close_uploads()
