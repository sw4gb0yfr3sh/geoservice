# Map styles · schema version 1

The four files in `styles/` are both the editable presets and the complete worked examples. Each value carries its unit or allowed choices on the same line. The value in the shipped file is that preset's default. Older presets may omit the overview label threshold. Omit the label field to follow the selected area’s language. An empty `classes: {}` is valid. Hidden items retain validated settings for when you turn them on.

| Preset | Cartographic intent | Shipped settings that distinguish it |
| --- | --- | --- |
| [minimalist](../styles/minimalist.yaml) | A route on quiet ivory ground | Brick-red 1.3 mm line, low-detail context, endpoint markers and legend hidden |
| [topographic](../styles/topographic.yaml) | Read the shape of the terrain along a route | Serif labels, shaded relief, woodland, path classes, 20 m contours with labeled 100 m index lines |
| [street](../styles/street.yaml) | Identify streets and nearby places | Building footprints, stronger road hierarchy, street and place labels, blue route; POI markers available on demand |
| [monochrome](../styles/monochrome.yaml) | Print on a grayscale device | Neutral fills, line weights, dark dashed core on white casing, circle and square endpoints |

## Edit a preset on the server

An operator edit applies to subsequent requests from every client selecting that preset.

From the checkout, build once to install the code for this stage. Compose mounts the host's `styles/` directory read-only inside the GIS container. Edit the host files. Each call to the loader reads the file again, including after an editor replaces it by rename. An invalid edit produces an error on the next load. Set `STYLE_SOURCE_DIR` in the Compose environment file and recreate the GIS service to bind a different host directory. The trusted process setting `STYLES_DIR` points to the directory inside the container.

```bash
docker compose up -d --build --wait gis
docker compose exec -T gis python -m local_gis.cli styles validate
docker compose exec -T gis python -m local_gis.cli styles validate street
docker compose exec -T gis python -m local_gis.cli styles validate topographic --base-interval-m 20
```

With a database connection the first two validation commands read the current catalog. If contours are ready, each enabled contour layer must be compatible with the published base. If the component is absent or stale, the command explicitly reports a schema-only check. Supplying `--base-interval-m` (integer 1–1000 m) checks a proposed base offline. A successful validation checks configuration. At render time a visible terrain layer also requires its ready revision and matching DEM. Enable hillshade only when its matching raster is available. The [terrain import guide](../README.md#import-mainland-elevation-and-contours) covers generating these products.

A failing command exits nonzero. Correct the reported key, field or interval and run it again. The `style` form field and CLI accept the four preset filenames above without extensions. Use a single UTF-8 YAML document up to 64 KiB, literal string keys, decimal numbers, lowercase booleans and quoted six-digit colors. Unknown keys, duplicate mapping keys or layer IDs, symlink files, explicit YAML tags, anchors, aliases and merges are rejected. The loader bounds nesting and parsing events. There are no style fields for expressions, provider URIs, fonts on disk or external assets.

## Send a custom style

A client can copy a preset, change its ID to `custom`, and edit it locally. Send the complete YAML as the `style_file` **file part** alongside `gpx` and `format`, omitting the `style` field. The upload uses the same strict schema and 64 KiB limit as a preset. Its settings apply to that request and the service discards them afterward. Every visible terrain layer needs its installed source. Choose a multiple of the ready contour dataset’s `active.layers[0].base_interval_m`. [Standalone example and schema reference](../geoservice_handoff_API_guide.md#send-a-custom-style) · [Request fields and errors](api.md#post-mapsgpx)

## Label languages and fonts

The four presets follow the selected area’s first configured language. A generic area uses the imported name. To prefer the native name everywhere, set `label_theme.field: name`. For a particular translation set, for example, `field: name:el` (Greek), `field: name:sr` (Serbian), or `field: name:cnr` (Montenegrin). Missing or empty translations fall back to the imported name. Features without a usable caption can still draw a symbol.

Allowed language suffixes are **be bg bs ca cnr cs cy da de el en es et eu fi fr ga gl hr hu is it lb lt lv mk mt nb nl nn no pl pt ro ru sk sl sq sr sv tr uk**. Use lowercase characters and the exact `name:` prefix. The allowlist applies to presets and uploads. Point and track clients have their own `lang` parameter.

The image pins DejaVu Sans, Serif and Sans Mono. All three cover the Latin Extended, Greek and Cyrillic characters used by the fixtures. PDF embeds font subsets and SVG references the selected family. For the same SVG metrics on another machine, install the same DejaVu family. The package license and redistribution notice ship under `/usr/share/doc/fonts-dejavu-core/copyright`. [Debian DejaVu packages and copyright](https://packages.debian.org/trixie/fonts-dejavu-core)

## Changes to try

Edit the indicated fields **in place**. The first example is a complete replacement for the `route` mapping in `street.yaml`. It changes the route to a violet 1.6 mm stroke with a light casing. Both endpoint colors remain independently editable.

```yaml
route:
  stroke: "#523878"
  width_mm: 1.6
  opacity: 1
  pattern: solid
  casing: {visible: true, color: "#FFFFFF", edge_mm: 0.4}
  start: {visible: true, diameter_mm: 3.2, color: "#276557"}
  end: {visible: true, diameter_mm: 2.8, color: "#742C24"}
```

- **Simplify urban detail.** In the `layers` entry with `id: buildings`, set `visible: false`. In `id: roads`, replace `classes.primary` with `{stroke: "#B56D30", width_mm: 0.9}`. Remove that class entry to restore the roads layer's base symbol. To change stacking, move the entire water-lines entry above roads by placing it later in the sequence.
- **Print fewer contours.** With a generated 20 m base, set topographic `interval_m: 40` and `major_interval_m: 200`. Set `minor.visible: false` for index lines only. Set it back to true for 40 m intermediate lines. Set `major.labels: true`, `major.repeat_mm: 55` and `major.max_scale_denominator: 50000` to request index labels roughly every 55 print mm through 1:50000. The same three controls on `minor` act independently. A 30 m display interval cannot select regularly spaced levels from a 20 m base.
- **Change the page.** Set `width_px: 2100`, `height_px: 1500`, `dpi: 200` and `margin_mm: 8` inside `page`. This yields a 266.7 × 190.5 mm page. Set `padding_m: 400` for additional ground context and `layout.title.align: left` for a left-aligned header. To swap the scale bar and legend, exchange their corner values together before validating.

## Renderer contract

Each request validates its selected preset or uploaded style. The subprocess checks its enabled contour interval against the published base and reads the data and credits from one repeatable-read catalog snapshot. PyQGIS renders the local basemap and PAL labels. A Qt painter places the route above those labels and prints the title, key, scale, north arrow and credits on the same page. PNG, SVG and PDF use the same measured map frame. [QGIS custom painter job](https://api.qgis.org/api/3.40/classQgsMapRendererCustomPainterJob.html)

| YAML fields | Mapping to PyQGIS behavior |
| --- | --- |
| `version`, `id` | Select the version 1 parser and confirm the file's identity. Preserve the applied ID for response metadata. |
| `page.width_px`, `height_px`, `dpi`, `margin_mm`, `background` | Size the Qt output device in millimetres using `25.4 × pixels / dpi`, set export DPI, inset content and use the explicit opaque ground for the page and map. Same physical page for PDF/SVG. Sides 256–8192 px, 72–600 DPI, at most 16 million pixels, at least 90 × 90 mm after 2–30 mm margins. |
| `page.min_extent_m`, `padding_m` | Transform the route to the selected map CRS, center the bounds, grow each axis to the specified minimum, add padding per edge, then expand the shorter axis to fit the actual map frame aspect. Account for header and footer and keep route symbols inside the frame. |
| `layout.font`, `ink`, `panel`, `furniture_size_pt` | Use the selected local Qt font for all text. Resolve by installed family, fall back to DejaVu Sans, and report a font error if neither is installed. Ink supplies furniture text and marks, panel supplies corner backgrounds and alternating bar fill. Use point sizes for captions. All three permitted DejaVu families are present in the service image. |
| `layout.title.visible/align/size_pt` | Use a plain-text layout label above the map when requested and enabled. Measure the header and apply horizontal alignment. |
| `layout.legend`, `north_arrow`, `scale_bar` with `visible/corner` | Anchor furniture beside the selected map corners in measured top and bottom bands. The key shows a representative symbol per populated layer and contour tier. The grid-north triangle points up. The divided scale bar uses 1, 2 or 5 × a power of ten in projected metres, converted to pixels using the final frame resolution. Band reservation protects route endpoints and labels from furniture. Enlarge the page if text or credits cannot fit. |
| `layout.attribution.align/size_pt/color/background` | Reserve a full-width opaque footer below the map. Wrap and measure complete credits as plain text at 8–14 pt, with a minimum sRGB luminance contrast ratio of 4.5:1. Include © OpenStreetMap contributors and the written `https://www.openstreetmap.org/copyright`, the catalog's required terrain/derivative notice for terrain used, and DGT coverage credit when used. Refuse an output that cannot fit mandatory credits. [Source and attribution guide](data-sources.md) |
| `layers[].id/visible/opacity` | Sequence is bottom first. Apply fractional opacity to the whole logical layer including its labels; use the QGIS map layer list in reverse order when QGIS expects first-on-top. Require exactly one of each ID. Query visible geometry from the published revision by extent. Route and endpoint overlays always draw above basemap symbols and labels. |
| Vector `symbol`, `classes`, `fill/stroke/width_mm/diameter_mm` | Create simple QGIS fill, line or circle marker symbols as applicable. A class entry fully replaces the layer's symbol for that class; unmatched features use the base symbol. Width and diameter are print millimetres. Vector pen/brush colors are explicit and opaque before layer opacity. |
| Vector `labels/priority`, `label_theme.field/size_pt/color/halo_color/halo_mm/max_scale_denominator/allow_overlap` | Select one whitelisted source name, falling back to the original for missing translations. Supply that text as a field. Apply `QgsTextFormat`, buffer size/color (zero disables), PAL placement and priority 0–10. Render OSM labels only where the scale denominator is at most the configured threshold. Apply placement overlap policy to OSM and contour text. [QGIS text format](https://api.qgis.org/api/3.40/classQgsTextFormat.html), [placement policy](https://api.qgis.org/api/3.40/classQgsLabelPlacementSettings.html) |
| Contour `interval_m/major_interval_m`, `minor/major.visible/stroke/width_mm` | Select generated levels divisible by the display step. Assign multiples of the larger index step to the major tier, including zero and negative multiples. Apply only that tier's visibility and pen. This samples stored lines without regenerating or interpolating terrain. |
| Contour `minor/major.labels/repeat_mm/max_scale_denominator` | Format integer `elevation_m` followed by “ m”. Use PAL line placement and repeat distance in millimetres, separate scale cutoff per tier, shared font, label color, size, buffer and overlap policy. A hidden tier produces neither lines nor labels. Collision avoidance or short lines may reduce repetitions. [QGIS PAL repeat distance](https://api.qgis.org/api/3.40/classQgsPalLayerSettings.html) |
| Hillshade `visible/opacity` | Draw the current local single-band raster as gray with nodata transparent. Its intensities come from the importer's Horn shading at 315° azimuth, 45° altitude, unit z factor. Changing light direction requires a new derived raster; opacity blends the existing pixels. [QGIS gray renderer](https://api.qgis.org/api/3.40/classQgsSingleBandGrayRenderer.html) |
| `route.stroke/width_mm/pattern/opacity`, `casing.visible/color/edge_mm` | Separate segment paths, optional continuous understroke of core width plus two casing edges, then a solid or Qt dashed core. Apply opacity to the composed overlay. A one-point segment needs a core-colored dot even with endpoint markers hidden. |
| `route.start/end.visible/diameter_mm/color` | Draw the start circle and then the end square at the document-order endpoints. Use the core ink for their outlines. Coincident endpoints share the position; the end symbol is uppermost. |

**Layer sources.** `landcover` and `buildings` use the corresponding OSM polygons. `water_lines` and `water_areas` split the water layer by geometry dimension. `roads` uses road linework; `admin` strokes polygon boundaries. For `places` and `pois`, use source points or a representative point on each non-point feature for the marker and point label. Use fixed, internal field mappings for classes: the source `class` column for ordinary OSM layers and the text `admin_level` for admin outlines. The adjacent `classes` comment in each layer lists every accepted key. Query parameters carry values, and provider identifiers come from the trusted catalog.

**Request precedence.** Page values in the chosen YAML are the defaults. The renderer calls `style.output_page(width_px=…, height_px=…, dpi=…, padding_m=…)` to apply a subset of those four overrides. Omitted values retain the selected style’s setting. The combined result must satisfy the same page limits. Plain title text and the selected output format are separate request inputs. A complete upload can set class rules, listed fonts and layer order. Source credits and file paths are controlled by the service.

## Country overviews

At 1:250,000 and smaller scales, and for every `extent=country` request, the renderer uses the published generalized OSM tables. The country outline always draws with the admin level 2 stroke. For a subarea the line follows its supported mask. Coastlines share the water-line pen. Major roads and water lines use 55% of the detailed pen width and settlements use 65% of marker diameter. Above 1:2,500,000 only motorways and trunks remain. Water polygons need four pixels of projected area. Above 1:2,000,000 the settlement layer shows cities. Settlement selection keeps one representative per 22 × 10 print mm cell, preferring tagged national capitals, cities and larger tagged populations. A matching settlement node takes precedence over its area representation.

`label_theme.overview_places_max_scale_denominator` controls enabled settlement labels at overview scale. The shipped presets use 10,000,000. Existing files omitting this field use 5,000,000. Other enabled labels retain their ordinary scale thresholds. Buildings, POIs, land cover and contour lines drop out at overview scale. A style with visible contours returns `contours_hidden_at_overview_scale`. Enabled hillshade is clipped to the selected coverage at page resolution. The topographic preset keeps its normal terrain readiness checks. The route, endpoints, scale bar and attribution retain their print sizes.

## Reading exports

The topographic preset requires the published DEM. With its shipped settings it also needs contours and hillshade derived from that DEM. Explicitly hiding hillshade removes that dependency. A bounded mask sample checks for terrain holes or missing edges within the map window. Read `X-Map-Warnings` for partial coverage. A level landscape can legitimately contain no contour in a particular window.

SVG and PDF keep route paths, furniture and text vector where the output device supports them. Hillshade is inherently raster. QGIS may composite translucent layers or label effects as images. Route opacity below one composites the complete route overlay at output DPI so overlapping strokes blend once. SVG text uses local font family names and can shift in a viewer with different fonts. Rasterize the export or use PNG for a fixed appearance. The written credits stay on the page in every format.

For a reproducible synthetic preview, run the map integration test with a writable export directory. The opt-in preview contains only the test's invented town, terrain and track. The test generates all four default PNGs, a topographic SVG, a street PDF and edited-style comparisons. From the checkout:

```bash
mkdir -p outputs/prompt08
docker compose run --rm -v "$PWD/outputs/prompt08:/samples" -e MAP_TEST_PREVIEWS=/samples \
  gis python -m pytest -q tests/integration/test_maps.py::test_maps
```
