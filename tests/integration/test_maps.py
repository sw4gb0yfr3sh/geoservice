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


def import_test_terrain(monkeypatch, tmp_path):
    monkeypatch.setattr(fixture, "WEST", -9.17)
    monkeypatch.setattr(fixture, "NORTH", 38.74)
    local = tmp_path / "tiles"
    fixture.synthetic(local, monkeypatch, surface=landscape)
    def mask(conn):
        return conn.execute("""SELECT ST_AsText(g), ST_XMin(g), ST_YMin(g), ST_XMax(g), ST_YMax(g), ST_Area(g)
            FROM (SELECT ST_Transform(ST_MakeEnvelope(-9.169,38.708,-9.105,38.739,4326),3763) g) m""").fetchone()
    monkeypatch.setattr(terrain, "cutline", mask)
    assert main(fixture.COMMAND + ["dem", "--dem-dir", str(local)]) == 0
    assert main(fixture.COMMAND + ["contours"]) == 0
    assert main(fixture.COMMAND + ["hillshade"]) == 0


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
        assert response.headers["X-Map-CRS"] == "EPSG:3763"
        assert json.loads(response.headers["X-Map-Sources"])["osm"] > 0
        assert response.headers["cache-control"] == "no-store"
        path = previews / f"{style}{suffix}.{fmt}"
        path.write_bytes(response.content)
        if fmt == "png":
            xmin, ymin, xmax, ymax = map(float, response.headers["X-Map-Bbox"].split(","))
            left, top, w, h = map(int, response.headers["X-Map-Frame"].split(","))
            res = (xmax - xmin) / w
            assert res == pytest.approx((ymax - ymin) / h, abs=.00001)
            project = Transformer.from_crs(4326, 3763, always_xy=True)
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
    assert response.json()["code"] == "incompatible_contours"


def test_rejections(isolated):
    client = TestClient(create_app(isolated))
    for options, code in [
        ({"gpx": b"<gpx/>"}, "empty_track"), ({"gpx": b"<bad>"}, "invalid_gpx"),
        ({"gpx": b"""<gpx><trk><trkseg><trkpt lon="-16.91" lat="32.65"/></trkseg></trk></gpx>"""}, "outside_coverage"),
        ({"width_px": "99999"}, "invalid_map_options"), ({"fmt": "jpeg"}, "invalid_map_options"),
        ({"style": "../street"}, "invalid_map_options"), ({"url": "external"}, "invalid_map_options")]:
        response = post(client, **options)
        assert response.status_code == 422 and response.json()["code"] == code
