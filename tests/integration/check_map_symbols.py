"""Probe native QGIS symbol and label configuration in a separate process."""
from qgis.core import Qgis, QgsApplication
from qgis.PyQt.QtGui import QColor

from local_gis.config import Settings
from local_gis.datasets.catalog import inventory
from local_gis.db import connect
from local_gis.maps.layers import vector_layer
from local_gis.maps.styles import load_style


def verify():
    style = load_style("street")
    style.label_theme.field = "name:en"
    style.label_theme.allow_overlap = True
    specs = {layer.id: layer for layer in style.layers}
    settings = Settings()
    with connect(settings) as conn:
        region, = inventory(conn, settings.data_root).regions
        sets = {d.component:d.active for d in region.datasets}
        tables = {l.name:l.table for l in sets["osm"].layers}
        bbox, = conn.execute("""SELECT ARRAY[ST_XMin(g),ST_YMin(g),ST_XMax(g),ST_YMax(g)] FROM
            (SELECT ST_Transform(ST_MakeEnvelope(-9.155,38.715,-9.13,38.735,4326),32629) g) m""").fetchone()

        def layer(spec, table, scale=1000, tier=None):
            return vector_layer(conn, table, spec, bbox, .2, 10000, style, style.layout.font, scale, tier,
                                srid=32629, source_srid=3035 if tier else 4326)[0]

        roads = layer(specs["roads"], tables["roads"])
        cats = {c.value():c.symbol().clone() for c in roads.renderer().categories()}
        assert cats["primary"].width() == specs["roads"].classes["primary"].width_mm
        assert cats["primary"].color() == QColor(specs["roads"].classes["primary"].stroke)
        pal = roads.labeling().settings()
        fmt = pal.format()
        assert pal.priority == specs["roads"].priority
        assert fmt.font().family() == style.layout.font and fmt.size() == style.label_theme.size_pt
        assert fmt.color() == QColor(style.label_theme.color)
        assert fmt.buffer().size() == style.label_theme.halo_mm
        assert fmt.buffer().color() == QColor(style.label_theme.halo_color)
        assert pal.placementSettings().overlapHandling() == Qgis.LabelOverlapHandling.AllowOverlapIfRequired
        assert not layer(specs["roads"], tables["roads"], scale=1e6).labelsEnabled()
        places = layer(specs["places"], tables["places"])
        assert "Lisbon" in [f["caption"] for f in places.getFeatures()]
        city = next(c for c in places.renderer().categories() if c.value() == "city")
        assert city.symbol().size() == specs["places"].classes["city"].diameter_mm
        buildings = layer(specs["buildings"], tables["buildings"])
        assert abs(buildings.opacity() - specs["buildings"].opacity) < 1e-6
        # Keep the owning symbol alive when inspecting its child through SIP.
        base_category = buildings.renderer().categories()[-1]
        base = base_category.symbol()
        assert base.symbolLayer(0).fillColor() == QColor(specs["buildings"].symbol.fill)
        assert base.symbolLayer(0).strokeWidth() == specs["buildings"].symbol.width_mm
        contours = specs["contours"]
        for interval in (20, 40):
            contours.interval_m = interval
            contours.major_interval_m = interval * 5
            for tier in ("minor", "major"):
                contour = layer(contours, sets["contours"].layers[0].table, tier=tier)
                heights = [int(f["caption"][:-2]) for f in contour.getFeatures()]
                assert heights and all(h % interval == 0 for h in heights)
                assert all((h % (interval * 5) == 0) == (tier == "major") for h in heights)
                pen = getattr(contours, tier)
                assert contour.renderer().symbol().color() == QColor(pen.stroke)
                assert contour.renderer().symbol().width() == pen.width_mm
                assert contour.labelsEnabled() == pen.labels
                if pen.labels:
                    assert contour.labeling().settings().repeatDistance == pen.repeat_mm


if __name__ == "__main__":
    QgsApplication.setPrefixPath("/usr", True)
    app = QgsApplication([], False)
    app.initQgis()
    verify()
    app.exitQgis()
