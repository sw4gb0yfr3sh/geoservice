"""Rebuild config/glo30.json.gz from the public tile list and S3 object metadata."""

import concurrent.futures
import gzip
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen
from xml.etree import ElementTree

BUCKET = "https://copernicus-dem-30m.s3.amazonaws.com/"
PATTERN = r"Copernicus_DSM_COG_10_[NS]\d{2}_00_[EW]\d{3}_00_DEM"


def fetch(url):
    for attempt in range(3):
        try:
            with urlopen(url, timeout=60) as response:
                return response.read()
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2**attempt)


def objects(prefix):
    query = {"list-type": 2, "prefix": prefix}
    result = {}
    while True:
        page = ElementTree.fromstring(fetch(BUCKET + "?" + urlencode(query)))
        for obj in page.findall("{*}Contents"):
            name, path = obj.findtext("{*}Key").split("/", 1)
            if path == name + ".tif":
                result[name] = [int(obj.findtext("{*}Size")), obj.findtext("{*}ETag").strip('"')]
        if page.findtext("{*}IsTruncated") == "false":
            return result
        query["continuation-token"] = page.findtext("{*}NextContinuationToken")


def main():
    raw = fetch(BUCKET + "tileList.txt")
    names = raw.decode("ascii").splitlines()
    if not names or len(set(names)) != len(names) or not all(re.fullmatch(PATTERN, n) for n in names):
        raise ValueError("Unexpected provider tile list")
    tiles = {}
    prefixes = sorted({n.split("_00_")[0] + "_00_" for n in names})
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for group in pool.map(objects, prefixes):
            tiles.update(group)
    if set(names) != tiles.keys():
        raise ValueError("List and bucket disagree. Inspect the provider release.")
    if any(size <= 0 or not re.fullmatch(r"[a-f0-9]{32}", etag) for size, etag in tiles.values()):
        raise ValueError("Unexpected object size or multipart ETag. Review the provider release.")
    payload = json.dumps(
        dict(url=BUCKET + "tileList.txt", list_sha256=hashlib.sha256(raw).hexdigest(), tiles=tiles),
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    target = Path(sys.argv[1])
    target.write_bytes(gzip.compress(payload, mtime=0))
    print(len(tiles), hashlib.sha256(payload).hexdigest())


if __name__ == "__main__":
    main()
