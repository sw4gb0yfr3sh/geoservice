import re
from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from local_gis.cli import main
from local_gis.maps.schema import PRESETS, Contours
from local_gis.maps.styles import DEFAULT_DIR, StyleError, load_style, parse_style


def test_shipped_presets():
    styles = [load_style(name, DEFAULT_DIR, base_interval_m=20) for name in PRESETS]
    assert [s.id for s in styles] == list(PRESETS)
    assert len({s.route.stroke for s in styles}) == 4
    visible = [{layer.id for layer in s.layers if layer.visible} for s in styles]
    assert "buildings" not in visible[0] and "buildings" in visible[2]
    assert {"hillshade", "contours"} <= visible[1]
    assert styles[3].route.pattern == "dash" and styles[3].route.casing.visible
    for s in styles:
        assert all("  # " in line for line in (DEFAULT_DIR / f"{s.id}.yaml").read_text().splitlines()
                   if line.strip() and not line.startswith("#"))


@pytest.fixture
def preset(tmp_path):
    target = tmp_path / "topographic.yaml"
    target.write_bytes((DEFAULT_DIR / target.name).read_bytes())
    return target


def test_reload_and_override(preset):
    initial = load_style("topographic", preset.parent)
    data = initial.model_dump()
    data["route"].update(stroke="#003366", width_mm=1.6)
    data["layers"].reverse()
    contours = next(layer for layer in data["layers"] if layer["id"] == "contours")
    contours.update(interval_m=40, major_interval_m=200)
    contours["minor"]["visible"] = False
    preset.write_text(yaml.safe_dump(data))
    revised = load_style("topographic", preset.parent, base_interval_m=20)
    assert revised.route.stroke == "#003366" and revised.route.width_mm == 1.6
    assert revised.layers[0].id == initial.layers[-1].id
    assert not next(l for l in revised.layers if isinstance(l, Contours)).minor.visible
    assert revised.output_page(width_px=1600, padding_m=50).width_px == 1600
    assert revised.page.width_px == 1800
    with pytest.raises(ValidationError, match="90 x 90"):
        revised.output_page(dpi=600)
    with pytest.raises(ValidationError, match="16 million"):
        revised.output_page(width_px=8000, height_px=8000)
    with pytest.raises(StyleError, match="generated 30 m"):
        load_style("topographic", preset.parent, base_interval_m=30)


@pytest.mark.parametrize("path,value,reason", [
    ("version", True, "integer"), ("version", 2, "1"),
    ("id", "street", "filename"), ("page.url", "file:///tmp", "Extra inputs"),
    ("page.padding_m", -1, "padding_m"), ("page.width_px", "1800", "integer"),
    ("layout.font", "/tmp/font.ttf", "layout.font"), ("layout.title.align", "above", "align"),
    ("layout.legend.corner", "top_right", "distinct corners"),
    ("layout.attribution.color", "#FFFCF1", "contrast"),
    ("layout.attribution.size_pt", 3, "size_pt"),
    ("layout.attribution.visible", False, "Extra inputs"),
    ("label_theme.field", "upper(name)", "label_theme.field"),
    ("label_theme.allow_overlap", 1, "boolean"), ("route.stroke", "blue", "stroke"),
    ("route.opacity", 0, "opacity"), ("route.width_mm", 8, "width_mm"),
    ("route.pattern", "url(foo)", "pattern"),
    ("roads.classes.airport", {"stroke": "#122334", "width_mm": .5}, "class keys"),
    ("roads.symbol.fill", "#122334", "Extra inputs"), ("pois.symbol.diameter_mm", 0, "diameter_mm"),
    ("hillshade.azimuth", 90, "Extra inputs"),
    ("contours.major_interval_m", 75, "larger whole multiple"),
    ("contours.major_interval_m", 20, "larger whole multiple"),
    ("contours.minor.repeat_mm", 1, "repeat_mm"),
])
def test_bad_fields(preset, path, value, reason):
    data = yaml.safe_load(preset.read_text())
    target = data
    keys = path.split(".")
    for key in keys[:-1]:
        if key in {layer["id"] for layer in data["layers"]}:
            target = next(l for l in data["layers"] if l["id"] == key)
        else:
            target = target[key]
    target[keys[-1]] = value
    preset.write_text(yaml.safe_dump(data))
    with pytest.raises(StyleError, match=reason):
        load_style("topographic", preset.parent)


@pytest.mark.parametrize("yaml_text,reason", [
    ("route: {casing: {visible: true, visible: false}}", "Duplicate key"),
    ("page: !!python/object/new:thing []", "explicit tags"),
    ("page: &a [*a]", "anchors"), ("page: {<<: {}}", "string keys"),
    ("a: true\n---\na: true", "single document"), ("page: " + "["*18 + "]"*18, "nesting"),
    ("page: yes", "true or false"), ("page: 010", "decimal numbers"),
    ("#" * 65537, "64 KiB"),
])
def test_yaml_boundary(preset, yaml_text, reason):
    preset.write_text(yaml_text)
    with pytest.raises(StyleError, match=reason):
        load_style("topographic", preset.parent)


def test_required_layers_and_fields(preset):
    original = yaml.safe_load(preset.read_text())
    for layers in (original["layers"][1:], original["layers"] + [deepcopy(original["layers"][0])]):
        preset.write_text(yaml.safe_dump(dict(original, layers=layers)))
        with pytest.raises(StyleError, match="exactly once"):
            load_style("topographic", preset.parent)
    del original["layout"]["attribution"]
    preset.write_text(yaml.safe_dump(original))
    with pytest.raises(StyleError, match="attribution"):
        load_style("topographic", preset.parent)


def test_file_boundary(tmp_path):
    for name in ("../street", "/etc/passwd", "topographic.yaml", "https://example.com"):
        with pytest.raises(StyleError, match="Choose a preset"):
            load_style(name, tmp_path)
    (tmp_path / "street.yaml").symlink_to(DEFAULT_DIR / "street.yaml")
    with pytest.raises(StyleError):
        load_style("street", tmp_path)


def test_cli(monkeypatch, capsys):
    monkeypatch.delenv("DB_PASSWORD", raising=False)
    assert main(["styles", "validate", "--base-interval-m", "20"]) == 0
    assert capsys.readouterr().out.count("Valid ") == 4
    assert main(["styles", "validate", "topographic", "--base-interval-m", "30"]) == 1
    assert "generated 30 m" in capsys.readouterr().err


def test_localized_label_allowlist(preset):
    from local_gis.datasets.areas import configured
    from local_gis.maps.schema import LabelTheme

    theme = load_style("topographic", preset.parent).label_theme.model_dump()
    for policy in configured().values():
        for language in policy.default_languages:
            assert LabelTheme(**(theme | {"field": "name:" + language})).field == "name:" + language
    for field in ("name:xx", "name:EL", "name:", "name:sr;name", "name:en-US", "alt_name"):
        with pytest.raises(ValidationError):
            LabelTheme(**(theme | {"field": field}))


@pytest.mark.parametrize("preset", PRESETS)
def test_complete_preset_as_upload(preset):
    raw = (DEFAULT_DIR / f"{preset}.yaml").read_bytes()
    uploaded = parse_style(raw.replace(f"id: {preset}".encode(), b"id: custom", 1), "custom")
    assert uploaded.model_dump(exclude={"id"}) == load_style(preset).model_dump(exclude={"id"})
    with pytest.raises(StyleError, match="Choose a preset"):
        load_style("custom")


def test_handoff_style_example():
    guide = Path(__file__).resolve().parents[2] / "geoservice_handoff_API_guide.md"
    section = guide.read_text(encoding="utf-8").split("## Send a custom style\n", 1)[1]
    example, = re.findall(r"^```yaml\n(.*?)^```$", section.split("\n## ", 1)[0], re.M | re.S)
    assert parse_style(example.encode("utf-8"), "custom").id == "custom"
