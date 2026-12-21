"""Read one operator-owned YAML preset afresh. Never evaluate YAML-supplied code."""

import os
import re
import stat
from pathlib import Path

import yaml
from pydantic import ValidationError
from yaml.events import AliasEvent, CollectionEndEvent, CollectionStartEvent

from local_gis.maps.schema import PRESETS, Style

DEFAULT_DIR = Path(__file__).resolve().parents[3] / "styles"
MAX_BYTES = 65536


class StyleError(ValueError):
    pass


class Loader(yaml.SafeLoader):
    def construct_scalar(self, node):
        kind = node.tag.removeprefix("tag:yaml.org,2002:")
        if kind == "bool" and node.value not in ("true", "false"):
            raise StyleError("Use lowercase true or false for switches.")
        if kind in ("int", "float") and not re.fullmatch(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?", node.value):
            raise StyleError("Use ordinary decimal numbers without leading zeros or unit suffixes.")
        if kind not in ("int", "float", "str", "bool", "null"):
            raise StyleError("Use only strings, decimal numbers and booleans as field values.")
        return super().construct_scalar(node)

    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            if key_node.tag != "tag:yaml.org,2002:str":
                raise StyleError("Use literal string keys; quote numeric class keys.")
            key = self.construct_object(key_node)
            if key in mapping:
                raise StyleError(f"Duplicate key {key!r} on line {key_node.start_mark.line + 1}.")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def load_style(preset: str, directory: Path | None = None, *, base_interval_m: int | None = None) -> Style:
    if preset not in PRESETS:
        raise StyleError(f"Choose a preset from {', '.join(PRESETS)}.")
    directory = directory if directory is not None else Path(os.environ.get("STYLES_DIR", DEFAULT_DIR))
    try:
        # O_NONBLOCK prevents waiting on a FIFO before fstat. Only regular, non-symlink files qualify.
        fd = os.open(directory / f"{preset}.yaml", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise StyleError("Preset must be a regular file.")
            raw = file.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise StyleError("Reduce the preset to at most 64 KiB.")
        document = raw.decode("utf-8")
        depth = 0
        for count, event in enumerate(yaml.parse(document, Loader=Loader), 1):
            if isinstance(event, AliasEvent) or getattr(event, "anchor", None) or getattr(event, "tag", None):
                raise StyleError("Use literal YAML without anchors, aliases or explicit tags.")
            if isinstance(event, CollectionStartEvent):
                depth += 1
            if isinstance(event, CollectionEndEvent):
                depth -= 1
            if count > 6000 or depth > 16:
                raise StyleError("Reduce YAML nesting or collection size.")
        style = Style.model_validate(yaml.load(document, Loader=Loader))
        if style.id != preset:
            raise StyleError(f"Set id to {preset} to match its filename.")
        if base_interval_m is not None:
            style.check_contours(base_interval_m)
        return style
    except StyleError:
        raise
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        field = ".".join(map(str, error["loc"])) or "style"
        raise StyleError(f"{preset}.{field}: {error['msg']}") from None
    except (ValueError, yaml.YAMLError, OSError, OverflowError) as exc:
        raise StyleError(f"Cannot load {preset}.yaml: {exc}") from None
