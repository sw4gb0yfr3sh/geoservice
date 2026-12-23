"""Opt-in acceptance against the running service with real Portugal and Montenegro imports."""

import json
from pathlib import Path
from time import monotonic

import httpx

from local_gis.config import Settings


def main():
    directory = Settings().data_root / "exports" / "prompt15"
    directory.mkdir(parents=True, exist_ok=True)
    time = "2026-01-01T10:00:00Z"
    probes = [
        ("europe/pt/mainland", 38.72, -9.14, "Lisboa", "Portugal continental · Lisboa"),
        ("europe/me", 42.44, 19.26, "Podgorica", "Crna Gora · Podgorica"),
    ]
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=90, trust_env=False) as api:
        schema = api.get("/openapi.json").raise_for_status().json()
        operation = schema["paths"]["/maps/gpx"]["post"]
        form = operation["requestBody"]["content"]["multipart/form-data"]["schema"]
        assert form["properties"]["extent"]["enum"] == ["route", "country"]
        assert "X-Map-Detail" in operation["responses"]["200"]["headers"]
        for area, lat, lon, city, title in probes:
            point = api.get("/reverse-geocode", params={"lat": lat, "lon": lon}).raise_for_status().json()
            hierarchy = point["hierarchy"]
            assert point["region"] == area and hierarchy["mapping"] == "/".join(area.split("/")[:2])
            municipality = hierarchy["municipality"]
            assert city in municipality["name"] and municipality in point["raw_admin_levels"]
            assert point["metadata"]["location"]["city_municipality"] == municipality["name"]
            gpx = (f'<gpx><trk><trkseg><trkpt lat="{lat}" lon="{lon}"><time>{time}</time></trkpt>'
                   f'<trkpt lat="{lat + .10}" lon="{lon + .15}"><time>2026-01-01T10:01:00Z</time></trkpt></trkseg></trk></gpx>')
            files = {"gpx": ("public-probe.gpx", gpx)}
            response = api.post("/geocode/track", files=files, data={
                "options": json.dumps({"timestamps": [{"id": "public", "captured_at": time}]})})
            item, = response.raise_for_status().json()["items"]
            assert item["status"] == "matched" and item["enrichment"] == point
            styles = ("street", "topographic", "minimalist", "monochrome") if area == "europe/me" else ("street",)
            for style in styles:
                start = monotonic()
                response = api.post("/maps/gpx", files=files, data={"style": style, "format": "png",
                                    "extent": "country", "title": title})
                assert response.status_code == 200, response.text[:300]
                assert response.headers["X-Map-CRS"] == "EPSG:3035"
                assert response.headers["X-Map-Detail"] == "overview"
                if style == "topographic":
                    assert "contours_hidden_at_overview_scale" in response.headers["X-Map-Warnings"]
                target = directory / (area.split("/")[1] + "-country" + ("" if style == "street" else "-" + style) + ".png")
                target.write_bytes(response.content)
                print(area, point["metadata"]["location"], municipality["admin_level"],
                      target.name, len(response.content), round(monotonic() - start, 2), flush=True)



if __name__ == "__main__":
    main()
