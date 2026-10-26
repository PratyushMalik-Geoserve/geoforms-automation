"""Ports must be in the ports master (else the form is HELD), and steaming /
main-engine hours are the window sum of SeaPassageTime."""
import json
from types import SimpleNamespace

from geoforms.aggregate import aggregate_report
from geoforms.ports import PortResolver


def _resolver(tmp_path, cache):
    p = tmp_path / "ports_cache.json"
    p.write_text(json.dumps(cache), encoding="utf-8")
    return PortResolver(cache_path=p)


MASTER = {"BRSSO": "SAO SEBASTIAO", "BRPSA": "FPSO P-76", "NLRTM": "ROTTERDAM"}


def test_unlocode_in_master_gives_the_master_name(tmp_path):
    r = _resolver(tmp_path, MASTER)
    assert r.match("brsso", "Sao Sebastiao (Port)") == ("SAO SEBASTIAO", "")


def test_name_matches_exactly_after_upper_casing(tmp_path):
    r = _resolver(tmp_path, MASTER)
    assert r.match(None, "Sao Sebastiao") == ("SAO SEBASTIAO", "")
    assert r.match("XXUNK", "rotterdam") == ("ROTTERDAM", "")


def test_name_match_is_exact_no_accent_space_or_suffix_tolerance(tmp_path):
    r = _resolver(tmp_path, MASTER)
    for near in ("São Sebastião", "SAO  SEBASTIAO", "FPSO P-76 (FPSO)", "Rotterdam Port"):
        name, why = r.match(None, near)
        assert name is None and "not in the ports master" in why, near


def test_commas_are_removed_before_the_name_match(tmp_path):
    r = _resolver(tmp_path, {**MASTER, "BRXXX": "FPSO PIONEIRO DE LIBRA"})
    assert r.match(None, "FPSO, Pioneiro de Libra") == ("FPSO PIONEIRO DE LIBRA", "")
    assert r.match("FPSO ,PIONEIRO DE LIBRA", None) == ("FPSO PIONEIRO DE LIBRA", "")  # code field
    assert r.match(None, "FPSO, FPSO PIONEIRO DE LIBRA")[0] is None         # only commas go


def test_name_carried_in_the_code_field(tmp_path):
    r = _resolver(tmp_path, MASTER)
    # the source sometimes puts a location NAME in its code fields
    assert r.match("fpso p-76", None) == ("FPSO P-76", "")


def test_master_name_is_sent_in_upper_case(tmp_path):
    r = _resolver(tmp_path, {"ESLKN": "LA CORUNA (Gran Canaria)"})
    assert r.match("ESLKN", None) == ("LA CORUNA (GRAN CANARIA)", "")
    assert r.match(None, "la coruna (gran canaria)") == ("LA CORUNA (GRAN CANARIA)", "")


def test_unknown_port_is_held_with_a_reason(tmp_path):
    r = _resolver(tmp_path, MASTER)
    name, why = r.match("BRP75", "Petrobras 75 FPSO")
    assert name is None and "BRP75" in why and "PETROBRAS 75 FPSO" in why and "--fetch-ports" in why
    name, why = r.match("FPSO P-77 (FPSO)", None)
    assert name is None and "not in the ports master" in why


def test_no_port_information_is_held(tmp_path):
    r = _resolver(tmp_path, MASTER)
    assert r.match("", None) == (None, "no port UNLOCODE or name in the source data")


def _row(et, lt, rid, sea_s=None, dur_s=3600):
    return {"Id": rid, "EventType": et, "SortNumber": "1",
            "LocalTime": f"{lt}:00+00:00", "UniversalTimeCoordinated": f"{lt}:00+00:00",
            "DurationSinceLastReport": str(dur_s), "SeaPassageTime": None if sea_s is None else str(sea_s),
            "SteamingTime": "163080", "TotalHfoRob": "500000", "TotalMdoMgoRob": "300000"}


def test_steaming_hours_sum_sea_passage_time_over_the_window():
    # EAGLE HALIFAX 14->15 Sep: the noon row's own SeaPassageTime is 14.8 h, but
    # the window (with special-area + changeover events) is 24 h at sea
    rows = [_row("NoonSea", "2026-09-14 12:00", "1", 76680),
            _row("LeavingSpecialArea", "2026-09-14 19:40", "2", 27600),
            _row("BeginFuelChangeOver", "2026-09-14 20:12", "3", 1920),
            _row("EndFuelChangeOver", "2026-09-14 21:12", "4", 3600),
            _row("NoonSea", "2026-09-15 12:00", "5", 53280)]
    assert aggregate_report(rows[-1], rows).sea_passage_h == 24.0


def test_steaming_hours_are_zero_in_port_not_the_carried_steaming_time():
    rows = [_row("EndOfSeaPassage", "2026-09-10 16:15", "1", 15300),
            _row("NoonPort", "2026-09-11 12:00", "2", None)]
    assert aggregate_report(rows[-1], rows).sea_passage_h == 0.0


def test_deliver_holds_without_writing_or_sending(tmp_path, monkeypatch):
    import geoforms.pipeline as P
    from geoforms.formobject import BuildResult

    monkeypatch.setattr(P, "build_form_object",
                        lambda *a, **k: BuildResult({"port": None}, 0, hold_reason="port X not in master"))
    settings = SimpleNamespace(path=lambda key: tmp_path, email={}, runtime={})
    vessel = SimpleNamespace(key="eagle_test")
    res = P._deliver(vessel, settings, "noon", {}, None, None, None, False,
                     stem="noon_x", message="NoonPort @ x", mailer=object())
    assert res.held and res.ok and not res.sent and "port X not in master" in res.message
    assert not any(tmp_path.rglob("*"))                   # no .eml/.code/.json written


# ---- ports master cache v2 (full live table, incl. ports with no UNLOCODE) ---- #
V2 = {"format": 2, "refreshed": "2026-10-01T09:54:48+00:00", "rows": 5,
      "by_code": {"BRSSO": ["SAO SEBASTIAO"], "NOAGO": ["AAGOTNES", "AGOTNES"]},
      "names": ["SAO SEBASTIAO", "AAGOTNES", "AGOTNES", "FPSO P-77 (FPSO)", "BRPYF"]}


def test_v2_cache_matches_ports_that_have_no_unlocode(tmp_path):
    r = _resolver(tmp_path, V2)
    assert r.match(None, "FPSO P-77 (FPSO)") == ("FPSO P-77 (FPSO)", "")     # name-only port
    assert r.match("FPSO P-77 (FPSO)", None) == ("FPSO P-77 (FPSO)", "")     # name in code field


def test_code_shaped_value_is_never_matched_as_a_name(tmp_path):
    # the master holds junk rows NAMED like codes ("BRPYF"); a code-only report must
    # hold, not go out with port name "BRPYF"
    name, why = _resolver(tmp_path, V2).match("BRPYF", None)
    assert name is None and "not in the ports master" in why


def test_code_with_several_master_names_prefers_the_reported_one(tmp_path):
    r = _resolver(tmp_path, V2)
    assert r.match("NOAGO", "agotnes") == ("AGOTNES", "")
    assert r.match("NOAGO", None) == ("AAGOTNES", "")                      # master's first


def test_placeholder_and_country_codes_are_not_unlocodes():
    from geoforms.ports import is_unlocode
    assert is_unlocode("brsso") and not is_unlocode("XZXXX") and not is_unlocode("BR")


# ---- Excel ingestion port gate ------------------------------------------------ #
def _excel_gate(tmp_path, monkeypatch, fo, location, needs_port):
    import geoforms.ports as P
    from geoforms.excel.ingest import _check_ports
    monkeypatch.setattr(P, "_RESOLVER", _resolver(tmp_path, {**V2, "names": V2["names"] + ["VARNA"]}))
    return _check_ports(fo, location, needs_port)


def test_excel_port_is_uppercased_to_the_master_name(tmp_path, monkeypatch):
    fo = {"port": " Sao Sebastiao ", "upcomingPorts": [{"upcomingport": "varna"}]}
    assert _excel_gate(tmp_path, monkeypatch, fo, "In Port", True) == ([], [])
    assert fo["port"] == "SAO SEBASTIAO" and fo["upcomingPorts"][0]["upcomingport"] == "VARNA"


def test_excel_five_letter_port_name_is_matched_as_a_name(tmp_path, monkeypatch):
    fo = {"port": "Varna"}                    # code-shaped, but it is a port NAME
    assert _excel_gate(tmp_path, monkeypatch, fo, None, True) == ([], []) and fo["port"] == "VARNA"


def test_excel_unknown_or_blank_port_is_held(tmp_path, monkeypatch):
    probs, _ = _excel_gate(tmp_path, monkeypatch, {"port": "Bourgas"}, "In Port", True)
    assert probs == ["Port 'BOURGAS' is not in the ports master"]
    probs, _ = _excel_gate(tmp_path, monkeypatch, {}, "In Port", True)
    assert probs == ["Port is blank (required: In Port report)"]


def test_excel_unmatched_upcoming_port_is_noted_not_held(tmp_path, monkeypatch):
    fo = {"port": "Varna", "upcomingPorts": [{"upcomingport": "Tianjin, China"}]}
    probs, notes = _excel_gate(tmp_path, monkeypatch, fo, "In Port", True)
    assert probs == [] and notes == ["Upcoming Port 'TIANJIN, CHINA' is not in the ports master"]
    assert fo["upcomingPorts"][0]["upcomingport"] == "TIANJIN, CHINA"        # sent, upper case


def test_excel_blank_port_at_sea_and_blank_upcoming_are_fine(tmp_path, monkeypatch):
    assert _excel_gate(tmp_path, monkeypatch, {"upcomingPorts": [{"eta": "x"}]}, "At Sea", False) == ([], [])


def test_stoppage_counts_in_steaming_but_not_main_engine_hours():
    # EAGLE HANOVER 16 Dec shape: stopped at 15 Dec 20:00 (StoppageArrival), under
    # way again 16 Dec 04:00 -> noon. 8 h stopped, 16 h under way.
    rows = [_row("NoonSea", "2025-12-15 12:00", "1", 86400),
            _row("StoppageArrival", "2025-12-15 20:00", "2", 28800, dur_s=28800),
            _row("StoppageDeparture", "2025-12-16 04:00", "3", None, dur_s=28800),
            _row("NoonSea", "2025-12-16 12:00", "4", 28800, dur_s=28800)]
    agg = aggregate_report(rows[-1], rows)
    assert agg.sea_passage_h == 16.0 and agg.stoppage_h == 8.0      # ME hrs 16, steaming 24


def test_stoppage_begun_before_the_window_is_still_excluded_from_me_hours():
    # stopped before the previous report; the stoppage row ends inside this window
    rows = [_row("StoppageArrival", "2026-01-21 10:00", "1", 3600),
            _row("NoonStoppage", "2026-01-21 12:00", "2", None, dur_s=7200),
            _row("StoppageDeparture", "2026-01-22 00:00", "3", 500, dur_s=43200),   # bogus sea time
            _row("NoonSea", "2026-01-22 12:00", "4", 43200, dur_s=43200)]
    agg = aggregate_report(rows[-1], rows)
    assert agg.sea_passage_h == 12.0 and agg.stoppage_h == 12.0


def test_bunker_form_is_not_held_by_the_report_port_gate():
    """Regression (2026-10-05): the report-port gate ran on the BUNKER form, which is
    built from a fuels row (no PortUnlocode/PortTo/PortName), and held every bunker
    with 'no port UNLOCODE or name' although fuels.BdnLocation carried the port."""
    import pandas as pd
    import pytest
    from geoforms.config import load_vessel
    from geoforms.datastore import Datastore
    from geoforms.formobject import build_form_object
    from geoforms.formspec import load_formspec
    from geoforms.mapping import load_mapping

    v = load_vessel("eagle_paraiso")
    if not v.form_html.exists():
        pytest.skip("vessel form HTML not present")
    m = load_mapping("bunker_report")
    spec = load_formspec(str(v.form_html), m.form_id)
    fuels = pd.DataFrame([{"Id": "1", "ShipId": "120", "TypeKey": "RMG180", "BdnNumber": "PA-001044/2026",
                           "BdnDateTime": "2026-10-01 11:12:00+00:00",
                           "BdnLocation": "{'Kind': 'Port', 'PortName': 'Sao Sebastiao', 'Unlocode': 'BRSSO'}"}])
    store = Datastore({"fuels": fuels, "logabstractentries": pd.DataFrame()})
    build = build_form_object(spec, m, store.rows("fuels")[0], store, v)
    assert build.hold_reason is None
