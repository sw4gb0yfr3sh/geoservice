"""Non-overlapping EPSG:3035 cores, with independently reproducible source context."""

import math
from dataclasses import dataclass

from pyproj import Transformer

from local_gis.datasets import glo30
from local_gis.datasets.publication import PublicationError
from local_gis.db.crs import TERRAIN_SRID

PIXEL = 30
SIDE = 1024
HALO = 2


@dataclass(frozen=True)
class Block:
    x: int  # west edge in projected metres
    y: int  # south edge
    pixels: int
    inputs: tuple[str, ...]

    def bounds(self, halo=0):
        m = halo * PIXEL
        side = self.pixels * PIXEL
        return self.x - m, self.y - m, self.x + side + m, self.y + side + m


def plan(conn, area, *, extract_outline=None):
    # The complete core is reusable by neighbours. Read source cells for its entire
    # footprint plus the resampling kernel, even at an administrative boundary.
    if extract_outline is not None:
        mask = conn.execute(
            "SELECT ST_AsEWKB(ST_Transform(ST_CollectionExtract(ST_MakeValid(ST_GeomFromGeoJSON(%s::text)),3),%s))",
            (extract_outline, TERRAIN_SRID),
        ).fetchone()
    else:
        mask = conn.execute(
            "SELECT ST_AsEWKB(ST_Transform(coverage,%s)) FROM regions WHERE region_id=%s", (TERRAIN_SRID, area)
        ).fetchone()
    if not mask:
        raise PublicationError("Import the selected OSM coverage before planning terrain.")
    rows = conn.execute(
        """
        WITH parts AS (SELECT (ST_Dump(ST_GeomFromEWKB(%s))).geom g)
        SELECT DISTINCT i,j FROM parts, ST_SquareGrid(%s,g) WHERE ST_Intersects(geom,g) ORDER BY i,j
    """,
        (mask[0], PIXEL * SIDE),
    ).fetchall()
    inverse = Transformer.from_crs(TERRAIN_SRID, 4326, always_xy=True)
    tiles, blocks, absent = {}, [], set()
    index = glo30.index()
    for i, j in rows:
        x, y = i * SIDE * PIXEL, j * SIDE * PIXEL
        bounds = Block(x, y, SIDE, ()).bounds(HALO + 2)
        west, south, east, north = inverse.transform_bounds(*bounds, densify_pts=32)
        inputs = []
        for lon in range(math.floor(west), math.ceil(east)):
            for lat in range(math.floor(south), math.ceil(north)):
                name = glo30.cell_name(lon, lat)
                if name in index:
                    tiles[name] = glo30.Tile(name, lon, lat + 1, *index[name])
                    inputs.append(name)
                else:
                    absent.add(name)
        if inputs:
            blocks.append(Block(x, y, SIDE, tuple(sorted(inputs))))
    return blocks, [tiles[k] for k in sorted(tiles)], absent
