"""Measured page furniture in output pixels. One painter serves bitmap and vector devices."""

import math

from qgis.PyQt.QtCore import QMarginsF, QPointF, QRectF, QSize, QSizeF, Qt
from qgis.PyQt.QtGui import (
    QColor, QFont, QFontDatabase, QFontMetricsF, QImage, QLinearGradient, QPageSize, QPainter,
    QPainterPath, QPdfWriter, QPen, QPolygonF,
)
from qgis.PyQt.QtSvg import QSvgGenerator
from qgis.core import Qgis, QgsGeometry, QgsLabelBlockingRegion, QgsMapRendererCustomPainterJob, QgsMapSettings, QgsRectangle

from local_gis.db.crs import ground_resolution
from local_gis.enrichment.point import LookupFailure
from local_gis.maps.schema import Contours, Dot, Fill, Hillshade


def fit_extent(segments, page, frame, route, country_bounds=None):
    xs = [p[0] for s in segments for p in s]
    ys = [p[1] for s in segments for p in s]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    if not all(map(math.isfinite, (x0, x1, y0, y1))):
        raise LookupFailure(422, "route_extent", "The route has coordinates outside the selected projection.")
    if country_bounds is None and max(x1 - x0, y1 - y0) > 900000:
        raise LookupFailure(422, "route_extent", "Use a route spanning at most 900 km.")
    if country_bounds is not None:
        west, south, east, north = country_bounds
        x0, y0 = min(west, x0), min(south, y0)
        x1, y1 = max(east, x1), max(north, y1)
    width = max(x1 - x0, page.min_extent_m) + 2 * page.padding_m
    height = max(y1 - y0, page.min_extent_m) + 2 * page.padding_m
    stroke = route.width_mm + (2 * route.casing.edge_mm if route.casing.visible else 0)
    footprint = max([stroke] + [m.diameter_mm + route.width_mm for m in (route.start, route.end) if m.visible])
    inset = footprint * page.dpi / 25.4 + 2
    if inset >= min(frame.width(), frame.height()):
        raise LookupFailure(422, "layout_too_small", "Enlarge the page to fit the route markers.")
    res = max(width / (frame.width() - inset), height / (frame.height() - inset))
    if res * max(frame.width(), frame.height()) > 4_500_000:
        raise LookupFailure(422, "map_extent", "The fitted frame exceeds 4500 km. Use a route extent or a less elongated page.")
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return (cx - res * frame.width() / 2, cy - res * frame.height() / 2,
            cx + res * frame.width() / 2, cy + res * frame.height() / 2), res


def device_for(fmt, page, path):
    size = QSize(page.width_px, page.height_px)
    if fmt == "png":
        device = QImage(size, QImage.Format_ARGB32_Premultiplied)
        device.setDotsPerMeterX(round(page.dpi / .0254))
        device.setDotsPerMeterY(round(page.dpi / .0254))
    elif fmt == "svg":
        device = QSvgGenerator()
        device.setFileName(str(path))
        device.setSize(size)
        device.setViewBox(QRectF(0, 0, size.width(), size.height()))
        device.setResolution(page.dpi)
    else:
        device = QPdfWriter(str(path))
        device.setResolution(page.dpi)
        device.setPageSize(QPageSize(QSizeF(size.width() * 25.4 / page.dpi, size.height() * 25.4 / page.dpi),
                                     QPageSize.Millimeter, "Map", QPageSize.ExactMatch))
        device.setPageMargins(QMarginsF(0, 0, 0, 0))
    return device


class Sheet:
    def __init__(self, style, title, credits, *, overview=False):
        self.style = style
        self.title = title if style.layout.title.visible else ""
        p, layout = style.page, style.layout
        self.mm = p.dpi / 25.4
        self.margin = round(p.margin_mm * self.mm)
        self.width = p.width_px - 2 * self.margin
        families = QFontDatabase().families()
        self.family = layout.font if layout.font in families else "DejaVu Sans"
        if self.family not in families:
            raise LookupFailure(503, "font_unavailable", "Restore the local DejaVu fonts.")
        self.credit_lines = self.wrap(credits, layout.attribution.size_pt)
        self.footer_h = self.line_height(layout.attribution.size_pt) * len(self.credit_lines) + 2 * self.mm
        self.title_h = 0
        if self.title:
            metrics = QFontMetricsF(self.font(layout.title.size_pt, True))
            if metrics.horizontalAdvance(self.title) > self.width - 2 * self.mm:
                raise LookupFailure(422, "title_too_long", "Shorten the title or enlarge the page.")
            self.title_h = metrics.height() + 3 * self.mm
        # Reserve measured furniture bands so labels, keys and endpoints never cover one another.
        active = []
        for layer in style.layers:
            if overview and layer.id == "admin":
                active.append(("Country outline", layer.symbol))
            elif overview and layer.id in {"landcover", "buildings", "pois", "contours"}:
                continue
            elif layer.visible:
                if overview and layer.id == "water_lines":
                    active.append(("Coastline", layer.symbol))
                if isinstance(layer, Contours):
                    active.extend((t.title() + " contours", getattr(layer, t)) for t in ("minor", "major")
                                  if getattr(layer, t).visible)
                else:
                    active.append((layer.id.replace("_", " ").title(), getattr(layer, "symbol", None)))
        self.legend_width = self.width * (.52 if self.shares_band(layout.legend) else 1)
        self.legend_lines = self.legend_rows([("Route", style.route)] + active)
        line = self.line_height(layout.furniture_size_pt)
        self.bands = {side: 0. for side in ("top", "bottom")}
        for obj, height in ((layout.legend, len(self.legend_lines) * line + 2 * self.mm),
                            (layout.north_arrow, line + 3 * self.mm), (layout.scale_bar, line + 4 * self.mm)):
            if obj.visible:
                side = obj.corner.split("_")[0]
                self.bands[side] = max(self.bands[side], height)
        y = math.ceil(self.margin + self.title_h + self.bands["top"])
        bottom = math.floor(p.height_px - self.margin - self.footer_h - self.bands["bottom"])
        if bottom - y < 30 * self.mm:
            raise LookupFailure(422, "layout_too_small", "Enlarge the page or reduce furniture sizes.")
        self.frame = QRectF(self.margin, y, self.width, bottom - y)

    def shares_band(self, obj):
        return any(x.visible and x.corner.split("_")[0] == obj.corner.split("_")[0]
                   for x in (self.style.layout.north_arrow, self.style.layout.scale_bar))

    def font(self, points, bold=False):
        font = QFont(self.family)
        font.setPixelSize(max(1, round(points * self.style.page.dpi / 72)))
        font.setBold(bold)
        return font

    def line_height(self, points):
        return math.ceil(QFontMetricsF(self.font(points)).height() + self.mm * .4)

    def wrap(self, text, size):
        metrics = QFontMetricsF(self.font(size))
        lines = []
        line = ""
        for word in text.split():
            if metrics.horizontalAdvance(word) > self.width - 2 * self.mm:
                raise LookupFailure(422, "layout_too_small", "Enlarge the page to fit the source credits.")
            buf = (line + " " + word).strip()
            if metrics.horizontalAdvance(buf) > self.width - 2 * self.mm:
                lines.append(line)
                line = word
            else:
                line = buf
        return lines + [line]

    def legend_rows(self, keys):
        metrics = QFontMetricsF(self.font(self.style.layout.furniture_size_pt))
        rows, row, width = [], [], self.mm
        for label, symbol in keys:
            size = 9 * self.mm + metrics.horizontalAdvance(label)
            if self.style.layout.legend.visible and size + self.mm > self.legend_width:
                raise LookupFailure(422, "layout_too_small", "Enlarge the page or reduce the legend font.")
            if row and width + size > self.legend_width:
                rows.append(row)
                row, width = [], self.mm
            row.append((label, symbol, size))
            width += size
        return rows + [row]

    def furniture(self, painter, keys, res):
        l, mm, frame = self.style.layout, self.mm, self.frame
        ink, panel = QColor(l.ink), QColor(l.panel)
        painter.setPen(ink)
        if self.title:
            painter.setFont(self.font(l.title.size_pt, True))
            align = {"left": Qt.AlignLeft, "center": Qt.AlignHCenter, "right": Qt.AlignRight}[l.title.align]
            painter.drawText(QRectF(self.margin, self.margin, self.width, self.title_h),
                             align | Qt.AlignVCenter, self.title)
        footer = QRectF(self.margin, self.style.page.height_px - self.margin - self.footer_h, self.width, self.footer_h)
        painter.fillRect(footer, QColor(l.attribution.background))
        painter.setPen(QColor(l.attribution.color))
        painter.setFont(self.font(l.attribution.size_pt))
        h = self.line_height(l.attribution.size_pt)
        align = Qt.AlignLeft if l.attribution.align == "left" else Qt.AlignRight
        for i, line in enumerate(self.credit_lines):
            painter.drawText(QRectF(footer.x() + mm, footer.y() + mm + i * h, self.width - 2 * mm, h),
                             align | Qt.AlignVCenter, line)
        painter.setFont(self.font(l.furniture_size_pt))
        h = self.line_height(l.furniture_size_pt)

        def box(item, w, height):
            x = frame.left() if item.corner.endswith("left") else frame.right() - w
            y = frame.top() - height if item.corner.startswith("top") else frame.bottom()
            rect = QRectF(x, y, w, height)
            painter.fillRect(rect, panel)
            painter.setPen(ink)
            return rect

        if l.legend.visible:
            rows = self.legend_rows([("Route", self.style.route)] + keys)
            r = box(l.legend, self.legend_width, h * len(rows) + 2 * mm)
            for i, row in enumerate(rows):
                x, y = r.left() + mm, r.top() + mm + i * h
                for name, pen, width in row:
                    swatch = QRectF(x, y + h / 2 - mm, 5 * mm, 2 * mm)
                    if pen is None:  # illumination key: neutral gradient represented by the panel and ink
                        gradient = QLinearGradient(swatch.topLeft(), swatch.topRight())
                        gradient.setColorAt(0, ink)
                        gradient.setColorAt(1, panel)
                        painter.fillRect(swatch, gradient)
                    elif isinstance(pen, Fill):
                        painter.setPen(QPen(QColor(pen.stroke), pen.width_mm * mm))
                        painter.setBrush(QColor(pen.fill))
                        if isinstance(pen, Dot):
                            painter.drawEllipse(swatch.center(), mm, mm)
                        else:
                            painter.drawRect(swatch)
                    else:
                        painter.setPen(QPen(QColor(pen.stroke), pen.width_mm * mm,
                                            Qt.DashLine if getattr(pen, "pattern", None) == "dash" else Qt.SolidLine))
                        painter.drawLine(round(swatch.left()), round(swatch.center().y()),
                                         round(swatch.right()), round(swatch.center().y()))
                    painter.setPen(ink)
                    painter.drawText(QRectF(x + 6 * mm, y, width - 6 * mm, h), Qt.AlignLeft|Qt.AlignVCenter, name)
                    x += width
        if l.north_arrow.visible:
            r = box(l.north_arrow, 14 * mm, h + 3 * mm)
            c = r.center()
            painter.setBrush(ink)
            painter.drawPolygon(QPolygonF([QPointF(c.x() - 4 * mm, c.y() + 2 * mm), QPointF(c.x() - 2 * mm, c.y() - 3 * mm),
                                           QPointF(c.x(), c.y() + 2 * mm)]))
            painter.drawText(r.adjusted(6 * mm, 0, 0, 0), Qt.AlignCenter, "N")
        if l.scale_bar.visible:
            target = min(self.width * .28, 42 * mm) * res
            power = 10**math.floor(math.log10(target))
            length = max(i * power for i in (1, 2, 5) if i * power <= target)
            w = length / res
            label = f"{length / 1000:g} km" if length >= 1000 else f"{length:g} m"
            r = box(l.scale_bar, max(w, QFontMetricsF(painter.font()).horizontalAdvance(label)) + 4 * mm, h + 4 * mm)
            painter.drawText(r.adjusted(0, 0, 0, -3 * mm), Qt.AlignCenter, label)
            bar = QRectF(r.center().x() - w / 2, r.bottom() - 3 * mm, w, 1.5 * mm)
            painter.setBrush(panel)
            painter.setPen(QPen(ink, .2 * mm))
            painter.drawRect(bar)
            painter.fillRect(QRectF(bar.x(), bar.y(), w / 2, bar.height()), ink)


def paint_route(painter, segments, style, bbox, frame, res, mm):
    def xy(p):
        return QPointF(frame.left() + (p[0] - bbox[0]) / res, frame.top() + (bbox[3] - p[1]) / res)
    route = style.route
    path = QPainterPath()
    dots = []
    for segment in segments:
        path.moveTo(xy(segment[0]))
        if all(p == segment[0] for p in segment):
            dots.append(xy(segment[0]))
        for point in segment[1:]:
            path.lineTo(xy(point))
    painter.save()
    painter.setBrush(Qt.NoBrush)
    def stroke(color, width, pattern):
        painter.setPen(QPen(QColor(color), width * mm, pattern, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(path)
        for dot in dots:
            painter.drawPoint(dot)
    if route.casing.visible:
        stroke(route.casing.color, route.width_mm + 2 * route.casing.edge_mm, Qt.SolidLine)
    stroke(route.stroke, route.width_mm, Qt.DashLine if route.pattern == "dash" else Qt.SolidLine)
    for marker, point, circle in [(route.start, segments[0][0], True), (route.end, segments[-1][-1], False)]:
        if marker.visible:
            radius = marker.diameter_mm * mm / 2
            pt = xy(point)
            painter.setBrush(QColor(marker.color))
            painter.setPen(QPen(QColor(route.stroke), min(route.width_mm, .4) * mm))
            if circle:
                painter.drawEllipse(pt, radius, radius)
            else:
                painter.drawRect(QRectF(pt.x() - radius, pt.y() - radius, 2 * radius, 2 * radius))
    painter.restore()


def export(path, fmt, sheet, crs, segments, bbox, res, layers, keys, *, overview=False):
    style = sheet.style
    page, frame = style.page, sheet.frame
    device = device_for(fmt, page, path)
    painter = QPainter(device)
    if not painter.isActive():
        raise LookupFailure(503, "export_failed", "Check temporary storage and Qt output support.")
    try:
        ground = QColor(page.background)
        painter.fillRect(QRectF(0, 0, page.width_px, page.height_px), ground)
        painter.setRenderHint(QPainter.Antialiasing)
        settings = QgsMapSettings()
        settings.setDestinationCrs(crs)
        settings.setExtent(QgsRectangle(*bbox))
        settings.setOutputSize(frame.size().toSize())
        settings.setOutputDpi(page.dpi)
        settings.setBackgroundColor(ground)
        settings.setLayers(list(reversed(layers)))
        settings.setFlag(Qgis.MapSettingsFlag.Antialiasing)
        settings.setFlag(Qgis.MapSettingsFlag.ForceVectorOutput, fmt != "png")
        placement = settings.labelingEngineSettings()
        placement.setFlag(Qgis.LabelingFlag.UsePartialCandidates, False)
        settings.setLabelingEngineSettings(placement)
        if overview:
            # Leave space for route endpoints, which the painter adds after PAL places labels.
            blocks = []
            for marker, (x, y) in ((style.route.start, segments[0][0]), (style.route.end, segments[-1][-1])):
                width = max(style.route.width_mm, marker.diameter_mm if marker.visible else 0)
                radius = (width / 2 + .75) * sheet.mm * res
                rect = QgsRectangle(x - radius, y - radius, x + radius, y + radius)
                blocks.append(QgsLabelBlockingRegion(QgsGeometry.fromRect(rect)))
            settings.setLabelBlockingRegions(blocks)
        settings.setTextRenderFormat(Qgis.TextRenderFormat.AlwaysText)
        painter.save()
        painter.translate(frame.topLeft())
        painter.setClipRect(QRectF(0, 0, frame.width(), frame.height()))
        job = QgsMapRendererCustomPainterJob(settings, painter)
        job.renderSynchronously()
        painter.restore()
        if job.errors():
            raise LookupFailure(503, "layer_failed", "Check active map layers and local raster integrity.")
        # SVG devices can ignore painter clip paths. Keep off-frame basemap strokes out of the furniture.
        for rect in (QRectF(0, 0, page.width_px, frame.top()),
                     QRectF(0, frame.bottom(), page.width_px, page.height_px - frame.bottom()),
                     QRectF(0, frame.top(), frame.left(), frame.height()),
                     QRectF(frame.right(), frame.top(), page.width_px - frame.right(), frame.height())):
            painter.fillRect(rect, ground)
        if style.route.opacity == 1:
            paint_route(painter, segments, style, bbox, frame, res, sheet.mm)
        else:
            # Composite once so translucent casing and markers do not double-darken at joins.
            overlay = QImage(page.width_px, page.height_px, QImage.Format_ARGB32_Premultiplied)
            overlay.fill(Qt.transparent)
            overlay_painter = QPainter(overlay)
            try:
                overlay_painter.setRenderHint(QPainter.Antialiasing)
                paint_route(overlay_painter, segments, style, bbox, frame, res, sheet.mm)
            finally:
                overlay_painter.end()
            painter.save()
            painter.setOpacity(style.route.opacity)
            painter.drawImage(0, 0, overlay)
            painter.restore()
        sheet.furniture(painter, keys, ground_resolution(crs.postgisSrid(), bbox, res))
    finally:
        painter.end()
    if fmt == "png" and not device.save(str(path), "PNG"):
        raise LookupFailure(503, "export_failed", "Check space for temporary map exports.")
