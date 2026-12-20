"""Pinned AWS Open Data GLO-30 COG selection and verified local snapshots."""

import hashlib
import json
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from local_gis.datasets.models import REGION, Source
from local_gis.datasets.publication import PublicationError
from local_gis.datasets.region import CONFIG

BUCKET = "https://copernicus-dem-30m.s3.amazonaws.com/"
CREDIT = ("produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and "
          "© Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS "
          "by the European Union and ESA; all rights reserved.")
STEP = 1 / 3600


@dataclass(frozen=True)
class Tile:
    name: str
    west: float
    north: float
    size: int
    etag: str
    pixels: int = 3600

    @property
    def filename(self):
        return self.name + ".tif"

    @property
    def url(self):
        return BUCKET + self.name + "/" + self.filename


def select_tiles(conn) -> list[Tile]:
    cells = conn.execute("""
        SELECT x,y FROM regions, generate_series(-10,-7) x, generate_series(36,42) y
        WHERE region_id=%s AND ST_Intersects(coverage,ST_MakeEnvelope(x,y,x+1,y+1,4326))
        ORDER BY y,x
    """, (REGION,)).fetchall()
    pinned = json.loads((CONFIG.parent / "glo30.json").read_text())
    tiles = []
    for x, y in cells:
        name = f"Copernicus_DSM_COG_10_N{y}_00_W{-x:03}_00_DEM"
        if name not in pinned:
            raise PublicationError("Coverage exceeds the verified GLO-30 index. Review config/glo30.json.")
        tiles.append(Tile(name, x, y + 1, **pinned[name]))
    return tiles


def describe(tiles, directory):
    missing = []
    for tile in tiles:
        path = directory / tile.filename
        available = path.is_file() and not path.is_symlink() and path.stat().st_size == tile.size
        print(f"{'present' if available else 'missing/size mismatch'} {tile.size} {tile.url}")
        if not available:
            missing.append(tile.filename)
    print(f"Mainland mask: {len(tiles)} tiles, {sum(t.size for t in tiles)} bytes, "
          f"{len(missing)} missing or wrong size. Full checksums verified on import.")
    return missing


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(path, tile):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != tile.size:
        raise PublicationError(f"Supply the exact public GLO-30 file {tile.filename}.")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "md5").hexdigest() != tile.etag:
            raise PublicationError(f"Checksum mismatch for {tile.filename}. Check the pinned AWS release.")


def download(client, tile, partial):
    for attempt in range(3):
        try:
            start = time.monotonic()
            with client.stream("GET", tile.url) as response:
                response.raise_for_status()
                with partial.open("wb") as stream:
                    for chunk in response.iter_bytes(256 * 1024):
                        if stream.tell() + len(chunk) > tile.size or time.monotonic() - start > 300:
                            raise PublicationError(f"Size or time limit exceeded for {tile.filename}.")
                        stream.write(chunk)
            return
        except httpx.HTTPError as exc:
            if attempt == 2:
                raise PublicationError(f"Cannot fetch {tile.filename}. Check AWS or supply it locally.") from exc
            time.sleep(2**attempt)


def acquire(tiles, directory, raw, client, profile):
    files, hashes = [], {}
    for tile in tiles:
        target = raw / tile.filename
        supplied = directory / tile.filename
        if client is None and supplied != target:
            verify(supplied, tile)
        if not target.exists():
            with NamedTemporaryFile(dir=raw, delete=False) as handle:
                partial = Path(handle.name)
            try:
                if client is None:
                    shutil.copyfile(supplied, partial)
                else:
                    download(client, tile, partial)
                verify(partial, tile)
                with partial.open("rb") as stream:
                    os.fsync(stream.fileno())
                os.replace(partial, target)
            finally:
                partial.unlink(missing_ok=True)
        verify(target, tile)
        hashes[tile.filename] = digest(target)
        files.append(f"raw/elevation/{target.name}")
    return Source(
        provider="Copernicus DEM GLO-30 Public / Sinergise on AWS",
        version="2021 release, AWS COG", license="Copernicus WorldDEM-30 free licence",
        attribution=CREDIT, files=files, urls=[tile.url for tile in tiles],
        tile_sha256=hashes, source_bytes=sum(t.size for t in tiles),
        sha256=hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(),
        import_profile=profile,
    )
