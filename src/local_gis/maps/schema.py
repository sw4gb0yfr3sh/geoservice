"""Version 1 of the local print-style contract. All shipped defaults live in YAML."""

from typing import Annotated, Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

Preset = Literal["minimalist", "topographic", "street", "monochrome"]
PRESETS = get_args(Preset)
Color = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$", min_length=7, max_length=7)]
Opacity = Annotated[float, Field(gt=0, le=1)]
Width = Annotated[float, Field(ge=0.05, le=6)]
TextSize = Annotated[float, Field(ge=6, le=24)]
Denominator = Annotated[int, Field(ge=100, le=10_000_000)]
Corner = Literal["top_left", "top_right", "bottom_left", "bottom_right"]

# Keys compare with the imported class column, except admin keys which select admin_level.
CLASSES = {
    "landcover": ("forest", "wood", "scrub", "grass", "farmland", "residential", "park"),
    "water_areas": ("water", "lake", "pond", "river", "reservoir"),
    "water_lines": ("river", "stream", "canal", "drain"),
    "buildings": ("yes", "house", "residential", "church", "industrial"),
    "roads": ("motorway", "trunk", "primary", "secondary", "tertiary", "residential", "service",
              "unclassified", "track", "path", "footway", "cycleway", "steps"),
    "admin": ("2", "6", "7", "8"),
    "places": ("city", "town", "village", "hamlet", "suburb", "locality"),
    "pois": ("peak", "viewpoint", "spring", "museum", "cafe", "castle"),
}


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


PagePixels = Annotated[int, Field(ge=256, le=8192)]
PageDpi = Annotated[int, Field(ge=72, le=600)]
ExtentPadding = Annotated[float, Field(ge=10, le=50000)]


class Page(Model):
    width_px: PagePixels
    height_px: PagePixels
    dpi: PageDpi
    margin_mm: Annotated[float, Field(ge=2, le=30)]
    background: Color
    padding_m: ExtentPadding
    min_extent_m: Annotated[float, Field(ge=50, le=100000)]

    @model_validator(mode="after")
    def fits(self) -> Self:
        if self.width_px * self.height_px > 16_000_000:
            raise ValueError("page exceeds 16 million pixels")
        w, h = (n * 25.4 / self.dpi - 2 * self.margin_mm for n in (self.width_px, self.height_px))
        if w < 90 or h < 90:
            raise ValueError("leave at least 90 x 90 mm inside page margins; enlarge dimensions or reduce DPI")
        return self


class Furniture(Model):
    visible: bool
    corner: Corner


class Title(Model):
    visible: bool
    align: Literal["left", "center", "right"]
    size_pt: TextSize


class Attribution(Model):
    align: Literal["left", "right"]
    size_pt: Annotated[float, Field(ge=8, le=14)]
    color: Color
    background: Color

    @model_validator(mode="after")
    def legible(self) -> Self:
        def luminance(rgb: str) -> float:
            channels = [int(rgb[i:i+2], 16) / 255 for i in (1, 3, 5)]
            linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
            return sum(c * weight for c, weight in zip(linear, (.2126, .7152, .0722)))

        low, high = sorted(map(luminance, (self.color, self.background)))
        if (high + .05) / (low + .05) < 4.5:
            raise ValueError("attribution text needs at least 4.5:1 contrast on its opaque background")
        return self


class Layout(Model):
    font: Literal["DejaVu Sans", "DejaVu Serif", "DejaVu Sans Mono"]
    ink: Color
    panel: Color
    furniture_size_pt: TextSize
    title: Title
    legend: Furniture
    north_arrow: Furniture
    scale_bar: Furniture
    attribution: Attribution

    @model_validator(mode="after")
    def distinct_corners(self) -> Self:
        corners = [f.corner for f in (self.legend, self.north_arrow, self.scale_bar) if f.visible]
        if len(set(corners)) != len(corners):
            raise ValueError("visible legend, north_arrow and scale_bar need distinct corners")
        return self


class LabelTheme(Model):
    field: Annotated[str, Field(pattern=r"^name(?::(be|bg|bs|ca|cnr|cs|cy|da|de|el|en|es|et|eu|fi|fr|ga|gl|hr|hu|is|it|lb|lt|lv|mk|mt|nb|nl|nn|no|pl|pt|ro|ru|sk|sl|sq|sr|sv|tr|uk))?$")] = "name"
    overview_places_max_scale_denominator: Denominator = 5_000_000
    size_pt: TextSize
    color: Color
    halo_color: Color
    halo_mm: Annotated[float, Field(ge=0, le=2)]
    max_scale_denominator: Denominator
    allow_overlap: bool


class Stroke(Model):
    stroke: Color
    width_mm: Width


class Fill(Stroke):
    fill: Color


class Dot(Fill):
    diameter_mm: Annotated[float, Field(ge=.5, le=12)]


class Layer(Model):
    visible: bool
    opacity: Opacity


class Vector(Layer):
    labels: bool
    priority: Annotated[int, Field(ge=0, le=10)]

    @model_validator(mode="after")
    def known_classes(self) -> Self:
        allowed = CLASSES[self.id]
        if set(self.classes).difference(allowed):
            raise ValueError(f"{self.id} class keys must be selected from {', '.join(allowed)}")
        return self


class Lines(Vector):
    id: Literal["roads", "admin", "water_lines"]
    symbol: Stroke
    classes: dict[str, Stroke]


class Areas(Vector):
    id: Literal["buildings", "water_areas", "landcover"]
    symbol: Fill
    classes: dict[str, Fill]


class Points(Vector):
    id: Literal["places", "pois"]
    symbol: Dot
    classes: dict[str, Dot]


class ContourPen(Stroke):
    visible: bool
    labels: bool
    repeat_mm: Annotated[float, Field(ge=5, le=300)]
    max_scale_denominator: Denominator


class Contours(Layer):
    id: Literal["contours"]
    interval_m: Annotated[int, Field(ge=1, le=2000)]
    major_interval_m: Annotated[int, Field(ge=2, le=10000)]
    minor: ContourPen
    major: ContourPen

    @model_validator(mode="after")
    def intervals(self) -> Self:
        if self.major_interval_m <= self.interval_m or self.major_interval_m % self.interval_m:
            raise ValueError("major_interval_m must be a larger whole multiple of interval_m")
        if self.visible and not (self.minor.visible or self.major.visible):
            raise ValueError("show at least one contour tier or hide the contours layer")
        return self


class Hillshade(Layer):
    id: Literal["hillshade"]


class Marker(Model):
    visible: bool
    diameter_mm: Annotated[float, Field(ge=1, le=15)]
    color: Color


class Casing(Model):
    visible: bool
    color: Color
    edge_mm: Width


class Route(Stroke):
    opacity: Opacity
    pattern: Literal["solid", "dash"]
    casing: Casing
    start: Marker
    end: Marker


MapLayer = Annotated[Lines | Areas | Points | Contours | Hillshade, Field(discriminator="id")]


class Style(Model):
    version: Annotated[int, Field(ge=1, le=1)]
    id: Preset | Literal["custom"]
    page: Page
    layout: Layout
    label_theme: LabelTheme
    layers: list[MapLayer]
    route: Route

    @model_validator(mode="after")
    def layer_order(self) -> Self:
        required = set(CLASSES) | {"contours", "hillshade"}
        ids = [layer.id for layer in self.layers]
        if set(ids) != required or len(ids) != len(required):
            raise ValueError(f"layers must include each ID exactly once: {', '.join(sorted(required))}")
        return self

    def check_contours(self, base_interval_m: int) -> None:
        if type(base_interval_m) is not int or not 1 <= base_interval_m <= 1000:
            raise ValueError("base contour interval must be an integer from 1 to 1000 metres")
        for layer in self.layers:
            if isinstance(layer, Contours) and layer.visible and layer.interval_m % base_interval_m:
                raise ValueError(f"contours.interval_m must be a multiple of the generated {base_interval_m} m base")

    def output_page(self, *, width_px=None, height_px=None, dpi=None, padding_m=None) -> Page:
        """Validate effective dimensions after applying only the supported request overrides."""
        values = self.page.model_dump()
        overrides = dict(width_px=width_px, height_px=height_px, dpi=dpi, padding_m=padding_m)
        values.update({k: v for k, v in overrides.items() if v is not None})
        return Page.model_validate(values)
