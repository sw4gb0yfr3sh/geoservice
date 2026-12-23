"""Emit comparable observations through the running HTTP service for recovery drills."""

import hashlib
import json
import sys
import httpx

me = sys.argv[1:] == ["montenegro"]
lat, lon = (42.44, 19.26) if me else (38.72, -9.14)
with httpx.Client(base_url="http://127.0.0.1:8000", timeout=90) as api:
    point = api.get("/reverse-geocode", params={"lat": lat, "lon": lon}).raise_for_status().json()
    assert point["osm_revision"] and point["elevation"]["status"] == "ok"
    gpx = f'<gpx><trk><trkseg><trkpt lat="{lat}" lon="{lon}"/></trkseg></trk></gpx>'
    raster = (
        api.post(
            "/maps/gpx", files={"gpx": ("public.gpx", gpx)}, data={"style": "topographic", "format": "png"}
        )
        .raise_for_status()
        .content
    )
    print(
        json.dumps(
            {
                "catalog": api.get("/datasets").raise_for_status().json(),
                "point": point,
                "png_sha256": hashlib.sha256(raster).hexdigest(),
            },
            sort_keys=True,
        )
    )
