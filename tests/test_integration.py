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


def _a_noon_date():
    """Pick a NoonPort/NoonSea date that exists in whatever data is loaded."""
    from geoforms.datastore import Datastore
    s = load_settings()
    store = Datastore.load(s.path("data_dir") / "eagle_passos")
    for r in sorted(store.rows("logabstractentries"), key=lambda x: x.get("LocalTime", ""), reverse=True):
        if r.get("EventType") in ("NoonPort", "NoonSea", "NoonRiver", "NoonStoppage"):
            return r["LocalTime"][:10], r["EventType"]
    return None, None


def test_noon_dry_run_builds_valid_code():
    from geoforms.pipeline import run_report

    d, et = _a_noon_date()
    if d is None:
        pytest.skip("no noon report in the current data")
    r = run_report("eagle_passos", "noon", d, do_fetch=False, dry_run=True)
    assert r.ok, r.message
    assert r.recipient == "forms@geoserves.com"
    assert "Noon Report" in r.subject
    obj = codegen.decrypt_form_object(r.code)          # code must round-trip
    assert obj["imo"] == "9858589"
    assert obj["vesselName"] == "EAGLE PASSOS"
    assert obj["location"] in ("In Port", "At Sea")
    # Latitude is emitted in the HTML form's DD MM' SS" N/S format.
    assert obj["latitude"].endswith(("N", "S")) and "'" in obj["latitude"]


def test_selection_missing_date_is_graceful():
    from geoforms.pipeline import run_report

    r = run_report("eagle_passos", "noon", "2000-01-01", do_fetch=False, dry_run=True)
    assert not r.ok
    assert "No data" in r.message
