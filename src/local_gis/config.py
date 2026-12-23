from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    db_host: str = Field(default="db", min_length=1)
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_user: str = Field(default="local_gis", min_length=1)
    db_name: str = Field(default="local_gis", min_length=1)
    db_password: SecretStr = Field(min_length=1)
    db_timeout_seconds: int = Field(default=5, ge=2, le=10)
    freshness_ttl_seconds: int = Field(default=3600, ge=0, le=604800)
    freshness_timeout_seconds: int = Field(default=8, ge=1, le=30)
    data_root: Path = Path("/data")
    api_host: str = Field(default="127.0.0.1", min_length=1)
    api_port: int = Field(default=8000, ge=1, le=65535)

    gpx_max_bytes: int = Field(default=10485760, ge=1, le=67108864)
    gpx_max_elements: int = Field(default=500000, ge=1, le=2000000)
    gpx_max_points: int = Field(default=100000, ge=1, le=500000)
    track_max_timestamps: int = Field(default=1000, ge=1, le=5000)
    track_timeout_seconds: int = Field(default=60, ge=1, le=300)

    render_timeout_seconds: int = Field(default=60, ge=1, le=300)
    map_max_pixels: int = Field(default=16000000, ge=65536, le=16000000)
    map_feature_limit: int = Field(default=50000, ge=1, le=200000)

    def active(self):
        """Read the pair selector once at the start of each operation."""
        import re
        try:
            token = (self.data_root / ".geoservice-active").read_text().strip()
        except FileNotFoundError:
            return self
        if not re.fullmatch(r"[a-f0-9]{32}", token):
            raise RuntimeError("Invalid .geoservice-active selector. Recover the previous verified revision.")
        return self.model_copy(update={"data_root": self.data_root / "installations" / token,
                                       "db_name": "pack_" + token})

    @field_validator("data_root")
    @classmethod
    def absolute_root(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("DATA_ROOT inside the service must be absolute")
        return value
