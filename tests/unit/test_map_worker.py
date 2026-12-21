"""Admission control and termination use the same async supervisor as real renders."""

import asyncio
import sys

import httpx
import pytest

from local_gis.api import create_app
from local_gis.api.maps import run_worker
from local_gis.config import Settings
from local_gis.enrichment.point import LookupFailure


@pytest.mark.parametrize("program,code", [
    ("raise SystemExit(2)", "renderer_failed"),
    ("import time; time.sleep(30)", "render_timeout"),
])
def test_child_failure(tmp_path, monkeypatch, program, code):
    spawn = asyncio.create_subprocess_exec
    children = []

    async def substitute(*args, **kwargs):
        proc = await spawn(sys.executable, "-c", program, **kwargs)
        children.append(proc)
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", substitute)
    settings = Settings(db_password="test", render_timeout_seconds=1)
    with pytest.raises(LookupFailure) as exc:
        asyncio.run(run_worker(tmp_path, settings))
    assert (exc.value.status, exc.value.code) == (503, code)
    assert children[0].returncode is not None


def test_capacity_and_upload_limit():
    async def run():
        app = create_app(Settings(db_password="test", gpx_max_bytes=128))
        transport = httpx.ASGITransport(app=app)
        entered, release = asyncio.Event(), asyncio.Event()

        async def stalled_upload():
            entered.set()
            await release.wait()
            yield b"--test--\r\n"

        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            first = asyncio.create_task(client.post("/maps/gpx", content=stalled_upload(),
                headers={"content-type": "multipart/form-data; boundary=test"}))
            await entered.wait()
            busy = await client.post("/maps/gpx")
            assert busy.status_code == 429 and busy.json()["code"] == "renderer_busy"
            release.set()
            assert (await first).status_code == 422
            oversized = await client.post("/maps/gpx", files={"gpx": ("track", b"x" * 129)},
                                          data={"style": "street", "format": "png"})
            assert oversized.status_code == 413 and oversized.json()["code"] == "upload_limit"
    asyncio.run(run())
