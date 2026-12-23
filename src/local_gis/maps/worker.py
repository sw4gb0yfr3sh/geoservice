"""Entrypoint for a single, time-limited, offscreen render in a private directory."""

import json
import os
import resource
import traceback
from pathlib import Path
from time import monotonic

import psycopg
from pydantic import ValidationError
from qgis.core import (
    QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCoordinateTransformContext,
    QgsCsException, QgsPointXY, QgsNetworkAccessManager,
)

from qgis.PyQt.QtNetwork import QNetworkAccessManager

from local_gis.db.crs import COUNTRY_CONTEXT_SRID, route_srid
from local_gis.datasets.areas import policy_for, storage_key
from local_gis.config import Settings
from local_gis.datasets.catalog import inventory
from local_gis.db import SchemaError, check_schema, connect
from local_gis.enrichment.gpx import parse_track
from local_gis.enrichment.point import LookupFailure
from local_gis.maps.layers import route_area, map_layers, terrain_coverage
from local_gis.maps.page import Sheet, export, fit_extent
from local_gis.maps.schema import Style


def render(settings):
    job = json.loads(Path("job.json").read_text())
    style = Style.model_validate(job["style"])
    with Path("input.gpx").open("rb") as stream:
        segments = parse_track(stream, settings, monotonic() + settings.render_timeout_seconds, geometry_only=True)
    with connect(settings) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        check_schema(conn)
        area, warnings = route_area(conn, segments)
        if "field" not in style.label_theme.model_fields_set:
            languages = policy_for(area).default_languages
            if languages:
                style.label_theme.field = "name:" + languages[0]
        region, = inventory(conn, settings.data_root, area=area).regions
        catalog = {d.component:d for d in region.datasets}
        visible = {l.id for l in style.layers if l.visible}
        required = ["osm"]
        if visible.intersection({"contours", "hillshade"}) or style.id == "topographic":
            required.append("dem")
        required.extend(name for name in ("contours", "hillshade") if name in visible)
        for name in required:
            if not catalog[name].ready:
                raise LookupFailure(503, name + "_unavailable", f"Import the {area} {name} component and retry.")
        if "contours" in required:
            try:
                style.check_contours(catalog["contours"].active.layers[0].base_interval_m)
            except ValueError as exc:
                raise LookupFailure(422 if style.id == "custom" else 503, "incompatible_contours", str(exc)) from None
        sources = {n: catalog[n].active.revision_id for n in required}
        sources["coverage"] = region.coverage.version
        credits = [catalog[n].active.source.attribution for n in required]
        if "https://www.openstreetmap.org/copyright" not in credits[0]:
            credits.insert(0, "© OpenStreetMap contributors https://www.openstreetmap.org/copyright")
        credits.append(region.coverage.attribution)
        credit_text = "   •   ".join(dict.fromkeys(credits))
        country = job.get("extent") == "country"
        sheet = Sheet(style, job["title"], credit_text, overview=country)
        try:
            srid = COUNTRY_CONTEXT_SRID if country or job.get("projection") == "country" else route_srid(segments)
        except ValueError as exc:
            raise LookupFailure(422, "route_extent", str(exc)) from None
        crs = QgsCoordinateReferenceSystem(f"EPSG:{srid}")
        transform = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), crs,
                                           QgsCoordinateTransformContext())
        try:
            projected = [[tuple(transform.transform(QgsPointXY(*p))) for p in s] for s in segments]
        except QgsCsException:
            raise LookupFailure(422, "route_extent", "Use a route within the supported UTM frame.") from None
        bounds = None
        if country:
            bounds = conn.execute("""SELECT ST_XMin(g),ST_YMin(g),ST_XMax(g),ST_YMax(g)
                FROM (SELECT ST_Transform(coverage,%s) g FROM regions WHERE region_id=%s) a""",
                                  (srid, area)).fetchone()
        bbox, res = fit_extent(projected, style.page, sheet.frame, style.route, bounds)
        overview = country or res * style.page.dpi / .0254 >= 250_000
        if overview:
            sources.pop("contours", None)
        if overview and not country:
            sheet = Sheet(style, job["title"], credit_text, overview=True)
            bbox, res = fit_extent(projected, style.page, sheet.frame, style.route)
        covered, = conn.execute("""SELECT ST_Covers(coverage,ST_Transform(ST_Segmentize(
            ST_MakeEnvelope(%s,%s,%s,%s,%s),5000),4326)) FROM regions WHERE region_id=%s""",
                                (*bbox, srid, region.id)).fetchone()
        if not covered:
            warnings.append("partial_frame_coverage")
        root = settings.data_root / "global" / storage_key(region.id)
        if "dem" in required:
            for n in ("dem", "hillshade"):
                if n in required:
                    terrain_coverage(root / catalog[n].active.layers[0].file, bbox, warnings, srid)
        layers, keys = map_layers(conn, style, catalog, bbox, res, sheet.family, root, warnings, settings.map_feature_limit, srid, overview=overview, area=area)
    export(Path("map"), job["format"], sheet, crs, projected, bbox, res, layers, keys, overview=overview)
    return {"detail": "overview" if overview else "detailed", "crs": crs.authid(), "sources": sources, "warnings": list(dict.fromkeys(warnings)), "bbox": bbox, "frame": sheet.frame.toRect().getRect()}


def main():
    # Bound native allocations and temporary output in addition to the parent wall-clock timer.
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (64 << 20, 64 << 20))
    resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30))
    os.environ["GDAL_PAM_ENABLED"] = "NO"
    settings = Settings()
    QgsApplication.setPrefixPath("/usr", True)
    app = QgsApplication([], False)
    QgsNetworkAccessManager.instance().setNetworkAccessible(QNetworkAccessManager.NotAccessible)
    app.initQgis()
    try:
        try:
            result = render(settings)
        except LookupFailure as exc:
            result = {"status": exc.status, "error": exc.code, "message": str(exc)}
        except (SchemaError, ValidationError, psycopg.Error):
            result = {"status": 503, "error": "map_database_unavailable",
                      "message": "Check database connectivity, schema and published layers. Reduce the extent if a query timed out."}
        except Exception as exc:
            frame = traceback.extract_tb(exc.__traceback__)[-1]
            result = {"status": 503, "error": "renderer_failed", "message": "Check the renderer diagnostic in GIS logs.",
                      "diagnostic": f"{type(exc).__name__} in {frame.name} line {frame.lineno}"}
        Path("result.json").write_text(json.dumps(result))
    finally:
        app.exitQgis()


if __name__ == "__main__":
    main()
