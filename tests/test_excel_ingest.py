"""Tests for the standalone Excel ingestion path (geoforms.excel)."""
from __future__ import annotations

from pathlib import Path

import pytest

from geoforms import codegen
from geoforms.excel import mapping as M
from geoforms.excel import reader as R

REPO = Path(__file__).resolve().parent.parent
WORKBOOK = REPO / "data" / "Boyne_Vessel_Reports_Ingestion_2025-11-30_to_2026-07-31.xlsx"
BOYNE_FORM = REPO / "forms" / "GeoPerform-BOYNE.html"

ALIASES = [
    {"source": ["LGO", "MGO", "MDO"], "form_types": ["LSMGO", "MDO"]},
    {"source": ["VLSFO"], "form_types": ["VLSFO (>20 CST)", "VLSFO"]},
]


# --------------------------------------------------------------------------- #
# Fuel resolution
# --------------------------------------------------------------------------- #
def test_resolve_fuel_alias_picks_vessel_type():
    assert M.resolve_fuel("LGO", ["LSMGO"], ALIASES) == "LSMGO"
    assert M.resolve_fuel("MGO", ["LSMGO"], ALIASES) == "LSMGO"
    # vessel has MDO but not LSMGO -> the other candidate wins
    assert M.resolve_fuel("LGO", ["MDO"], ALIASES) == "MDO"


def test_resolve_fuel_identity_and_passthrough():
    assert M.resolve_fuel("LSMGO", ["LSMGO"], ALIASES) == "LSMGO"     # already a form type
    assert M.resolve_fuel("WEIRDFUEL", ["LSMGO"], ALIASES) == "WEIRDFUEL"  # last resort
    assert M.resolve_fuel(None, ["LSMGO"], ALIASES) is None


# --------------------------------------------------------------------------- #
# Datetime
# --------------------------------------------------------------------------- #
def test_parse_and_format_datetime_with_offset():
    dt = M.parse_excel_dt("30-11-2025 01:36+01:00")
    assert M.to_form_iso(dt) == "2025-11-30T01:36:00+01:00"


def test_parse_datetime_naive_gets_utc():
    assert M.to_form_iso(M.parse_excel_dt("18-01-2025 00:00")) == "2025-01-18T00:00:00+00:00"


# --------------------------------------------------------------------------- #
# Consumption rule: main = prop+maneuver, aux = the rest, total = main+aux
# --------------------------------------------------------------------------- #
def test_consumption_rule():
    uses = {"propulsion": 0.20, "maneuver": 0.05, "generator": 0.70, "boiler": 0.10}
    out = M._consumption(uses)
    assert out["mainEngineConsumption"] == "0.25"
    assert out["auxEngineConsumption"] == "0.80"
    assert out["consumption"] == "1.05"
    assert "adjustment" not in out             # form computes it


def test_fuel_row_report_vs_nested_keys():
    cells = {100: 71.29, 101: 70.39, 102: 0.20, 104: 0.70}   # start, remaining, propulsion, generator
    report = M._fuel_row(cells, 100, "LSMGO", nested=False)
    assert report["remaining"] == "70.39" and "robend" not in report
    nested = M._fuel_row(cells, 100, "LSMGO", nested=True)
    assert nested["robend"] == "70.39" and "remaining" not in nested


# --------------------------------------------------------------------------- #
# Routing + keys
# --------------------------------------------------------------------------- #
def test_form_routing():
    assert M.FORM_ROUTING["departure"] == ("DepartureNoticeForm", "departure")
    assert M.FORM_ROUTING["noon in port"][1] == "noon"
    assert M.FORM_ROUTING["noon at sea"][0] == "NoonReportForm"


def test_dedup_keys():
    rg = R.ReportGroup(imo="9369928", report_dt_raw="30-11-2025 01:36+01:00",
                       form_identifier="Departure", main={}, events=[])
    assert rg.key == "9369928|30-11-2025 01:36+01:00"
    br = R.BunkerRow(imo="9369928", supplier=None, port=None, country=None,
                     fuel_grade="LGO", delivery_dt_raw="2025-01-18", qty_ship=None,
                     qty_bdn=72.5, density=0.88, viscosity=5.1, sulphur=0.08)
    assert br.key == "9369928|LGO|2025-01-18"


# --------------------------------------------------------------------------- #
# Tiling
# --------------------------------------------------------------------------- #
def _ev(start, end):
    return {R.EVENT_TYPE_COL: "IDLE IN PORT", M._EV_START_DT: start, M._EV_END_DT: end}


def test_tiling_ok_contiguous():
    rg = R.ReportGroup(
        imo="1", report_dt_raw="01-01-2026 12:00+00:00", form_identifier="Noon In Port",
        main={}, events=[_ev("01-01-2026 06:00+00:00", "01-01-2026 12:00+00:00"),
                         _ev("01-01-2026 00:00+00:00", "01-01-2026 06:00+00:00")])
    ok, why = M.check_tiling(rg, "01-01-2026 00:00+00:00")
    assert ok, why


def test_tiling_rejects_gap_and_empty():
    rg = R.ReportGroup(imo="1", report_dt_raw="01-01-2026 12:00+00:00",
                       form_identifier="Noon In Port", main={},
                       events=[_ev("01-01-2026 00:00+00:00", "01-01-2026 05:00+00:00"),
                               _ev("01-01-2026 06:00+00:00", "01-01-2026 12:00+00:00")])
    assert M.check_tiling(rg, "01-01-2026 00:00+00:00")[0] is False
    empty = R.ReportGroup(imo="1", report_dt_raw="01-01-2026 12:00+00:00",
                          form_identifier="Noon In Port", main={}, events=[])
    assert M.check_tiling(empty, "01-01-2026 00:00+00:00")[0] is False


def test_tiling_rejects_wrong_end_boundary():
    rg = R.ReportGroup(imo="1", report_dt_raw="01-01-2026 12:00+00:00",
                       form_identifier="Departure", main={},
                       events=[_ev("01-01-2026 00:00+00:00", "01-01-2026 11:00+00:00")])
    ok, why = M.check_tiling(rg, "01-01-2026 00:00+00:00")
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

    reports, bunkers, imo, blocks = R.read_workbook(WORKBOOK)
    assert imo == "9369928"
    assert len(reports) == 331 and len(bunkers) == 21
    assert ("100", "LSMGO") != blocks[0]  # labelled correctly (base is int)
    assert blocks[0] == (100, "LSMGO")

    vessel = ExcelVesselConfig.from_file(REPO / "config" / "excel_vessels" / "boyne.yaml")
    colmap, aliases = load_column_map(), load_fuel_aliases()

    dep = next(r for r in reports if r.form_identifier == "Departure")
    spec = load_formspec(str(vessel.form_html), "DepartureNoticeForm")
    fo, location = M.build_report_form_object(spec, vessel, dep, colmap, aliases, blocks)

    # nested per-event fuel table present + consumption rule
    evs = fo["inporteventrobdetails"]
    assert evs and "gsinporteventtypesbunkerrobdetails" in evs[0]
    br = fo["inportbunkerrobdetails"][0]
    assert br["fuelType"] == "LSMGO"
    assert "adjustment" not in br

    # code round-trips (byte-identical AES the form uses)
    code = codegen.encrypt_form_object(fo)
    assert codegen.decrypt_form_object(code) == fo

    # scavenge bar -> mmWg, ME Counter -> mainenginehrs, no averagespeed
    nspec = load_formspec(str(vessel.form_html), "NoonReportForm")
    for r in reports:
        if r.form_identifier.startswith("Noon") and M._num(r.main.get(55)) is not None:
            nfo, _ = M.build_report_form_object(nspec, vessel, r, colmap, aliases, blocks)
            bar = M._num(r.main.get(55))
            assert abs(float(nfo["scavengeairpressuremmwg"]) - round(bar * 10197.16, 1)) < 0.5
            if M._num(r.main.get(28)) is not None:      # form 'Main Engine Hrs' = Excel col 28
                assert nfo["mainenginehrs"] == M._scalar_str(r.main.get(28))
            assert "averagespeed" not in nfo            # form auto-calculates speed
            break

    # bunker LGO -> LSMGO, BDN qty, density MT/m3 -> kg/m3 (x1000)
    bspec = load_formspec(str(vessel.form_html), "BunkerReportForm")
    bfo = M.build_bunker_form_object(bspec, vessel, bunkers[0], aliases)
    frow = bfo["gsfueltypeandquantity"][0]
    assert frow["fuelType"] == "LSMGO"
    if M._num(bunkers[0].density) is not None:
        assert float(frow["fueldensity"]) == M._num(bunkers[0].density) * 1000
