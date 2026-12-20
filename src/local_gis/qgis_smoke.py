"""Check native bindings in a short-lived process, never in the API worker."""

import json
import platform

from osgeo import gdal
from qgis.core import Qgis, QgsApplication, QgsProviderRegistry
from qgis.PyQt.QtCore import PYQT_VERSION_STR, qVersion


def main() -> None:
    QgsApplication.setPrefixPath("/usr", True)
    app = QgsApplication([], False)
    app.initQgis()
    try:
        providers = QgsProviderRegistry.instance().providerList()
        missing = {"gdal", "ogr", "postgres"} - set(providers)
        if missing or not gdal.GetDriverByName("GTiff") or app.platformName() != "offscreen":
            raise RuntimeError(f"Check Qt platform and GDAL drivers. Missing providers {missing}")
        print(json.dumps({
            "python": platform.python_version(),
            "qgis": Qgis.QGIS_VERSION,
            "qt": qVersion(),
            "pyqt": PYQT_VERSION_STR,
            "gdal": gdal.VersionInfo("RELEASE_NAME"),
            "platform": app.platformName(),
            "providers": providers,
        }))
    finally:
        app.exitQgis()


if __name__ == "__main__":
    main()
