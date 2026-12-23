"""Decode the three real exports and compare the ink bounding boxes of the PAL labels."""
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal
from PIL import Image
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QFont, QGuiApplication, QImage, QPainter, QRawFont
from qgis.PyQt.QtSvg import QSvgRenderer


def label_boxes(rgb):
    ink = (rgb[:, :, 0] > 170) & (rgb[:, :, 1] < 80) & (rgb[:, :, 2] > 175)
    ys = np.where(ink.any(axis=1))[0]
    groups = np.split(ys, np.where(np.diff(ys) > 8)[0] + 1)
    result = []
    for group in groups:
        rows, cols = np.where(ink[group.min():group.max() + 1])
        assert len(cols) > 80
        result.append((cols.min(), group.min(), cols.max(), group.max()))
    return np.array(result)


def verify(directory):
    for family in ("DejaVu Sans", "DejaVu Serif", "DejaVu Sans Mono"):
        raw = QRawFont.fromFont(QFont(family, 16))
        assert raw.familyName() == family
        glyphs = raw.glyphIndexesForString("ΑθήναЖабљакČeský")
        assert all(glyphs) and all(not raw.pathForGlyph(g).isEmpty() for g in glyphs)
    png = np.asarray(Image.open(directory / "labels.png").convert("RGB"))
    svg = QSvgRenderer(str(directory / "labels.svg"))
    canvas = QImage(png.shape[1], png.shape[0], QImage.Format_RGB32)
    canvas.fill(Qt.white)
    painter = QPainter(canvas)
    svg.render(painter)
    painter.end()
    assert canvas.save(str(directory / "decoded.png"))
    with gdal.ExceptionMgr(), gdal.OpenEx(str(directory / "labels.pdf"), open_options=["DPI=120"]) as pdf:
        rgb = pdf.ReadAsArray()[:3].transpose(1, 2, 0)
    reference = label_boxes(png)
    # Lisboa, the native city label, appears in addition to the three multilingual rows.
    assert len(reference) >= 3
    for decoded in (rgb, np.asarray(Image.open(directory / "decoded.png").convert("RGB"))):
        boxes = label_boxes(decoded)
        assert boxes.shape == reference.shape, (reference, boxes)
        assert np.max(np.abs(boxes - reference)) < 22, (reference, boxes)


if __name__ == "__main__":
    app = QGuiApplication([])
    verify(Path(sys.argv[1]))
