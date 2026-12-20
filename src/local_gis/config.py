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
    data_root: Path = Path("/data")
    api_host: str = Field(default="127.0.0.1", min_length=1)
    api_port: int = Field(default=8000, ge=1, le=65535)

    @field_validator("data_root")
    @classmethod
    def absolute_root(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("DATA_ROOT inside the service must be absolute")
        return value
