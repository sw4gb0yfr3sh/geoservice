"""Read-only acceptance client for the running GIS service. Uses only loopback HTTP."""
import argparse
import json
from io import BytesIO
from pathlib import Path
from time import monotonic
from xml.etree import ElementTree

import httpx
from PIL import Image, ImageStat

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
STYLES = ("minimalist", "topographic", "street", "monochrome")
ROUTES = {"/health", "/datasets", "/reverse-geocode", "/geocode/track", "/maps/gpx"}


def check_places(client, mainland):
    probes = {"Lisboa": (38.72, -9.14)}
    if mainland:
        probes.update(Porto=(41.15, -8.61), Alentejo=(38.443, -7.555), Estrela=(40.32, -7.61))
    for label, (lat, lon) in probes.items():
        result = client.get("/reverse-geocode", params={"lat": lat, "lon": lon}).raise_for_status().json()
        area = result["hierarchy"]["municipality"]
        elevation = result["elevation"]
        assert result["coverage"] == "inside" and area and area["name"], label
        if mainland:
            expected = {"Lisboa": "Lisboa", "Porto": "Porto", "Alentejo": "Reguengos de Monsaraz", "Estrela": "Covilhã"}
            assert area["name"] == expected[label], (label, area["name"])
        assert elevation["status"] == "ok" and elevation["units"] == "m", label
        if not mainland:
            assert elevation["source"] == "Synthetic release fixture (dem)"
        assert result["metadata"]["gps"]["altitude_m"] == elevation["elevation_m"]
        print(label, area["name"], round(elevation["elevation_m"], 1), "m")
    for lat, lon in [(32.65, -16.91), (37.74, -25.67), (38.88, -6.97)]:
        result = client.get("/reverse-geocode", params={"lat": lat, "lon": lon}).raise_for_status().json()
        assert result["coverage"] == "outside" and result["elevation"] is None

    times = [("interpolated", "10:00:02.500"), ("unmatched", "09:00:00"), ("outside", "11:00:00")]
    options = {"timestamps": [{"id": name, "captured_at": f"2025-01-02T{time}Z"} for name, time in times]}
    response = client.post("/geocode/track", data={"options": json.dumps(options)},
                           files={"gpx": ("test.gpx", (FIXTURES / "timestamp-track.xml").read_bytes())})
    items = response.raise_for_status().json()["items"]
    assert [i["id"] for i in items] == [name for name, _ in times]
    assert [i["status"] for i in items] == ["matched", "no_match", "out_of_coverage"]
    first = items[0]
    assert first["match"]["fraction"] == .25 and first["match"]["gpx_elevation_m"] == 22.5
    match = first["match"]
    single = client.get("/reverse-geocode", params={"lat": match["lat"], "lon": match["lon"]})
    assert first["enrichment"] == single.raise_for_status().json()


def check_maps(client, region, sources, output, mainland):
    pngs = []
    for style in STYLES:
        for fmt, mime in [("png", "image/png"), ("svg", "image/svg+xml"), ("pdf", "application/pdf")]:
            start = monotonic()
            response = client.post("/maps/gpx", files={"gpx": ("route.gpx", (FIXTURES / "map-track.xml").read_bytes())},
                                   data={"style": style, "format": fmt,
                                         "title": "Lisboa" if mainland else "Lisboa · percurso sintético"})
            if response.is_error:
                raise RuntimeError(f"{style}.{fmt}: {response.status_code} {response.text}")
            assert response.headers["content-type"] == mime and response.headers["x-map-style"] == style
            assert response.headers["x-map-crs"] == "EPSG:32629"
            warnings = response.headers["x-map-warnings"]
            # The small fixture covers the route but may stop inside the padded topo frame.
            if mainland or style != "topographic":
                assert not warnings, warnings
            else:
                assert warnings in ("", "partial_terrain"), warnings
            refs = json.loads(response.headers["x-map-sources"])
            assert refs.pop("coverage") == region["coverage"]["version"]
            assert all(rev == sources[key]["revision_id"] for key, rev in refs.items())
            if style == "topographic":
                assert set(refs) == {"osm", "dem", "hillshade", "contours"}
            _, _, width, height = map(int, response.headers["x-map-frame"].split(","))
            west, south, east, north = map(float, response.headers["x-map-bbox"].split(","))
            assert abs((east - west) / width - (north - south) / height) < .00001
            body = response.content
            if fmt == "png":
                with Image.open(BytesIO(body)) as image:
                    assert image.format == "PNG" and max(ImageStat.Stat(image.convert("RGB")).stddev) > 5
                pngs.append(body)
            elif fmt == "pdf":
                assert body.startswith(b"%PDF-") and body.rstrip().endswith(b"%%EOF")
            else:
                root = ElementTree.fromstring(body)
                assert root.tag.endswith("}svg")
                text = " ".join(" ".join(root.itertext()).split())
                assert "https://www.openstreetmap.org/copyright" in text and "DGT" in text
                if "dem" in refs:
                    assert "DLR" in text and "Airbus" in text
            (output / f"{style}.{fmt}").write_bytes(body)
            print(f"{style}.{fmt} {len(body)} bytes {monotonic()-start:.2f} s")
    assert len(set(pngs)) == 4
    if not mainland:
        sheet = Image.new("RGB", (1120, 800), "white")
        for i, body in enumerate(pngs):
            image = Image.open(BytesIO(body)).convert("RGB")
            image.thumbnail((552, 390), Image.Resampling.LANCZOS)
            sheet.paste(image, ((i % 2) * 560, (i // 2) * 400))
        sheet.save(output / "four-presets.jpg", quality=90)


def check_edited_street(output):
    """The host changed the fixture copy of the street preset while the server was running."""
    import numpy as np

    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=90, trust_env=False) as client:
        response = client.post("/maps/gpx", files={"gpx": ("route.gpx", (FIXTURES / "map-track.xml").read_bytes())},
                               data={"style": "street", "format": "png", "title": "Lisboa · percurso sintético"})
        response.raise_for_status()
    before = np.asarray(Image.open(output / "street.png").convert("RGB"))
    after = np.asarray(Image.open(BytesIO(response.content)).convert("RGB"))
    magenta = [255, 0, 255]
    assert not (before == magenta).all(axis=2).any()
    assert (after == magenta).all(axis=2).sum() > 1000
    (output / "street-edited.png").write_bytes(response.content)


def check(dataset, output):
    mainland = dataset == "mainland"
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=90, trust_env=False) as client:
        schema = client.get("/openapi.json").raise_for_status().json()
        assert set(schema["paths"]) == ROUTES
        health = client.get("/health").raise_for_status().json()
        assert health["ready"] and not health["degraded"], health
        inventory = client.get("/datasets").raise_for_status().json()
        region = next(r for r in inventory["regions"] if r["id"] == "europe/pt/mainland")
        sources = {d["component"]: d["active"] for d in region["datasets"] if d["ready"]}
        assert set(sources) == {"osm", "dem", "hillshade", "contours"}
        tiles = set(sources["dem"]["source"]["tile_sha256"])
        if mainland:
            from local_gis.datasets.glo30 import index
            assert len(tiles) >= 19 and all(name[:-4] in index() for name in tiles)
        else:
            assert tiles == {"synthetic_0.tif", "synthetic_1.tif"}
        print(dataset, {k: v["revision_id"] for k, v in sources.items()})
        output.mkdir(parents=True, exist_ok=False)
        (output / "datasets.json").write_text(json.dumps(inventory, indent=2))
        check_places(client, mainland)
        check_maps(client, region, sources, output, mainland)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=["fixture", "mainland"])
    parser.add_argument("output", type=Path, help="new directory for acceptance results")
    args = parser.parse_args()
    check(args.dataset, args.output)
