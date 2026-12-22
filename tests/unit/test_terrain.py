import hashlib

import httpx
import pytest

from local_gis.cli import main
from local_gis.datasets import glo30
from local_gis.datasets.models import REGION
from local_gis.datasets.publication import PublicationError


@pytest.mark.parametrize("args", [
    ["contours", "--interval-m", "0"], ["contours", "--interval-m", "1.5"],
    ["contours", "--interval-m", "1001"], ["dem", "--interval-m", "5"],
    ["dem", "--download-dem", "--from-local", "input"],
    ["all", "--dem-dir", "tiles", "--download-dem"],
    ["hillshade", "--from-local", "path"], ["dem", "--sha256", "abc"],
])
def test_bad_options(args, monkeypatch):
    monkeypatch.setenv("DB_PASSWORD", "test")
    with pytest.raises(SystemExit) as exc:
        main(["datasets", "import", REGION, "--component", *args])
    assert exc.value.code == 2


@pytest.mark.parametrize("payload", [b"too long", b"xx", b"bad", None])
def test_download_failure_is_atomic(tmp_path, monkeypatch, payload):
    tile = glo30.Tile("tile", -9, 39, 3, hashlib.md5(b"abc").hexdigest())
    calls = []

    def serve(request):
        calls.append(request)
        return httpx.Response(503 if payload is None else 200, content=payload)

    monkeypatch.setattr(glo30.time, "sleep", lambda delay: None)
    with httpx.Client(transport=httpx.MockTransport(serve)) as client, pytest.raises(PublicationError):
        glo30.acquire([tile], tmp_path, tmp_path, client, "a" * 64)
    assert len(calls) == (3 if payload is None else 1)
    assert not any(f.is_file() for f in tmp_path.rglob("*"))
