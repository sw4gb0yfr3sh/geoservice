"""Two independent sorted extracts share an actual highway and boundary nodes."""

import hashlib
import subprocess
from types import SimpleNamespace
from uuid import uuid4
from xml.etree import ElementTree as ET

import httpx
import pytest
from psycopg import sql

from local_gis.datasets import geofabrik as gf, osm_countries, osm_selection
from local_gis.datasets.backup import backup, restore
from local_gis.datasets.osm_selection import execute
from local_gis.datasets.catalog import inventory
from local_gis.datasets.areas import Policy
from local_gis.datasets.publication import PublicationError
from local_gis.db import connect

pytestmark = pytest.mark.integration
BASE = "https://download.geofabrik.de/europe/"


def country_pbf(tmp, iso, west, seed, *, buildings=True):
    osm = ET.Element("osm", version="0.6")
    by_type = {}

    def object(kind, id, tags=None, **attrs):
        node = ET.Element(kind, id=str(id), version="1", timestamp="2026-01-01T00:00:00Z", **attrs)
        by_type[kind, id] = node
        for k, v in (tags or {}).items():
            ET.SubElement(node, "tag", k=k, v=v)
        return node

    def way(id, refs, tags):
        w = object("way", id, tags)
        for ref in reversed(refs):
            w.insert(0, ET.Element("nd", ref=str(ref)))

    for x in (west, west + 1):
        for y in (40, 41):
            object("node", x * 100 + y, lon=str(x), lat=str(y))
    corners = [
        west * 100 + 40,
        (west + 1) * 100 + 40,
        (west + 1) * 100 + 41,
        west * 100 + 41,
        west * 100 + 40,
    ]
    way(seed, corners, {})
    rel = object(
        "relation",
        seed,
        {
            "type": "boundary",
            "boundary": "administrative",
            "admin_level": "2",
            "ISO3166-1:alpha2": iso,
            "name": iso,
        },
    )
    ET.SubElement(rel, "member", type="way", ref=str(seed), role="outer")
    municipal = object(
        "relation",
        seed + 1,
        {"type": "boundary", "boundary": "administrative", "admin_level": "7", "name": "Test district"},
    )
    ET.SubElement(municipal, "member", type="way", ref=str(seed), role="outer")
    object(
        "node",
        seed + 10,
        {"place": "town", "name": "Selo", "name:sr": "Село", "amenity": "cafe"},
        lon=str(west + 0.5),
        lat="40.5",
    )
    for i, (dx, dy) in enumerate(((0.2, 0.2), (0.3, 0.2), (0.3, 0.3))):
        object("node", seed + 20 + i, lon=str(west + dx), lat=str(40 + dy))
    ring = [seed + 20, seed + 21, seed + 22, seed + 20]
    way(seed + 1, ring, {"landuse": "forest", **({"building": "yes"} if buildings else {})})
    way(seed + 2, ring, {"natural": "water", "water": "lake"})
    way(100, [2140, 2141], {"highway": "primary", "name": "Shared border road"})
    for kind in ("node", "way", "relation"):
        for (k, i), node in sorted(by_type.items()):
            if k == kind:
                osm.append(node)
    path = tmp / (iso + ".osm")
    ET.ElementTree(osm).write(path, encoding="utf-8")
    return subprocess.check_output(["osmium", "cat", path, "-f", "pbf"])


def test_selection_end_to_end(isolated, tmp_path, monkeypatch):
    payload = {
        key: country_pbf(tmp_path, iso, x, seed)
        for key, iso, x, seed in [("hungary", "HU", 20, 3000), ("slovakia", "SK", 21, 4000)]
    }
    areas = ["europe/hu", "europe/sk"]
    features = []
    for key, iso in (("hungary", "HU"), ("slovakia", "SK")):
        features.append(
            dict(
                type="Feature",
                properties=dict(
                    id=key,
                    parent="europe",
                    **{"iso3166-1:alpha2": [iso]},
                    urls={"pbf": BASE + key + "-latest.osm.pbf", "poly": BASE + key + ".poly"},
                ),
            )
        )
    features.append(dict(type="Feature", properties=dict(id="europe")))
    sample = SimpleNamespace(name="Село", lon=20.5, lat=40.5)
    monkeypatch.setattr(
        osm_countries,
        "configured",
        lambda: {areas[0]: SimpleNamespace(english_name="Synthetic West", sample_places=[sample])},
    )
    monkeypatch.setattr(
        osm_countries, "policy_for", lambda area: Policy(admin_levels={"2": "country", "7": "municipality"})
    )
    bulk = []

    def handler(req):
        if str(req.url) == gf.INDEX:
            return httpx.Response(200, json={"type": "FeatureCollection", "features": features})
        name = req.url.path.split("/")[-1]
        key = name.split("-")[0].split(".")[0]
        if name.endswith(".poly"):
            return httpx.Response(200, content=b"fixture\n1\n19 39\n23 39\n23 42\n19 42\n19 39\nEND\nEND\n")
        raw = payload[key]
        if "latest" in name:
            assert req.method == "HEAD"
            return httpx.Response(307, headers={"Location": BASE + key + "-260101.osm.pbf"})
        if req.method == "HEAD":
            return httpx.Response(200, headers={"Content-Length": str(len(raw))})
        if name.endswith(".md5"):
            return httpx.Response(200, text=hashlib.md5(raw).hexdigest() + "  " + name[:-4])
        bulk.append(key)
        return httpx.Response(200, content=raw)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        plan = execute(isolated, areas, client=client)
        assert not bulk and not plan["refused"]
        sample.lon = 22.5
        with pytest.raises(PublicationError, match="sample"):
            execute(isolated, areas, apply=True, client=client)
        with connect(isolated) as conn:
            assert not conn.execute("SELECT FROM regions WHERE region_id=ANY(%s)", (areas,)).fetchall()
        sample.lon = 20.5
        rev = execute(isolated, areas, apply=True, client=client)
        assert execute(isolated, areas, apply=True, client=client) == rev and len(bulk) == 2
        with connect(isolated) as conn:
            assert conn.execute(
                "SELECT ST_Equals(coverage,ST_MakeEnvelope(20,40,22,41,4326)) "
                "FROM revision_coverage WHERE revision_id=%s",
                (rev,),
            ).fetchone()[0]
            for name in ("roads", "context_major_roads"):
                assert (
                    conn.execute(
                        sql.SQL("SELECT count(*) FROM {} WHERE osm_id=100").format(
                            sql.Identifier(f"osm_r{rev}", name)
                        )
                    ).fetchone()[0]
                    == 1
                )
            assert (
                conn.execute(
                    sql.SQL("SELECT DISTINCT tags->>'name:sr' FROM {}").format(
                        sql.Identifier(f"osm_r{rev}", "places")
                    )
                ).fetchone()[0]
                == "Село"
            )
        payload["slovakia"] = country_pbf(tmp_path, "SK", 21, 4000, buildings=False)
        with pytest.raises(PublicationError, match="missing buildings"):
            execute(isolated, areas, apply=True, client=client)
        with connect(isolated) as conn:
            for area in areas:
                d = inventory(conn, isolated.data_root, area=area).regions[0].datasets[0]
                assert d.ready and d.active.revision_id == rev and d.state == "failed"
        with pytest.raises(gf.ImportFailure, match="replace-shared"):
            execute(isolated, areas[:1], client=client)
        # Exercise the actual continental tool flags with a tiny, sparse node-ID range.
        original_plan = osm_selection.plan
        monkeypatch.setattr(
            osm_selection,
            "plan",
            lambda *args: {**original_plan(*args), "flat_nodes_bytes": 1 << 30, "cache_mb": 0},
        )
        next_rev = execute(isolated, areas[:1], apply=True, replace_shared=True, client=client)
        with connect(isolated) as conn:
            assert (
                inventory(conn, isolated.data_root, area=areas[0]).regions[0].datasets[0].active.revision_id
                == next_rev
            )
            assert not inventory(conn, isolated.data_root, area=areas[1]).regions[0].datasets[0].ready

        bundle = tmp_path / "test-bundle"
        backup(isolated, bundle)
        name = "test_restore_" + uuid4().hex
        try:
            restore(isolated, bundle, name, tmp_path / "recovered")
        finally:
            with connect(isolated) as conn:
                conn.autocommit = True
                conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
