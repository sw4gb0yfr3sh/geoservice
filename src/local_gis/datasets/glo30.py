"""Pinned AWS Open Data GLO-30 COG selection and verified local snapshots."""

import gzip
import hashlib
import math
from functools import lru_cache
import json
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from local_gis.datasets.models import Source
from local_gis.datasets.publication import PublicationError
from local_gis.datasets.region import CONFIG

BUCKET = "https://copernicus-dem-30m.s3.amazonaws.com/"
CREDIT = (
    "produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and "
    "© Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS "
    "by the European Union and ESA; all rights reserved."
)
STEP = 1 / 3600


@dataclass(frozen=True)
class Tile:
    name: str
    west: float
    north: float
    size: int
    etag: str
    span: float = 1.0

    @property
    def filename(self):
        return self.name + ".tif"

    @property
    def url(self):
        return BUCKET + self.name + "/" + self.filename


INDEX_SHA256 = "13c1a83ea4ed274be977f86052bf5e0ed80d0a4d3faf8e8082489fcdfc351c4f"


@lru_cache(maxsize=1)
def index():
    payload = gzip.decompress((CONFIG.parent / "glo30.json.gz").read_bytes())
    if hashlib.sha256(payload).hexdigest() != INDEX_SHA256:
        raise PublicationError("GLO-30 index checksum mismatch. Restore the packaged index.")
    return json.loads(payload)["tiles"]


def cell_name(west, south):
    return (
        f"Copernicus_DSM_COG_10_{'N' if south >= 0 else 'S'}{abs(south):02}_00_"
        f"{'E' if west >= 0 else 'W'}{abs(west):03}_00_DEM"
    )


def point_cell(lon, lat):
    return cell_name(min(179, math.floor(lon)), min(89, math.floor(lat)))


def source_path(tile):
    return Path("sources/dem/glo30") / tile.etag / tile.filename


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
                raise PublicationError(
                    f"Cannot fetch {tile.filename}. Check AWS or supply it locally."
                ) from exc
            time.sleep(2**attempt)


def acquire(tiles, directory, root, client, profile, absent=()):
    files, hashes = [], {}
    for tile in tiles:
        relative = source_path(tile)
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        supplied = directory / tile.filename if directory else None
        if not target.exists():
            with NamedTemporaryFile(dir=target.parent, delete=False) as handle:
                partial = Path(handle.name)
            try:
                if supplied and supplied.is_file():
                    verify(supplied, tile)
                    shutil.copyfile(supplied, partial)
                elif client is not None:
                    print(f"Downloading {tile.filename} ({tile.size} bytes)", flush=True)
                    download(client, tile, partial)
                else:
                    raise PublicationError(f"Supply {tile.filename} or use --download-dem.")
                verify(partial, tile)
                with partial.open("rb") as stream:
                    os.fsync(stream.fileno())
                os.replace(partial, target)
            finally:
                partial.unlink(missing_ok=True)
        verify(target, tile)
        hashes[tile.filename] = digest(target)
        files.append(relative.as_posix())
    return Source(
        provider="Copernicus DEM GLO-30 Public / Sinergise on AWS",
        version="AWS COG index " + INDEX_SHA256,
        license="Copernicus WorldDEM-30 free licence",
        attribution=CREDIT,
        files=files,
        urls=[tile.url for tile in tiles],
        tile_sha256=hashes,
        source_bytes=sum(t.size for t in tiles),
        absent_at_source=sorted(absent),
        sha256=hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(),
        import_profile=profile,
    )
