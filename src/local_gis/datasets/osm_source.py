"""Manual Geofabrik discovery and content-addressed OSM snapshot storage."""

import hashlib
import os
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from local_gis.datasets.models import REGION

BASE = "https://download.geofabrik.de/europe/portugal/"
LATEST = BASE + "portugal-latest.osm.pbf"
MIB = 1024**2
MAX_BYTES = 2 * 1024**3


class ImportFailure(RuntimeError):
    """Only operator-safe messages, never raw subprocess output or credentials."""


@dataclass(frozen=True)
class Snapshot:
    size: int
    local: Path | None = None
    url: str | None = None
    md5: str | None = None
    sha256: str | None = None

    def space_estimate(self) -> tuple[int, int]:
        # Include a new raw copy, extraction scratch and headroom for validation.
        artifacts = 3 * self.size + 128 * MIB
        database = 64 * self.size + 1024 * MIB
        return artifacts, database

    def plan(self, root: Path) -> tuple[str, bool]:
        artifacts, database = self.space_estimate()
        free = shutil.disk_usage(root).free
        label = "local PBF"
        if self.url:
            date = datetime.strptime(self.url.rsplit("-", 1)[1][:6], "%y%m%d").date()
            label = f"{self.url} dated {date}"
        report = (
            f"Region {REGION}, mainland + 2 km context, complete intersecting features\n"
            f"Source {label} ({self.size:,} bytes)\n"
            f"Provider MD5 {self.md5 or 'unavailable'}\n"
            f"Estimated additional DATA_ROOT {artifacts / MIB:.0f} MiB, free {free / MIB:.0f} MiB\n"
            f"Allow another ~{database / MIB:.0f} MiB for PostGIS including staging and WAL. "
            "Check database volume space separately."
        )
        return report, free >= artifacts


def retry(operation):
    for attempt in range(3):
        try:
            return operation()
        except (httpx.HTTPError, TimeoutError) as exc:
            if attempt == 2:
                raise ImportFailure("Geofabrik unavailable after 3 attempts. Retry or use --from-local.") from exc
            time.sleep(2**attempt)


def snapshot_date(filename):
    match = re.fullmatch(r"portugal-([0-9]{6})\.osm\.pbf", filename)
    if match:
        try:
            return datetime.strptime(match[1], "%y%m%d").date()
        except ValueError:
            pass
    return None


def discover(client: httpx.Client) -> Snapshot:
    def metadata():
        head = client.head(LATEST, follow_redirects=True)
        head.raise_for_status()
        url = str(head.url)
        match = re.fullmatch(re.escape(BASE) + r"portugal-([0-9]{6})\.osm\.pbf", url)
        size = head.headers.get("content-length", "")
        if not match or not size.isdecimal() or not 0 < int(size) <= MAX_BYTES:
            raise ImportFailure("Unexpected Geofabrik redirect or size. Check the Portugal download page.")
        if not snapshot_date(url.rsplit("/", 1)[1]):
            raise ImportFailure("Invalid Geofabrik snapshot date.")
        # Pin the sidecar to the dated redirect, even during daily rollover.
        with client.stream("GET", url + ".md5") as response:
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ImportFailure("Expected an uncompressed Geofabrik checksum.")
            body = bytearray()
            for chunk in response.iter_bytes(chunk_size=512):
                body.extend(chunk)
                if len(body) > 512:
                    raise ImportFailure("Oversized Geofabrik checksum response.")
        parts = body.split()
        if (len(parts) != 2 or not re.fullmatch(rb"[0-9a-fA-F]{32}", parts[0])
                or parts[1] != url.rsplit("/", 1)[1].encode()):
            raise ImportFailure("Expected a dated Geofabrik MD5 sidecar. Check provider metadata.")
        return Snapshot(size=int(size), url=url, md5=parts[0].decode().lower())

    return retry(metadata)


def local_snapshot(path: Path, expected: str | None) -> Snapshot:
    if not path.is_file() or path.suffix.lower() != ".pbf" or not 0 < path.stat().st_size <= MAX_BYTES:
        raise ImportFailure("Supply a readable, nonempty .pbf file up to 2 GiB inside the GIS container.")
    if expected is not None and not re.fullmatch("[0-9a-fA-F]{64}", expected):
        raise ImportFailure("Expected a 64-digit hexadecimal SHA-256.")
    return Snapshot(size=path.stat().st_size, local=path, sha256=expected.lower() if expected else None)


def acquire(client: httpx.Client, snapshot: Snapshot, directory: Path,
            inspect: Callable[[Path], datetime | None]) -> tuple[Path, str, datetime | None]:
    """Check length, checksum and PBF structure before exposing a raw snapshot."""
    def copy():
        sha = hashlib.sha256()
        md5 = hashlib.md5(usedforsecurity=False)
        deadline = time.monotonic() + 1800
        total = 0
        with NamedTemporaryFile(dir=directory, suffix=".part.osm.pbf", delete=False) as output:
            temp = Path(output.name)
            try:
                def write(chunks):
                    nonlocal total
                    for chunk in chunks:
                        if time.monotonic() > deadline:
                            raise TimeoutError
                        total += len(chunk)
                        if total > snapshot.size:
                            raise ImportFailure("PBF exceeded the planned size. Recheck the source.")
                        sha.update(chunk)
                        md5.update(chunk)
                        output.write(chunk)

                if snapshot.local:
                    with snapshot.local.open("rb") as source:
                        write(iter(lambda: source.read(MIB), b""))
                else:
                    with client.stream("GET", snapshot.url) as response:
                        response.raise_for_status()
                        write(response.iter_bytes(chunk_size=MIB))
                digest = sha.hexdigest()
                if (total != snapshot.size or (snapshot.md5 and md5.hexdigest() != snapshot.md5)
                        or (snapshot.sha256 and digest != snapshot.sha256)):
                    raise ImportFailure("PBF length or checksum mismatch. Recheck the source before retrying.")
                output.flush()
                os.fsync(output.fileno())
                output.close()
                stamp = inspect(temp)
                target = directory / f"{digest}.osm.pbf"
                # Avoid rewriting a verified immutable snapshot on a local retry.
                if target.is_file() and not target.is_symlink() and target.stat().st_size == total:
                    with target.open("rb") as cached:
                        if hashlib.file_digest(cached, "sha256").hexdigest() == digest:
                            return target, digest, stamp
                os.replace(temp, target)
                return target, digest, stamp
            finally:
                temp.unlink(missing_ok=True)

    return copy() if snapshot.local else retry(copy)
