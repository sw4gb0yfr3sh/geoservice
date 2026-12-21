"""Strictly offline provider protocol tests."""

import hashlib
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from local_gis.datasets import osm_source as source

DATA = b"synthetic download"
MD5 = hashlib.md5(DATA, usedforsecurity=False).hexdigest()
URL = source.BASE + "portugal-251231.osm.pbf"


def provider(request):
    if request.url == source.LATEST:
        assert request.method == "HEAD"
        return httpx.Response(307, headers={"Location": URL})
    if request.url == URL + ".md5":
        assert request.method == "GET"
        return httpx.Response(200, content=f"{MD5}  portugal-251231.osm.pbf\n".encode())
    assert request.method == "HEAD" and request.url == URL
    return httpx.Response(200, headers={"Content-Length": str(len(DATA))})


def test_plan_never_gets_bulk(tmp_path, monkeypatch):
    with httpx.Client(transport=httpx.MockTransport(provider)) as client:
        snapshot = source.discover(client)
    assert snapshot.size == len(DATA) and snapshot.md5 == MD5
    monkeypatch.setattr(source.shutil, "disk_usage", lambda _: SimpleNamespace(free=1))
    report, enough = snapshot.plan(tmp_path)
    assert not enough and URL in report and MD5 in report and "PostGIS" in report


@pytest.mark.parametrize("body", [b"", b"bad", b"x" * 2048, f"{MD5} wrong.pbf".encode()])
def test_bad_sidecar(body):
    def handler(request):
        if request.url == URL + ".md5":
            return httpx.Response(200, content=body)
        return provider(request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(source.ImportFailure):
            source.discover(client)


@pytest.mark.parametrize("body", [DATA[:-1], DATA + b"x", b"x" * len(DATA)])
def test_bad_transfer_never_replaces_raw(tmp_path, body):
    target = tmp_path / (hashlib.sha256(DATA).hexdigest() + ".osm.pbf")
    target.write_bytes(DATA)
    snapshot = source.Snapshot(size=len(DATA), md5=MD5, url=URL)
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=body))) as client:
        with pytest.raises(source.ImportFailure):
            source.acquire(client, snapshot, tmp_path, lambda _: None)
    assert list(tmp_path.iterdir()) == [target] and target.read_bytes() == DATA


@pytest.mark.parametrize("succeed", [True, False])
def test_retry_limit_and_atomic_transfer(tmp_path, monkeypatch, succeed):
    attempts = []
    monkeypatch.setattr(source.time, "sleep", lambda _: None)

    def transfer(request):
        attempts.append(request.url)
        if succeed and len(attempts) == 3:
            return httpx.Response(200, content=DATA)
        raise httpx.ReadTimeout("offline")

    def inspect(path: Path):
        assert ".part." in path.name and path.read_bytes() == DATA

    snapshot = source.Snapshot(size=len(DATA), md5=MD5, url=URL)
    with httpx.Client(transport=httpx.MockTransport(transfer)) as client:
        if succeed:
            path, digest, _ = source.acquire(client, snapshot, tmp_path, inspect)
            assert digest == hashlib.sha256(DATA).hexdigest()
            assert path.read_bytes() == DATA and list(tmp_path.iterdir()) == [path]
        else:
            with pytest.raises(source.ImportFailure, match="3 attempts"):
                source.acquire(client, snapshot, tmp_path, inspect)
            assert not list(tmp_path.iterdir())
    assert attempts == [URL] * 3


def test_freshness_provider_deadline(monkeypatch):
    import subprocess
    import sys

    from local_gis.datasets import freshness

    run = subprocess.run
    def stalled_provider(args, **kwargs):
        return run([sys.executable, "-c", "import time; time.sleep(20)"], **kwargs)

    monkeypatch.setattr(subprocess, "run", stalled_provider)
    assert freshness.probe(1) is None


def test_freshness_ambiguous_snapshot():
    from local_gis.datasets.freshness import osm_result

    active = SimpleNamespace(provider="Geofabrik", version="portugal-251231.osm.pbf",
                             provider_md5="f" * 32, source_bytes=128)
    same_day = source.Snapshot(size=128, url=URL, md5="a" * 32)
    assert osm_result(active, same_day) == "unknown"
    assert osm_result(active, source.Snapshot(size=512, md5=active.provider_md5, url=URL)) == "unknown"
    active.version = "portugal-260101.osm.pbf"
    assert osm_result(active, same_day) == "unknown"
