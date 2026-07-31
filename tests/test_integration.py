"""End-to-end dry run against the bundled EAGLE PASSOS assets.

Skipped automatically if the vessel HTML / sample data aren't present (e.g. a
fresh clone before the first fetch), so the rest of the suite still runs.
"""
from datetime import date

import pytest

from geoforms import codegen
from geoforms.config import REPO_ROOT, load_settings, load_vessel

_HTML = REPO_ROOT / "forms" / "eagle_passos" / "GeoPerform-EAGLE PASSOS.html"
_DATA = REPO_ROOT / "data" / "eagle_passos"
_have_assets = _HTML.exists() and _DATA.exists() and any(_DATA.glob("*.csv"))

pytestmark = pytest.mark.skipif(not _have_assets, reason="EAGLE PASSOS assets not present")


def test_noon_dry_run_builds_valid_code():
    from geoforms.pipeline import run_report

    # NoonPort report — verified against the analyst Excel (23° 00.60' S).
    r = run_report("eagle_passos", "noon", "2025-12-02", do_fetch=False, dry_run=True)
    assert r.ok, r.message
    assert r.recipient == "forms@geoserves.com"
    assert "Noon Report" in r.subject
    obj = codegen.decrypt_form_object(r.code)
    assert obj["imo"] == "9858589"
    assert obj["vesselName"] == "EAGLE PASSOS"
    assert obj["location"] == "In Port"          # NoonPort -> In Port
    # Latitude/Longitude are RADIANS in the source; emitted as the HTML form's
    # DD MM' SS" (23° 00.60' == 23 00' 36").
    assert obj["latitude"] == "23 00' 36\" S"
    assert obj["longitude"] == "044 19' 12\" W"


def test_selection_missing_date_is_graceful():
    from geoforms.pipeline import run_report

    r = run_report("eagle_passos", "noon", "2000-01-01", do_fetch=False, dry_run=True)
    assert not r.ok
    assert "No data" in r.message
