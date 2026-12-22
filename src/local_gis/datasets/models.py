from datetime import date, datetime
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from local_gis.datasets.areas import MAINLAND, AreaId, canonical_id

# Default owner for the existing PT-only acquisition tools.
REGION = MAINLAND
Component = Literal["osm", "dem", "contours", "hillshade"]
Freshness = Literal["not_checked", "unknown", "current", "newer_available"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Count = Annotated[int, Field(strict=True, ge=0)]
RelativeFile = Annotated[str, Field(pattern=r"^(raw|derived)/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*(/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*)+$")]
SourceFile = Annotated[str, Field(pattern=r"^(raw|derived|sources/osm|sources/dem)/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*(/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*)+$")]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Coverage(Model):
    version: Text
    provider: Text
    source_url: Annotated[Text, Field(pattern=r"^https://[^/@ ]+/[^ ]+$")]
    source_sha256: Digest
    license: Text
    license_url: Annotated[Text, Field(pattern=r"^https://[^/@ ]+/[^ ]+$")]
    attribution: Text
    file: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]+\.geojson$")] | None = None
    sha256: Digest
    srid: Literal[4326]


class Definition(Model):
    id: AreaId
    name: Text
    country_code: str = Field(pattern=r"^[A-Z]{2}$")
    coverage: Coverage


    @model_validator(mode="after")
    def area_identity(self):
        if canonical_id(self.id).split("/")[1].upper() != self.country_code:
            raise ValueError("Area ID and country code disagree.")
        return self


class Source(Model):
    provider: Text
    license: Text
    attribution: Text
    version: Text
    source_date: date | None = None
    data_timestamp: datetime | None = None
    provider_md5: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")] | None = None
    import_profile: Digest | None = None
    urls: list[Text] = Field(default_factory=list)
    sha256: Digest
    source_bytes: Count
    files: list[SourceFile] = Field(default_factory=list)
    tile_sha256: dict[str, Digest] = Field(default_factory=dict)
    absent_at_source: list[str] = Field(default_factory=list)
    parent_revision: Annotated[int, Field(gt=0)] | None = None

    @field_validator("urls")
    @classmethod
    def public_urls(cls, urls):
        for url in urls:
            parts = urlsplit(url)
            if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                    or parts.query or parts.fragment or any(c.isspace() for c in url)):
                raise ValueError("use public HTTPS source URLs without credentials or queries")
        return urls


class RasterTile(Model):
    file: Annotated[str, Field(pattern=r"^derived/(?:dem|hillshade)/3035/[a-f0-9]{64}\.tif$")]
    sha256: Digest
    size_bytes: Count
    x: int
    y: int
    pixels: int = Field(gt=0)
    valid_pixels: Count


class Raster(Model):
    sha256: Digest
    bounds: tuple[float, float, float, float]
    width: Count
    height: Count
    valid_pixels: Count
    nodata: float
    overviews: list[int]
    tiles: list[RasterTile] = Field(default_factory=list)


class Layer(Model):
    model_config = ConfigDict(revalidate_instances="always")

    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")]
    table: Annotated[str, Field(pattern=r"^([a-z][a-z0-9_]{0,62}\.)?[a-z][a-z0-9_]{0,62}$")] | None = None
    file: RelativeFile | None = None
    srid: Annotated[int, Field(gt=0, le=998999)]
    records: Count | None = None
    size_bytes: Count | None = None
    warnings: list[Text] = Field(default_factory=list)
    raster: Raster | None = None
    vertical_reference: Text | None = None
    processing: Text | None = None
    resolution_m: Annotated[float, Field(gt=0)] | None = None
    base_interval_m: Annotated[int, Field(gt=0, strict=True)] | None = None

    @model_validator(mode="after")
    def storage(self) -> Self:
        if bool(self.table) == bool(self.file):
            raise ValueError("specify one table or file per layer")
        if self.table and self.records is None:
            raise ValueError("provide a table record count")
        return self


class Revision(Model):
    area_ids: list[AreaId]
    owner_area: AreaId
    revision_id: int
    imported_at: datetime
    source: Source
    layers: list[Layer] = Field(min_length=1)


class Attempt(Model):
    revision_id: int
    state: Literal["importing", "ready", "failed"]
    started_at: datetime
    finished_at: datetime | None
    error: str | None


class ComponentStatus(Model):
    component: Component
    state: Literal["absent", "importing", "ready", "failed"]
    ready: bool
    freshness: Freshness
    checked_at: datetime | None


class Dataset(ComponentStatus):
    active: Revision | None
    latest_attempt: Attempt | None


class Region(Definition):
    bbox: tuple[float, float, float, float]
    storage: str
    datasets: list[Dataset]


class Inventory(Model):
    regions: list[Region]
