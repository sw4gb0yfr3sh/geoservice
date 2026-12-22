"""Public Geofabrik index, dated snapshots and restartable immutable inputs."""

import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import httpx

from local_gis.datasets.areas import MAINLAND, canonical_id, configured
from local_gis.datasets.osm_source import ImportFailure, retry

INDEX = "https://download.geofabrik.de/index-v1.json"
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SPECIAL = {
    "dach": ("de", "at", "ch"),
    "alps": ("at", "it", "ch", "de", "fr"),
    "britain-and-ireland": ("gb", "ie"),
    "great-britain": ("gb",),
}


def checked_path(path):
    if path.resolve() != path:
        raise ImportFailure(f"Symlink in managed OSM storage at {path.name}. Check DATA_ROOT.")
    return path


def atomic(path, content):
    checked_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def small(client, url, limit):
    with client.stream("GET", url) as response:
        response.raise_for_status()
        data = bytearray()
        for block in response.iter_bytes(65536):
            data.extend(block)
            if len(data) > limit:
                raise ImportFailure("Provider metadata exceeds the configured bound.")
        return bytes(data)


def public_url(url):
    p = urlsplit(url)
    if (
        p.scheme != "https"
        or p.netloc != "download.geofabrik.de"
        or p.query
        or p.fragment
        or not re.fullmatch(r"/[a-zA-Z0-9_./-]+", p.path)
        or ".." in p.path
    ):
        raise ImportFailure("Unexpected public Geofabrik asset URL.")
    return url


def index(client, root, refresh=False):
    path = checked_path(root / "sources/osm/index-v1.json")
    if not refresh and path.is_file() and time.time() - path.stat().st_mtime < 86400:
        data = path.read_bytes()
    else:
        data = retry(lambda: small(client, INDEX, 32 << 20))
    try:
        doc = json.loads(data)
        if doc["type"] != "FeatureCollection":
            raise ValueError
        items = {f["properties"]["id"]: f["properties"] for f in doc["features"]}
        if len(items) != len(doc["features"]) or "europe" not in items:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise ImportFailure("Unexpected Geofabrik index-v1 FeatureCollection.") from None
    if refresh or not path.exists() or time.time() - path.stat().st_mtime >= 86400:
        atomic(path, data)
    return items, hashlib.sha256(data).hexdigest()


def selection(items, requested):
    countries = {}
    for key, p in items.items():
        if p.get("parent") == "europe" or key == "russia":
            for iso in p.get("iso3166-1:alpha2", []):
                countries[canonical_id("europe/" + iso.lower())] = key
    for area, cfg in configured().items():
        if cfg.geofabrik_id in items:
            countries[area] = cfg.geofabrik_id
    for iso, key in (("im", "isle-of-man"), ("je", "guernsey-jersey"), ("gg", "guernsey-jersey")):
        if key in items:
            countries["europe/" + iso] = key
    if "europe" in requested:
        if len(set(requested)) != 1:
            raise ImportFailure("Choose europe alone, or select individual countries including europe/ru.")
        return {
            area: "europe"
            for area, key in sorted(countries.items())
            if items[key].get("parent") == "europe"
        }
    chosen = {}
    for entry in requested:
        for value in (["europe/" + iso for iso in SPECIAL[entry]] if entry in SPECIAL else [entry]):
            area = canonical_id(value)
            key = countries.get("europe/pt" if area == MAINLAND else area)
            if not key:
                raise ImportFailure(f"No mapped European Geofabrik extract for {area}.")
            chosen[area] = key
    if not chosen:
        raise ImportFailure("Select one or more areas or set selected_areas in geoservice.yaml.")
    return dict(sorted(chosen.items()))


@dataclass(frozen=True)
class Extract:
    id: str
    url: str
    poly: str
    date: str
    size: int
    md5: str

    def __post_init__(self):
        if not SLUG.fullmatch(self.id) or not re.fullmatch(r"[a-f0-9]{32}", self.md5) or self.size <= 0:
            raise ImportFailure("Invalid pinned Geofabrik extract identity or length.")
        datetime.strptime(self.date, "%y%m%d")
        public_url(self.url)
        public_url(self.poly)
        if self.url.rsplit("/", 1)[1] != f"{self.id}-{self.date}.osm.pbf":
            raise ImportFailure("Snapshot URL does not match its extract ID and date.")

    def path(self, root):
        return root / "sources/osm" / self.id / f"{self.id}-{self.date}-{self.md5}.osm.pbf"


def sidecar(client, dated):
    fields = small(client, dated + ".md5", 512).split()
    if (
        len(fields) != 2
        or not re.fullmatch(rb"[0-9a-fA-F]{32}", fields[0])
        or fields[1] != dated.rsplit("/", 1)[1].encode()
    ):
        raise ImportFailure("Checksum sidecar does not identify the expected PBF.")
    return fields[0].decode().lower()


@contextmanager
def dated_response(client, method, url, headers=None):
    """Contact the indexed provider first. Accept the observed GWDG mirror only for the same dated file."""
    with client.stream(method, url, headers=headers) as res:
        if not res.is_redirect:
            yield res
            return
        target = urlsplit(str(res.url.join(res.headers["location"])))
    if (
        target.scheme != "https"
        or target.netloc != "ftp.gwdg.de"
        or target.query
        or target.fragment
        or not target.path.startswith("/pub/misc/openstreetmap/download.geofabrik.de/")
        or ".." in target.path
        or target.path.rsplit("/", 1)[1] != url.rsplit("/", 1)[1]
    ):
        raise ImportFailure(
            "Unrecognized dated-snapshot mirror. Verify the provider redirect before importing."
        )
    with client.stream(method, target.geturl(), headers=headers) as res:
        yield res


def describe(client, p):
    key = p["id"]
    if not SLUG.fullmatch(key):
        raise ImportFailure("Invalid extract ID in provider index.")
    url = public_url(p["urls"]["pbf"])
    poly = public_url(p["urls"]["poly"])
    prefix = url.removesuffix("-latest.osm.pbf")

    def fetch():
        res = client.head(url)
        if not res.is_redirect:
            res.raise_for_status()
        destination = str(res.url.join(res.headers.get("location", url)))
        match = re.fullmatch(re.escape(prefix) + r"-(\d{6})\.osm\.pbf", destination)
        if match:
            date = match[1]
            checksum = sidecar(client, destination)
        else:
            # Continental latest can redirect to a moving mirror. Match its official checksum
            # to a published dated sidecar; no bulk GET or redirect to a moving PBF is needed.
            latest = sidecar(client, url)
            anchor = (
                parsedate_to_datetime(res.headers["date"]).date()
                if "date" in res.headers
                else datetime.now(UTC).date()
            )
            for offset in range(8):
                date = (anchor - timedelta(days=offset)).strftime("%y%m%d")
                destination = f"{prefix}-{date}.osm.pbf"
                try:
                    checksum = sidecar(client, destination)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 404:
                        continue
                    raise
                if checksum == latest:
                    break
            else:
                raise ImportFailure(
                    f"{key}: no published dated PBF matched the latest checksum in eight days."
                )
        with dated_response(client, "HEAD", destination) as pinned:
            pinned.raise_for_status()
            size = pinned.headers.get("content-length", "")
        if not size.isdecimal() or int(size) <= 0:
            raise ImportFailure(f"{key}: expected a positive dated HEAD Content-Length.")
        return Extract(key, destination, poly, date, int(size), checksum)

    return retry(fetch)


def digest(path, algorithm):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, algorithm).hexdigest()


def acquire(client, item, root):
    """The selection importer holds an exclusive filesystem lock across these writes."""
    path = item.path(root)
    checked_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.stat().st_size != item.size or digest(path, "md5") != item.md5:
            raise ImportFailure(f"Corrupt cached {item.id} PBF. Move it aside and retry.")
        return path
    part = checked_path(path.with_suffix(".pbf.partial"))

    def resume():
        offset = part.stat().st_size if part.exists() else 0
        if offset > item.size:
            raise ImportFailure(f"Oversized partial for {item.id}. Move it aside and retry.")
        if offset < item.size:
            headers = {"Range": f"bytes={offset}-"} if offset else {}
            with dated_response(client, "GET", item.url, headers=headers) as res:
                res.raise_for_status()
                if res.headers.get("content-encoding", "identity") != "identity":
                    raise ImportFailure("Expected identity encoding for PBF transfer.")
                if res.status_code == 206:
                    if res.headers.get("content-range") != f"bytes {offset}-{item.size-1}/{item.size}":
                        raise ImportFailure("Invalid provider Content-Range; partial file retained.")
                elif res.status_code == 200:
                    offset = 0  # Server ignored Range. Restart this partial only.
                else:
                    raise ImportFailure("Unexpected HTTP status for PBF transfer.")
                with part.open("ab" if offset else "wb") as stream:
                    next_progress = offset + (64 << 20)
                    for block in res.iter_bytes(1 << 20):
                        if stream.tell() + len(block) > item.size:
                            raise ImportFailure("Provider exceeded the pinned PBF length.")
                        stream.write(block)
                        if stream.tell() >= next_progress:
                            print(f"{item.id}: {stream.tell():,}/{item.size:,} bytes", flush=True)
                            next_progress = stream.tell() + (64 << 20)
                    stream.flush()
                    os.fsync(stream.fileno())
        if part.stat().st_size != item.size:
            raise httpx.ReadError("Incomplete PBF transfer")

    retry(resume)
    if digest(part, "md5") != item.md5:
        part.unlink()  # only this corrupt, unpublished transfer
        raise ImportFailure(f"{item.id} MD5 mismatch. Retry the pinned download.")
    part.replace(path)
    return path


def polygon(raw):
    """Osmosis polygon filter format: signed polygon sections, terminated by END."""
    lines = iter(s.strip() for s in raw.decode().splitlines() if s.strip())
    next(lines, None)  # header
    outer, holes = [], []
    for name in lines:
        if name == "END":
            if outer and next(lines, None) is None:
                return tuple(
                    json.dumps({"type": "MultiPolygon", "coordinates": rings}) for rings in (outer, holes)
                )
            break
        ring = []
        for line in lines:
            if line == "END":
                break
            lon, lat = map(float, line.split())
            if not -180 <= lon <= 180 or not -90 <= lat <= 90:
                raise ImportFailure("Invalid coordinate in provider .poly.")
            ring.append([lon, lat])
        if len(ring) < 3:
            break
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        (holes if name.startswith("!") else outer).append([ring])
    raise ImportFailure("Incomplete Geofabrik .poly outline.")
