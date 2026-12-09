"""Form fields that need more than the report row and its own event blob.

The mapping files bind a field to a column of the REPORT row (or its linked
EventReportData). Some values are recorded elsewhere:

  * Departure (BeginOfSeaPassage) rows carry no fresh water / sludge / bilge /
    IGS / shore-power / stand-by-engine figures: they are on the `Departure`
    event row (and the other event rows) just before it.
  * Arrival (EndOfSeaPassage) rows carry no heading / sludge / bilge figures:
    the last report or event row before it has them.
  * Main-engine gauge readings come with a separate `EnginePerformanceStatus`
    event logged at (or within an hour of) the noon.
  * The Upcoming Ports table is the report's own Destination / ETA / distance
    to go / intended speed; the Berthing table is assembled from the port
    call's Arrival (berthing) and Departure (unberthing) events.

Every function only ADDS values the form object does not already have.
"""
from __future__ import annotations

import math
from datetime import timedelta
from typing import Any, Callable

from . import classification as C
from . import transforms as T
from .eventdata import parse_event_report_data

# A form's datetime offset must be a real UTC offset; anything outside this is a
# source LocalTime defect (e.g. the pre-2025 -16:00 rows) and is not sent.
_MIN_OFFSET_MIN, _MAX_OFFSET_MIN = -12 * 60, 14 * 60

# Departure: LEVEL readings (ROB / tank %) -> the latest value in the window;
# FLOW figures (produced / consumed / received / running hours) -> the window sum.
DEPARTURE_LEVELS = ("freshwaterrob", "totalsludgetankrobcubm", "totalsludgetankcontentofmax",
                    "totalbilgewatertankrobcubm", "totalbilgewatertankcontentofmax",
                    "sbeengineatberth")
DEPARTURE_FLOWS = ("dailyfwproduction", "freshwaterconsumed", "freshwaterreceived",
                   "igsrunninghours", "shoreelectricityrunninghrs")
# Arrival: the last reading at/before the end of sea passage.
ARRIVAL_LEVELS = ("heading", "totalsludgetankrobcubm", "totalsludgetankcontentofmax",
                  "totalbilgewatertankrobcubm", "totalbilgewatertankcontentofmax")

# Engine-performance event accepted when within this of the report's UTC.
EP_TOLERANCE = timedelta(hours=1)
_PA_PER_MMWG = 9.80665


# --------------------------------------------------------------------------- #
# Row-window helpers (rows sorted by LocalTime, SortNumber)
# --------------------------------------------------------------------------- #
def _index_of(row: dict, rows: list[dict]) -> int | None:
    rid, rlt = str(row.get("Id")), str(row.get("LocalTime"))
    return next((k for k, r in enumerate(rows)
                 if str(r.get("Id")) == rid and str(r.get("LocalTime")) == rlt), None)


def report_window(row: dict, rows: list[dict]) -> tuple[list[dict], dict | None]:
    """(rows after the previous report up to and INCLUDING this one, previous
    report row or None)."""
    i = _index_of(row, rows)
    if i is None:
        return [row], None
    j = i - 1
    while j >= 0 and not C.is_report(rows[j].get("EventType", "")):
        j -= 1
    return rows[j + 1: i + 1], (rows[j] if j >= 0 else None)


def local_iso(local_raw: Any, utc_raw: Any) -> str | None:
    """[LocalTime, UTC] -> the form's ISO datetime, or None when either is missing
    or the implied offset is not a real UTC offset."""
    lt, ut = T._parse_dt(local_raw), T._parse_dt(utc_raw)
    if lt is None or ut is None:
        return None
    off = (lt.replace(tzinfo=None) - ut.replace(tzinfo=None)).total_seconds() / 60.0
    if not _MIN_OFFSET_MIN <= off <= _MAX_OFFSET_MIN:
        return None
    return T.iso_datetime_from_local_utc([local_raw, utc_raw])


# --------------------------------------------------------------------------- #
# Event-report index (eventreports rows by Id; EnginePerformanceStatus by UTC)
# --------------------------------------------------------------------------- #
def _norm_id(v: Any) -> str | None:
    if T.is_empty(v):
        return None
    try:
        return str(int(float(str(v).strip())))
    except ValueError:
        return str(v).strip()


def _event_index(store) -> dict:
    """{"by_id": {Id: eventreports row}, "eps": [(utc, row)]} cached on the store."""
    if not store.has("eventreports"):
        return {"by_id": {}, "eps": []}
    rows = store.rows("eventreports")
    cached = getattr(store, "_enrich_index", None)
    if cached is not None and cached[0] == len(rows):
        return cached[1]
    by_id, eps = {}, []
    for r in rows:
        eid = _norm_id(r.get("Id"))
        if eid:
            by_id[eid] = r
        if r.get("Type") == "EnginePerformanceStatus":
            t = T._parse_dt(r.get("Utc"))
            if t is not None:
                eps.append((t.replace(tzinfo=None), r))
    idx = {"by_id": by_id, "eps": eps}
    store._enrich_index = (len(rows), idx)
    return idx


def event_data(store, row: dict) -> dict:
    er = _event_index(store)["by_id"].get(_norm_id(row.get("EventId")) or "")
    return parse_event_report_data(er.get("EventReportData")) if er else {}


# --------------------------------------------------------------------------- #
# Departure / arrival values from the other rows of the window (B3, B4, B5)
# --------------------------------------------------------------------------- #
Resolver = Callable[[Any, str, dict], Any]   # (FieldMapping, form type, row) -> value | None


def fill_from_window(fo: dict, spec, mapping, row: dict, rows: list[dict],
                     resolve: Resolver) -> list[str]:
    """Departure and arrival reports: fill the configured fields the report row
    itself left empty, from the other rows of its window. Returns the names filled."""
    key = C.report_key(row.get("EventType", ""))
    if key not in ("departure", "arrival"):
        return []
    window, prev = report_window(row, rows)
    filled: list[str] = []

    def todo(names):
        return [n for n in names if n in spec.fields and n not in fo and n in mapping.fields]

    if key == "departure":
        for name in todo(DEPARTURE_LEVELS):
            for r in reversed(window):
                val = resolve(mapping.fields[name], spec.fields[name].type, r)
                if val is not None:
                    fo[name] = val
                    filled.append(name)
                    break
        for name in todo(DEPARTURE_FLOWS):
            fm = mapping.fields[name]
            total, seen = 0.0, False
            for r in window:
                x = T._to_float(resolve(fm, spec.fields[name].type, r))
                if x is not None:
                    total, seen = total + x, True
            if seen and total > 0:
                prec = fm.params.get("precision", 2) if fm.params else 2
                fo[name] = T._fmt_number(total, prec)
                filled.append(name)
    else:   # arrival: the latest reading back to (and including) the previous report
        candidates = ([prev] if prev else []) + window
        for name in todo(ARRIVAL_LEVELS):
            for r in reversed(candidates):
                val = resolve(mapping.fields[name], spec.fields[name].type, r)
                if val is not None:
                    fo[name] = val
                    filled.append(name)
                    break
    return filled


# --------------------------------------------------------------------------- #
# Main-engine performance (B1)
# --------------------------------------------------------------------------- #
def _num(d: dict, k: str) -> float | None:
    return T._to_float(d.get(k)) if isinstance(d, dict) else None


def _in(x: float | None, lo: float, hi: float) -> float | None:
    """x when it is a plausible reading (lo < x <= hi), else None (typos such as
    a 305,403 K exhaust temperature are dropped, not sent)."""
    return x if x is not None and lo < x <= hi else None


def _mean(xs: list[float | None]) -> float | None:
    v = [x for x in xs if x is not None]
    return sum(v) / len(v) if v else None


def engine_performance(row: dict, store) -> dict[str, str]:
    """Main-engine gauge readings from the EnginePerformanceStatus event nearest the
    report (within EP_TOLERANCE). The main engine is the EnginePerformances entry
    that reports an RPM (slow-speed, <= 5 rev/s); auxiliary engines carry none.
    Its turbochargers are the TurboChargerPerformances entries with the same
    EngineKey. Units: K -> degC, Pa -> mmWG, rev/s -> rpm, W & rev/s -> N*m."""
    t = T._parse_dt(row.get("UniversalTimeCoordinated"))
    eps = _event_index(store)["eps"]
    if t is None or not eps:
        return {}
    t = t.replace(tzinfo=None)
    best = min(eps, key=lambda e: abs(e[0] - t))
    if abs(best[0] - t) > EP_TOLERANCE:
        return {}
    d = parse_event_report_data(best[1].get("EventReportData"))
    me = next((e for e in d.get("EnginePerformances") or []
               if _in(_num(e, "RPM"), 0, 5) is not None), None)
    if me is None:
        return {}
    tcs = [tc for tc in d.get("TurboChargerPerformances") or []
           if tc.get("EngineKey") == me.get("EngineKey")]
    out: dict[str, str] = {}

    def put(name, val, prec):
        if val is not None:
            out[name] = T._fmt_number(val, prec)

    scav_p = _in(_num(me, "ScavAirPressure"), 0, 500_000)            # gauge Pa (<= 5 bar)
    put("scavengeairpressuremmwg", scav_p / _PA_PER_MMWG if scav_p else None, 0)
    scav_t = _in(_num(me, "ScavAirTemp"), 273.15, 373.15)           # after the air cooler
    put("meaircoolerairtempoutdegc", scav_t - 273.15 if scav_t else None, 1)
    cool_t = _in(_num(me, "AirCoolantTemp"), 273.15, 373.15)        # cooling water inlet
    put("meaircoolerwatertempin", cool_t - 273.15 if cool_t else None, 1)
    rps, power = _num(me, "RPM"), _in(_num(me, "Power"), 0, 1e8)
    put("metorque", power / (2 * math.pi * rps) if power and rps else None, 0)
    tc_rps = _mean([_in(_num(tc, "Speed"), 0, 500) for tc in tcs])   # <= 30,000 rpm
    put("metchrgrrpm", tc_rps * 60 if tc_rps else None, 0)
    exh = _mean([_in(_num(tc, "ExhaustTempAfter"), 373.15, 873.15) for tc in tcs])
    put("egbexhgastempin", exh - 273.15 if exh else None, 1)       # T/C outlet = EGB inlet
    drop = _mean([_in(_num(tc, "PressureDrop"), 0, 10_000) for tc in tcs])
    put("dropafteraircooler", drop / _PA_PER_MMWG if drop else None, 0)
    return out


# --------------------------------------------------------------------------- #
# Upcoming Ports table (B2)
# --------------------------------------------------------------------------- #
def upcoming_ports(row: dict, store, current_port: str | None) -> list[dict]:
    """One row: the report's destination (matched to the ports master, else no
    table), ETA (destination local time from Eta + UtcOffsetEta; a past ETA is
    dropped), distance to go (m -> nm) and intended speed (m/s -> kn). An in-port
    noon whose destination is the port it is in gets no table."""
    from .ports import get_resolver

    dest = str(row.get("Destination") or "").strip()
    if not dest:
        return []
    port, _why = get_resolver().match(dest, None)
    if not port or (current_port and port == current_port):
        return []
    rec: dict[str, str] = {"upcomingport": port}
    eta = T._parse_dt(row.get("Eta"))
    rep = T._parse_dt(row.get("UniversalTimeCoordinated"))
    if eta is not None and (rep is None or eta.replace(tzinfo=None) >= rep.replace(tzinfo=None)):
        off_s = T._to_float(row.get("UtcOffsetEta"))
        off_min = round(off_s / 60.0) if off_s is not None else 0
        if not _MIN_OFFSET_MIN <= off_min <= _MAX_OFFSET_MIN:
            off_min = 0
        lt = eta.replace(tzinfo=None) + timedelta(minutes=off_min)
        rec["eta"] = lt.strftime("%Y-%m-%dT%H:%M:%S") + T._offset_str(off_min)
    dtg = T._to_float(row.get("DistanceToGo"))
    if dtg and dtg > 0:
        rec["distancetogo"] = str(round(dtg / 1852.0))
    spd = T._to_float(row.get("IntendedSpeedNext24Hrs"))
    if spd and spd > 0:
        rec["projectedspeed"] = T.knots_from_m_s(spd)
    return [rec]


# --------------------------------------------------------------------------- #
# Berthing-Unberthing table (B9) — departure only
# --------------------------------------------------------------------------- #
def berthing_details(row: dict, rows: list[dict], store) -> list[dict]:
    """The port call ending at this departure: from the last EndOfSeaPassage before
    it. First line ashore + terminal/berth text from the first `Arrival` (shifting
    to berth) event's LineAshore / Berthings; all clear berth = the last
    `Departure` event's LineAshore (its last line off); tugs from NoOfTugs on those
    events. There is no all-fast time in the source."""
    if C.report_key(row.get("EventType", "")) != "departure":
        return []
    i = _index_of(row, rows)
    if i is None:
        return []
    k = i - 1
    while k >= 0 and C.source_type(rows[k]) != "EndOfSeaPassage":
        k -= 1
    call = rows[k + 1: i]
    arrivals = [r for r in call if C.source_type(r) == "Arrival"]
    departures = [r for r in call if C.source_type(r) == "Departure"]
    rec: dict[str, str] = {}
    if arrivals:
        a = arrivals[0]
        d = event_data(store, a)
        la = d.get("LineAshore") or {}
        if la.get("IsFirstLineAshore") in (True, "true", "True"):
            v = local_iso(la.get("LineAshoreLt"), la.get("LineAshoreUtc"))
            if v:
                rec["ltfirstlineashore"] = v
        berth = next((str(b.get("TerminalBerthFreeText")).strip()
                      for b in d.get("Berthings") or []
                      if not T.is_empty(b.get("TerminalBerthFreeText"))), None)
        if berth:
            rec["terminalnamests"] = berth
        tugs = T.to_int(a.get("NoOfTugs"))
        if tugs and tugs != "0":
            rec["nooftugsarrival"] = tugs
    if departures:
        dp = departures[-1]
        la = event_data(store, dp).get("LineAshore") or {}
        if la.get("IsFirstLineAshore") in (False, "false", "False"):
            v = local_iso(la.get("LineAshoreLt"), la.get("LineAshoreUtc"))
            if v:
                rec["ltallclearberth"] = v
        tugs = T.to_int(dp.get("NoOfTugs"))
        if tugs and tugs != "0":
            rec["nooftugsdeparture"] = tugs
    return [rec] if rec else []
