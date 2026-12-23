"""Public point lookup contract, shared with timestamp enrichment."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from local_gis.datasets.raster import Elevation


class PointQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    region: str | None = Field(default=None, max_length=80, description="Installed area ID or legacy mainland alias. Omit for point-in-coverage selection.")
    radius_m: float = Field(default=500, ge=0, le=5000)
    lang: str | None = Field(default=None, description="Defaults to the selected area’s preferred language.", pattern=r"^[a-z]{2,3}(-[A-Z]{2})?$")


class Feature(BaseModel):
    osm_type: Literal["N", "W", "R"]
    osm_id: int
    name: str | None


class Area(Feature):
    admin_level: str
    border_type: str | None


class Candidate(Feature):
    name: str
    feature_class: str
    distance_m: float


class Hierarchy(BaseModel):
    mapping: str | None = Field(default=None, description="Curated area policy ID, generic for raw OSM levels, or null outside coverage.")
    country: Area | None = None
    country_code: str | None = None
    region: Area | None = None
    region_kind: Literal["district", "administrative_region"] | None = None
    district: Area | None = None
    municipality: Area | None = Field(default=None, description="Municipal boundary from the area policy, retaining its original OSM level. Some cities also serve as a region.")
    parish: Area | None = None
    locality: Area | Feature | None = None
    covering_place: Feature | None = Field(default=None, description="OSM settlement geometry covering this point.")


class GPS(BaseModel):
    latitude: float
    longitude: float
    crs: Literal["EPSG:4326"] = "EPSG:4326"
    altitude_m: float | None = None
    altitude_source: str | None = None


class Location(BaseModel):
    country_name: str | None = None
    country_code: str | None = None
    province_state: str | None = None
    city_municipality: str | None = None
    sublocation: str | None = None


class Suggestions(BaseModel):
    gps: GPS
    location: Location
    keyword_candidates: list[str]


WarningCode = Literal["outside_coverage", "overlapping_admin", "missing_municipality",
                      "unnamed_admin", "dem_not_imported", "dem_unavailable",
                      "dem_absent_at_source", "dem_nodata", "dem_outside_raster"]


class PointResult(BaseModel):
    raw_admin_levels: list[Area] = Field(default_factory=list, description="Selected source area at each covering OSM level.")
    region: str | None
    coverage: Literal["inside", "outside"]
    coverage_version: str | None
    osm_revision: int | None
    hierarchy: Hierarchy
    nearby: list[Candidate]
    elevation: Elevation | None
    metadata: Suggestions
    warnings: list[WarningCode]
