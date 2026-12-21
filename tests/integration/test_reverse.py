"""Published OSM layers, exact border ties, metadata and public error contracts."""

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from local_gis.api import create_app
from local_gis.cli import main
from local_gis.datasets.models import REGION
from local_gis.db import connect
from local_gis.enrichment.models import PointQuery
from local_gis.enrichment.point import enrich_coordinate

pytestmark = pytest.mark.integration
POINT = {"lat": 38.72, "lon": -9.14}
URL = "/reverse-geocode"


def test_coverage_and_validation(isolated):
    client = TestClient(create_app(isolated))
    for lat, lon in [(37.74, -25.67), (32.65, -16.91), (38.88, -6.97)]:
        reply = client.get(URL, params={"lat": lat, "lon": lon})
        assert reply.status_code == 200
        data = reply.json()
        assert data["coverage"] == "outside" and data["warnings"] == ["outside_coverage"]
        assert not any(data["hierarchy"].values()) and data["elevation"] is None
        assert data["metadata"]["gps"]["longitude"] == lon and not data["nearby"]
    reply = client.get(URL, params=POINT)
    assert reply.status_code == 503 and reply.json()["code"] == "osm_unavailable"
    for extra in [{"lat": 91}, {"lon": -181}, {"lat": "NaN"}, {"radius_m": -1},
                  {"radius_m": 5001}, {"lang": "bad/lang"}, {"unknown": "private"}]:
        reply = client.get(URL, params=POINT | extra)
        assert reply.status_code == 422 and reply.json()["code"] == "invalid_input"
        assert "private" not in reply.text and "38.72" not in reply.text
    reply = client.get(URL, params=POINT | {"region": "another"})
    assert reply.status_code == 422 and reply.json()["code"] == "unsupported_region"


def test_enrichment(isolated):
    pbf = isolated.data_root / "fixture.osm.pbf"
    xml = Path(__file__).parents[1] / "fixtures/mainland.osm.xml"
    subprocess.run(["osmium", "cat", xml, "-o", pbf], check=True, timeout=30)
    assert main(["datasets", "import", REGION, "--component", "osm", "--from-local", str(pbf)]) == 0
    client = TestClient(create_app(isolated))

    def lookup(**options):
        params = POINT | options
        reply = client.get(URL, params=params)
        assert reply.status_code == 200
        assert reply.json() == enrich_coordinate(isolated, PointQuery(**params)).model_dump(mode="json")
        return reply.json()

    data = lookup(lang="en", radius_m=1000)
    hierarchy = data["hierarchy"]
    assert hierarchy["municipality"]["name"] == "Município Teste"
    assert hierarchy["locality"]["name"] == "Lisbon"
    assert hierarchy["country_code"] == "PT" and hierarchy["region"] is None
    assert data["elevation"]["status"] == "not_imported"
    assert data["metadata"]["gps"]["altitude_m"] is None
    assert data["metadata"]["keyword_candidates"] == ["Test Cafe", "Monte Sintético"]
    cafe, peak = data["nearby"]
    assert cafe["distance_m"] == pytest.approx(141, abs=1) and cafe["osm_id"] == 4
    assert peak["feature_class"] == "peak" and 554 < peak["distance_m"] < 556
    assert lookup(lang="fr")["nearby"][0]["name"] == "Café do Teste"
    assert not lookup(radius_m=140)["nearby"]
    assert lookup(lat=38.732, lon=-9.147)["hierarchy"]["municipality"] is None

    # The probe lies on the shared eastern edge of two identical small polygons.
    # Both are nested in 201. The smaller area wins, then the lower ID.
    with connect(isolated) as conn:
        conn.execute("""
            INSERT INTO osm.admin(osm_type,osm_id,class,name,admin_level,tags,geom)
            SELECT 'R', id, 'administrative', name, lvl, tags::jsonb,
                ST_MakeEnvelope(-9.141,38.719,-9.14,38.721,4326)
            FROM (VALUES (501,'Border A','7','{}'),(502,'Border B','7','{}'),
                         (503,NULL,'8','{"border_type":"freguesia"}'),
                         (504,'Distrito Teste','6','{"border_type":"distrito"}'),
                         (505,'Portugal','2','{"ISO3166-1":"PT"}')) v(id,name,lvl,tags)
        """)
        conn.execute("""INSERT INTO osm.pois(osm_type,osm_id,class,name,tags,geom)
                        SELECT osm_type,700,class,name,tags,geom FROM osm.pois WHERE osm_id=4""")
    data = lookup()
    h = data["hierarchy"]
    assert h["municipality"]["osm_id"] == 501 and h["parish"]["name"] is None
    assert h["region_kind"] == "district" and h["region"] == h["district"]
    assert h["country"]["name"] == "Portugal" and h["parish"]["border_type"] == "freguesia"
    assert {"overlapping_admin", "unnamed_admin"} <= set(data["warnings"])
    assert [r["osm_id"] for r in data["nearby"]] == [4, 700]
    assert data["metadata"]["location"]["province_state"] == "Distrito Teste"
    assert data["metadata"]["keyword_candidates"] == ["Café do Teste"]
