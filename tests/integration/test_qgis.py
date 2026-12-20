import json
import subprocess
import sys

import pytest


@pytest.mark.integration
def test_offscreen_process():
    result = subprocess.run(
        [sys.executable, "-m", "local_gis.qgis_smoke"],
        timeout=30, check=True, stdout=subprocess.PIPE, text=True,
    )
    versions = json.loads(result.stdout)
    assert versions["platform"] == "offscreen"
    assert {"postgres", "ogr", "gdal"} <= set(versions["providers"])
