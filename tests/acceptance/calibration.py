"""Opt-in four-area HTTP recovery drill using synthetic tracks at public city centres."""

import argparse
import hashlib
import json
from pathlib import Path

import httpx

PROBES = [
    ("europe/pt/mainland", 38.72, -9.14, "Lisboa", "EPSG:32629"),
    ("europe/me", 42.44, 19.26, "Podgorica", "EPSG:32634"),
    ("europe/cz", 50.08, 14.43, "Praha", "EPSG:32633"),
    ("europe/si", 46.05, 14.51, "Ljubljana", "EPSG:32633"),
]


def exercise(api, area, lat, lon, city, utm, previews):
    point = api.get("/reverse-geocode", params={"lat": lat, "lon": lon}).raise_for_status().json()
    assert point["region"] == area and point["elevation"]["status"] == "ok", area
    municipality = point["hierarchy"]["municipality"]
    assert municipality in point["raw_admin_levels"] and city in municipality["name"], area
    assert point["metadata"]["location"]["city_municipality"] == municipality["name"]
    start, middle, end = [f"2026-01-01T10:00:{s}Z" for s in ("00", "10", "20")]
    track = (f'<gpx><trk><trkseg><trkpt lat="{lat}" lon="{lon}"><time>{start}</time></trkpt>'
             f'<trkpt lat="{lat+.004}" lon="{lon+.006}"><time>{end}</time></trkpt></trkseg></trk></gpx>')
    files = {"gpx": ("public-probe.gpx", track)}
    options = {"timestamps": [{"id": t, "captured_at": t} for t in (start, middle)]}
    result = api.post("/geocode/track", files=files, data={"options": json.dumps(options)}).raise_for_status().json()
    first, second = result["items"]
    assert first["enrichment"] == point and first["status"] == second["status"] == "matched", area
    assert second["enrichment"]["region"] == area and second["enrichment"]["elevation"]["status"] == "ok"
    maps = {}
    for extent, style, crs in [("route", "topographic", utm), ("country", "street", "EPSG:3035")]:
        title = "Подгорица" if area == "europe/me" else city
        response = api.post("/maps/gpx", files=files, data={"style": style, "format": "png",
                            "extent": extent, "title": title}).raise_for_status()
        assert response.headers["X-Map-CRS"] == crs and response.content.startswith(b"\x89PNG")
        if extent == "country":
            assert response.headers["X-Map-Detail"] == "overview"
        maps[extent] = hashlib.sha256(response.content).hexdigest()
        if previews:
            (previews / f"{area.split('/')[1]}-{extent}.png").write_bytes(response.content)
    return {"point": point, "track": result, "png_sha256": maps}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previews", type=Path)
    args = parser.parse_args()
    if args.previews:
        args.previews.mkdir(parents=True, exist_ok=True)
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=120, trust_env=False) as api:
        api.get("/health").raise_for_status()
        catalog = api.get("/datasets").raise_for_status().json()
        ready = {r["id"]: {d["component"] for d in r["datasets"] if d["ready"]} for r in catalog["regions"]}
        observations = {}
        for probe in PROBES:
            area = probe[0]
            assert ready[area] == {"osm", "dem", "hillshade", "contours"}, area
            observations[area] = exercise(api, *probe, args.previews)
        print(json.dumps({"catalog": catalog, "observations": observations}, sort_keys=True))


if __name__ == "__main__":
    main()
