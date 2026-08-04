#!/usr/bin/env python
"""Replay the incremental fetch by ReportingTime and verify complete-or-hold, then
calibrate the sent values against the analyst Excel.

    python tools/simulate_fetch.py

Part 1 steps through each daily fetch (grouped by ReportingTime date). At each
step the data available = all rows with ReportingTime <= that day. It runs the
real completeness check and reports what would be SENT (complete) vs HELD
(incomplete) — proving each report is emitted exactly once, only when complete.

Part 2 builds each sent report with the fully-settled data and diffs the scalar
values against the Excel (Port ignored — SQL not reachable here).
"""
from __future__ import annotations

import csv
import glob
import os
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

os.environ.setdefault("GEOFORMS_SKIP_PORT_DB", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))   # for calibrate helpers
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
csv.field_size_limit(50_000_000)

from geoforms import classification as C          # noqa: E402
from geoforms.completeness import report_completeness, sort_timeline  # noqa: E402
from geoforms.config import load_settings, load_vessel  # noqa: E402
from geoforms.datastore import Datastore           # noqa: E402
from geoforms.formobject import build_form_object   # noqa: E402
from geoforms.formspec import load_formspec         # noqa: E402
from geoforms.mapping import load_mapping           # noqa: E402
from geoforms.pipeline import REPORT_MAPPINGS       # noqa: E402
from calibrate import FIELD_MAP, compare, event_types_for  # noqa: E402

VESSEL = "eagle_passos"
LOG = "deltashare_prod.silver_slog_logabstractentries.csv"


def rt(r):
    return str(r.get("ReportingTime") or "")


def rtd(r):
    return rt(r)[:10]                # fetch day = ReportingTime date


def lt16(r):
    return str(r.get("LocalTime", ""))[:16]


def main():
    settings = load_settings()
    vessel = load_vessel(VESSEL)
    data_dir = settings.path("data_dir") / vessel.key
    all_rows = [r for r in csv.DictReader(open(data_dir / LOG, encoding="utf-8"))
                if str(r.get("ShipId", "")).split(".")[0] == str(vessel.ship_id)]

    fetch_days = sorted({rtd(r) for r in all_rows if rtd(r)})
    all_reports = [r for r in all_rows if C.is_report(r.get("EventType", ""))]
    rid = lambda r: (lt16(r), r.get("EventType"))

    print("=" * 78)
    print("PART 1 — incremental fetch replay (complete-or-hold)")
    print("=" * 78)
    print(f"{len(all_reports)} reports across {len(fetch_days)} fetch days: {fetch_days}\n")

    sent: dict = {}          # report-key -> fetch day it was sent
    first_held: dict = {}    # report-key -> first fetch day it was held
    for day in fetch_days:
        available = [r for r in all_rows if rtd(r) <= day]
        timeline = sort_timeline(available)
        newly_sent, held = [], []
        for r in sorted((x for x in available if C.is_report(x.get("EventType", ""))), key=lt16):
            if rid(r) in sent:
                continue
            ok, reason = report_completeness(r, timeline)
            if ok:
                sent[rid(r)] = day
                newly_sent.append(r)
            else:
                held.append((r, reason))
                first_held.setdefault(rid(r), day)
        print(f"--- fetch {day}: {len(available)} rows available "
              f"({len(newly_sent)} sent, {len(held)} held) ---")
        for r in newly_sent:
            waited = f"  (was held since {first_held[rid(r)]})" if rid(r) in first_held else ""
            print(f"   SENT  {r['EventType']:18} {lt16(r)}{waited}")
        for r, reason in held:
            print(f"   HELD  {r['EventType']:18} {lt16(r)}  <- {reason[:70]}")
        print()

    # integrity checks
    still_held = [rid(r) for r in all_reports if rid(r) not in sent]
    print(f"Integrity: {len(sent)}/{len(all_reports)} reports SENT, each exactly once; "
          f"{len(still_held)} never completed.")
    held_then_sent = [k for k in sent if k in first_held]
    print(f"           {len(held_then_sent)} reports were HELD first, then auto-sent once complete:")
    for k in sorted(held_then_sent, key=lambda x: x[0]):
        print(f"             {k[1]:18} {k[0]}  held {first_held[k]} -> sent {sent[k]}")

    # ---- PART 1b: send-time value stability -------------------------------- #
    # The point of complete-or-hold is that a report's emailed values never
    # change after it is sent. Prove it: for every report, build its form object
    # from ONLY the data available on its send-day, and diff against the build
    # from the fully-settled data. Any difference = a premature send.
    print("\n" + "=" * 78)
    print("PART 1b — send-time value stability (send-day build == settled build)")
    print("=" * 78)
    import pandas as pd
    _base = Datastore.load(data_dir)
    _la_aliases = [k for k in _base._frames if "logabstract" in k.lower()]
    _la_cols = list(_base._frames[_la_aliases[0]].columns)

    def _store_with(subset):
        # Replace the logabstract frame across ALL its aliases (short/medium/full
        # names all point at one DataFrame) with a subset frame, so store.rows()
        # actually returns the restricted data.
        s = Datastore.load(data_dir)
        df = pd.DataFrame(subset, columns=_la_cols, dtype=str) if subset \
            else pd.DataFrame(columns=_la_cols)
        for k in _la_aliases:
            s._frames[k] = df
        s._rows_cache = {}
        return s

    _sm: dict = {}

    def _build(r, subset):
        rk = C.report_key(r["EventType"])
        if rk not in _sm:
            m = load_mapping(REPORT_MAPPINGS[rk])
            _sm[rk] = (load_formspec(str(vessel.form_html), m.form_id), m)
        spec, m = _sm[rk]
        return build_form_object(spec, m, r, _store_with(subset), vessel).form_object

    def _norm(fo):
        import json
        return {k: (json.dumps(v, sort_keys=True) if isinstance(v, (list, dict)) else str(v))
                for k, v in fo.items()}

    differ = 0
    for r in sorted((x for x in all_rows if C.is_report(x.get("EventType", ""))), key=lt16):
        day = sent.get(rid(r))
        if not day:
            continue
        snap = [x for x in all_rows if rtd(x) <= day]
        a, b = _norm(_build(r, snap)), _norm(_build(r, all_rows))
        dk = [k for k in set(a) | set(b) if a.get(k) != b.get(k)]
        if dk:
            differ += 1
            print(f"   PREMATURE {r['EventType']:16} {lt16(r)} (sent {day}): {dk}")
    if not differ:
        print(f"All {len(sent)} reports: send-day build is byte-identical to the settled "
              f"build.\n=> No report is ever emailed with values that later change.")
    else:
        print(f"\n{differ} report(s) would be sent with non-final values — investigate.")

    # ---- PART 2: value calibration on the settled data ----
    print("\n" + "=" * 78)
    print("PART 2 — value calibration vs Excel (Port ignored)")
    print("=" * 78)
    store = Datastore.load(data_dir)
    xlf = [x for x in glob.glob(str(data_dir / "*.xlsx")) if "2026-07-31" in x][0]
    import openpyxl
    ws = openpyxl.load_workbook(xlf, data_only=True)["Vessel Report Template"]
    xr = list(ws.iter_rows(values_only=True))
    H = [("" if c is None else str(c)) for c in xr[2]]
    xi = {h: i for i, h in enumerate(H)}

    def xg(row, k):
        i = xi.get(k)
        return "" if i is None or i >= len(row) or row[i] is None else str(row[i]).strip()

    def excel_key(s):
        import re
        m = re.match(r"(\d{2})-(\d{2})-(\d{4}) (\d{2}):(\d{2})", s)
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)} {m.group(4)}:{m.group(5)}" if m else None

    la_index = {}
    for r in store.rows("logabstractentries"):
        if C.is_report(r.get("EventType", "")):
            la_index[(C.report_key(r["EventType"]), r["LocalTime"][:16])] = r

    seen = set()
    stats = defaultdict(lambda: defaultdict(int))
    mism = []
    matched = 0
    smcache = {}
    for row in xr[3:]:
        if not row or not xg(row, "Form Identifier"):
            continue
        key = (xg(row, "Form Identifier"), xg(row, "Report Date/Time"), xg(row, "Location"))
        if key in seen:
            continue
        seen.add(key)
        ets = event_types_for(xg(row, "Form Identifier"), xg(row, "Location"))
        rkey = C.report_key(ets[0]) if ets else None
        if not rkey:
            continue
        la = la_index.get((rkey, excel_key(xg(row, "Report Date/Time"))))
        if la is None:
            continue
        matched += 1
        if rkey not in smcache:
            m = load_mapping(REPORT_MAPPINGS[rkey])
            smcache[rkey] = (load_formspec(str(vessel.form_html), m.form_id), m)
        spec, mp = smcache[rkey]
        fo = build_form_object(spec, mp, la, store, vessel).form_object
        for xc, hf in FIELD_MAP.items():
            if xc == "Port":
                continue                      # ignore (SQL not reachable)
            if hf not in spec.fields:
                continue
            st = compare(xc, xg(row, xc), str(fo.get(hf, "")))
            stats[xc][st] += 1
            if st == "MISMATCH" and len(mism) < 60:
                mism.append((xg(row, "Form Identifier"), excel_key(xg(row, "Report Date/Time")),
                             xc, xg(row, xc), str(fo.get(hf, ""))))

    print(f"Matched {matched} Excel reports to data. Port column ignored.\n")
    print(f"{'FIELD':30}{'OK':>5}{'MISMATCH':>9}{'EXCEL_ONLY':>11}{'MINE_ONLY':>10}{'BOTH_MT':>8}")
    print("-" * 73)
    for xc in FIELD_MAP:
        if xc == "Port":
            continue
        c = stats[xc]
        if c:
            print(f"{xc:30}{c['OK']:>5}{c['MISMATCH']:>9}{c['EXCEL_ONLY']:>11}{c['MINE_ONLY']:>10}{c['BOTH_EMPTY']:>8}")
    ok = sum(c["OK"] for x, c in stats.items() if x != "Port")
    mm = sum(c["MISMATCH"] for x, c in stats.items() if x != "Port")
    print(f"\nBoth-valued comparisons: {ok + mm}  ({ok} OK, {mm} MISMATCH -> "
          f"{100 * ok / max(1, ok + mm):.1f}% match, Port excluded)")
    if mism:
        print(f"\nMismatches ({len(mism)}):")
        for f, lt, xc, xv, mv in mism:
            print(f"  [{f} {lt}] {xc}: excel={xv!r} mine={mv!r}")


if __name__ == "__main__":
    main()
