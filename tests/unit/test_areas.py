import pytest
from pydantic import ValidationError

from local_gis.datasets.areas import AreaConfig, LEGACY_MAINLAND, MAINLAND, canonical_id, configured, policy_for


def test_shipped_country_definitions():
    areas = configured()
    assert {a.iso2 for a in areas.values()} == set("PT CZ NO SI HR BA RS ME XK MK AL BG RO GR".split())
    assert canonical_id(LEGACY_MAINLAND) == MAINLAND
    assert policy_for(MAINLAND) == areas["europe/pt"]
    assert policy_for("europe/cz").admin_levels["8"] == "municipality"
    assert policy_for("europe/fr").admin_levels == {"2": "country"}
    assert policy_for("europe/fr").default_languages == []
    assert canonical_id("europe/xk") == "europe/xk"


@pytest.mark.parametrize("value", ["Europe/CZ", "europe/zz", "europe/pt/../x", "europe/pt/", "europe/cz/a/b"])
def test_invalid_area(value):
    with pytest.raises(ValueError):
        canonical_id(value)


@pytest.mark.parametrize("changes", [
    {"iso2":"CZ"}, {"admin_levels":{"2":"country","12":"district"}},
    {"admin_levels":{"2":"country","6":"district","7":"district"}},
    {"sample_places":[{"name":"bad","lat":91,"lon":0}]}, {"default_languages":[]},
    {"geofabrik_id":"../new"}, {"unknown":True},
])
def test_bad_definition(changes):
    fields = configured()["europe/pt"].model_dump()
    with pytest.raises(ValidationError):
        AreaConfig.model_validate(fields | changes)
