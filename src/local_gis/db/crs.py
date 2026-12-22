"""Projected terrain grid, country context and route map frames (metres)."""

import math

TERRAIN_SRID = 3035
COUNTRY_CONTEXT_SRID = 3035


def route_srid(segments):
    coords = [point for segment in segments for point in segment]
    xs, ys = zip(*coords)
    lon = (min(xs) + max(xs)) / 2
    lat = (min(ys) + max(ys)) / 2
    if not -80 <= lat <= 84:
        raise ValueError("UTM route centres must be between 80°S and 84°N.")
    zone = min(60, math.floor((lon + 180) / 6) + 1)
    return (32600 if lat >= 0 else 32700) + zone


def ground_resolution(srid, bbox, metres_per_pixel):
    """Horizontal scale at frame centre on the WGS84 ellipsoid."""
    from pyproj import Geod, Transformer

    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    inverse = Transformer.from_crs(srid, 4326, always_xy=True)
    west = inverse.transform(cx - 50, cy)
    east = inverse.transform(cx + 50, cy)
    return metres_per_pixel * Geod(ellps="WGS84").inv(*west, *east)[2] / 100
