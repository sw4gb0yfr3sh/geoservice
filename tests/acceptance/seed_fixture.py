"""Populate the release drill's new, private Compose project with invented geography."""
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from pytest import MonkeyPatch

from local_gis.cli import main
from local_gis.config import Settings
from local_gis.datasets import osm, terrain
from local_gis.datasets.publication import publish
from local_gis.db import connect
from tests.integration.test_maps import import_test_terrain, synthetic_town
from tests.integration.test_terrain import COMMAND

def publish_fixture(settings, component, source, build, **kwargs):
    # Exercise the print notices while making the invented inputs identifiable in exported inventories.
    if component in ("osm", "dem"):
        source = source.model_copy(update={
            "provider": f"Synthetic release fixture ({component})", "version": "invented-town-v1",
            "urls": [], "license": "Synthetic test data",
            "attribution": "Synthetic fixture. Example production credit: " + source.attribution,
        })
    return publish(settings, component, source, build, **kwargs)


if __name__ == "__main__":
    settings = Settings()
    with connect(settings) as conn:
        if settings.db_name != "release_fixture" or conn.execute("SELECT 1 FROM dataset_revisions LIMIT 1").fetchone():
            raise SystemExit("Use the new, empty release_fixture database created by the fixture quickstart.")
    with TemporaryDirectory() as work, MonkeyPatch.context() as patch:
        patch.setattr(osm, "publish", publish_fixture)
        patch.setattr(terrain, "publish", publish_fixture)
        folder = Path(work)
        pbf = folder / "town.osm.pbf"
        subprocess.run(["osmium", "cat", synthetic_town(folder), "-o", pbf], check=True)
        if main(COMMAND + ["osm", "--from-local", str(pbf)]):
            raise SystemExit("Synthetic OSM publication failed.")
        import_test_terrain(patch, folder)
