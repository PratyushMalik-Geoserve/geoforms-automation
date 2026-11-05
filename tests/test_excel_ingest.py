"""Tests for the standalone Excel ingestion path (geoforms.excel).

Columns are addressed by header NAME, so the tests build small synthetic layouts
rather than relying on fixed column positions.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from geoforms import codegen
from geoforms.excel import mapping as M
from geoforms.excel import reader as R

REPO = Path(__file__).resolve().parent.parent
BOYNE_CFG = REPO / "config" / "excel_vessels" / "boyne.yaml"


def _boyne_workbook() -> Path:
    """Any Boyne workbook, wherever it currently lives — they move from excel_new/
    to excel_ingested/ once sent, so a fixed path silently turns this into a skip."""
    for d in ("excel_new", "excel_ingested", "data"):
        hits = sorted((REPO / d).glob("Boyne_Vessel_Reports_Ingestion*.xlsx"))
        if hits:
            return hits[-1]
    return REPO / "data" / "Boyne_Vessel_Reports_Ingestion.xlsx"   # not present -> skip


WORKBOOK = _boyne_workbook()


def _boyne_form() -> Path:
    """Boyne's form path, resolved from its config, so relocating the forms folder
    can't silently turn the integration test into a skip."""
    try:
        from geoforms.excel.config import ExcelVesselConfig
        return ExcelVesselConfig.from_file(BOYNE_CFG).form_html
    except Exception:
        return REPO / "forms" / "excel_ingestion" / "GeoPerform-BOYNE.html"


BOYNE_FORM = _boyne_form()

ALIASES = [
    {"source": ["LGO", "MGO", "MDO"], "form_types": ["LSMGO", "MDO"]},
    {"source": ["VLSFO>20cst"], "form_types": ["VLSFO (>20 CST)", "VLSFO"]},
    {"source": ["VLSFO<=20cst"], "form_types": ["VLSFO (<=20 CST)", "VLSFO"]},
]

COLMAP = {
    "key_columns": {"imo": "IMO Number", "report_datetime": "Report Date/Time",
                    "form_identifier": "Form Identifier", "voyage_number": "Voyage No",
                    "location": "Location"},
    "events": {"event_type": "Event Type",
               "observeddistance": "Event Obs Distance (NM)",
               "startTime": "Event Start Date/Time",
               "endTime": "Event End Date/Time"},
    "fuel_block": {"robstart": "Start (MT)", "remaining": "Remaining (MT)",
                   "uses": {"propulsion": "Propulsion (MT)",
                            "maneuver": "Manoeuvring (MT)",
                            "generator": "Generator (MT)"}},
}


def _ci(pairs: dict[str, int]) -> R.ColumnIndex:
    ci = R.ColumnIndex()
    for label, idx in pairs.items():
        ci.add(label, idx)
    return ci


def _layout(cols=None, blocks=None) -> R.TemplateLayout:
    return R.TemplateLayout(header_row=2, data_start=3,
                            cols=cols or R.ColumnIndex(), fuel_blocks=blocks or [])


# --------------------------------------------------------------------------- #
# Name-based column resolution
# --------------------------------------------------------------------------- #
def test_column_index_exact_and_containment():
    ci = _ci({"Density (MT/m³)": 8, "Fuel Grade": 4, "Supplier": 1})
    assert ci.col("Density (MT/m³)") == 8          # exact
    assert ci.col("Density") == 8                  # unique containment
    assert ci.col("Fuel Grade") == 4
    assert ci.col("Nope") is None
    assert ci.col(None) is None                    # unmapped optional key


def test_column_index_ambiguous_containment_is_unresolved():
    ci = _ci({"Port": 4, "Upcoming Port": 11})
    assert ci.col("Port") == 4                     # exact wins over containment
    assert ci.col("Upcoming Port") == 11


def test_layout_survives_inserted_columns():
    """A new column shifting everything right must not break name lookups."""
    a = _ci({"IMO Number": 0, "Port": 4})
    b = _ci({"IMO Number": 0, "New Vessel Column": 4, "Port": 9})
    assert a.col("Port") == 4 and b.col("Port") == 9


# --------------------------------------------------------------------------- #
# Fuel resolution
# --------------------------------------------------------------------------- #
def test_resolve_fuel_alias_picks_vessel_type():
    assert M.resolve_fuel("LGO", ["LSMGO"], ALIASES) == "LSMGO"
    assert M.resolve_fuel("MGO", ["LSMGO"], ALIASES) == "LSMGO"
    assert M.resolve_fuel("LGO", ["MDO"], ALIASES) == "MDO"


def test_resolve_fuel_vlsfo_bands_do_not_collapse():
    """With both bands on the vessel, each must map to its own form option."""
    types = ["LSMGO", "VLSFO (<=20 CST)", "VLSFO (>20 CST)"]
    assert M.resolve_fuel("VLSFO>20cst", types, ALIASES) == "VLSFO (>20 CST)"
    assert M.resolve_fuel("VLSFO<=20cst", types, ALIASES) == "VLSFO (<=20 CST)"


def test_bunker_form_variants_are_both_supported():
    """The fleet carries two bunker-form builds with the same row schema but a
    different form id and table name; both must be filled."""
    assert M.BUNKER_FORM_IDS == ("BunkerReportForm", "BunkeringFormForm")
    assert M.BUNKER_TABLE_FIELDS == ("gsfueltypeandquantity", "fueltypeandquantity")

    class _F:
        def __init__(s, names): s.fields = {n: None for n in names}
        metadata = {}
    class _V:
        fuel_types = ["LSMGO"]
    bunker = R.BunkerRow(imo="1", fuel_grade="LGO", delivery_dt_raw="29-07-2026 11:30",
                         qty_bdn=100.0, density=0.87)
    for tbl in M.BUNKER_TABLE_FIELDS:
        spec = _F(["reporttime", "port", tbl])
        fo, _res = M.build_bunker_form_object(spec, _V(), bunker, ALIASES)
        assert tbl in fo, f"{tbl} not filled"
        assert fo[tbl][0]["fuelType"] == "LSMGO"
        assert fo[tbl][0]["quantitylifted"] == "100.00"
        assert fo[tbl][0]["fueldensity"] == "870"      # MT/m3 -> kg/m3


def test_report_fuel_block_labels_resolve_to_form_options():
    """The report sheet labels VLSFO>20cst / VLSFO<=20cst are NOT the form's
    option strings, so they must be aliased or the fuel type renders blank."""
    from geoforms.excel.config import load_fuel_aliases
    al = load_fuel_aliases()
    types = ["VLSFO (<=20 CST)", "VLSFO (>20 CST)", "LSMGO"]
    assert M.resolve_fuel("VLSFO>20cst", types, al) == "VLSFO (>20 CST)"
    assert M.resolve_fuel("VLSFO<=20cst", types, al) == "VLSFO (<=20 CST)"
    assert M.resolve_fuel("LSMGO", types, al) == "LSMGO"
    # bunker-sheet ShipWatch names (data/Besiktas Fleet.xlsx)
    assert M.resolve_fuel("LFO", types, al) == "VLSFO (>20 CST)"
    assert M.resolve_fuel("LS LFO", types, al) == "VLSFO (<=20 CST)"
    assert M.resolve_fuel("LGO", types, al) == "LSMGO"


def test_resolve_fuel_identity_and_passthrough():
    assert M.resolve_fuel("LSMGO", ["LSMGO"], ALIASES) == "LSMGO"
    assert M.resolve_fuel("WEIRDFUEL", ["LSMGO"], ALIASES) == "WEIRDFUEL"
    assert M.resolve_fuel(None, ["LSMGO"], ALIASES) is None


# --------------------------------------------------------------------------- #
# Datetime
# --------------------------------------------------------------------------- #
def test_parse_and_format_datetime_with_offset():
    assert M.to_form_iso(M.parse_excel_dt("30-11-2025 01:36+01:00")) == "2025-11-30T01:36:00+01:00"


def test_parse_datetime_naive_gets_utc():
    assert M.to_form_iso(M.parse_excel_dt("18-01-2025 00:00")) == "2025-01-18T00:00:00+00:00"


# --------------------------------------------------------------------------- #
# Consumption rule: main = prop+maneuver, aux = the rest, total = main+aux
# --------------------------------------------------------------------------- #
def test_consumption_rule():
    out = M._consumption({"propulsion": 0.20, "maneuver": 0.05,
                          "generator": 0.70, "boiler": 0.10})
    assert out["mainEngineConsumption"] == "0.25"
    assert out["auxEngineConsumption"] == "0.80"
    assert out["consumption"] == "1.05"
    assert "adjustment" not in out             # form computes it


def test_fuel_row_report_vs_nested_keys():
    block = R.FuelBlock(grade="LSMGO", cols=_ci({
        "Start (MT)": 100, "Remaining (MT)": 101,
        "Propulsion (MT)": 102, "Generator (MT)": 104}))
    cells = {100: 71.29, 101: 70.39, 102: 0.20, 104: 0.70}
    fb = COLMAP["fuel_block"]
    report = M._fuel_row(cells, block, "LSMGO", fb, nested=False)
    assert report["remaining"] == "70.39" and "robend" not in report
    assert report["mainEngineConsumption"] == "0.20"
    assert report["auxEngineConsumption"] == "0.70"
    assert report["consumption"] == "0.90"
    nested = M._fuel_row(cells, block, "LSMGO", fb, nested=True)
    assert nested["robend"] == "70.39" and "remaining" not in nested


# --------------------------------------------------------------------------- #
# Routing + keys
# --------------------------------------------------------------------------- #
def test_form_routing_is_per_vessel():
    from geoforms.excel.config import ExcelVesselConfig
    boyne = ExcelVesselConfig.from_file(BOYNE_CFG)
    assert M.route_report("Departure", boyne) == ("DepartureNoticeForm", "departure")
    assert M.route_report("noon in port", boyne) == ("NoonReportForm", "noon")
    assert M.route_report("Noon At Sea", boyne) == ("NoonReportForm", "noon")
    assert M.route_report("Pump Log", boyne) is None

    al_sene = ExcelVesselConfig.from_file(REPO / "config" / "excel_vessels" / "al_sene.yaml")
    assert M.route_report("Noon At Sea", al_sene) == ("NoonReportPerformanceReportingLNGForm",
                                                      "noon")
    assert M.route_report("Arrival", al_sene)[0] == "ArrivalNoticePerformanceReportingLNGForm"
    assert al_sene.bunker_form_type == "BunkeringFormForm"


def test_report_kind_inferred_for_yaml_only_identifier():
    assert M.report_kind("Noon Report", "NoonReportPerformanceReportingLNGForm") == "noon"
    assert M.report_kind("Departure", "Whatever") == "departure"


def test_default_form_types_when_yaml_has_none(tmp_path):
    from geoforms.excel.config import DEFAULT_FORM_TYPES, ExcelVesselConfig
    p = tmp_path / "v.yaml"
    p.write_text('key: v\nimo: "1"\nform_html: "x.html"\n', encoding="utf-8")
    v = ExcelVesselConfig.from_file(p)
    assert v.form_type_for("NOON AT SEA") == DEFAULT_FORM_TYPES["Noon At Sea"]
    assert v.bunker_form_type is None


def test_every_vessel_form_types_exist_in_its_html():
    """Each vessel YAML's mapping must name form ids its own HTML carries."""
    from geoforms.excel.config import list_excel_vessels
    from geoforms.excel.ingest import _check_form_types
    for v in list_excel_vessels():
        if not v.form_html.exists():
            continue
        _check_form_types(v, v.form_html.read_text(encoding="utf-8", errors="replace"))


def test_check_form_types_rejects_unknown_form_id():
    from geoforms.excel.config import ExcelVesselConfig
    from geoforms.excel.ingest import _check_form_types
    v = ExcelVesselConfig(key="x", imo="1", vessel_name="", vessel_code="", client_name="",
                          form_html=Path("x.html"),
                          form_types={"noon at sea": "NoSuchForm"})
    with pytest.raises(RuntimeError, match="NoSuchForm"):
        _check_form_types(v, '<form id="NoonReportForm">')


def test_dedup_keys():
    rg = R.ReportGroup(imo="9369928", report_dt_raw="30-11-2025 01:36+01:00",
                       form_identifier="Departure", main={}, events=[])
    assert rg.key == "9369928|30-11-2025 01:36+01:00"
    br = R.BunkerRow(imo="9369928", fuel_grade="LGO", delivery_dt_raw="2025-01-18")
    assert br.key == "9369928|LGO|2025-01-18T00:00:00"


def test_bunker_key_uses_full_datetime():
    """The delivery time-of-day is part of the key; a date-only cell keys at T00:00:00,
    and the same instant keys identically however the sheet stores it."""
    from datetime import datetime
    date_only = R.BunkerRow(imo="1", fuel_grade="LGO", delivery_dt_raw="29-07-2026")
    timed = R.BunkerRow(imo="1", fuel_grade="LGO", delivery_dt_raw="29-07-2026 11:30")
    assert date_only.key == "1|LGO|2026-07-29T00:00:00"
    assert timed.key == "1|LGO|2026-07-29T11:30:00"
    assert date_only.key != timed.key
    # a real datetime cell and its string form agree
    as_dt = R.BunkerRow(imo="1", fuel_grade="LGO",
                        delivery_dt_raw=datetime(2026, 7, 29, 11, 30))
    assert as_dt.key == timed.key


# --------------------------------------------------------------------------- #
# Mandatory key columns (IMO / Form Identifier / Report Date/Time / Voyage No)
# --------------------------------------------------------------------------- #
_SYNTH_HEADERS = ["IMO Number", "Voyage No", "Report Date/Time", "Form Identifier",
                  "Location", "Event Type", "Event Start Date/Time",
                  "Event End Date/Time", "Start (MT)", "Remaining (MT)"]


def _make_workbook(tmp_path, rows):
    """A minimal template sheet: title row, grade row, header row, then data."""
    import pandas as pd
    n = len(_SYNTH_HEADERS)
    title = [None] * n
    title[0] = "VESSEL REPORT DATA TEMPLATE"
    grade = [None] * n
    grade[_SYNTH_HEADERS.index("Start (MT)")] = "LSMGO"
    df = pd.DataFrame([title, grade, _SYNTH_HEADERS] + rows)
    p = tmp_path / "synth.xlsx"
    with pd.ExcelWriter(p) as w:
        df.to_excel(w, sheet_name="Vessel Report Template", header=False, index=False)
    return p


def _row(imo=9369928, voy=23, rdt="01-01-2026 12:00+00:00", fi="Noon At Sea",
         loc="N", ev=None, evs=None, eve=None, start=100.0, rem=99.0):
    return [imo, voy, rdt, fi, loc, ev, evs, eve, start, rem]


def test_missing_voyage_number_flags_report_with_excel_row(tmp_path):
    p = _make_workbook(tmp_path, [
        _row(rdt="01-01-2026 12:00+00:00"),                    # Excel row 4: complete
        _row(rdt="02-01-2026 12:00+00:00", voy=None),          # Excel row 5: no Voyage No
    ])
    wb = R.read_workbook(p, COLMAP)
    assert len(wb.reports) == 2
    good = [r for r in wb.reports if not r.issues]
    bad = [r for r in wb.reports if r.issues]
    assert len(good) == 1 and len(bad) == 1
    issue = bad[0].issues[0]
    assert issue.excel_row == 5                                # 1-based, as in Excel
    assert issue.missing == ["Voyage No"]
    text = issue.describe()
    assert "Excel row 5" in text and "Voyage No" in text
    assert "9369928" in text                                   # context to locate the row


def test_missing_form_identifier_is_flagged(tmp_path):
    p = _make_workbook(tmp_path, [_row(fi=None)])
    wb = R.read_workbook(p, COLMAP)
    assert wb.reports[0].issues[0].missing == ["Form Identifier"]


def test_row_without_imo_or_report_time_becomes_an_orphan(tmp_path):
    p = _make_workbook(tmp_path, [_row(), _row(imo=None, rdt=None, voy=None)])
    wb = R.read_workbook(p, COLMAP)
    assert len(wb.reports) == 1                # the bad row joins no report
    assert len(wb.orphan_issues) == 1
    orphan = wb.orphan_issues[0]
    assert orphan.excel_row == 5
    assert "IMO Number" in orphan.missing and "Report Date/Time" in orphan.missing


def test_event_row_missing_voyage_flags_the_whole_report(tmp_path):
    """An incomplete EVENT row must block its report, not be silently dropped."""
    p = _make_workbook(tmp_path, [
        _row(rdt="01-01-2026 12:00+00:00"),                            # main row
        _row(rdt="01-01-2026 12:00+00:00", voy=None, ev="IDLE IN PORT",
             evs="01-01-2026 00:00+00:00", eve="01-01-2026 12:00+00:00"),
    ])
    wb = R.read_workbook(p, COLMAP)
    assert len(wb.reports) == 1
    rep = wb.reports[0]
    assert len(rep.events) == 1                # the event is still attached
    assert rep.issues and rep.issues[0].excel_row == 5


# --------------------------------------------------------------------------- #
# Tiling
# --------------------------------------------------------------------------- #
_EV_COLS = _ci({"Event Type": 80, "Event Start Date/Time": 84, "Event End Date/Time": 85})


def _ev(start, end):
    return {80: "IDLE IN PORT", 84: start, 85: end}


def _rg(events, rdt="01-01-2026 12:00+00:00", fi="Noon In Port"):
    return R.ReportGroup(imo="1", report_dt_raw=rdt, form_identifier=fi,
                         main={}, events=events)


def test_tiling_ok_contiguous():
    rg = _rg([_ev("01-01-2026 06:00+00:00", "01-01-2026 12:00+00:00"),
              _ev("01-01-2026 00:00+00:00", "01-01-2026 06:00+00:00")])
    ok, why = M.check_tiling(rg, "01-01-2026 00:00+00:00", _layout(_EV_COLS), COLMAP)
    assert ok, why


def test_tiling_rejects_gap_and_empty():
    rg = _rg([_ev("01-01-2026 00:00+00:00", "01-01-2026 05:00+00:00"),
              _ev("01-01-2026 06:00+00:00", "01-01-2026 12:00+00:00")])
    layout = _layout(_EV_COLS)
    assert M.check_tiling(rg, "01-01-2026 00:00+00:00", layout, COLMAP)[0] is False
    assert M.check_tiling(_rg([]), "01-01-2026 00:00+00:00", layout, COLMAP)[0] is False


def test_tiling_rejects_wrong_end_boundary():
    rg = _rg([_ev("01-01-2026 00:00+00:00", "01-01-2026 11:00+00:00")], fi="Departure")
    ok, why = M.check_tiling(rg, "01-01-2026 00:00+00:00", _layout(_EV_COLS), COLMAP)
    assert ok is False and "end at the report time" in why


# --------------------------------------------------------------------------- #
# Integration: real workbook + real form -> encrypt round-trips
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(not (WORKBOOK.exists() and BOYNE_FORM.exists()),
                    reason="Boyne workbook/form not present")
def test_end_to_end_build_and_encrypt():
    from geoforms.excel.config import (ExcelVesselConfig, load_column_map,
                                       load_fuel_aliases)
    from geoforms.formspec import load_formspec

    colmap, aliases = load_column_map(), load_fuel_aliases()
    wb = R.read_workbook(WORKBOOK, colmap)
    assert wb.imo == "9369928"
    # counts vary between workbook exports; assert only that both sheets parsed
    assert len(wb.reports) > 100 and len(wb.bunkers) >= 1
    # fuel blocks discovered by header name, grade label from the row above
    grades = [b.grade for b in wb.layout.fuel_blocks]
    assert "LSMGO" in grades

    vessel = ExcelVesselConfig.from_file(BOYNE_CFG)
    dep = next(r for r in wb.reports if r.form_identifier == "Departure")
    spec = load_formspec(str(vessel.form_html), "DepartureNoticeForm")
    fo, _loc, badfuel = M.build_report_form_object(spec, vessel, dep, colmap, aliases, wb.layout)
    assert not badfuel

    # nested per-event fuel table present + consumption rule, no adjustment
    evs = fo["inporteventrobdetails"]
    assert evs and "gsinporteventtypesbunkerrobdetails" in evs[0]
    br = fo["inportbunkerrobdetails"][0]
    assert br["fuelType"] == "LSMGO" and "adjustment" not in br

    # code round-trips (byte-identical AES the form uses)
    code = codegen.encrypt_form_object(fo)
    assert codegen.decrypt_form_object(code) == fo

    # scavenge bar -> mmWg; Main Engine Hrs from the Excel column of that name
    nspec = load_formspec(str(vessel.form_html), "NoonReportForm")
    scav_label = colmap["scalars"]["scavengeairpressuremmwg"]
    meh_label = colmap["scalars"]["mainenginehrs"]
    for r in wb.reports:
        bar = M._num(wb.layout.cols.value(r.main, scav_label))
        if r.form_identifier.startswith("Noon") and bar is not None:
            nfo, _, _bf = M.build_report_form_object(nspec, vessel, r, colmap, aliases, wb.layout)
            assert abs(float(nfo["scavengeairpressuremmwg"]) - round(bar * 10197.16, 1)) < 0.5
            meh = wb.layout.cols.value(r.main, meh_label)
            if M._num(meh) is not None:
                assert nfo["mainenginehrs"] == M._scalar_str(meh)
            assert "averagespeed" not in nfo
            break

    # bunker: LGO -> LSMGO, BDN qty, density MT/m3 -> kg/m3 (x1000)
    bspec = load_formspec(str(vessel.form_html), "BunkerReportForm")
    bfo, _bres = M.build_bunker_form_object(bspec, vessel, wb.bunkers[0], aliases)
    frow = bfo["gsfueltypeandquantity"][0]
    assert frow["fuelType"] == "LSMGO"
    if M._num(wb.bunkers[0].density) is not None:
        assert float(frow["fueldensity"]) == M._num(wb.bunkers[0].density) * 1000
    if M._num(wb.bunkers[0].qty_bdn) is not None:
        assert frow["quantitylifted"] == M._fmt2(wb.bunkers[0].qty_bdn)


# --------------------------------------------------------------------------- #
# Fuel must resolve to a type the vessel's own form offers
# --------------------------------------------------------------------------- #
FORM_WITH = '... "LSMGO" ... "VLSFO (>20 CST)" ...'      # stands in for a form HTML
FORM_WITHOUT = '... "MGO" ... "HSFO" ...'


def test_fuel_prefers_a_type_the_form_offers():
    """The winner must be available in the form; config picks among those."""
    r = M.resolve_fuel_detailed("LGO", ["LSMGO"], ALIASES, FORM_WITH)
    assert r.ok and r.value == "LSMGO" and not r.manual


def test_fuel_config_disambiguates_only_among_form_options():
    """MDO is configured but absent from the form -> the available one wins."""
    aliases = [{"source": ["LGO"], "form_types": ["LSMGO", "MDO"]}]
    r = M.resolve_fuel_detailed("LGO", ["MDO"], aliases, FORM_WITH)
    assert r.ok and r.value == "LSMGO"


def test_fuel_unavailable_in_form_is_an_error_not_a_forced_guess():
    """Previously this silently forced form_types[0]; now it blocks the report."""
    r = M.resolve_fuel_detailed("VLSFO>20cst", ["VLSFO (>20 CST)"], ALIASES, FORM_WITHOUT)
    assert r.ok is False and r.value is None
    assert "VLSFO (>20 CST)" in r.candidates
    assert "not" in r.describe("X.html").lower() or "none" in r.describe("X.html").lower()


def test_biofuel_passes_through_as_manual_entry():
    """Names in no alias group are manual text entries and must NOT be blocked."""
    r = M.resolve_fuel_detailed("BEZE-LIS-091120252020", ["LSMGO"], ALIASES, FORM_WITH)
    assert r.ok and r.manual and r.value == "BEZE-LIS-091120252020"


def test_unresolvable_fuel_blocks_only_records_that_use_it():
    """A block with no data for this record must not block it."""
    block = R.FuelBlock(grade="VLSFO>20cst", cols=_ci({
        "Start (MT)": 100, "Remaining (MT)": 101, "Propulsion (MT)": 102}))
    layout = _layout(blocks=[block])
    fb = COLMAP["fuel_block"]
    res = {"VLSFO>20cst": M.resolve_fuel_detailed("VLSFO>20cst", [], ALIASES, FORM_WITHOUT)}
    empty, used = set(), set()
    M._fuel_rows({}, layout, fb, [], ALIASES, nested=False, resolutions=res, unresolved=empty)
    M._fuel_rows({100: 50.0, 101: 40.0}, layout, fb, [], ALIASES,
                 nested=False, resolutions=res, unresolved=used)
    assert empty == set()                 # no data in that block -> not blocked
    assert used == {"VLSFO>20cst"}        # block carries data -> blocked


# --------------------------------------------------------------------------- #
# LNG workbook: columns after the fuel blocks, per-grade fuel-row scalars
# --------------------------------------------------------------------------- #
def _raw_template(headers, grades):
    import pandas as pd
    grade_row = [grades.get(i) for i in range(len(headers))]
    return pd.DataFrame([[None] * len(headers), grade_row, headers])


def test_columns_after_last_fuel_block_are_scalar_columns():
    blk = ["Start (MT)", "Remaining (MT)", "Generator (MT)", "Total Consumption (MT)"]
    headers = (["IMO Number", "Report Date/Time"] + blk + blk
               + ["Vessel Type", "LNG LCV", "Total Consumption (MT)", "CT1 Pressure (kpa)"])
    L = R.build_template_layout(_raw_template(headers, {2: "LNG", 6: "MGO"}), COLMAP)
    assert [b.grade for b in L.fuel_blocks] == ["LNG", "MGO"]
    assert L.fuel_blocks[1].cols.col("Remaining (MT)") == 7
    assert L.fuel_blocks[1].cols.col("LNG LCV") is None       # not swallowed by MGO
    assert L.cols.col("LNG LCV") == 11
    assert L.cols.col("CT1 Pressure (kpa)") == 13
    assert L.cols.col("IMO Number") == 0


def test_single_fuel_block_still_runs_to_end_of_sheet():
    headers = ["IMO Number", "Report Date/Time", "Start (MT)", "Remaining (MT)", "Others (MT)"]
    L = R.build_template_layout(_raw_template(headers, {2: "LSMGO"}), COLMAP)
    assert L.fuel_blocks[0].cols.col("Others (MT)") == 4


def test_fuel_row_scalar_lands_on_matching_grade_only():
    rows = [{"fuelType": "LNG"}, {"fuelType": "LSMGO"}]
    cols = _ci({"LNG LCV": 5})
    spec = [{"field": "lcv", "column": "LNG LCV", "fuel_types": ["LNG"], "decimals": 3}]
    M._apply_fuel_row_scalars(rows, {5: 49.9658}, cols, spec, ["fuelType", "lcv"])
    assert rows == [{"fuelType": "LNG", "lcv": "49.966"}, {"fuelType": "LSMGO"}]
    # a form whose fuel table has no lcv column is left alone
    rows = [{"fuelType": "LNG"}]
    M._apply_fuel_row_scalars(rows, {5: 49.9658}, cols, spec, ["fuelType"])
    assert rows == [{"fuelType": "LNG"}]


def test_al_sene_constants_are_valid_form_options():
    from geoforms.excel.config import ExcelVesselConfig
    from geoforms.excel.ingest import _check_constants
    v = ExcelVesselConfig.from_file(REPO / "config" / "excel_vessels" / "al_sene.yaml")
    assert v.constants == {"fueloilequivalent": "0.492",
                           "modeofoperation": "Boil Off - Gas Mode", "typeofboiloff": "NBOG"}
    if v.form_html.exists():
        _check_constants(v, v.form_types.values())
        v.constants = {"typeofboiloff": "FBOG only"}
        with pytest.raises(RuntimeError, match="typeofboiloff"):
            _check_constants(v, v.form_types.values())


def test_match_option_ignores_case():
    opts = ["Boil Off - Gas Mode", "Fuel Oil"]
    assert M.match_option("Boil Off - Gas mode", opts) == "Boil Off - Gas Mode"
    assert M.match_option("Gas", opts) is None


def test_scalar_label_list_takes_first_non_empty():
    cols = _ci({"MID Draft (m)": 3, "Mean Draft": 7})
    assert M._first_value(cols, {3: None, 7: 9.8}, ["MID Draft (m)", "Mean Draft"]) == 9.8
    assert M._first_value(cols, {3: 10.1, 7: 9.8}, ["MID Draft (m)", "Mean Draft"]) == 10.1
    assert M._first_value(cols, {7: 9.8}, "Mean Draft") == 9.8


def test_exact_column_skips_containment_fallback():
    # a workbook with ME1 'Average KW' but no 'Average KW (ME2)' column
    cols = _ci({"Average KW": 4})
    assert cols.col("Average KW (ME2)") == 4                  # loose match would copy ME1
    from geoforms.excel.config import load_column_map
    exact = frozenset(load_column_map()["exact_columns"])
    assert M._first_value(cols, {4: 3742}, "Average KW (ME2)", exact) is None
    assert M._first_value(cols, {4: 3742}, "Average KW", exact) == 3742


def test_lng_engine_variant_fuel_names_resolve_to_form_options():
    from geoforms.excel.config import load_fuel_aliases
    aliases = load_fuel_aliases()
    ft = ["LNG", "LSMGO", "VLSFO (>20 CST)", "HSFO"]
    assert M.resolve_fuel("LNG Otto DFMS", ft, aliases) == "LNG"
    assert M.resolve_fuel("LNG Diesel", ft, aliases) == "LNG"
    assert M.resolve_fuel("VLSFO (<=80 CST)", ft, aliases) == "VLSFO (>20 CST)"


def test_nbog_flag_sets_type_of_boil_off_per_report():
    from geoforms.excel.config import ExcelVesselConfig, load_column_map, load_fuel_aliases
    from geoforms.formspec import load_formspec
    v = ExcelVesselConfig.from_file(REPO / "config" / "excel_vessels" / "adam_lng.yaml")
    if not v.form_html.exists():
        pytest.skip("Adam LNG form not present")
    spec = load_formspec(str(v.form_html), "NoonReportPerformanceReportingLNGForm")
    colmap = load_column_map()
    layout = R.TemplateLayout(header_row=0, data_start=1,
                              cols=_ci({"Report Date/Time": 0, "NBOG (source flag)": 1}))
    def boil_off(flag):
        rep = R.ReportGroup(imo="9501186", report_dt_raw="x", form_identifier="Noon at sea",
                            main={0: "13-06-2026 12:00-05:00", 1: flag})
        fo, _, _ = M.build_report_form_object(spec, v, rep, colmap,
                                              load_fuel_aliases(), layout)
        return fo.get("typeofboiloff"), fo.get("modeofoperation")
    assert boil_off("Yes") == ("NBOG", "Boil Off - Gas Mode")
    assert boil_off("No") == ("NBOG plus FBOG", "Boil Off - Gas Mode")
    assert boil_off(None) == ("NBOG", "Boil Off - Gas Mode")
    assert colmap["value_maps"]["typeofboiloff"]["default"] == "NBOG"
