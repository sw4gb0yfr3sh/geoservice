import os
from pathlib import Path
import subprocess

import pytest
import yaml

from local_gis.operator_config import ROOT, load_operator
from local_gis.storage_paths import normalize, probe
from local_gis.storage_report import check_capacity, check_live, file_usage


def test_config(tmp_path):
    original = load_operator(ROOT / "geoservice.example.yaml")
    assert original.default_contour_interval_m == 20
    for changes in ({"DATA_ROOT": "/"}, {"pack_locations": {}}, {"import_parallelism": True},
                    {"free_space_reserve_gib": -1}, {"default_pack_location": "missing"},
                    {"default_contour_interval_m": 1001}, {"selected_areas": ["europe/zz"]},
                    {"selected_areas": ["europe/pt/mainland", "europe/portugal/mainland"]}):
        f = tmp_path / "cfg"
        f.write_text(yaml.safe_dump(original.model_dump() | changes))
        with pytest.raises(RuntimeError, match="geoservice.yaml"):
            load_operator(f)
    f.write_text("default_pack_location: one\ndefault_pack_location: two")
    with pytest.raises(RuntimeError, match="Duplicate"):
        load_operator(f)


def test_paths(tmp_path):
    drive = chr(81)
    target = Path("/mnt", drive.lower(), "Pack space")
    assert normalize(drive + ":\\Pack space", tmp_path) == normalize(str(target), tmp_path) == target
    assert normalize("./packs", tmp_path) == tmp_path / "packs"
    assert normalize("/srv/pack", tmp_path) == Path("/srv/pack")
    for value in (drive + ":relative", "../elsewhere", r"\\server\share", "~/packs"):
        with pytest.raises(ValueError):
            normalize(value, tmp_path)
    assert probe(tmp_path / "future")["status"] == "creatable"
    assert "Insufficient" in probe(tmp_path, required=10**30)["error"]
    (tmp_path / "backup").mkdir()
    (tmp_path / "backup/backup.json").touch()
    assert probe(tmp_path)["packs"] == ["backup"]


def test_filesystems(monkeypatch, tmp_path):
    import json
    drive = chr(81)
    mount = Path("/mnt", drive.lower())
    row = dict(target="/", fstype="ext4", options="rw")
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: json.dumps({"filesystems": [row]}))
    assert "missing" in probe(mount / "future")["error"]
    row.update(target=str(mount), fstype="9p")
    monkeypatch.setattr(os, "access", lambda *a: True)
    assert probe(mount, drives={drive:"exFAT"})["filesystem"] == "exFAT"
    row.update(options="ro")
    assert "Read-only" in probe(tmp_path)["error"]


def test_guard(tmp_path, monkeypatch):
    folder = Path("/mnt", chr(81).lower(), "missing")
    with pytest.raises(RuntimeError, match="Unsupported live storage"):
        check_live(folder)
    fake = tmp_path / "findmnt"
    monkeypatch.setenv("PATH", str(tmp_path) + ":" + os.environ["PATH"])
    for fs in ("exfat", "vfat", "nfs4", "cifs", "9p", "fuseblk"):
        fake.write_text("#!/bin/sh\necho " + fs + "\n")
        fake.chmod(0o755)
        with pytest.raises(RuntimeError, match="local Linux filesystem"):
            check_live(tmp_path)
    fake.write_text("#!/bin/sh\necho ext4\n")
    check_live(tmp_path)


def test_accounting(tmp_path):
    for folder in ("raw/osm", "staging", "derived/dem"):
        path = tmp_path / folder
        path.mkdir(parents=True)
        (path / "file").write_bytes(b"geo")
    os.link(tmp_path / "raw/osm/file", tmp_path / "raw/osm/hardlink")
    (tmp_path / "loop").symlink_to(tmp_path)
    sizes = file_usage(tmp_path)
    assert sizes["sources"] == sizes["work"] == sizes["derived_rasters"] > 0
    assert sizes["other"] == 0


def test_capacity(tmp_path):
    from types import SimpleNamespace
    with pytest.raises(RuntimeError, match="reserve"):
        check_capacity(SimpleNamespace(data_root=tmp_path), 10**30, 0)


def test_budget_includes_database_and_artifacts(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from local_gis import storage_report

    @contextmanager
    def database(settings):
        yield SimpleNamespace(execute=lambda sql: SimpleNamespace(fetchone=lambda: (1024,)))

    monkeypatch.setattr(storage_report, "load_operator",
                        lambda: SimpleNamespace(free_space_reserve_gib=0, live_budget_gib=1))
    monkeypatch.setattr(storage_report, "connect", database)
    monkeypatch.setattr(storage_report, "database_disk", lambda conn: (4 * 1024**3, tmp_path.stat().st_dev))
    settings = SimpleNamespace(data_root=tmp_path)
    check_capacity(settings, 0, 1024**3 - 1024)
    with pytest.raises(RuntimeError, match="live_budget_gib"):
        check_capacity(settings, 1, 1024**3 - 1024)
    monkeypatch.setattr(storage_report, "database_disk", lambda conn: (100, tmp_path.stat().st_dev))
    with pytest.raises(RuntimeError, match="database disk space"):
        check_capacity(settings, 60, 50)
