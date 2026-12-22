"""Materialize only the requested window from one PostGIS snapshot into QGIS layers."""

import json
import math
from pathlib import Path
from xml.etree import ElementTree
from itertools import groupby

from osgeo import gdal
from psycopg import sql
from qgis.core import (
    Qgis, QgsCategorizedSymbolRenderer, QgsFeature, QgsFillSymbol, QgsGeometry, QgsLineSymbol,
    QgsMarkerSymbol, QgsPalLayerSettings, QgsRasterLayer, QgsRendererCategory,
    QgsSingleBandGrayRenderer, QgsSingleSymbolRenderer, QgsTextBufferSettings, QgsTextFormat,
    QgsVectorLayer, QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtGui import QColor, QFont

from pyproj import Transformer
from local_gis.enrichment.point import LookupFailure
from local_gis.maps.schema import Areas, Contours, Dot, Fill, Hillshade, Points


def route_area(conn, segments):
    unique_segments = ([point for point, _ in groupby(segment)] for segment in segments)
    geometries = [{"type": "Point", "coordinates": s[0]} if len(s) == 1 else
                  {"type": "LineString", "coordinates": s} for s in unique_segments]
    row = conn.execute("""
        WITH route AS (SELECT ST_SetSRID(ST_GeomFromGeoJSON(%s),4326) g)
        SELECT region_id, ST_Covers(coverage,g) inside FROM regions, route
        WHERE ST_Intersects(coverage,g)
        ORDER BY EXISTS (SELECT FROM revision_areas m WHERE m.region_id=regions.region_id
                         AND m.component='osm' AND m.published) DESC,
                 inside DESC, ST_Covers(coverage,ST_Point(%s,%s,4326)) DESC,
                 ST_Area(coverage::geography),region_id LIMIT 1
    """, (json.dumps({"type": "GeometryCollection", "geometries": geometries}), *segments[0][0])).fetchone()
    if not row:
        raise LookupFailure(422, "outside_coverage", "Supply a track intersecting an installed area.")
    return row[0], [] if row[1] else ["partial_track_coverage"]


def symbol(pen):
    if isinstance(pen, Fill):
        props = {"color": pen.fill, "outline_color": pen.stroke, "outline_width": str(pen.width_mm),
                 "outline_style": "solid", "joinstyle": "round"}
        if isinstance(pen, Dot):
            return QgsMarkerSymbol.createSimple(dict(props, name="circle", size=str(pen.diameter_mm)))
        return QgsFillSymbol.createSimple(props)
    return QgsLineSymbol.createSimple({"line_color": pen.stroke, "line_width": str(pen.width_mm),
                                       "joinstyle": "round", "capstyle": "round"})


def labels(layer, theme, family, opacity, priority, repeat_mm=None):
    text = QgsTextFormat()
    text.setFont(QFont(family))
    text.setSize(theme.size_pt)
    text.setColor(QColor(theme.color))
    buffer = QgsTextBufferSettings()
    buffer.setEnabled(theme.halo_mm > 0)
    buffer.setColor(QColor(theme.halo_color))
    buffer.setSize(theme.halo_mm)
    # PAL paints labels in a separate pass from layer compositing.
    text.setOpacity(opacity)
    buffer.setOpacity(opacity)
    text.setBuffer(buffer)
    pal = QgsPalLayerSettings()
    pal.fieldName = "caption"
    pal.setFormat(text)
    pal.priority = priority
    placements = {Qgis.GeometryType.Point: Qgis.LabelPlacement.OrderedPositionsAroundPoint,
                  Qgis.GeometryType.Line: Qgis.LabelPlacement.Line,
                  Qgis.GeometryType.Polygon: Qgis.LabelPlacement.OverPoint}
    pal.placement = placements[layer.geometryType()]
    placement = pal.placementSettings()
    placement.setOverlapHandling(Qgis.LabelOverlapHandling.AllowOverlapIfRequired if theme.allow_overlap
                                 else Qgis.LabelOverlapHandling.PreventOverlap)
    pal.setPlacementSettings(placement)
    if layer.geometryType() == Qgis.GeometryType.Line and repeat_mm is None:
        line = pal.lineSettings()
        line.setMergeLines(True)
        pal.setLineSettings(line)
    if repeat_mm is not None:
        pal.repeatDistance = repeat_mm
        pal.repeatDistanceUnit = Qgis.RenderUnit.Millimeters
    layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))
    layer.setLabelsEnabled(True)


def vector_layer(conn, table, spec, bbox, tolerance, budget, style, family, scale, tier=None, *, srid, source_srid):
    contour = isinstance(spec, Contours)
    kind = 1 if isinstance(spec, Points) else 3 if isinstance(spec, Areas) else 2
    geometry = {1: "MultiPoint", 2: "MultiLineString", 3: "MultiPolygon"}[kind]
    layer = QgsVectorLayer(f"{geometry}?crs=epsg:{srid}&field=class:string&field=caption:string",
                           spec.id if not tier else tier, "memory")
    provider = layer.dataProvider()
    params = {"srid": srid, "box": list(bbox), "tolerance": tolerance, "limit": budget + 1,
              "dim": kind, "field": style.label_theme.field}
    # Enlarge query window slightly to keep clipped polygon outlines outside the printed frame.
    box = sql.SQL("ST_Expand(ST_MakeEnvelope((b)[1],(b)[2],(b)[3],(b)[4],%(srid)s),%(tolerance)s*60)")
    box = sql.SQL("ST_Envelope(ST_Transform(ST_Segmentize({},5000),%(source_srid)s))").format(box)
    params["source_srid"] = source_srid
    if contour:
        pen = getattr(spec, tier)
        cls, caption = sql.SQL("''"), sql.SQL("elevation_m::text || ' m'")
        expr = sql.SQL("geom")
        op = sql.SQL("=" if tier == "major" else "<>")
        condition = sql.SQL("mod(elevation_m,%(interval)s)=0 AND mod(elevation_m,%(major)s) {} 0").format(op)
        params.update(interval=spec.interval_m, major=spec.major_interval_m)
        layer.setRenderer(QgsSingleSymbolRenderer(symbol(pen)))
        if pen.labels and scale <= pen.max_scale_denominator:
            labels(layer, style.label_theme, family, spec.opacity, 5, pen.repeat_mm)
    else:
        cls = sql.Identifier("admin_level" if spec.id == "admin" else "class")
        caption = sql.SQL("coalesce(nullif(tags->>%(field)s,''),name)")
        expr = sql.SQL("ST_Boundary(geom)" if spec.id == "admin" else
                       "ST_PointOnSurface(geom)" if kind == 1 else "geom")
        condition = sql.SQL("ST_Dimension(geom)=%(dim)s-1") if spec.id.startswith("water_") else sql.SQL("true")
        categories = [QgsRendererCategory(key, symbol(value), key) for key, value in spec.classes.items()]
        categories.append(QgsRendererCategory(None, symbol(spec.symbol), "Other"))
        layer.setRenderer(QgsCategorizedSymbolRenderer("class", categories))
        if spec.labels and scale <= style.label_theme.max_scale_denominator:
            labels(layer, style.label_theme, family, spec.opacity, spec.priority)
    query = sql.SQL("""
        WITH view_bounds AS MATERIALIZED (SELECT {box} AS win FROM (SELECT %(box)s::float8[] b) v),
        clipped AS (SELECT {cls} AS category, {caption} AS caption,
          ST_CollectionExtract(ST_ClipByBox2D({expr},win::box2d),%(dim)s) AS part
          FROM {table},view_bounds WHERE geom && win AND {condition})
        SELECT category, caption, ST_AsBinary(ST_Multi(ST_SimplifyPreserveTopology(
               ST_Transform(part,%(srid)s),%(tolerance)s))) FROM clipped
        WHERE NOT ST_IsEmpty(part) LIMIT %(limit)s
    """).format(box=box, cls=cls, caption=caption, expr=expr,
                                      table=sql.Identifier(*table.split(".")), condition=condition)
    count = 0
    with conn.cursor(name="map_features") as cur:
        cur.execute(query, params)
        while rows := cur.fetchmany(256):
            count += len(rows)
            if count > budget:
                raise LookupFailure(413, "map_feature_limit", "Use a shorter route or hide detailed layers.")
            features = []
            for category, caption, wkb in rows:
                feature = QgsFeature(layer.fields())
                geom = QgsGeometry()
                geom.fromWkb(bytes(wkb))
                feature.setGeometry(geom)
                feature.setAttributes([category, caption])
                features.append(feature)
            if not provider.addFeatures(features)[0]:
                raise LookupFailure(503, "layer_failed", "Check the geometry of the published map layers.")
    layer.updateExtents()
    layer.setOpacity(spec.opacity)
    return layer, count


def terrain_coverage(path, bbox, warnings, srid):
    with gdal.ExceptionMgr(), gdal.OpenEx(str(path), gdal.OF_RASTER, allowed_drivers=["GTiff", "VRT"]) as dataset:
        x, dx, _, y, _, dy = dataset.GetGeoTransform()
        left, bottom, right, top = Transformer.from_crs(
            srid, dataset.GetSpatialRef().GetAuthorityCode(None), always_xy=True
        ).transform_bounds(*bbox)
        col, row = math.floor((left - x) / dx), math.floor((top - y) / dy)
        end, last = math.ceil((right - x) / dx), math.ceil((bottom - y) / dy)
        x0, y0 = max(0, col), max(0, row)
        x1, y1 = min(dataset.RasterXSize, end), min(dataset.RasterYSize, last)
        if x1 <= x0 or y1 <= y0:
            raise LookupFailure(503, "terrain_outside_raster", "The published DEM does not cover this map.")
        mask = dataset.GetRasterBand(1).GetMaskBand().ReadAsArray(
            x0, y0, x1 - x0, y1 - y0, min(128, x1 - x0), min(128, y1 - y0))
        if not mask.any():
            raise LookupFailure(503, "terrain_nodata", "The sampled map window has no usable terrain.")
        if (x0, y0, x1, y1) != (col, row, end, last) or not mask.all():
            warnings.append("partial_terrain")


def map_layers(conn, style, catalog, bbox, metre_per_px, family, root, warnings, limit, srid):
    layers, keys = [], []
    tables = {layer.name: layer.table for layer in catalog["osm"].active.layers}
    scale = metre_per_px * style.page.dpi / .0254
    for spec in style.layers:
        if not spec.visible:
            continue
        if isinstance(spec, Hillshade):
            path = root / catalog["hillshade"].active.layers[0].file
            if path.suffix == ".vrt":
                # QGIS asks GDAL to cache display statistics. A VRT can persist
                # those into its XML even when opened for reading. Give each job
                # a private VRT with the same trusted source tiles.
                vrt = ElementTree.parse(path)
                for filename in vrt.iter("SourceFilename"):
                    filename.text = str((path.parent / filename.text).resolve())
                    filename.set("relativeToVRT", "0")
                path = Path.cwd() / "hillshade.vrt"
                vrt.write(path, encoding="utf-8")
            raster = QgsRasterLayer(str(path), "Hillshade", "gdal")
            if not raster.isValid():
                raise LookupFailure(503, "hillshade_unavailable", "Reimport the local hillshade.")
            renderer = QgsSingleBandGrayRenderer(raster.dataProvider(), 1)
            renderer.setOpacity(spec.opacity)
            raster.setRenderer(renderer)
            layers.append(raster)
            keys.append(("Hillshade", None))
            continue
        if isinstance(spec, Contours):
            table = catalog["contours"].active.layers[0].table
            tiers = [tier for tier in ("minor", "major") if getattr(spec, tier).visible]
        else:
            name = "water" if spec.id.startswith("water_") else spec.id
            if name not in tables:
                warnings.append("missing_" + name)
                continue
            table, tiers = tables[name], [None]
        for tier in tiers:
            layer, count = vector_layer(conn, table, spec, bbox, metre_per_px * .25, limit,
                                        style, family, scale, tier, srid=srid,
                                        source_srid=catalog["contours"].active.layers[0].srid if tier else 4326)
            limit -= count
            if count:
                layers.append(layer)
                label = tier.title() + " contours" if tier else spec.id.replace("_", " ").title()
                keys.append((label, getattr(spec, tier) if tier else spec.symbol))
    if not layers:
        warnings.append("no_visible_context")
    return layers, keys
