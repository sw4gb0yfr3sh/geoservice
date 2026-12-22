"""Cross-core render and numerical checks using real GDAL, PostGIS and QGIS."""

from io import BytesIO
from xml.etree import ElementTree as ET

import numpy as np
import pytest
from fastapi.testclient import TestClient
from osgeo import gdal
from PIL import Image
from pyproj import Geod, Transformer

from local_gis.api import create_app
from local_gis.cli import main
from local_gis.datasets import terrain
from local_gis.datasets.glo30 import point_cell
from local_gis.datasets.models import Layer
from local_gis.datasets.publication import publish
from local_gis.datasets.raster import sample_elevation
from local_gis.db import connect
from tests.integration import test_terrain as fixture
from tests.integration.test_catalog import SOURCE

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("latitude,width", [(39.5, 120), (55.5, 80), (64.5, 60)])
def test_tile_seams_and_scale(isolated, monkeypatch, tmp_path, latitude, width):
    area, west = "europe/no", 10.0
    monkeypatch.setattr(fixture, "WEST", west)
    monkeypatch.setattr(fixture, "NORTH", latitude)
    directory = tmp_path / "input"
    sources = fixture.synthetic(directory, monkeypatch)
    with gdal.ExceptionMgr(), gdal.Open(str(directory / sources[0].filename)) as ds:
        assert (ds.RasterXSize, ds.RasterYSize) == (width, 120)
    lon, lat = west + 0.033, latitude - 0.016
    absent = point_cell(lon + 1, lat)
    blocks, tiles, _ = terrain.plan(None, area)
    monkeypatch.setattr(terrain, "plan", lambda conn, area: (blocks, tiles, {absent}))
    with connect(isolated) as conn:
        conn.execute(
            """INSERT INTO regions SELECT %s,'Fixture','NO',
            ST_Multi(ST_MakeEnvelope(%s,%s,%s,%s,4326)),provenance FROM regions LIMIT 1""",
            (area, west - 1, latitude - 1, west + 2, latitude + 1),
        )
        conn.execute("INSERT INTO datasets(region_id,component) SELECT %s,component FROM datasets", (area,))

    def places(conn, revision):
        conn.execute(
            """CREATE TABLE seam_places AS SELECT 'town'::text class, 'Fixture'::text name,
                     '{}'::jsonb tags,ST_Point(%s,%s,4326) geom""",
            (lon, lat),
        )
        return [Layer(name="places", table="seam_places", records=1, srid=4326)]

    publish(isolated, "osm", SOURCE, places, area_ids=(area,))
    args = ["datasets", "import", area, "--component", "terrain", "--dem-dir", str(directory)]
    assert main(args) == 0
    catalog = terrain.components(isolated, area)
    assert sample_elevation(tmp_path, catalog["dem"], lon=lon + 1, lat=lat).status == "absent_at_source"
    if latitude == 64.5:
        # A neighbour selects the same buffered cores at the border. Reuse must
        # survive a different owner, revision ID and VRT directory.
        neighbour = "europe/se"
        with connect(isolated) as conn:
            conn.execute(
                """INSERT INTO regions SELECT %s,'Neighbour','SE',
                ST_Multi(ST_MakeEnvelope(%s,%s,%s,%s,4326)),provenance
                FROM regions WHERE region_id=%s""",
                (neighbour, lon, lat - 0.01, lon + 0.02, lat + 0.01, area),
            )
            conn.execute(
                "INSERT INTO datasets(region_id,component) SELECT %s,component FROM datasets WHERE region_id=%s",
                (neighbour, area),
            )
        with monkeypatch.context() as reuse:

            def unexpected(*args, **kwargs):
                pytest.fail("A shared border tile was regenerated")

            from local_gis.datasets import contours

            reuse.setattr(terrain, "warped_tile", unexpected)
            reuse.setattr(terrain, "shaded_tile", unexpected)
            reuse.setattr(contours, "generate", unexpected)
            assert main(["datasets", "import", neighbour, "--component", "terrain"]) == 0
        adjacent = terrain.components(isolated, neighbour)
        assert adjacent["dem"].active.layers[0].raster.tiles == catalog["dem"].active.layers[0].raster.tiles
        assert adjacent["contours"].active.layers[0].records == catalog["contours"].active.layers[0].records
    if latitude == 55.5:
        with monkeypatch.context() as failed:

            def reject(*args, **kwargs):
                raise RuntimeError("Simulated hillshade publication failure")

            failed.setattr(terrain, "shaded_tile", reject)
            # Force fresh cache keys for this interrupted generation.
            failed.setattr(terrain, "LIGHT", "changed lighting profile")
            assert main(args + ["--force"]) == 1
        after = terrain.components(isolated, area)
        assert all(after[n].active == old.active and after[n].ready for n, old in catalog.items())
    rev = catalog["contours"].active.revision_id
    with connect(isolated) as conn:
        total, dissolved = conn.execute(
            """SELECT sum(ST_Length(geom)),
            ST_Length(ST_UnaryUnion(ST_Collect(geom))) FROM terrain.tile_lines
            JOIN terrain.revision_tiles USING(key) WHERE revision_id=%s""",
            (rev,),
        ).fetchone()
        assert total == pytest.approx(dissolved, abs=1.0e-5)
        count = conn.execute("SELECT count(*) FROM terrain.tile_lines").fetchone()[0]
    assert main(args + ["--force"]) == 0
    with connect(isolated) as conn:
        assert conn.execute("SELECT count(*) FROM terrain.tile_lines").fetchone()[0] == count
    catalog = terrain.components(isolated, area)
    dem = catalog["dem"].active.layers[0]
    shade = catalog["hillshade"].active.layers[0]
    base = tmp_path / "global" / area
    reference = base / "derived/elevation/reference.tif"
    with gdal.ExceptionMgr(), gdal.DEMProcessing(
        str(reference), str(base / dem.file), "hillshade", scale=1, alg="Horn", azimuth=315, altitude=45
    ) as ref:
        with gdal.Open(str(base / shade.file)) as stitched:
            assert np.array_equal(ref.ReadAsArray(), stitched.ReadAsArray())

    gpx = f'<gpx><trk><trkseg><trkpt lat="{lat}" lon="{lon-.005}"/><trkpt lat="{lat}" lon="{lon+.005}"/></trkseg></trk></gpx>'
    client = TestClient(create_app(isolated))

    def render(fmt, projection="local"):
        response = client.post(
            "/maps/gpx",
            files={"gpx": ("route.gpx", gpx)},
            data={"style": "topographic", "format": fmt, "projection": projection, "padding_m": "100"},
        )
        assert response.status_code == 200, response.text[:300] if response.is_error else ""
        return response

    tiled = render("png")
    assert tiled.headers["X-Map-CRS"] == "EPSG:32632"
    vector = render("svg")
    svg = ET.fromstring(vector.content)
    # The scale label is the last furniture text and the bar uses an outlined rect.
    label = svg.findall(".//{*}text")
    number, unit = "".join(label[-1].itertext()).strip().split()
    bar = svg.findall(".//{*}rect")[-2]
    bar_px = float(bar.attrib["width"])
    frame = list(map(float, vector.headers["X-Map-Frame"].split(",")))
    x0, y0, x1, y1 = map(float, vector.headers["X-Map-Bbox"].split(","))
    dx = (x1 - x0) / frame[2] * bar_px
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    inverse = Transformer.from_crs(32632, 4326, always_xy=True)
    dist = Geod(ellps="WGS84").inv(*inverse.transform(cx - dx / 2, cy), *inverse.transform(cx + dx / 2, cy))[
        2
    ]
    assert dist == pytest.approx(float(number) * (1000 if unit == "km" else 1), rel=0.002)
    assert render("png", "country").headers["X-Map-CRS"] == "EPSG:3035"

    # Render the independent one-piece reference on exactly the same QGIS page.
    ref_layer = shade.model_copy(
        update={"file": "derived/elevation/reference.tif", "size_bytes": reference.stat().st_size}
    )
    publish(
        isolated,
        "hillshade",
        catalog["hillshade"].active.source,
        lambda conn, rev: [ref_layer],
        area_ids=(area,),
    )
    expected = render("png")
    assert np.array_equal(
        np.asarray(Image.open(BytesIO(tiled.content))), np.asarray(Image.open(BytesIO(expected.content)))
    )
