"""The fetch must never save (and the pipeline must never use) another ship's
rows. 2026-09-30: a swallowed probe error saved EAGLE PASSOS's logabstractentries
with no ShipId filter (79 ships) and 64 other ships' reports were sent as PASSOS."""
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

import geoforms.fetch as F
from geoforms.datastore import Datastore
from geoforms.pipeline import _assert_single_vessel

SCHEMA = json.dumps({"fields": [{"name": "Id", "type": "long"},
                                {"name": "ShipId", "type": "long"},
                                {"name": "ReportingTime", "type": "timestamp"}]})
FLEET = pd.DataFrame({"Id": [1, 2, 3, 4], "ShipId": [121, 7, 121, 132],
                      "ReportingTime": ["2026-09-10 10:00:00+00:00"] * 4})


class _Client:
    def __init__(self, profile):
        pass

    def list_shares(self):
        return [SimpleNamespace(name="share")]

    def list_schemas(self, share):
        return [SimpleNamespace(name="deltashare_prod")]

    def list_tables(self, schema):
        return [SimpleNamespace(name="silver_slog_logabstractentries")]


def _settings(tmp_path):
    return SimpleNamespace(
        fetch={"lookback_days": 30, "ship_id_column": "ShipId", "archive": False,
               "date_columns": {"silver_slog_logabstractentries": ["ReportingTime", "timestamp"]}},
        path=lambda key: tmp_path)


def _vessel(tmp_path):
    profile = tmp_path / "profile.json"
    profile.write_text("{}")
    return SimpleNamespace(key="eagle_passos", ship_id=121, delta_sharing_profile=profile)


@pytest.fixture
def share(monkeypatch):
    calls = {"predicates": []}
    monkeypatch.setattr(F.delta_sharing, "SharingClient", _Client)
    monkeypatch.setattr(F.delta_sharing, "get_table_metadata",
                        lambda url, use_delta_format=True: SimpleNamespace(schema_string=SCHEMA))

    def load(url, jsonPredicateHints=None, **kw):
        calls["predicates"].append(jsonPredicateHints)
        return FLEET.copy()
    monkeypatch.setattr(F.delta_sharing, "load_as_pandas", load)
    return calls


def test_saves_only_this_vessel_and_pushes_the_ship_filter(tmp_path, share):
    from datetime import date
    out = F.fetch_vessel_data(_vessel(tmp_path), _settings(tmp_path), end=date(2026, 9, 30),
                              fresh=True, quiet=True)
    df = pd.read_csv(out["silver_slog_logabstractentries"])
    assert set(df.ShipId) == {121} and len(df) == 2
    # one download per table (no whole-table probe), with the ShipId predicate sent
    assert len(share["predicates"]) == 1
    assert '"ShipId"' in share["predicates"][0] and '"121"' in share["predicates"][0]


def test_schema_failure_stops_the_vessel(tmp_path, share, monkeypatch):
    def boom(url, use_delta_format=True):
        raise TimeoutError("proxy timeout")
    monkeypatch.setattr(F.delta_sharing, "get_table_metadata", boom)
    with pytest.raises(F.FetchError, match="schema"):
        F.fetch_vessel_data(_vessel(tmp_path), _settings(tmp_path), fresh=True, quiet=True)
    assert not list(tmp_path.glob("*.csv"))            # nothing unfiltered written


def test_download_failure_stops_the_vessel(tmp_path, share, monkeypatch):
    def boom(url, **kw):
        raise ConnectionError("reset")
    monkeypatch.setattr(F.delta_sharing, "load_as_pandas", boom)
    with pytest.raises(F.FetchError, match="download"):
        F.fetch_vessel_data(_vessel(tmp_path), _settings(tmp_path), fresh=True, quiet=True)


def test_table_without_shipid_is_refused(tmp_path, share, monkeypatch):
    no_ship = json.dumps({"fields": [{"name": "Id", "type": "long"}]})
    monkeypatch.setattr(F.delta_sharing, "get_table_metadata",
                        lambda url, use_delta_format=True: SimpleNamespace(schema_string=no_ship))
    with pytest.raises(F.FetchError, match="no 'ShipId'"):
        F.fetch_vessel_data(_vessel(tmp_path), _settings(tmp_path), fresh=True, quiet=True)


def test_only_ship_handles_float_and_string_ids():
    df = pd.DataFrame({"ShipId": ["121", "121.0", " 121 ", "7", None]})
    assert list(F._only_ship(df, "ShipId", [121]).ShipId) == ["121", "121", "121"]


def test_pipeline_refuses_a_mixed_data_folder(tmp_path):
    FLEET.to_csv(Path(tmp_path) / "deltashare_prod.silver_slog_logabstractentries.csv", index=False)
    store = Datastore.load(tmp_path)
    with pytest.raises(RuntimeError, match="other ShipIds"):
        _assert_single_vessel(store, SimpleNamespace(key="eagle_passos", ship_id=121))
    FLEET[FLEET.ShipId == 121].to_csv(
        Path(tmp_path) / "deltashare_prod.silver_slog_logabstractentries.csv", index=False)
    _assert_single_vessel(Datastore.load(tmp_path), SimpleNamespace(key="eagle_passos", ship_id=121))


# ---- fleet fetch: one download per table, split per vessel, all-or-nothing ---- #
class _Client2(_Client):
    def list_tables(self, schema):
        return [SimpleNamespace(name="silver_slog_logabstractentries"),
                SimpleNamespace(name="silver_slog_eventreports")]


def _fleet_settings(tmp_path):
    s = _settings(tmp_path)
    s.fetch["date_columns"]["silver_slog_eventreports"] = ["ReportingTime", "timestamp"]
    return s


def _fleet(tmp_path):
    profile = tmp_path / "profile.json"
    profile.write_text("{}")
    return [SimpleNamespace(key="eagle_passos", ship_id=121, delta_sharing_profile=profile),
            SimpleNamespace(key="eagle_paraiso", ship_id=132, delta_sharing_profile=profile)]


def test_fleet_fetch_downloads_each_table_once_and_splits(tmp_path, share, monkeypatch):
    from datetime import date
    monkeypatch.setattr(F.delta_sharing, "SharingClient", _Client2)
    out = F.fetch_fleet_data(_fleet(tmp_path), _fleet_settings(tmp_path), end=date(2026, 9, 30),
                             fresh=True, quiet=True)
    assert len(share["predicates"]) == 2                  # 2 tables, not 2 x 2 vessels
    assert '"121"' in share["predicates"][0] and '"132"' in share["predicates"][0]
    for key, sid, n in (("eagle_passos", 121, 2), ("eagle_paraiso", 132, 1)):
        for t in ("silver_slog_logabstractentries", "silver_slog_eventreports"):
            df = pd.read_csv(out[key][t])
            assert set(df.ShipId) == {sid} and len(df) == n
    assert not list(tmp_path.glob("_staging_fetch_*"))    # staging cleaned up


def test_fleet_fetch_failure_leaves_every_folder_untouched(tmp_path, share, monkeypatch):
    monkeypatch.setattr(F.delta_sharing, "SharingClient", _Client2)
    old = tmp_path / "eagle_paraiso" / "deltashare_prod.silver_slog_logabstractentries.csv"
    old.parent.mkdir()
    old.write_text("Id,ShipId\n99,132\n")

    def load(url, jsonPredicateHints=None, **kw):
        if url.endswith("eventreports"):
            raise ConnectionError("reset")                  # 2nd table fails
        return FLEET.copy()
    monkeypatch.setattr(F.delta_sharing, "load_as_pandas", load)
    with pytest.raises(F.FetchError, match="eventreports"):
        F.fetch_fleet_data(_fleet(tmp_path), _fleet_settings(tmp_path), fresh=True, quiet=True)
    assert old.read_text() == "Id,ShipId\n99,132\n"        # not overwritten
    assert not (tmp_path / "eagle_passos").exists()        # nothing half-written
    assert not list(tmp_path.glob("_staging_fetch_*"))


def test_full_export_table_has_no_date_window_but_is_still_split_by_ship(tmp_path, share, monkeypatch):
    """voyages is a full export (a LastChangedOn window would drop voyage rows not
    re-saved recently) - but each vessel's folder must still hold only its rows."""
    from datetime import date

    class _Voyages(_Client):
        def list_tables(self, schema):
            return [SimpleNamespace(name="silver_slog_voyages")]
    monkeypatch.setattr(F.delta_sharing, "SharingClient", _Voyages)
    old = FLEET.assign(ReportingTime="2024-01-01 00:00:00+00:00")     # far outside the window
    monkeypatch.setattr(F.delta_sharing, "load_as_pandas",
                        lambda url, jsonPredicateHints=None, **kw:
                        share["predicates"].append(jsonPredicateHints) or old.copy())
    s = _settings(tmp_path)
    s.fetch["date_columns"]["silver_slog_voyages"] = ["ReportingTime", "timestamp"]   # even if left in
    s.fetch["full_export_tables"] = ["silver_slog_voyages"]
    out = F.fetch_fleet_data(_fleet(tmp_path), s, end=date(2026, 9, 30), fresh=True, quiet=True)
    assert "ReportingTime" not in share["predicates"][0]                # no date filter
    assert '"121"' in share["predicates"][0] and '"132"' in share["predicates"][0]
    for key, sid, n in (("eagle_passos", 121, 2), ("eagle_paraiso", 132, 1)):
        df = pd.read_csv(out[key]["silver_slog_voyages"])
        assert set(df.ShipId) == {sid} and len(df) == n


def test_poll_window_is_shared_by_all_vessels():
    from datetime import date
    from geoforms.pipeline import poll_fetch_window
    s = SimpleNamespace(completeness={"hold_days": 21})
    assert poll_fetch_window(s, None, None, date(2026, 9, 30)) == (date(2026, 9, 2), date(2026, 9, 30))
    assert poll_fetch_window(s, "2025-12-01", "2025-12-31", date(2026, 9, 30)) == \
        (date(2025, 11, 10), date(2026, 1, 21))
