"""Operator-owned storage choices, separate from Compose and credentials."""
import fcntl
from pathlib import Path
from typing import Annotated

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from local_gis.datasets.areas import canonical_id
from local_gis.maps.styles import Loader
from local_gis.storage_paths import normalize

ROOT = Path(__file__).resolve().parents[2]
Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")]


class OperatorConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    pack_locations: dict[Name, str] = Field(min_length=1, max_length=128)
    default_pack_location: Name
    import_parallelism: int = Field(ge=1, le=32)
    live_budget_gib: int | None = Field(gt=0)
    free_space_reserve_gib: int = Field(ge=0)
    default_contour_interval_m: int = Field(ge=1, le=1000)
    selected_areas: list[str] = Field(max_length=512)

    @model_validator(mode="after")
    def consistent(self):
        if self.default_pack_location not in self.pack_locations:
            raise ValueError("default_pack_location must name a configured location")
        for value in self.pack_locations.values():
            normalize(value, Path("/"))
        if self.selected_areas == ["europe"]:
            return self
        areas = [canonical_id(v) for v in self.selected_areas]
        if len(set(areas)) != len(areas) or any(not v.startswith("europe/") for v in areas):
            raise ValueError("Select distinct European area IDs")
        self.selected_areas = areas
        return self


def load_operator(path=None):
    path = path or ROOT / "geoservice.yaml"
    try:
        with path.open("rb") as stream:
            fcntl.flock(stream, fcntl.LOCK_SH)
            raw = stream.read(65537)
        return parse_operator(raw)
    except (OSError, ValueError, yaml.YAMLError, RecursionError) as exc:
        raise RuntimeError(f"Check geoservice.yaml (copy geoservice.example.yaml for defaults): {exc}") from None


def parse_operator(raw):
    if len(raw) > 65536:
        raise ValueError("Maximum size is 64 KiB")
    for event in yaml.parse(raw, Loader=Loader):
        if getattr(event, "anchor", None) or getattr(event, "tag", None):
            raise ValueError("Use literal YAML without anchors or explicit tags")
    return OperatorConfig.model_validate(yaml.load(raw, Loader=Loader))
