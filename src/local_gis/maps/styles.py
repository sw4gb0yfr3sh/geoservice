"""Read and validate a complete version 1 map style."""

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
    def __init__(self, message):
        super().__init__("".join(c if c.isprintable() else " " for c in message)[:300])


class Loader(yaml.SafeLoader):
    def construct_scalar(self, node):
        kind = node.tag.removeprefix("tag:yaml.org,2002:")
        if kind == "bool" and node.value not in ("true", "false"):
            raise StyleError(f"Line {node.start_mark.line + 1}: Use lowercase true or false for switches.")
        if kind in ("int", "float") and not re.fullmatch(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?", node.value):
            raise StyleError(f"Line {node.start_mark.line + 1}: Use ordinary decimal numbers without leading zeros or unit suffixes.")
        if kind not in ("int", "float", "str", "bool", "null"):
            raise StyleError(f"Line {node.start_mark.line + 1}: Use only strings, decimal numbers and booleans as field values.")
        return super().construct_scalar(node)

    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            if key_node.tag != "tag:yaml.org,2002:str":
                raise StyleError(f"Line {key_node.start_mark.line + 1}: Use literal string keys; quote numeric class keys.")
            key = self.construct_object(key_node)
            if key in mapping:
                raise StyleError(f"Line {key_node.start_mark.line + 1}: Duplicate key.")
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
        style = parse_style(raw, preset)
        if base_interval_m is not None:
            style.check_contours(base_interval_m)
        return style
    except StyleError:
        raise
    except (OSError, ValueError) as exc:
        raise StyleError(f"Cannot load {preset}.yaml: {exc}") from None


def parse_style(raw: bytes, expected_id: str) -> Style:
    try:
        if len(raw) > MAX_BYTES:
            raise StyleError("Reduce style_file to at most 64 KiB.")
        document = raw.decode("utf-8")
        if not document.strip():
            raise StyleError("style_file is empty. Supply a complete version 1 style.")
        depth = 0
        for count, event in enumerate(yaml.parse(document, Loader=Loader), 1):
            if isinstance(event, AliasEvent) or getattr(event, "anchor", None) or getattr(event, "tag", None):
                raise StyleError(f"Line {event.start_mark.line + 1}: Use literal YAML without anchors, aliases or explicit tags.")
            if isinstance(event, CollectionStartEvent):
                depth += 1
            if isinstance(event, CollectionEndEvent):
                depth -= 1
            if count > 6000 or depth > 16:
                raise StyleError(f"Line {event.start_mark.line + 1}: Reduce YAML nesting or collection size.")
        style = Style.model_validate(yaml.load(document, Loader=Loader))
        if style.id != expected_id:
            raise StyleError("Set id to custom for style_file." if expected_id == "custom"
                             else f"Set id to {expected_id} to match its filename.")
        return style
    except UnicodeDecodeError as exc:
        line = raw[:exc.start].count(b"\n") + 1
        raise StyleError(f"Line {line}: style_file must be UTF-8.") from None
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        field = f"Line {mark.line + 1}" if mark else "style_file"
        raise StyleError(f"{field}: {exc.context or 'Invalid YAML'}: {exc.problem or 'check syntax'}.") from None
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        field = ".".join(map(str, error["loc"]))[:120] or "style_file"
        raise StyleError(f"{field}: {error['msg']}") from None
    except StyleError:
        raise
    except (ValueError, yaml.YAMLError, OverflowError):
        raise StyleError("style_file: Invalid YAML character or scalar value.") from None
