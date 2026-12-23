"""Real, local OSM + projected terrain + one headless process per export."""
from io import BytesIO
import json
import os
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pytest
import yaml
from fastapi.testclient import TestClient
from osgeo import gdal
from PIL import Image
from pyproj import Transformer

from local_gis.api import create_app
from local_gis.cli import main
from local_gis.datasets import terrain
from local_gis.datasets.models import REGION
from local_gis.maps.styles import DEFAULT_DIR
from local_gis.db import connect
from tests.integration import test_terrain as fixture

pytestmark = pytest.mark.integration
FILES = Path(__file__).parents[1] / "fixtures"
GPX = (FILES / "map-track.xml").read_bytes()


def post(client, style="street", fmt="png", gpx=GPX, **fields):
    return client.post("/maps/gpx", files={"gpx": ("route.gpx", gpx, "application/gpx+xml")},
                       data={"style": style, "format": fmt, "title": "Lisboa · percurso de teste", **fields})


def landscape(index):
    """Two adjoining synthetic hills, evaluated on the same grid on both tiles."""
    y, x = np.indices((fixture.N, fixture.N))
    x = x + index * fixture.N
    return (35 + .35 * y + 145 * np.exp(-((x - 86)**2 / 950 + (y - 47)**2 / 330))
            + 90 * np.exp(-((x - 110)**2 / 460 + (y - 69)**2 / 1100)))


def synthetic_town(directory):
    """Add small print-scale streets, blocks and a park to the three required OSM probes."""
    root = ElementTree.parse(FILES / "mainland.osm.xml").getroot()
    nodes, ways = [], []
    def way(points, tags, closed=False):
        way = ElementTree.Element("way", id=str(3000 + len(ways)))
        refs = []
        for x, y in points:
            ref = str(5000 + len(nodes))
            nodes.append(ElementTree.Element("node", id=ref, lon=f"{x:.7f}", lat=f"{y:.7f}"))
            refs.append(ref)
        for ref in refs + (refs[:1] if closed else []):
            ElementTree.SubElement(way, "nd", ref=ref)
        for key, value in tags.items():
            ElementTree.SubElement(way, "tag", k=key, v=value)
        ways.append(way)

    def xy(i, j):
        return (-9.152 + .0021 * i + .00035 * j, 38.715 + .00175 * j - .0003 * i)
    for j in range(8):
        tags = {"highway": "secondary" if j == 4 else "residential"}
        if j == 4:
            tags["name"] = "Alameda de Ensaio"
        way([xy(0, j), xy(8, j)], tags)
    for i in range(9):
        way([xy(i, 0), xy(i, 7)], {"highway": "residential"})
        if i < 8:
            for j in range(7):
                way([xy(i + .15, j + .18), xy(i + .75, j + .18), xy(i + .75, j + .65), xy(i + .15, j + .65)],
                    {"building": "yes"}, True)
    way([xy(0, 7.2), xy(5.2, 7.2), xy(6, 9), xy(2, 10), xy(-1, 9)], {"leisure": "park"}, True)
    root.extend(nodes + ways)
    root[:] = sorted(root, key=lambda e: (("node", "way", "relation").index(e.tag), int(e.get("id"))))
    xml = directory / "town.osm"
    ElementTree.ElementTree(root).write(xml, encoding="utf-8")
    return xml


def import_test_terrain(monkeypatch, tmp_path, *, products=("contours", "hillshade")):
    monkeypatch.setattr(fixture, "WEST", -9.17)
    monkeypatch.setattr(fixture, "NORTH", 38.74)
    local = tmp_path / "tiles"
    fixture.synthetic(local, monkeypatch, surface=landscape)
    assert main(fixture.COMMAND + ["dem", "--dem-dir", str(local)]) == 0
    for component in products:
        assert main(fixture.COMMAND + [component]) == 0


def test_maps(isolated, monkeypatch, tmp_path):
    client = TestClient(create_app(isolated))
    response = post(client)
    assert (response.status_code, response.json()["code"]) == (503, "osm_unavailable")
    pbf = isolated.data_root / "synthetic.osm.pbf"
    subprocess.run(["osmium", "cat", synthetic_town(tmp_path), "-o", pbf], check=True)
    assert main(fixture.COMMAND + ["osm", "--from-local", str(pbf)]) == 0
    # Hold a real catalog lock past the worker deadline. Releasing it must permit the next job.
    with connect(isolated) as lock:
        lock.execute("LOCK TABLE regions IN ACCESS EXCLUSIVE MODE")
        deadline_client = TestClient(create_app(isolated.model_copy(update={"render_timeout_seconds": 1})))
        timed = post(deadline_client)
        assert timed.status_code == 503 and timed.json()["code"] == "render_timeout"
    response = post(client, "topographic")
    assert response.status_code == 503 and response.json()["code"] == "dem_unavailable"
    import_test_terrain(monkeypatch, tmp_path)
    subprocess.run([sys.executable, "-X", "faulthandler", str(Path(__file__).with_name("check_map_symbols.py"))], check=True, timeout=40)
    previews = Path(os.environ.get("MAP_TEST_PREVIEWS", tmp_path))
    def export(style, fmt="png", suffix="", **fields):
        response = post(client, style, fmt, **fields)
        assert response.status_code == 200, response.text[:300] if response.status_code != 200 else ""
        media = {"png": "image/png", "svg": "image/svg+xml", "pdf": "application/pdf"}
        assert response.headers["content-type"] == media[fmt]
        assert response.headers["content-disposition"] == f'attachment; filename="route-{style}.{fmt}"'
        assert response.headers["X-Map-CRS"] == "EPSG:32629"
        assert json.loads(response.headers["X-Map-Sources"])["osm"] > 0
        assert response.headers["cache-control"] == "no-store"
        path = previews / f"{style}{suffix}.{fmt}"
        path.write_bytes(response.content)
        if fmt == "png":
            xmin, ymin, xmax, ymax = map(float, response.headers["X-Map-Bbox"].split(","))
            left, top, w, h = map(int, response.headers["X-Map-Frame"].split(","))
            res = (xmax - xmin) / w
            assert res == pytest.approx((ymax - ymin) / h, abs=.00001)
            project = Transformer.from_crs(4326, 32629, always_xy=True)
            def pixel(lon, lat):
                x, y = project.transform(lon, lat)
                return round(left + (x - xmin) / res), round(top + (ymax - y) / res)
            for pt in ElementTree.fromstring(GPX).findall(".//{*}trkpt"):
                x, y = pixel(float(pt.get("lon")), float(pt.get("lat")))
                assert left + 2 < x < left + w - 2 and top + 2 < y < top + h - 2
            if style == "street":
                img = Image.open(path).convert("RGB")
                assert img.getpixel(pixel(-9.147, 38.720)) == (19, 105, 89)
                assert img.getpixel(pixel(-9.146, 38.732)) == (144, 61, 38)
                gap = pixel((-9.1406 - 9.1390) / 2, (38.7243 + 38.7270) / 2)
                assert img.getpixel(gap) != (33, 77, 164)
        return path
    images = {}
    for style in ("minimalist", "topographic", "street", "monochrome"):
        images[style] = np.asarray(Image.open(export(style)).convert("RGB"))
        colors = np.unique(images[style][::4, ::4].reshape(-1, 3), axis=0)
        assert len(colors) > 60
    assert (images["monochrome"].max(axis=2) == images["monochrome"].min(axis=2)).all()
    svg = export("topographic", "svg")
    root = ElementTree.parse(svg).getroot()
    assert root.tag.endswith("svg")
    text = " ".join(root.itertext())
    assert "OpenStreetMap" in text and "DLR" in text and "DGT" in text
    assert "Lisboa" in text and "100 m" in text
    pdf = export("street", "pdf")
    assert pdf.read_bytes().startswith(b"%PDF-")
    with gdal.ExceptionMgr(), gdal.OpenEx(str(pdf), open_options=["DPI=90"]) as ds:
        assert ds.RasterXSize > 600 and np.std(ds.ReadAsArray()) > 8
    if "MAP_TEST_PREVIEWS" in os.environ:
        contact = Image.new("RGB", (1120, 800), "white")
        for i, style in enumerate(images):
            sample = Image.fromarray(images[style])
            sample.thumbnail((552, 390), Image.Resampling.LANCZOS)
            contact.paste(sample, ((i%2) * 560, (i//2) * 400))
        contact.save(previews / "four-presets.jpg", quality=88)
    single = b'<gpx><trk><trkseg><trkpt lat="38.72" lon="-9.14"/></trkseg></trk></gpx>'
    point = post(client, "minimalist", gpx=single, width_px="1000", height_px="800", dpi="120", title="")
    assert point.status_code == 200 and Image.open(BytesIO(point.content)).size == (1000, 800)
    repeated = single.replace(b"</trkseg>", b'<trkpt lat="38.72" lon="-9.14"/></trkseg>')
    assert post(client, "minimalist", gpx=repeated).status_code == 200
    coastal = single.replace(b"</trkseg>", b'<trkpt lat="38.72" lon="-9.55"/></trkseg>')
    response = post(client, "minimalist", gpx=coastal)
    assert response.status_code == 200 and "partial_track_coverage" in response.headers["X-Map-Warnings"]
    folder = tmp_path / "presets"
    folder.mkdir()
    target = folder / "topographic.yaml"
    data = yaml.safe_load((DEFAULT_DIR / target.name).read_text())
    monkeypatch.setenv("STYLES_DIR", str(folder))
    data["route"]["stroke"] = "#FF00FF"
    target.write_text(yaml.safe_dump(data))
    thin = np.asarray(Image.open(export("topographic", suffix="-color")).convert("RGB"))
    data["route"]["width_mm"] = 2.8
    target.write_text(yaml.safe_dump(data))
    wide = np.asarray(Image.open(export("topographic", suffix="-width")).convert("RGB"))
    def magenta(img):
        return ((img == [255, 0, 255]).all(axis=2)).sum()
    assert magenta(wide) > 2 * magenta(thin) > 0
    shade = next(l for l in data["layers"] if l["id"] == "hillshade")
    shade["visible"] = False
    target.write_text(yaml.safe_dump(data))
    plain = np.asarray(Image.open(export("topographic", suffix="-no-shading")).convert("RGB"))
    assert (plain != wide).any(axis=2).mean() > .1
    contour = next(l for l in data["layers"] if l["id"] == "contours")
    contour.update(interval_m=40, major_interval_m=200)
    contour["minor"]["visible"] = False
    target.write_text(yaml.safe_dump(data))
    monkeypatch.setenv("STYLES_DIR", str(folder))
    edited = np.asarray(Image.open(export("topographic", suffix="-edited")).convert("RGB"))
    assert ((edited == [255, 0, 255]).all(axis=2)).sum() > 2000
    assert (edited != plain).any(axis=2).sum() > 2000
    contour["interval_m"] = 25
    target.write_text(yaml.safe_dump(data))
    response = post(client, "topographic")
    assert (response.status_code, response.json()["code"]) == (503, "incompatible_contours")


def test_rejections(isolated):
    client = TestClient(create_app(isolated))
    for options, code in [
        ({"gpx": b"<gpx/>"}, "empty_track"), ({"gpx": b"<bad>"}, "invalid_gpx"),
        ({"gpx": b"""<gpx><trk><trkseg><trkpt lon="-16.91" lat="32.65"/></trkseg></trk></gpx>"""}, "outside_coverage"),
        ({"width_px": "99999"}, "invalid_map_options"), ({"fmt": "jpeg"}, "invalid_map_options"),
        ({"style": "../street"}, "invalid_map_options"), ({"url": "external"}, "invalid_map_options")]:
        response = post(client, **options)
        assert response.status_code == 422 and response.json()["code"] == code


def test_multilingual_labels_and_overview(isolated, monkeypatch, tmp_path):
    root = ElementTree.fromstring((FILES / "mainland.osm.xml").read_bytes())
    # Three separated rows. The third uses an empty translation and exercises native fallback.
    for i, (native, translation) in enumerate([("South", "Αθήνα"), ("Central", "Жабљак"), ("Český", "")]):
        node = ElementTree.Element("node", id=str(410 + i), lat=str(38.7205 + i * .0045), lon="-9.142")
        for key, value in (("place", "town"), ("name", native), ("name:pt", "Nome local" if i == 0 else ""),
                           ("name:sr", translation)):
            ElementTree.SubElement(node, "tag", k=key, v=value)
        root.insert(0, node)
    root[:] = sorted(root, key=lambda e: (("node", "way", "relation").index(e.tag), int(e.get("id"))))
    xml = tmp_path / "labels.osm"
    ElementTree.ElementTree(root).write(xml, encoding="utf-8")
    pbf = tmp_path / "labels.osm.pbf"
    subprocess.run(["osmium", "cat", xml, "-o", pbf], check=True)
    assert main(fixture.COMMAND + ["osm", "--from-local", str(pbf)]) == 0
    data = yaml.safe_load((DEFAULT_DIR / "street.yaml").read_text())
    for layer in data["layers"]:
        layer["visible"] = layer["id"] == "places"
    data["label_theme"].update(field="name:sr", color="#F000FF", size_pt=16)
    data["page"].update(width_px=1200, height_px=900, dpi=120)
    (tmp_path / "street.yaml").write_text(yaml.safe_dump(data))
    monkeypatch.setenv("STYLES_DIR", str(tmp_path))
    client = TestClient(create_app(isolated))
    for fmt in ("png", "pdf", "svg"):
        response = post(client, fmt=fmt, title="")
        assert response.status_code == 200 and response.headers["X-Map-Detail"] == "detailed"
        (tmp_path / f"labels.{fmt}").write_bytes(response.content)
    text = " ".join(ElementTree.parse(tmp_path / "labels.svg").getroot().itertext())
    assert all(name in text for name in ("Αθήνα", "Жабљак", "Český"))
    subprocess.run([sys.executable, str(Path(__file__).with_name("check_glyphs.py")), tmp_path],
                   check=True, timeout=30)
    for field, expected in [(None, "Nome local"), ("name", "South")]:
        if field is None:
            del data["label_theme"]["field"]
        else:
            data["label_theme"]["field"] = field
        (tmp_path / "street.yaml").write_text(yaml.safe_dump(data))
        svg = post(client, fmt="svg", title="")
        assert svg.status_code == 200 and expected in " ".join(ElementTree.fromstring(svg.content).itertext())
    # Country bounds include all three mainland probes. The same route with a large
    # padding switches to generalized sources automatically while retaining UTM.
    with connect(isolated) as conn:
        # Distinguish the two source tables while preserving the published catalog.
        conn.execute("UPDATE osm_r1.places SET name='Detail-only sentinel', tags='{}'")
    for fields, crs in [({"extent": "country"}, 3035), ({"padding_m": "50000"}, 32629)]:
        response = post(client, fmt="svg", **fields)
        assert response.status_code == 200, response.text[:300]
        assert b"Detail-only sentinel" not in response.content
        assert response.headers["X-Map-Detail"] == "overview"
        assert response.headers["X-Map-CRS"] == f"EPSG:{crs}"
        if "extent" in fields:
            west, south, east, north = map(float, response.headers["X-Map-Bbox"].split(","))
            project = Transformer.from_crs(4326, crs, always_xy=True)
            for lon, lat in [(-9.14, 38.72), (-8.61, 41.15), (-7.93, 37.02)]:
                x, y = project.transform(lon, lat)
                assert west < x < east and south < y < north
    remote = GPX.replace(b"</trkseg>", b'<trkpt lat="40" lon="115"/></trkseg>', 1)
    oversized = post(client, gpx=remote, extent="country")
    assert oversized.status_code == 422 and oversized.json()["code"] == "map_extent"
    invalid = post(client, extent="europe")
    assert invalid.status_code == 422 and invalid.json()["code"] == "invalid_map_options"


def test_custom_style_renderer(isolated, monkeypatch, tmp_path):
    client = TestClient(create_app(isolated))
    pbf = isolated.data_root / "custom-fixture.osm.pbf"
    subprocess.run(["osmium", "cat", synthetic_town(tmp_path), "-o", pbf], check=True)
    assert main(fixture.COMMAND + ["osm", "--from-local", str(pbf)]) == 0
    original = yaml.safe_load((DEFAULT_DIR / "street.yaml").read_bytes())
    original["id"] = "custom"

    def render(style, fmt="png", **fields):
        return client.post("/maps/gpx", files={"gpx": ("route.gpx", GPX),
                           "style_file": ("ignored", yaml.safe_dump(style), "application/octet-stream")},
                           data={"format": fmt, "title": "Lisboa · percurso de teste", **fields})

    bad = render({"id": "custom"})
    assert (bad.status_code, bad.json()["code"]) == (422, "invalid_custom_style")
    preset = post(client)
    assert preset.status_code == 200
    # Neither a visible terrain product nor the topographic preset is in use here.
    equivalent = render(original)
    assert equivalent.status_code == 200
    assert np.array_equal(np.asarray(Image.open(BytesIO(equivalent.content))),
                          np.asarray(Image.open(BytesIO(preset.content))))

    original["route"].update(stroke="#FF00FF", width_mm=3)
    original["page"].update(width_px=1200, height_px=900, dpi=120)
    buildings = next(layer for layer in original["layers"] if layer["id"] == "buildings")
    building_fill = f'fill="{buildings["symbol"]["fill"].lower()}"'.encode()
    assert building_fill in post(client, fmt="svg").content.lower()
    buildings["visible"] = False
    for fmt in ("png", "svg", "pdf"):
        response = render(original, fmt)
        assert response.status_code == 200
        assert response.headers["X-Map-Style"] == "custom"
        assert response.headers["content-disposition"] == f'attachment; filename="route-custom.{fmt}"'
        if fmt == "svg":
            assert building_fill not in response.content.lower()
            doc = ElementTree.fromstring(response.content)
            assert doc.attrib["viewBox"] == "0 0 1200 900"
            assert any(n.get("stroke") == "#ff00ff" and
                       float(n.get("stroke-width", 0)) == pytest.approx(3 * 120 / 25.4, rel=.001)
                       for n in doc.iter())
            text = " ".join(doc.itertext())
            assert "Buildings" not in text and "OpenStreetMap" in text
        else:
            if fmt == "png":
                rgb = np.asarray(Image.open(BytesIO(response.content)).convert("RGB"))
            else:
                pdf = tmp_path / "custom.pdf"
                pdf.write_bytes(response.content)
                with gdal.ExceptionMgr(), gdal.OpenEx(str(pdf), open_options=["DPI=120"]) as document:
                    rgb = document.ReadAsArray()[:3].transpose(1, 2, 0)
            assert abs(rgb.shape[0] - 900) <= 1 and abs(rgb.shape[1] - 1200) <= 1
            assert np.count_nonzero((rgb == [255, 0, 255]).all(axis=2)) > 1000

    overrides = dict(width_px=1100, height_px=800, dpi=100, padding_m=1000)
    changed = render(original, **overrides)
    assert changed.status_code == 200 and Image.open(BytesIO(changed.content)).size == (1100, 800)
    original["page"].update(overrides)
    assert render(original).content == changed.content
    assert post(client).content == preset.content

    contour = next(layer for layer in original["layers"] if layer["id"] == "contours")
    contour.update(visible=True, interval_m=25, major_interval_m=100)
    missing = render(original)
    assert (missing.status_code, missing.json()["code"]) == (503, "dem_unavailable")
    import_test_terrain(monkeypatch, tmp_path, products=())
    missing = render(original)
    assert (missing.status_code, missing.json()["code"]) == (503, "contours_unavailable")
    contour["visible"] = False
    hillshade = next(layer for layer in original["layers"] if layer["id"] == "hillshade")
    hillshade["visible"] = True
    missing = render(original)
    assert (missing.status_code, missing.json()["code"]) == (503, "hillshade_unavailable")
    hillshade["visible"] = False
    contour["visible"] = True
    assert main(fixture.COMMAND + ["contours"]) == 0
    mismatch = render(original)
    assert (mismatch.status_code, mismatch.json()["code"]) == (422, "incompatible_contours")
    assert "contours.interval_m" in mismatch.json()["message"]
