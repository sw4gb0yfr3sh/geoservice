import json
from hashlib import sha256
from pathlib import Path

import pytest
from pydantic import ValidationError

from local_gis.datasets import region
from local_gis.datasets.models import Layer, Source
from local_gis.datasets.storage import layout
from local_gis.db import SchemaError
from local_gis.db.spatial import covers

FIXTURE = Path(__file__).parents[1] / "fixtures" / "catalog.json"


@pytest.mark.parametrize("change", [
    {"sha256": "abc"}, {"source_bytes": -1}, {"version": " "}, {"provider": ""},
    {"source_date": "2025-02-29"}, {"files": ["../credentials"]},
    {"files": ["raw/osm/../escape"]}, {"files": ["/data/raw/osm/file"]},
    {"urls": ["https://user:pass@example.org/file"]}, {"urls": ["https://example.org/?token=x"]},
    {"unknown": "ignored?"},
])
def test_bad_provenance(change):
    source = json.loads(FIXTURE.read_text())
    assert sha256(b"abc").hexdigest() == source["sha256"]
    with pytest.raises(ValidationError):
        Source(**{**source, **change})


@pytest.mark.parametrize("change", [
    {"table": "roads;drop"}, {"records": -2}, {"file": "derived/elevation/file.tif"},
    {"srid": 0}, {"resolution_m": float("nan")}, {"base_interval_m": 0},
])
def test_bad_layer(change):
    with pytest.raises(ValidationError):
        Layer(**{"name": "roads", "table": "test.roads", "srid": 4326, "records": 1, **change})


def test_file_layout_and_mask_integrity(tmp_path, monkeypatch):
    base = layout(tmp_path)
    assert (base / "raw/osm").is_dir() and (base / "derived/elevation").is_dir()
    (base / "manifests").rmdir()
    (base / "manifests").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(OSError):
        layout(tmp_path)
    filename = "portugal-mainland.yaml"
    (tmp_path / filename).write_bytes((region.CONFIG / filename).read_bytes())
    (tmp_path / "portugal-mainland.geojson").write_text("{}")
    monkeypatch.setattr(region, "CONFIG", tmp_path)
    with pytest.raises(SchemaError, match="digest"):
        region.read_definition()


@pytest.mark.parametrize("lat,lon", [(91, 0), (0, -181), (float("nan"), 0)])
def test_bad_coordinates(lat, lon):
    with pytest.raises(ValueError):
        covers(None, lat=lat, lon=lon)
