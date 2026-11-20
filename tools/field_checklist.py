#!/usr/bin/env python
"""Regenerate FIELD_CHECKLIST.md: every form field of the four API reports, how
it is filled (mapping / builder / constant / auto), how often it is ACTUALLY
filled on the Eagle fleet, and why a blank field stays blank.

    python tools/field_checklist.py                # measure on archive samples
    python tools/field_checklist.py --sample 80    # bigger sample per vessel/report
    python tools/field_checklist.py --no-measure   # structure + reasons only

The default measurement rebuilds 1,200 forms and takes around 10 minutes.

Measurement rebuilds forms IN MEMORY (nothing is written to output/ or state/,
nothing is sent) from each vessel's widest archived extract
(data/<vessel>/_archive/*/), sampling reports from 2025-01-01 on (the pre-2025
rows carry the -8 h LocalTime source defect). Bunker fill rates are counted from
the bunker forms already generated in output/<vessel>/json/.
"""
import argparse
import glob
import json
import random
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

from geoforms import classification as C          # noqa: E402
from geoforms import enrich                         # noqa: E402
from geoforms.config import load_vessel             # noqa: E402
from geoforms.formspec import META_NAMES, load_formspec   # noqa: E402
from geoforms.mapping import load_mapping           # noqa: E402
from geoforms.pipeline import REPORT_MAPPINGS       # noqa: E402

FORM_VESSEL = "eagle_passos"          # form HTML used for the field list
FLEET = ["eagle_halifax", "eagle_hamilton", "eagle_hanover", "eagle_hatteras", "eagle_helsinki",
         "eagle_lyon", "eagle_paraiso", "eagle_passos", "eagle_paulinia", "eagle_petrolina"]
REPORTS = ["noon", "arrival", "departure", "bunker"]
META = set(META_NAMES)

# --------------------------------------------------------------------------- #
# Fields filled in CODE (not, or not only, by a mapping binding)
# --------------------------------------------------------------------------- #
_EP = "enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine"
BUILT = {
    "firstname": "officers extract (Master in command at the report time), else vessel config",
    "lastname": "officers extract (Master in command at the report time), else vessel config",
    "port": "current port call matched to the ports master (code / name / position / port review); blank at sea",
    "cargoonboard": "last non-empty TotalCargoWeight at/before the report, kg -> MT",
    "cpspeed": "speedorder.py: the report's linked voyage speed order, m/s -> kn",
    "observeddistancesincelastreport": "window sum of DistanceOverGround since the last report (blank for berth noons)",
    "distbyspeedlognm": "window sum of DistanceThroughWater since the last report",
    "mainenginehrs": "window SeaPassageTime excluding stoppages (noon at sea / arrival only)",
    "steaminghours": "window SeaPassageTime + stoppage time (noon at sea / arrival only)",
    "scavengeairpressuremmwg": _EP + " ScavAirPressure, Pa -> mmWG",
    "meaircoolerairtempoutdegc": _EP + " ScavAirTemp (after the cooler), K -> degC",
    "meaircoolerwatertempin": _EP + " AirCoolantTemp, K -> degC",
    "metorque": _EP + " Power / (2*pi*RPM), N*m",
    "metchrgrrpm": _EP + " turbocharger Speed, rev/s x 60",
    "egbexhgastempin": _EP + " turbocharger ExhaustTempAfter (= EGB inlet), K -> degC",
    "dropafteraircooler": _EP + " turbocharger PressureDrop, Pa -> mmWG",
}
BUILT_TABLES = {
    "atseabunkerrobdetails": "aggregate.py FUEL_SPEC: ROB + consumption per machine, grade-TOTAL columns, kg -> MT",
    "inportbunkerrobdetails": "aggregate.py FUEL_SPEC: ROB + consumption per machine, grade-TOTAL columns, kg -> MT",
    "atseaeventrobdetails": "aggregate.py: events in the window (maneuvers / cargo ops / idle) with prorated fuel",
    "inporteventrobdetails": "aggregate.py: events in the window (maneuvers / cargo ops / idle) with prorated fuel",
    "fuelchangeoverrob": "aggregate.py: Begin/EndFuelChangeOver pairs clipped to the window",
}
# Values the mapping binds on the report row and the builder then completes from
# other rows when the row itself has none.
CARRY = {
    "latitude": "in-port carry-forward of the last report's fix",
    "longitude": "in-port carry-forward of the last report's fix",
    "vesselcondition": "overridden from cargo onboard (> 1,000 MT = Laden)",
    "dwt": "carried forward when the row has none",
    "displacement": "carried forward when the row has none",
    "fwddraft": "carried forward when the row has none",
    "aftdraft": "carried forward when the row has none",
    "meandraft": "carried forward when the row has none",
    "reportedspeed": "noon at sea = window average; arrival/departure = AverageSpeedSinceLastReport",
}
BUNKER_BUILT = {
    "port": "pipeline: fuels.BdnLocation matched to the ports master, else nearest port / port review",
    "reporttime": "pipeline: the matched Bunkering event's LocalTime + offset",
    "voyagenumber": "pipeline: the Bunkering event's VoyageName, digits kept verbatim "
                    "(new: on 222 of 224 archived bunkerings; the % below predates it)",
    "gsfueltypeandquantity": "pipeline: fuels BDN rows (type, BDN no., density, sulphur %, viscosity cSt) + Bunkering masses",
    "firstname": "officers extract / vessel config",
    "lastname": "officers extract / vessel config",
}

# --------------------------------------------------------------------------- #
# Why a blank field stays blank.
#   N = no source in the API data (checked against the 2-year Eagle archive)
#   E = the source column exists but is (almost) never populated
#   H = on hold: data exists, waiting on a decision
# --------------------------------------------------------------------------- #
H_BLEND = "on hold: blend / biofuel handling (needs the blend register + fuel-type code)"
REASON = {
    "stslocation": ("N", "no STS location in the source (STS Operation is fixed to No)"),
    "expectedrobandintake": ("N", "no planned arrival ROB / max intake in the source"),
    "enginedistance": ("N", "needs propeller pitch x revolutions; pitch is a ratio on 4 vessels only - left for the crew"),
    "mainenginerevs": ("H", "on hold: PropellerOperations.RevolutionCounter exists; the analyst leaves ME counter blank"),
    "milesinseca": ("H", "on hold: could sum distance on rows flagged in an ECA; the analyst leaves it blank"),
    "fwgeneratorhours": ("N", "no fresh-water generator running hours in the source"),
    "Incineratorhours": ("N", "only incinerator fuel mass exists, no running hours"),
    "meaircoolerairtempindegc": ("N", "no main-engine charge-air temperature before the cooler (ChargeAirTemp is on the A/Es only)"),
    "meaircoolerwatertempout": ("N", "no air cooler water outlet temperature in the source"),
    "egbexhgastempoutdegc": ("N", "no exhaust gas boiler outlet temperature in the source"),
    "fueltempatflowmeter": ("N", "no fuel temperature at the flowmeter in the source"),
    "sterntubelublosttosealtr": ("N", "only a stern-tube oil ROB exists (one vessel, constant 0.5), no loss figure"),
    "totalbilgewatertankrobcubm": ("N", "bilge is only a filling ratio (%), no volume"),
    "seadirection": ("H", "on hold: WindWaveDir is never filled; could assume the wind direction"),
    "twentyfourhrsotherconstypereasonduration": ("H", "on hold: could be text from FuelConsumptions reasons"),
    "slopswater": ("N", "only a total SlopRob (7 rows, one vessel); no water/oil split"),
    "slopsoil": ("N", "only a total SlopRob (7 rows, one vessel); no water/oil split"),
    "charterercleaningchemicalsrob": ("N", "charterer desk entry; not in the source"),
    "charterercleaningkitonboard": ("N", "charterer desk entry; not in the source"),
    "hourscargotankheatingmaintained": ("N", "cargo-tank heating/cleaning is not in the source"),
    "numberoftanksheatingmaintained": ("N", "cargo-tank heating/cleaning is not in the source"),
    "hourscargotankheatingincreased": ("N", "cargo-tank heating/cleaning is not in the source"),
    "numberoftanksheatingincreased": ("N", "cargo-tank heating/cleaning is not in the source"),
    "hourscargotankscleaned": ("N", "cargo-tank heating/cleaning is not in the source"),
    "numberoftankscleaned": ("N", "cargo-tank heating/cleaning is not in the source"),
    "scrubberinoperation": ("N", "no scrubber data on the Eagle fleet"),
    "currentmodeofscrubber": ("N", "no scrubber data on the Eagle fleet"),
    "Supplier": ("E", "BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)"),
    "bargename": ("E", "BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)"),
    "bargealongside": ("E", "BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)"),
    "bunkerhoseconnected": ("E", "BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)"),
    "commencedbunkering": ("E", "BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)"),
    "bunkerhosedisconnected": ("E", "BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)"),
    "bargecasteoff": ("E", "BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)"),
    "bdnbiofuel": ("H", H_BLEND),
}
# Mapped fields that are still (nearly) always blank, and why.
MAPPED_NOTE = {
    "avgcargotemp": "AverageCargoTemperature is never populated on the Eagle fleet",
    "shoreelectricitykwhrs": "ShorePowerWork is never populated on the Eagle fleet",
    "shoreelectricityrunninghrs": "ShorePowerDuration only while on shore power (rare)",
    "slopsrob": "SlopRob: 7 rows on one vessel in two years",
    "freshwaterreceived": "only when water was received",
    "portetd": "EtdEts is on about a quarter of in-port rows",
    "igsrunninghours": "only while the IGS ran (in port)",
    "swell": "needs a swell height AND period; swell is reported on a minority of reports",
    "swellheight": "swell is reported on a minority of reports (mostly 5 vessels)",
    "swelldirection": "swell is reported on a minority of reports (mostly 5 vessels)",
}
# Table columns that stay blank, and why.
TABLE_COL_NOTE = {
    ("atseabunkerrobdetails", "maneuver"): "H",
    ("upcomingPorts", "via"): "N",
    ("berthingdetails", "ltallfast"): "N",
    ("berthingdetails", "berthnameship"): "N",
}
TABLE_NOTES = {
    "atseabunkerrobdetails": [
        "Operation-based columns (maneuver, loaddischarge, deballast, cargoheating, tankcleaning, flushing): "
        "**H** on hold - FuelConsumptions.ReasonKey has the split; needs a no-double-count decision.",
        "lcv / viscosity: **H** on hold - per-BDN values exist; needs the BDN-in-use decision.",
        "Blend (biofuel) ROB / consumption: **H** " + H_BLEND + ".",
    ],
    "atseaeventrobdetails": ["remarks: **N** free text, no source. Start position is only set for logged events "
                             "(cargo / idle slices have no fix of their own)."],
    "upcomingPorts": ["via: **N** no source. ETA only when the crew reported one and it is still ahead "
                      "(about 40% of passage reports). No table when the destination is not in the ports master."],
    "berthingdetails": ["ltallfast: **N** no all-fast time in the source. berthnameship: **N** the source has one "
                        "free-text terminal/berth value, sent as terminalnamests. Tugs only when recorded (~4%)."],
    "gsfueltypeandquantity": ["Blend BDNs are mislabelled as the light fuel with no quantity: **H** " + H_BLEND + "."],
}
TABLE_NOTES["inportbunkerrobdetails"] = TABLE_NOTES["atseabunkerrobdetails"]
TABLE_NOTES["inporteventrobdetails"] = TABLE_NOTES["atseaeventrobdetails"]


# --------------------------------------------------------------------------- #
# Measurement
# --------------------------------------------------------------------------- #
def _filled(v) -> bool:
    return v not in (None, "", [], {})


def measure(sample: int):
    """Rebuild sampled archived reports per vessel; return
    ({report: Counter(field -> forms filled)}, {report: forms}, {report: Counter(table.col)})."""
    import pandas as pd
    from geoforms.datastore import Datastore
    from geoforms.formobject import build_form_object

    fill, cols, tot = defaultdict(Counter), defaultdict(Counter), Counter()
    rnd = random.Random(7)
    for v in FLEET:
        vessel = load_vessel(v)
        live = Datastore.load(_ROOT / "data" / v)
        frames = dict(live._frames)
        arch = sorted(glob.glob(str(_ROOT / "data" / v / "_archive" / "*" / "*logabstractentries*.csv")),
                      key=lambda f: Path(f).stat().st_size)
        if arch:
            la = pd.read_csv(arch[-1], dtype=str, low_memory=False)
            erf = arch[-1].replace("logabstractentries", "eventreports")
            er = pd.read_csv(erf, dtype=str, low_memory=False) if Path(erf).exists() else None
            for k in list(frames):
                if k.endswith("logabstractentries"):
                    frames[k] = la
                if er is not None and k.endswith("eventreports"):
                    frames[k] = er
        store = Datastore(frames)
        rows = store.rows("logabstractentries")
        for rk in ("noon", "arrival", "departure"):
            m = load_mapping(REPORT_MAPPINGS[rk])
            spec = load_formspec(str(vessel.form_html), m.form_id)
            cand = [r for r in rows if C.report_key(r.get("EventType", "")) == rk
                    and str(r.get("LocalTime", "")) >= "2025-01-01"]
            for r in rnd.sample(cand, min(sample, len(cand))):
                fo = build_form_object(spec, m, r, store, vessel).form_object
                tot[rk] += 1
                for n, val in fo.items():
                    if _filled(val):
                        fill[rk][n] += 1
                    if isinstance(val, list):
                        seen = {c for row in val if isinstance(row, dict)
                                for c, x in row.items() if _filled(x)}
                        for c in seen:
                            cols[rk][f"{n}.{c}"] += 1
        print(f"  measured {v}", flush=True)
    # bunker: forms the pipeline already generated
    for f in glob.glob(str(_ROOT / "output" / "eagle_*" / "json" / "bunker_*.json")):
        d = json.load(open(f, encoding="utf-8"))
        tot["bunker"] += 1
        for n, val in d.items():
            if _filled(val):
                fill["bunker"][n] += 1
            if isinstance(val, list):
                seen = {c for row in val if isinstance(row, dict) for c, x in row.items() if _filled(x)}
                for c in seen:
                    cols["bunker"][f"{n}.{c}"] += 1
    return fill, tot, cols


# --------------------------------------------------------------------------- #
# Render
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=40, help="reports per vessel per report type")
    ap.add_argument("--no-measure", action="store_true")
    a = ap.parse_args()

    fill, tot, cols = (defaultdict(Counter), Counter(), defaultdict(Counter))
    if not a.no_measure:
        print("Measuring fill rates (in memory, nothing is written or sent)...")
        fill, tot, cols = measure(a.sample)

    def pct(rk, name):
        if not tot[rk]:
            return ""
        return f" - **{100 * fill[rk][name] / tot[rk]:.0f}%**"

    vessel = load_vessel(FORM_VESSEL)
    win = {"departure": (set(enrich.DEPARTURE_LEVELS), set(enrich.DEPARTURE_FLOWS)),
           "arrival": (set(enrich.ARRIVAL_LEVELS), set())}
    lines = [
        "# Field coverage checklist - Eagle fleet (API vessels)", "",
        f"Auto-generated {date.today().isoformat()} by `python tools/field_checklist.py`. Do not edit by hand.", "",
        "Field list from the EAGLE PASSOS form HTML (the Eagle forms share one template).",
    ]
    if tot:
        lines += [
            f"Fill % = share of forms where the field has a value, measured by rebuilding a random sample "
            f"of reports from 2025-01-01 on ({a.sample} per vessel per report type, all 10 Eagle vessels; "
            f"noon {tot['noon']}, arrival {tot['arrival']}, departure {tot['departure']} forms) with the "
            f"current code, in memory. Bunker % is counted from the {tot['bunker']} bunker forms already "
            f"generated in output/ (built before the bunker voyage-number change).",
        ]
    lines += [
        "", "Legend: `[x]` filled by the pipeline | `[ ]` left blank for the crew / analyst.",
        "Sources: `map` = mappings/*.yaml binding (`eventdata:` = the linked EventReportData blob) | "
        "`code` = set by the builder | `const` = fixed value | `auto` = form HTML metadata.",
        "Blank-field reasons: **N** = no source in the API data (checked against the two-year Eagle archive) | "
        "**E** = the source has the field but it is (almost) never populated | "
        "**H** = on hold, data exists but waiting on a decision.", "",
    ]
    intro, lines = lines, []
    summary = []
    for rk in REPORTS:
        m = load_mapping(REPORT_MAPPINGS[rk])
        spec = load_formspec(str(vessel.form_html), m.form_id)
        lines.append(f"\n## {rk.upper()}  ({m.form_id}) - {len(spec.fields)} fields\n")
        cur = None
        n_fill = n_blank = 0
        cats = Counter()
        lv, fl = win.get(rk, (set(), set()))
        for name, f in spec.fields.items():
            if f.section != cur:
                cur = f.section
                lines.append(f"\n**{cur}**\n")
            p = pct(rk, name)
            fm = m.fields.get(name)
            src = None
            if name in META:
                src = "auto: form HTML"
            elif rk == "bunker" and name in BUNKER_BUILT:
                src = "code: " + BUNKER_BUILT[name]
            elif rk != "bunker" and name in BUILT:
                src = "code: " + BUILT[name]
            elif fm is not None and fm.has_const:
                src = f"const: {fm.const!r}"
            elif fm is not None and fm.source is not None and name not in ("port",):
                s = ", ".join(fm.source) if isinstance(fm.source, list) else fm.source
                tr = fm.transform or "auto"
                src = f"map: {'eventdata:' if fm.table == 'eventdata' else ''}{s} -> {tr}"
                if fm.fallback is not None:
                    fb = fm.fallback
                    fs_ = ", ".join(fb.source) if isinstance(fb.source, list) else fb.source
                    src += f", else {'eventdata:' if fb.table == 'eventdata' else ''}{fs_}"
                if name in CARRY:
                    src += f"; code: {CARRY[name]}"
                if name in lv:
                    src += "; code: latest value in the window when the report row has none"
                if name in fl:
                    src += "; code: window sum when the report row has none"
                if fm.verify:
                    src += " _(verify: unit/column still unconfirmed)_"
                if name in MAPPED_NOTE:
                    src += f" - note: {MAPPED_NOTE[name]}"
            elif f.is_table and rk != "bunker" and name in BUILT_TABLES:
                src = "code: " + BUILT_TABLES[name]
            elif f.is_table and (m.tables.get(name) or {}).get("builder", "manual") not in ("manual", "skip"):
                b = m.tables[name]["builder"]
                src = f"code: enrich.{b}" if b in ("upcoming_ports", "berthing_details") else f"table: {b}"

            kind = "table" if f.is_table else f.type
            if src:
                lines.append(f"- [x] `{name}` [{kind}] - {src}{p}")
                n_fill += 1
                if f.is_table and fill[rk][name] >= 5:   # enough forms to judge its columns
                    blank = [c for c in (f.table_columns or []) if cols[rk][f"{name}.{c}"] == 0]
                    if blank:
                        lines.append(f"  - columns never filled in the sample: {', '.join(blank)}")
                for note in TABLE_NOTES.get(name, []) if f.is_table else []:
                    lines.append(f"  - {note}")
            else:
                cat, reason = REASON.get(name, ("N", "no matching field in the API data"))
                lines.append(f"- [ ] `{name}` [{kind}] - **{cat}**: {reason}")
                for note in TABLE_NOTES.get(name, []) if f.is_table else []:
                    lines.append(f"  - {note}")
                n_blank += 1
                cats[cat] += 1
        summary.append((rk, len(spec.fields), n_fill, n_blank, cats))

    head = ["", "## Summary", "", "| Report | Fields | Filled by pipeline | Left blank | N (no source) | E (never populated) | H (on hold) |",
            "|---|---|---|---|---|---|---|"]
    for rk, t, nf, nb, c in summary:
        head.append(f"| {rk} | {t} | {nf} | {nb} | {c['N']} | {c['E']} | {c['H']} |")
    out = _ROOT / "FIELD_CHECKLIST.md"
    out.write_text("\n".join(intro + head + lines) + "\n", encoding="utf-8")
    print(f"Wrote {out.name}")
    for rk, t, nf, nb, c in summary:
        print(f"  {rk:10} fields {t:4}  filled {nf:4}  blank {nb:4}  (N {c['N']}, E {c['E']}, H {c['H']})")


if __name__ == "__main__":
    main()
