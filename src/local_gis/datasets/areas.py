"""Offline country policies. Coverage is installed separately from these definitions."""

from functools import lru_cache
from pathlib import Path
import re
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

# ISO 3166-1 alpha-2 (iso-codes), plus the user-assigned Kosovo code.
ISO_CODES = frozenset("""
AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS
BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE
EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM
HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC
LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA
NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW
SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO
TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW XK
""".split())

MAINLAND = "europe/pt/mainland"
LEGACY_MAINLAND = "europe/portugal/mainland"
AREA_PATTERN = r"^[a-z]+/[a-z]{2}(?:/[a-z0-9]+(?:-[a-z0-9]+)*)?$"
AreaId = Annotated[str, Field(pattern=AREA_PATTERN, max_length=80)]
Language = Annotated[str, Field(pattern=r"^[a-z]{2,3}(-[A-Z]{2})?$")]
Semantic = Literal["country", "region", "district", "municipality", "parish", "locality"]
CONFIG = Path(__file__).resolve().parents[3] / "config" / "areas"


def canonical_id(value: str) -> str:
    if value == LEGACY_MAINLAND:
        return MAINLAND
    if len(value) > 80 or not re.fullmatch(AREA_PATTERN, value) or value.split("/")[1].upper() not in ISO_CODES:
        raise ValueError("Use a continent/iso2 area ID with an optional subarea slug.")
    return value


def storage_key(area_id: str) -> str:
    """V1 published files are immutable and can stay on their original volume."""
    area_id = canonical_id(area_id)
    return LEGACY_MAINLAND if area_id == MAINLAND else area_id


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class SamplePlace(Model):
    name: str = Field(min_length=1)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class Policy(Model):
    default_languages: list[Language] = Field(default_factory=list)
    admin_levels: dict[Annotated[str, Field(pattern=r"^(?:[2-9]|1[01])$")], Semantic] = {"2": "country"}

    # Municipalities whose one OSM relation also serves a higher administrative level.
    municipal_relations: list[Annotated[int, Field(gt=0)]] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent(self):
        if self.admin_levels.get("2") != "country" or len(set(self.admin_levels.values())) != len(self.admin_levels):
            raise ValueError("Map level 2 to country and each semantic field only once.")
        if len(set(self.default_languages)) != len(self.default_languages):
            raise ValueError("Duplicate default language.")
        return self


class AreaConfig(Policy):
    id: AreaId
    iso2: str
    geofabrik_id: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    english_name: str = Field(min_length=1)
    native_name: str = Field(min_length=1)
    admin_source: str = Field(pattern=r"^https://wiki\.openstreetmap\.org/w/index\.php\?oldid=[0-9]+$")
    sample_places: list[SamplePlace] = Field(min_length=2, max_length=3)

    @model_validator(mode="after")
    def check_identity(self):
        if canonical_id(self.id).split("/")[1].upper() != self.iso2 or not self.default_languages:
            raise ValueError("Check area ISO code and configured default languages.")
        return self


@lru_cache(maxsize=1)
def configured() -> dict[str, AreaConfig]:
    result = {}
    for path in sorted(CONFIG.glob("*.yaml")):
        area = AreaConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        if area.id in result or path.stem != area.id.replace("/", "-"):
            raise ValueError("Inconsistent or duplicate packaged area definition.")
        result[area.id] = area
    return result


def policy_for(area_id: str) -> Policy:
    canonical = canonical_id(area_id)
    country = "/".join(canonical.split("/")[:2])
    return configured().get(canonical) or configured().get(country) or Policy()
