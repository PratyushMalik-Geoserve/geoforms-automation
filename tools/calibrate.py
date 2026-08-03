#!/usr/bin/env python
"""Wider calibration harness: compare generated form values against the analyst
Excel across the whole window, per report type, and verify the source-row export.

    python tools/calibrate.py                 # all distinct Excel reports
    python tools/calibrate.py --limit 40      # sample the first 40
    python tools/calibrate.py --show-mismatch # print concrete mismatches

For every matched report it builds the form object exactly as the pipeline does,
diffs the scalar fields against the Excel (numbers with tolerance, positions and
datetimes by value not format, form-absent fields flagged separately), and
checks that output/<vessel>/source/<...>.csv holds exactly the raw rows the
aggregate used (report row + its coverage-window event rows).
"""
from __future__ import annotations

import argparse
import csv
import glob
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
csv.field_size_limit(50_000_000)

import openpyxl  # noqa: E402

from geoforms import classification as C  # noqa: E402
from geoforms.aggregate import aggregate_report  # noqa: E402
from geoforms.config import load_settings, load_vessel  # noqa: E402
from geoforms.datastore import Datastore  # noqa: E402
from geoforms.formobject import build_form_object  # noqa: E402
from geoforms.formspec import load_formspec  # noqa: E402
from geoforms.mapping import load_mapping  # noqa: E402
from geoforms.pipeline import REPORT_MAPPINGS, _window_rows, _export_source  # noqa: E402

# Excel column -> HTML form field (scalars present in the forms).
FIELD_MAP = {
    "Voyage No": "voyagenumber", "Port": "port", "Report Date/Time": "reporttime",
    "Latitude": "latitude", "Longitude": "longitude", "Within Ice Edge": "withiniceedge",
    "Refuge Port Call": "refugeportcall", "Vessel Condition": "vesselcondition",
    "CP Speed": "cpspeed", "Observed Distance": "observeddistancesincelastreport",
    "Engine Distance": "enginedistance", "Dist By Speed Log": "distbyspeedlognm",
    "Slip": "slip", "Main Engine Hrs": "mainenginehrs", "Steaming Hrs": "steaminghours",
    "Obs Speed": "reportedspeed", "ME Counter": "mainenginerevs", "Average KW": "averagekw",
    "ME Output %": "meoutput", "Gen FW Hrs": "fwgeneratorhours",
    "Avg Cargo Temp (°C)": "avgcargotemp", "Heading": "heading", "Aux Boiler Hrs": "auxboilerhours",
    "Incinerator Hrs": "Incineratorhours", "FWD Draft (m)": "fwddraft", "AFT Draft (m)": "aftdraft",
    "MID Draft (m)": "meandraft", "Cargo Quantity (MT)": "cargoonboard", "DWT (MT)": "dwt",
    "Displacement (MT)": "displacement", "Miles in SECA": "milesinseca", "Water Type": "watertype",
}
# Excel Form Identifier + Location -> logabstract EventType(s)
def event_types_for(form_id: str, location: str) -> list[str]:
    if form_id == "Arrival":
        return ["EndOfSeaPassage"]
    if form_id == "Departure":
        return ["BeginOfSeaPassage"]
    if form_id == "Noon":
        return ["NoonSea"] if location == "At Sea" else ["NoonPort", "NoonRiver", "NoonStoppage"]
    return []


# ----- value normalisation / comparison ----------------------------------- #
def _pos_to_deg(s: str):
    m = re.match(r"\s*(\d+)[°\s]+(\d+(?:\.\d+)?)'(?:\s*(\d+(?:\.\d+)?)\")?\s*([NSEW])", s)
    if not m:
        return None
    d, mins, secs, hemi = m.groups()
    val = float(d) + float(mins) / 60 + (float(secs) / 3600 if secs else 0)
    return -val if hemi in ("S", "W") else val


def _dt_to_utc(s: str):
    s = s.strip()
    for fmt in ("%d-%m-%Y %H:%M%z", "%Y-%m-%dT%H:%M:%S%z", "%d-%m-%Y %H:%M"):
        try:
            dt = datetime.strptime(s.replace("Z", "+0000") if fmt.endswith("%z") else s,
                                   fmt.replace(":", "") if False else fmt)
            return dt
        except ValueError:
            continue
    # colon-in-offset variants
    try:
        return datetime.fromisoformat(s.replace(" ", "T"))
    except ValueError:
        return None


def compare(excel_col: str, xv: str, mv: str) -> str:
    """Return OK / MISMATCH / FORM_ABSENT / BOTH_EMPTY / EXCEL_ONLY / MINE_ONLY."""
    xv, mv = (xv or "").strip(), (mv or "").strip()
    if not xv and not mv:
        return "BOTH_EMPTY"
    if xv and not mv:
        return "EXCEL_ONLY"          # (often: form lacks the field)
    if mv and not xv:
        return "MINE_ONLY"
    if excel_col in ("Latitude", "Longitude"):
        a, b = _pos_to_deg(xv), _pos_to_deg(mv)
        return "OK" if (a is not None and b is not None and abs(a - b) < 0.02) else "MISMATCH"
    if excel_col == "Report Date/Time":
        a, b = _dt_to_utc(xv), _dt_to_utc(mv)
        if a and b and a.utcoffset() is not None and b.utcoffset() is not None:
            return "OK" if a == b else "MISMATCH"
        return "OK" if (a and b and a.replace(tzinfo=None) == b.replace(tzinfo=None)) else "MISMATCH"
    # numeric?
    try:
        fa = float(re.split(r"[°\s]", xv)[0])
        fb = float(re.split(r"[°\s]", mv)[0])
        tol = max(0.05, abs(fa) * 0.02)
        return "OK" if abs(fa - fb) <= tol else "MISMATCH"
    except ValueError:
        pass
    return "OK" if xv.casefold() == mv.casefold() else "MISMATCH"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--vessel", default="eagle_passos")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--show-mismatch", action="store_true")
    ap.add_argument("--export-check", type=int, default=8,
                    help="how many reports to also run through the source-row export check")
    ap.add_argument("--no-db", action="store_true",
                    help="skip the SQL Server port lookup (ports show as UNLOCODEs)")
    a = ap.parse_args(argv)

    from geoforms.config import load_dotenv
    load_dotenv()                              # pick up SQL creds from .env
    if a.no_db:
        os.environ["GEOFORMS_SKIP_PORT_DB"] = "1"

    settings = load_settings()
    vessel = load_vessel(a.vessel)
    store = Datastore.load(settings.path("data_dir") / vessel.key)
    la_rows = store.rows("logabstractentries")

    # index logabstract report rows by (report_key, LocalTime[:16])
    la_index = {}
    for r in la_rows:
        if C.is_report(r.get("EventType", "")):
            la_index[(C.report_key(r["EventType"]), r["LocalTime"][:16])] = r

    # distinct Excel reports
    wb = openpyxl.load_workbook(glob.glob(str(settings.path("data_dir") / vessel.key / "*.xlsx"))[0], data_only=True)
    ws = wb["Vessel Report Template"]
    xr = list(ws.iter_rows(values_only=True))
    H = [("" if c is None else str(c)) for c in xr[2]]
    idx = {h: i for i, h in enumerate(H)}

    def g(row, k):
        i = idx.get(k)
        return "" if i is None or i >= len(row) or row[i] is None else str(row[i]).strip()

    seen = set()
    reports = []
    for row in xr[3:]:
        if not row or not g(row, "Form Identifier"):
            continue
        key = (g(row, "Form Identifier"), g(row, "Report Date/Time"), g(row, "Location"))
        if key in seen:
            continue
        seen.add(key)
        reports.append(row)

    # cache formspec/mapping per report key
    spec_cache, map_cache = {}, {}

    def get_sm(rkey):
        if rkey not in map_cache:
            map_cache[rkey] = load_mapping(REPORT_MAPPINGS[rkey])
            spec_cache[rkey] = load_formspec(str(vessel.form_html), map_cache[rkey].form_id)
        return spec_cache[rkey], map_cache[rkey]

    stats = defaultdict(Counter)         # field -> Counter(status)
    per_type = Counter()
    mismatches = []
    matched = missing = 0
    export_ok = export_fail = 0
    checked_reports = 0

    # convert excel ReportDateTime "01-12-2025 12:00-03:00" -> logabstract LocalTime[:16]
    def excel_dt_key(s: str):
        m = re.match(r"(\d{2})-(\d{2})-(\d{4}) (\d{2}):(\d{2})", s)
        if not m:
            return None
        dd, mm, yy, hh, mi = m.groups()
        return f"{yy}-{mm}-{dd} {hh}:{mi}"

    todo = reports[: a.limit] if a.limit else reports
    for xrow in todo:
        form_id = g(xrow, "Form Identifier")
        loc = g(xrow, "Location")
        ets = event_types_for(form_id, loc)
        rkey = C.report_key(ets[0]) if ets else None
        if not rkey:
            continue
        lt = excel_dt_key(g(xrow, "Report Date/Time"))
        la = la_index.get((rkey, lt))
        if la is None:
            missing += 1
            continue
        matched += 1
        per_type[form_id + ("/" + loc if loc else "")] += 1
        spec, mp = get_sm(rkey)
        fo = build_form_object(spec, mp, la, store, vessel).form_object
        for xc, hf in FIELD_MAP.items():
            if hf not in spec.fields:      # this form doesn't have the field
                status = "FORM_ABSENT" if g(xrow, xc) else "N/A"
            else:
                status = compare(xc, g(xrow, xc), str(fo.get(hf, "")))
            if status == "N/A":
                continue
            stats[xc][status] += 1
            if status == "MISMATCH" and len(mismatches) < 40:
                mismatches.append((form_id, lt, xc, g(xrow, xc), str(fo.get(hf, ""))))

        # ---- source-row export check ----
        if checked_reports < a.export_check:
            checked_reports += 1
            rows_used = _window_rows(store, la)
            stem = f"_caltest_{rkey}_{(lt or '').replace(':', '').replace(' ', 'T')}"
            path = _export_source(settings, vessel.key, stem, rows_used)
            exported = list(csv.DictReader(open(path, encoding="utf-8")))
            used_ids = {str(r.get("Id")) for r in rows_used}
            exp_ids = {str(r.get("Id")) for r in exported}
            if used_ids == exp_ids and la.get("Id") in exp_ids:
                export_ok += 1
            else:
                export_fail += 1
            Path(path).unlink(missing_ok=True)

    # ---- report ----
    print(f"\n{'='*74}\nWIDER CALIBRATION — {vessel.key}\n{'='*74}")
    print(f"Excel distinct reports: {len(reports)} | matched to data: {matched} | no data row: {missing}")
    print("By type:", dict(per_type))
    print(f"\nSource-row export check: {export_ok}/{export_ok + export_fail} reports had their exact "
          f"raw rows (report + coverage-window events) written out and re-readable.\n")

    print(f"{'FIELD':30}{'OK':>5}{'MISMATCH':>9}{'FORM_ABSENT':>12}{'EXCEL_ONLY':>11}{'MINE_ONLY':>10}{'BOTH_MT':>8}")
    print("-" * 85)
    for xc in FIELD_MAP:
        c = stats[xc]
        if not c:
            continue
        print(f"{xc:30}{c['OK']:>5}{c['MISMATCH']:>9}{c['FORM_ABSENT']:>12}"
              f"{c['EXCEL_ONLY']:>11}{c['MINE_ONLY']:>10}{c['BOTH_EMPTY']:>8}")

    tot_ok = sum(c["OK"] for c in stats.values())
    tot_mm = sum(c["MISMATCH"] for c in stats.values())
    print(f"\nField comparisons where both had a value: {tot_ok + tot_mm}  "
          f"({tot_ok} OK, {tot_mm} MISMATCH -> {100*tot_ok/max(1,tot_ok+tot_mm):.1f}% match)")

    if a.show_mismatch and mismatches:
        print(f"\nMismatches ({len(mismatches)} shown):")
        for form_id, lt, xc, xv, mv in mismatches:
            print(f"  [{form_id} {lt}] {xc}: excel={xv!r} mine={mv!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
