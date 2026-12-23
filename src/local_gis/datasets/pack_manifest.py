"""Portable pack catalogue, compatibility checks and offline payload verification."""

import hashlib
import ntpath
import re
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from local_gis import __version__
from local_gis.datasets.models import Component, Digest, Inventory
from local_gis.datasets.areas import MAINLAND, storage_key
from local_gis.db import scripts

MIRROR = Path("global") / storage_key(MAINLAND) / "manifests/catalog.json"
COMMIT = Path(__file__).resolve().parents[3] / "git-commit"
VERSION = __version__


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class File(Model):
    size: Annotated[int, Field(ge=0)]
    sha256: Digest


class Published(Model):
    revision: int
    source_date: str | None
    license: str
    base_interval_m: int | None
    srids: list[int]


def summary(catalog):
    return {
        area.id: {
            d.component: Published(
                revision=d.active.revision_id,
                source_date=str(d.active.source.source_date) if d.active.source.source_date else None,
                license=d.active.source.license,
                srids=sorted({l.srid for l in d.active.layers}),
                base_interval_m=next((l.base_interval_m for l in d.active.layers if l.base_interval_m), None),
            )
            for d in area.datasets
            if d.active
        }
        for area in catalog.regions
    }


def allowed(name, sources):
    parts = name.split("/")
    if any(
        not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", p) or p.endswith(".") or ntpath.isreserved(p)
        for p in parts
    ):
        return False
    if name == MIRROR.as_posix() or re.fullmatch(r"database/(toc\.dat|[0-9]+\.dat(?:\.gz)?)", name):
        return True
    if re.fullmatch(r"derived/(dem|hillshade)/3035/[0-9a-f]{64}\.tif", name):
        return True
    area = r"global/[a-z]+/(?:[a-z]{2}|portugal)(?:/[a-z0-9-]+)?/"
    if re.fullmatch(area + r"derived/elevation/[\w.-]+\.(?:tif|vrt)(?:\.ovr)?", name):
        return True
    if re.fullmatch(area + r"raw/osm/[0-9a-f]{64}\.json", name):
        return True  # Selection provenance is useful even in a sources-free pack.
    return sources and (
        re.fullmatch(area + r"raw/(osm/[\w.-]+\.pbf|elevation/[\w.-]+\.tif)", name)
        or re.fullmatch(
            r"sources/(osm/[\w-]+/[\w.-]+\.(osm\.pbf|poly|md5)|dem/glo30/[0-9a-f]{32}/[\w.-]+\.tif)", name
        )
    )


class Manifest(Model):
    pack_format: Literal[1]
    geoservice_version: str
    git_commit: Annotated[str, Field(pattern=r"^[a-f0-9]{40}(?:[a-f0-9]{24})?$")]
    schema_level: str
    postgresql_version: Annotated[str, Field(pattern=r"^\d+\.\d+(?:\.\d+)?$")]
    postgis_version: Annotated[str, Field(pattern=r"^\d+\.\d+\.\d+$")]
    areas: dict[str, dict[Component, Published]]
    crs: dict[str, str]
    files: dict[str, File]
    include_sources: bool
    created_at: datetime
    host_label: Annotated[str, Field(min_length=1, max_length=80)]
    total_size: Annotated[int, Field(ge=0)]

    @model_validator(mode="after")
    def consistent(self):
        if not self.created_at.tzinfo or self.created_at.utcoffset().total_seconds() != 0:
            raise ValueError("Use UTC creation time.")
        if not {"database/toc.dat", MIRROR.as_posix()} <= self.files.keys():
            raise ValueError("Missing dump or catalog.")
        if any(not allowed(n, self.include_sources) for n in self.files):
            raise ValueError("Unexpected payload path.")
        if len({n.lower() for n in self.files}) != len(self.files):
            raise ValueError("Case-insensitive filename collision.")
        return self


def read_manifest(bundle, partial=False):
    if bundle.is_symlink() or (bundle.name.endswith(".partial") and not partial):
        raise RuntimeError("Select a completed pack directory.")
    path = bundle / "manifest.json"
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("Missing manifest.json. Select a completed pack.")
    try:
        return Manifest.model_validate_json(path.read_bytes())
    except ValueError:
        raise RuntimeError(
            "Invalid manifest or unsupported pack format. Verify the copy and geoservice release."
        ) from None


def verify(bundle, *, partial=False):
    m = read_manifest(bundle, partial)
    observed = set()
    for path in bundle.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise RuntimeError("Pack contains a link or special file.")
        if path.is_file() and path != bundle / "manifest.json":
            observed.add(path.relative_to(bundle).as_posix())
    if observed != m.files.keys():
        raise RuntimeError("Unexpected or missing pack payload. Recopy the complete pack.")
    for name, info in m.files.items():
        path = bundle / name
        if path.stat().st_size != info.size or digest(path) != info.sha256:
            raise RuntimeError(f"Damaged pack file {name}. Recover a verified copy.")
    if m.total_size != sum(v.size for v in m.files.values()) + (bundle / "manifest.json").stat().st_size:
        raise RuntimeError("Pack size differs from manifest.")
    catalog = Inventory.model_validate_json((bundle / MIRROR).read_bytes())
    if summary(catalog) != m.areas:
        raise RuntimeError("Pack area summary differs from catalog mirror.")
    for area in catalog.regions:
        for slot in area.datasets:
            if slot.active:
                base = Path("global") / storage_key(slot.active.owner_area)
                source = slot.active.source
                for name in source.files:
                    selection_manifest = source.provider == "Geofabrik selection" and name == source.files[0]
                    if not (m.include_sources or selection_manifest):
                        continue
                    entry = name if name.startswith("sources/") else str(base / name)
                    if entry not in m.files:
                        raise RuntimeError(f"Pack omits catalog dependency {entry}.")
                for layer in slot.active.layers:
                    paths = {t.file: t.sha256 for t in layer.raster.tiles} if layer.raster else {}
                    if layer.file:
                        paths[str(base / layer.file)] = layer.raster.sha256 if layer.raster else None
                    if any(n not in m.files or (h and m.files[n].sha256 != h) for n, h in paths.items()):
                        raise RuntimeError(
                            "Pack omits a published raster dependency or its catalog checksum differs."
                        )
    return m


def versions(conn):
    pg, gis = conn.execute("SELECT current_setting('server_version'),postgis_lib_version()").fetchone()
    return pg.split()[0], gis


def compatibility(manifest, target):
    if manifest.schema_level not in [p.name for p in scripts()]:
        return "Unknown or newer migration level. Use a geoservice release containing that migration."
    for source, current, name in zip(
        (manifest.postgresql_version, manifest.postgis_version), target, ("PostgreSQL", "PostGIS")
    ):
        if int(source.split(".")[0]) > int(current.split(".")[0]):
            return f"Install {name} major {source.split('.')[0]} or newer before restoring."
    return None
