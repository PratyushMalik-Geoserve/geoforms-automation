"""Event-aggregation engine (user points 10 + the reported-consumption revision).

Source of truth = the REPORTED consumption. Each logabstractentries row carries
its own consumption for its segment [previous row -> this row]. So:

  * a report's total per-fuel consumption = SUM of the segment consumptions in
    its window (previous report -> this report];
  * each event keeps its OWN reported consumption (no even ROB-split);
  * the ROB drop (previous ROB - this ROB) is kept only as a VALIDATION figure
    for the analyst (robstart / remaining on the bunker table).

If an event ever genuinely spans more than one report window, its consumption is
prorated across the overlapping reports by duration — but in the normal row
chain each segment sits inside exactly one report, so it maps 1:1.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import classification as C
from . import transforms as T
from .eventdata import parse_event_report_data

# Per-fuel ROB column (validation) + per-use consumption columns (kg -> MT).
# Consumption reads the GRADE-TOTAL column per consumer (MeHfoConsumptionMass,
# not MeVlsHfoConsumptionMass): the vessel's single heavy / light grade is set in
# config, so summing the grade-total guarantees nothing is missed whichever
# sulphur grade the vessel physically burns. ROB likewise reads the Total*Rob
# roll-up. EVERY machine-based source consumer is mapped to its form "Used For"
# column so nothing is dropped: Me->propulsion, Ae->generator, Boiler->boiler,
# InertGasGenerator->igs, Incinerator->incinerator, and MGE + OtherAndVirtual ->
# others. A `uses` value may be a single column or a LIST of columns (summed), used
# where two source consumers share one form column (others = MGE + OtherAndVirtual).
# The form's operation-based columns (maneuver, L/D, deballast, cargo heating, tank
# cleaning, flushing) have no source consumer and stay blank.
FUEL_SPEC = [
    {
        "type": "VLSFO",
        "category": "heavy",
        "rob": "TotalHfoRob",
        "uses": {
            "propulsion": "MeHfoConsumptionMass",
            "generator": "AeHfoConsumptionMass",
            "boiler": "BoilerHfoConsumptionMass",
            "igs": "InertGasGeneratorHfoConsumptionMass",
            "incinerator": "IncineratorHfoConsumptionMass",
            "others": ["MGEHfoConsumptionMass", "OtherAndVirtualHfoConsumptionsMass"],
        },
    },
    {
        "type": "ULSMGO",
        "category": "light",
        "rob": "TotalMdoMgoRob",
        "uses": {
            "propulsion": "MeMdoMgoConsumptionMass",
            "generator": "AeMdoMgoConsumptionMass",
            "boiler": "BoilerMdoMgoConsumptionMass",
            "igs": "InertGasGeneratorMdoMgoConsumptionMass",
            "incinerator": "IncineratorMdoMgoConsumptionMass",
            "others": ["MGEMdoMgoConsumptionMass", "OtherAndVirtualMdoMgoConsumptionsMass"],
        },
    },
]


# Machinery-level consumption for the FUEL CHANGEOVER table, per fuel category.
# Grade-total columns (like FUEL_SPEC) so nothing is missed. The form's "Used For"
# columns are operation-based (maneuver, L/D, deballast, cargo heating, tank
# cleaning, flushing) with no source column, so only the machine-based ones below
# are filled; the rest stay blank. In the Consumption group: Main = propulsion,
# Aux = every other machine summed, Total = Main + Aux.
CHANGEOVER_MACHINES = {
    "heavy": {
        "propulsion": ["MeHfoConsumptionMass"],
        "generator": ["AeHfoConsumptionMass"],
        "boiler": ["BoilerHfoConsumptionMass"],
        "igs": ["InertGasGeneratorHfoConsumptionMass"],
        "incinerator": ["IncineratorHfoConsumptionMass"],
        "others": ["MGEHfoConsumptionMass", "OtherAndVirtualHfoConsumptionsMass"],
    },
    "light": {
        "propulsion": ["MeMdoMgoConsumptionMass"],
        "generator": ["AeMdoMgoConsumptionMass"],
        "boiler": ["BoilerMdoMgoConsumptionMass"],
        "igs": ["InertGasGeneratorMdoMgoConsumptionMass"],
        "incinerator": ["IncineratorMdoMgoConsumptionMass"],
        "others": ["MGEMdoMgoConsumptionMass", "OtherAndVirtualMdoMgoConsumptionsMass"],
    },
}
_CHANGEOVER_AUX = ("generator", "boiler", "igs", "incinerator", "others")


def fuel_spec_for(bunker_fuel_types: dict | None = None) -> list[dict]:
    """FUEL_SPEC with each entry's `type` LABEL replaced by the vessel's configured
    bunker fuel type for that category (heavy/light/bio), so the bunker-ROB and
    event-ROB tables use the form's predefined fuel names (e.g. light -> LSMGO).
    Only the displayed label changes; the source columns are untouched. Falls back
    to the built-in label when the vessel hasn't configured that category."""
    labels = bunker_fuel_types or {}
    return [({**fs, "type": labels[fs["category"]]} if labels.get(fs.get("category")) else fs)
            for fs in FUEL_SPEC]


@dataclass
class FuelLine:
    fuel_type: str
    rob_start: float | None = None     # MT (validation: opening ROB)
    rob_end: float | None = None       # MT (validation: closing ROB / Remaining)
    uses: dict[str, float] = field(default_factory=dict)   # reported MT per use
    consumption: float = 0.0           # reported total MT


@dataclass
class CargoOp:
    """A Loading/Discharging operation, reported once on its completion event but
    spanning one or more report windows (sliced per report). Times are LOCAL."""
    name: str                 # "Loading" | "Discharging"
    commence: datetime | None
    completion: datetime | None
    event_id: str = ""


def collect_cargo_ops(store) -> list[CargoOp]:
    """Parse every eventreports.EventReportData.CargoOperations for this vessel.
    Cargo ops live only on the COMPLETION (Departure) event, carry a commence +
    completion datetime, and each spans several reports. Loading vs Discharging is
    taken from the completion row's AeConsumptionUsedFor / TotalCargoWeight. Cached
    on the store so repeated report builds don't re-parse every blob."""
    cached = getattr(store, "_cargo_ops_cache", None)
    if cached is not None:
        return cached
    ops: list[CargoOp] = []
    if store.has("eventreports"):
        la_by_eid = {str(r.get("EventId")): r for r in store.rows("logabstractentries")}
        for er in store.rows("eventreports"):
            data = parse_event_report_data(er.get("EventReportData"))
            co = data.get("CargoOperations")
            if not isinstance(co, dict):
                continue
            c1 = co.get("CommenceOfCargoOperationLt")
            c2 = co.get("CompletionOfCargoOperationLt")
            if not c1 or not c2:
                continue
            lar = la_by_eid.get(str(er.get("Id")), {})
            name = C.cargo_op_name(lar.get("AeConsumptionUsedFor"),
                                   _to_float_or_none(lar.get("TotalCargoWeight"))) or "Loading"
            ops.append(CargoOp(name=name, commence=T._parse_dt(str(c1)),
                               completion=T._parse_dt(str(c2)), event_id=str(er.get("Id"))))
    try:
        store._cargo_ops_cache = ops
    except Exception:
        pass
    return ops


def _to_float_or_none(v):
    return None if T.is_empty(v) else T._to_float(v)


# --------------------------------------------------------------------------- #
# Fuel changeover: Begin/EndFuelChangeOver pairs, sliced per report window.
# --------------------------------------------------------------------------- #
def vessel_fuel_options(form_html: str | Path) -> list[str]:
    """The exact `vesselFuelType` option strings the form offers (e.g.
    'VLSFO (>20 CST)', 'VLSFO (<=20 CST)', 'LSMGO'). These are the verbatim values
    the changeover grade-selects and per-fuel rows must carry, or the dropdown
    renders blank. Read from the fuelgradefrom select's options in the form HTML."""
    try:
        html = Path(form_html).read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return []
    m = re.search(r'"name"\s*:\s*"fuelgradefrom".*?"options"\s*:\s*(\[.*?\])', html, re.S)
    if not m:
        return []
    seen, out = set(), []
    for v in re.findall(r'"value"\s*:\s*"([^"]+)"', m.group(1)):
        if v and v not in seen:
            seen.add(v)
            out.append(v)
    return out


def changeover_labels(form_html: str | Path, fuel_spec: list[dict]) -> dict:
    """Map each fuel category ('heavy'/'light') to the exact form fuel-type label.
    Heavy prefers the '>20 CST' VLSFO variant (per the vessel decision); light takes
    the LSMGO option. Falls back to the fuel_spec label if the form lists none."""
    opts = vessel_fuel_options(form_html)
    labels: dict[str, str] = {}
    for fs in fuel_spec:
        cat = fs.get("category")
        base = ((fs.get("type") or "").upper().split() or [""])[0]
        matches = [o for o in opts if base and base in o.upper()]
        if cat == "heavy":
            pick = next((o for o in matches if ">20" in o.replace(" ", "")),
                        matches[0] if matches else fs.get("type"))
        else:
            pick = matches[0] if matches else fs.get("type")
        if cat:
            labels[cat] = pick
    return labels


def _grade_family(token: str | None) -> str | None:
    """Classify an ISO 8217 grade token into 'heavy' (residual, RMx / *HFO*) or
    'light' (distillate, DMx / *MGO*/*MDO*)."""
    t = (token or "").strip().upper()
    if not t:
        return None
    if t[0] == "R" or any(k in t for k in ("HFO", "HSFO", "VLSFO")):
        return "heavy"
    if t[0] == "D" or any(k in t for k in ("MGO", "MDO", "LSMGO")):
        return "light"
    return None


def _grade_tokens(row: dict) -> list[str]:
    raw = str(row.get("MeFuelType") or row.get("AeFuelTypes") or "")
    return [t.strip() for t in raw.split(",") if t.strip()]


def _changeover_direction(begin_row: dict, end_row: dict, labels: dict) -> tuple[str, str]:
    """From = the main-engine grade at Begin; To = the NEW grade at End (the token
    present at End but not at Begin). Falls back to the opposite family."""
    b_toks = _grade_tokens(begin_row)
    e_toks = _grade_tokens(end_row)
    from_fam = _grade_family(b_toks[0]) if b_toks else None
    new = next((t for t in e_toks if t not in b_toks), e_toks[0] if e_toks else None)
    to_fam = _grade_family(new)
    if from_fam and not to_fam:
        to_fam = "light" if from_fam == "heavy" else "heavy"
    if to_fam and not from_fam:
        from_fam = "light" if to_fam == "heavy" else "heavy"
    return (labels.get(from_fam or "heavy", ""), labels.get(to_fam or "light", ""))


@dataclass
class Changeover:
    """A Begin->End fuel changeover. Times are UTC (pro-ration is by real elapsed
    time). `fuels` maps category -> {label, rob_begin_mt, machines{machine: MT}}."""
    begin_utc: datetime
    end_utc: datetime
    from_label: str
    to_label: str
    fuels: dict
    total_distance_nm: float
    total_hours: float


@dataclass
class ChangeoverSlice:
    """One report-window slice of a changeover (pro-rated). Times are LOCAL."""
    from_label: str
    to_label: str
    distance_nm: float
    start_local: datetime
    end_local: datetime
    fuels: list   # [{label, rob_start, rob_end, machines{machine: MT}}]


def collect_changeovers(store, fuel_spec: list[dict], labels: dict) -> list[Changeover]:
    """Pair every BeginFuelChangeOver with the next EndFuelChangeOver and total the
    distance (over ground) and per-fuel, per-machine consumption over the span."""
    cached = getattr(store, "_changeovers_cache", None)
    if cached is not None:
        return cached
    rows = sorted(store.rows("logabstractentries"),
                  key=lambda r: (str(r.get("UniversalTimeCoordinated") or r.get("LocalTime") or ""),
                                 str(r.get("SortNumber", ""))))
    out: list[Changeover] = []
    i = 0
    while i < len(rows):
        if C.source_type(rows[i]) == "BeginFuelChangeOver":
            begin = rows[i]
            end = next((rows[j] for j in range(i + 1, len(rows))
                        if C.source_type(rows[j]) == "EndFuelChangeOver"), None)
            if end is not None:
                b, e = _utc_dt(begin), _utc_dt(end)
                if b and e and e > b:
                    win = [r for r in rows if (_utc_dt(r) or b) > b and (_utc_dt(r) or b) <= e]
                    dist_m = sum((_num(r, "DistanceOverGround") or 0.0) for r in win)
                    fuels: dict = {}
                    for fs in fuel_spec:
                        cat = fs.get("category")
                        machines = CHANGEOVER_MACHINES.get(cat or "", {})
                        mtot = {}
                        for m, cols in machines.items():
                            s = sum(_mt(r, c) for r in win for c in cols)
                            if s:
                                mtot[m] = round(s, 3)
                        rob0 = _num(begin, fs["rob"])
                        fuels[cat] = {"label": labels.get(cat or "", fs.get("type")),
                                      "rob_begin_mt": rob0 / 1000.0 if rob0 is not None else None,
                                      "machines": mtot}
                    frm, to = _changeover_direction(begin, end, labels)
                    out.append(Changeover(
                        begin_utc=b, end_utc=e, from_label=frm, to_label=to, fuels=fuels,
                        total_distance_nm=round(dist_m / 1852.0, 2),
                        total_hours=round((e - b).total_seconds() / 3600.0, 6)))
        i += 1
    try:
        store._changeovers_cache = out
    except Exception:
        pass
    return out


def _slice_changeovers(changeovers: list[Changeover], cov_start_utc: datetime | None,
                       cov_end_utc: datetime | None, offset_min: int) -> list[ChangeoverSlice]:
    """Clip each changeover to this report's window [cov_start, cov_end] (UTC) and
    pro-rate distance + consumption by the slice's time fraction; ROB start/end
    chain from the changeover's opening ROB minus the pro-rated consumption so each
    slice's ROB drop equals its consumption. Display times are LOCAL (report offset)."""
    if cov_end_utc is None:
        return []
    slices: list[ChangeoverSlice] = []
    for co in changeovers:
        if co.end_utc <= (cov_start_utc or co.begin_utc) or co.begin_utc >= cov_end_utc:
            continue
        s = max(co.begin_utc, cov_start_utc) if cov_start_utc else co.begin_utc
        e = min(co.end_utc, cov_end_utc)
        if e <= s:
            continue
        total_h = co.total_hours or ((co.end_utc - co.begin_utc).total_seconds() / 3600.0) or None
        frac = ((e - s).total_seconds() / 3600.0 / total_h) if total_h else 1.0
        frac_before = ((s - co.begin_utc).total_seconds() / 3600.0 / total_h) if total_h else 0.0
        fuels = []
        for cat, fd in co.fuels.items():
            machines = {m: round(v * frac, 3) for m, v in fd["machines"].items() if v}
            fuel_total = sum(fd["machines"].values())
            rob_begin = fd.get("rob_begin_mt")
            rob_start = rob_end = None
            if rob_begin is not None:
                rob_start = round(rob_begin - fuel_total * frac_before, 2)
                rob_end = round(rob_start - fuel_total * frac, 2)
            fuels.append({"label": fd["label"], "rob_start": rob_start,
                          "rob_end": rob_end, "machines": machines})
        off = timedelta(minutes=offset_min)
        slices.append(ChangeoverSlice(
            from_label=co.from_label, to_label=co.to_label,
            distance_nm=round(co.total_distance_nm * frac, 2),
            start_local=s + off, end_local=e + off, fuels=fuels))
    return slices


@dataclass
class EventLine:
    name: str
    csv_event_type: str
    start_dt: datetime | None
    end_dt: datetime | None
    start_lat: str | None = None
    start_lon: str | None = None
    end_lat: str | None = None
    end_lon: str | None = None
    obs_distance: float | None = None
    duration_h: float = 0.0
    fuels: list[FuelLine] = field(default_factory=list)


@dataclass
class ReportAggregate:
    report_row: dict
    prev_report_row: dict | None
    coverage_start: datetime | None
    coverage_end: datetime | None
    fuels: list[FuelLine]              # report totals (reported) + ROB validation
    events: list[EventLine]
    offset_min: int = 0
    rob_check: dict[str, dict] = field(default_factory=dict)   # fuel -> {reported, rob_drop}
    # "since last report" cumulative figures, summed across the coverage window
    obs_distance_nm: float | None = None
    engine_distance_nm: float | None = None
    obs_speed_kn: float | None = None
    duration_h: float | None = None
    sea_passage_h: float | None = None     # time at sea under way: SeaPassageTime, stoppages excluded
    stoppage_h: float | None = None        # time stopped / drifting (StoppageArrival -> StoppageDeparture)
    changeovers: list = field(default_factory=list)   # ChangeoverSlice per window overlap


# --------------------------------------------------------------------------- #
def _num(row: dict, col: str) -> float | None:
    v = row.get(col)
    return None if T.is_empty(v) else T._to_float(v)


def _mt(row: dict, col: str) -> float:
    v = _num(row, col)
    return 0.0 if v is None else v / 1000.0


def _local_dt(row: dict) -> datetime | None:
    return T._parse_dt(row.get("LocalTime"))


def _utc_dt(row: dict) -> datetime | None:
    """Real (UTC) instant of a row. Changeover pro-ration is by real elapsed time,
    so its arithmetic uses this, not LocalTime (which jumps on clock changes)."""
    return T._parse_dt(row.get("UniversalTimeCoordinated")) or T._parse_dt(row.get("LocalTime"))


def _pos_at(rows: list[dict], t: datetime | None) -> tuple[float, float] | None:
    """(Latitude, Longitude) in radians of the last row (rows sorted by LocalTime)
    at or before `t` that carries a position: where the vessel was when an event
    began (its start position)."""
    if t is None:
        return None
    best = None
    for r in rows:
        rt = _local_dt(r)
        if rt is None:
            continue
        if rt > t:
            break
        lat, lon = _num(r, "Latitude"), _num(r, "Longitude")
        if lat is not None and lon is not None:
            best = (lat, lon)
    return best


def _rob_at(rows: list[dict], t: datetime | None, col: str) -> float | None:
    """Raw ROB of `col` at time `t` = the last row (rows sorted by LocalTime) at or
    before t with a non-empty value. ROB is a step reading recorded per row, so
    this is the fuel remaining at that instant."""
    if t is None:
        return None
    best = None
    for r in rows:
        rt = _local_dt(r)
        if rt is None:
            continue
        if rt > t:
            break
        v = _num(r, col)
        if v is not None:
            best = v
    return best


def _offset_min(row: dict) -> int:
    lw = T._parse_dt(row.get("LocalTime"))
    uw = T._parse_dt(row.get("UniversalTimeCoordinated"))
    if lw is None or uw is None:
        return 0
    return round((lw.replace(tzinfo=None) - uw.replace(tzinfo=None)).total_seconds() / 60.0)


def _row_uses(row: dict, fuel_spec: list[dict]) -> dict[str, dict[str, float]]:
    """Reported per-fuel per-use consumption (MT) for one row/segment. A `uses`
    value may be one column or a list of columns (summed, e.g. others = MGE +
    OtherAndVirtual)."""
    out: dict[str, dict[str, float]] = {}
    for fs in fuel_spec:
        uses = {}
        for use, col in fs["uses"].items():
            cols = col if isinstance(col, (list, tuple)) else [col]
            mt = round(sum(_mt(row, c) for c in cols), 3)
            if mt:
                uses[use] = mt
        out[fs["type"]] = uses
    return out


def _maneuver_label(a: datetime, b: datetime, event_at: dict) -> tuple[str | None, dict | None]:
    """Label a non-cargo (gap) segment [a, b] from the event row that bounds it.
    A segment ENDING at an arrival is the approach; one STARTING at a departure is
    the run out to sea; sitting at a berth/anchorage after arriving is idle. Returns
    (None, None) when nothing bounds it (e.g. a plain sea passage) so the caller can
    decide (in-port reports fall back to Idle In Port; at-sea reports emit nothing)."""
    end_ev = event_at.get(b)
    if end_ev is not None:
        et = C.source_type(end_ev)
        if et == "Arrival":
            return "Shifting to Berth", end_ev
        if et == "StoppageArrival":
            return "Shifting to Anchorage", end_ev
    start_ev = event_at.get(a)
    if start_ev is not None:
        et = C.source_type(start_ev)
        if et == "Departure":
            return "Shifting from Last Berth to Sea", start_ev
        if et in ("Arrival", "StoppageDeparture"):     # sitting in port after arriving
            return "Idle In Port", None
    return None, None


def aggregate_report(report_row: dict, all_rows: list[dict],
                     fuel_spec: list[dict] | None = None,
                     cargo_ops: list[CargoOp] | None = None,
                     changeovers: list[Changeover] | None = None) -> ReportAggregate:
    fuel_spec = fuel_spec or FUEL_SPEC
    rows = sorted(all_rows, key=lambda r: (str(r.get("LocalTime", "")), str(r.get("SortNumber", ""))))

    def key(r):
        return (str(r.get("LocalTime", "")), str(r.get("SortNumber", "")), str(r.get("Id", "")))
    try:
        idx = next(i for i, r in enumerate(rows) if key(r) == key(report_row))
    except StopIteration:
        idx = len(rows) - 1

    prev_report = None
    prev_idx = -1
    for j in range(idx - 1, -1, -1):
        if C.is_report(rows[j].get("EventType", "")):
            prev_report, prev_idx = rows[j], j
            break

    cov_start = _local_dt(prev_report) if prev_report else None
    cov_end = _local_dt(report_row)
    offset = _offset_min(report_row)
    window = rows[prev_idx + 1: idx + 1]

    # ---- report totals = SUM of segment reported consumption -------------- #
    fuels: list[FuelLine] = []
    rob_check: dict[str, dict] = {}
    for fs in fuel_spec:
        total_uses: dict[str, float] = {}
        for r in window:
            for use, mt in _row_uses(r, [fs])[fs["type"]].items():
                total_uses[use] = round(total_uses.get(use, 0.0) + mt, 3)
        total = round(sum(total_uses.values()), 3)
        rob_start = _mt(prev_report, fs["rob"]) if prev_report else None
        rob_end = _mt(report_row, fs["rob"])
        if total or total_uses or rob_end:
            fuels.append(FuelLine(fs["type"], rob_start, rob_end, total_uses, total))
            rob_check[fs["type"]] = {
                "reported": total,
                "rob_drop": round((rob_start - rob_end), 3) if rob_start is not None else None,
            }

    # ---- events: a CONTINUOUS partition of the window on the LOCAL timeline - #
    # Cargo operations (reported once on a later completion event, so one op spans
    # several reports) occupy their slice as Loading/Discharging; the remaining
    # gaps are the maneuvering/idle segments, each labelled from the event row that
    # bounds it (Arrival -> Shifting to Berth, Departure -> Shifting from Last
    # Berth to Sea, StoppageArrival -> Shifting to Anchorage, else Idle In Port).
    # Segments never overlap and each window row's consumption lands in exactly
    # one of them.
    events: list[EventLine] = []
    in_port_report = C.location_for(report_row.get("EventType", "")) == "In Port"
    if cov_start is not None and cov_end is not None and cov_end > cov_start:
        event_at: dict[datetime, dict] = {}
        # A noon promoted from a 12:00 event (C.promote_missing_noons) is still that
        # event: it bounds the segment after it too (e.g. a 12:00 berth Departure
        # starts the next report's "Shifting from Last Berth to Sea").
        if prev_report is not None and C.is_event(C.source_type(prev_report)):
            event_at[cov_start] = prev_report
        for r in window:
            if C.is_event(C.source_type(r)):
                t = _local_dt(r)
                if t is not None and cov_start <= t <= cov_end:
                    event_at[t] = r
        cargo_slices = []
        for op in (cargo_ops or []):
            if op.commence is None or op.completion is None:
                continue
            s, e = max(op.commence, cov_start), min(op.completion, cov_end)
            if s < e:
                cargo_slices.append((s, e, op.name))
        bounds = {cov_start, cov_end}
        bounds.update(event_at)
        for s, e, _ in cargo_slices:
            bounds.update((s, e))
        ordered = sorted(bounds)

        # Consumption is reported cumulatively per row (each row covers the gap back
        # to the previous row), so attributing a whole row to the single segment that
        # holds its timestamp starved the intervening events (idle / loading / ...).
        # Build the per-row coverage intervals once, then PRORATE each row's
        # consumption across the segments its interval overlaps, by time fraction.
        cover: list = []
        prev_t = cov_start
        for r in window:
            t = _local_dt(r)
            if t is None:
                continue
            cover.append((prev_t, t, _row_uses(r, fuel_spec)))
            prev_t = t

        def _prorated(a: datetime, b: datetime) -> dict:
            acc: dict[str, dict[str, float]] = {}
            for s, e, uses in cover:
                dur = (e - s).total_seconds()
                if dur > 0:
                    ov = (min(e, b) - max(s, a)).total_seconds()
                    frac = ov / dur if ov > 0 else 0.0
                else:
                    frac = 1.0 if a < e <= b else 0.0   # zero-duration row: point in (a, b]
                if frac <= 0:
                    continue
                for ftype, u in uses.items():
                    for use, mt in u.items():
                        d = acc.setdefault(ftype, {})
                        d[use] = round(d.get(use, 0.0) + mt * frac, 3)
            return acc

        for a, b in zip(ordered, ordered[1:]):
            if b <= a:
                continue
            mid = a + (b - a) / 2
            cargo = next((nm for (s, e, nm) in cargo_slices if s <= mid < e), None)
            if cargo:
                name, ev_row = cargo, None
            else:
                name, ev_row = _maneuver_label(a, b, event_at)
                if name is None:
                    # a plain sea passage carries no in-port event; an unlabelled
                    # gap inside an in-port report is the vessel sitting idle.
                    if not in_port_report:
                        continue
                    name = "Idle In Port"
            ev = EventLine(
                name=name,
                csv_event_type=(ev_row.get("EventType") if ev_row else "CargoOperation"),
                start_dt=a, end_dt=b,
                end_lat=T.radians_to_lat(_num(ev_row, "Latitude"), style="dms") if ev_row else None,
                end_lon=T.radians_to_lon(_num(ev_row, "Longitude"), style="dms") if ev_row else None,
                obs_distance=(((_num(ev_row, "DistanceOverGround") or 0) / 1852.0) or None) if ev_row else None,
                duration_h=round((b - a).total_seconds() / 3600.0, 2),
            )
            # start position = the last fix at/before the event began (only for a
            # logged event, like the end position)
            start = _pos_at(rows, a) if ev_row else None
            if start:
                ev.start_lat = T.radians_to_lat(start[0], style="dms")
                ev.start_lon = T.radians_to_lon(start[1], style="dms")
            acc = _prorated(a, b)
            # One fuel row PER fuel type, each with its ROB start/end (the
            # logabstract ROB readings at the event's boundaries, kg -> MT) — shown
            # even when that fuel wasn't consumed during the event.
            for fs in fuel_spec:
                u = acc.get(fs["type"]) or {}
                rs = _rob_at(rows, a, fs["rob"])
                re_ = _rob_at(rows, b, fs["rob"])
                ev.fuels.append(FuelLine(
                    fs["type"],
                    rob_start=round(rs / 1000.0, 2) if rs is not None else None,
                    rob_end=round(re_ / 1000.0, 2) if re_ is not None else None,
                    uses=u, consumption=round(sum(u.values()), 3) if u else 0.0))
            events.append(ev)

    # "since last report" cumulative distances/speed = window sums (not the
    # single report-row value, which only covers the last segment).
    og_m = sum((_num(r, "DistanceOverGround") or 0.0) for r in window)
    tw_m = sum((_num(r, "DistanceThroughWater") or 0.0) for r in window)
    dur_s = sum((_num(r, "DurationSinceLastReport") or 0.0) for r in window)
    # Hours for the window (SteamingTime is a carried-forward passage total, so it
    # is not used). A row is a STOPPAGE row when it falls after a StoppageArrival
    # up to and including the StoppageDeparture that ends it (vessel stopped at
    # anchorage / drifting — main engine stopped; the stoppage may have begun
    # before this window). Per row:
    #   * under way  -> its SeaPassageTime (blank in port), summed across events
    #   * stoppage   -> its DurationSinceLastReport (time stopped)
    # Main Engine Hrs = under-way time; Steaming Hrs = under-way + stoppage time.
    stopped, in_stop = False, set()
    for r in rows[: idx + 1]:
        st = C.source_type(r)
        if stopped:
            in_stop.add(id(r))
        if st == "StoppageArrival":
            stopped = True
        elif st == "StoppageDeparture":
            stopped = False
    sea_s = sum((_num(r, "SeaPassageTime") or 0.0) for r in window if id(r) not in in_stop)
    stop_s = sum((_num(r, "DurationSinceLastReport") or 0.0) for r in window if id(r) in in_stop)
    obs_distance_nm = round(og_m / 1852.0, 2) if og_m else None
    engine_distance_nm = round(tw_m / 1852.0, 2) if tw_m else None
    obs_speed_kn = round((og_m / dur_s) * 3600.0 / 1852.0, 2) if (og_m and dur_s) else None

    # Fuel changeovers overlapping this window, clipped + pro-rated per report.
    co_slices = _slice_changeovers(
        changeovers or [],
        _utc_dt(prev_report) if prev_report else None, _utc_dt(report_row), offset)

    return ReportAggregate(report_row, prev_report, cov_start, cov_end, fuels, events,
                           offset_min=offset, rob_check=rob_check,
                           obs_distance_nm=obs_distance_nm, engine_distance_nm=engine_distance_nm,
                           obs_speed_kn=obs_speed_kn,
                           duration_h=round(dur_s / 3600.0, 2) if dur_s else None,
                           sea_passage_h=round(sea_s / 3600.0, 2),
                           stoppage_h=round(stop_s / 3600.0, 2),
                           changeovers=co_slices)


# --------------------------------------------------------------------------- #
# Serialize the aggregate into the HTML form's bunker-ROB + event-ROB tables.
# --------------------------------------------------------------------------- #
def _fmt(x: float | None) -> str | None:
    return None if x is None else f"{x:.2f}"


def _fmt_dt(dt: datetime | None, off: int) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + T._offset_str(off) if dt else None


def _consumption_fields(uses: dict, consumption: float | None,
                        rob_start: float | None = None, rob_end: float | None = None,
                        with_adj: bool = False) -> dict:
    """The Consumption section (Main / Aux / Total / Adj), computed exactly as the
    receiving form does — so the WHOLE consumption lands in Total instead of leaking
    into Adj when the form doesn't recompute on load:
        Main  = propulsion + maneuver
        Aux   = Total - Main   (everything that isn't main engine)
        Total = Main + Aux     (the full reported consumption)
        Adj   = ROB Start - ROB End - Total   (reconciliation vs the ROB drop)
    Adj is only meaningful where ROB Start/End are real boundary readings (the
    report-level bunker table); pass with_adj=False for event rows, whose ROB
    readings are coarse (carried-forward) and would make Adj misleading."""
    out: dict = {}
    total = round(consumption or 0.0, 3)
    main = round((uses.get("propulsion") or 0.0) + (uses.get("maneuver") or 0.0), 3)
    aux = round(total - main, 3)
    if main:
        out["mainEngineConsumption"] = _fmt(main)
    if aux:
        out["auxEngineConsumption"] = _fmt(aux)
    if total:
        out["consumption"] = _fmt(total)
    if with_adj and rob_start is not None and rob_end is not None:
        adj = round(rob_start - rob_end - total, 3)
        out["adjustment"] = _fmt(0.0 if abs(adj) < 0.005 else adj)
    return out


def _bunker_rows(agg: ReportAggregate) -> list[dict]:
    rows = []
    for f in agg.fuels:
        row = {"fuelType": f.fuel_type}
        if f.rob_start is not None:
            row["robstart"] = _fmt(f.rob_start)        # validation
        if f.rob_end is not None:
            row["remaining"] = _fmt(f.rob_end)         # validation
        for use, v in f.uses.items():
            if v:
                row[use] = _fmt(v)
        row.update(_consumption_fields(f.uses, f.consumption, f.rob_start, f.rob_end, with_adj=True))
        rows.append(row)
    return rows


def _event_rows(agg: ReportAggregate, at_sea: bool) -> list[dict]:
    # The event-type field + its nested bunker table are named differently for the
    # at-sea vs in-port event tables (gsatseaeventtypes / gsinporteventtypes).
    off = agg.offset_min
    type_key = "gsatseaeventtypes" if at_sea else "gsinporteventtypes"
    sub_key = type_key + "bunkerrobdetails"
    out = []
    for e in agg.events:
        # The event-type column is a SELECT whose predefined options are UPPERCASE
        # (e.g. "SHIFTING TO BERTH", "IDLE IN PORT", "LOADING"); emit that exact
        # casing or the dropdown renders blank.
        obj = {type_key: e.name.upper() if e.name else e.name,
               "startTime": _fmt_dt(e.start_dt, off), "endTime": _fmt_dt(e.end_dt, off)}
        if e.obs_distance:
            obj["observeddistance"] = _fmt(e.obs_distance)
        for k, v in (("startlatitude", e.start_lat), ("startlongitude", e.start_lon),
                     ("endlatitude", e.end_lat), ("endlongitude", e.end_lon)):
            if v:
                obj[k] = v
        sub = []
        for f in e.fuels:
            fr = {"fuelType": f.fuel_type}
            if f.rob_start is not None:
                fr["robstart"] = _fmt(f.rob_start)     # ROB Start (MT)
            if f.rob_end is not None:
                fr["robend"] = _fmt(f.rob_end)         # ROB End (MT)
            for use, v in f.uses.items():
                if v:
                    fr[use] = _fmt(v)
            fr.update(_consumption_fields(f.uses, f.consumption, with_adj=False))
            if len(fr) > 1:
                sub.append(fr)
        if sub:
            obj[sub_key] = sub
        out.append({k: v for k, v in obj.items() if v is not None})
    return out


def _changeover_rows(agg: ReportAggregate) -> list[dict]:
    """Serialize the pro-rated changeover slices into the FUEL CHANGEOVER table:
    one parent row per slice (grade from/to, distance, start/end) with a nested
    ChangeOverROBs sub-table (ROB start/end + machinery consumption per fuel)."""
    off = agg.offset_min
    out = []
    for cs in agg.changeovers:
        parent = {
            "fuelgradefrom": cs.from_label or None,
            "fuelgradeto": cs.to_label or None,
            "distancecoverednm": _fmt(cs.distance_nm) if cs.distance_nm else None,
            "fuelchangeoverstart": _fmt_dt(cs.start_local, off),
            "fuelchangeoverend": _fmt_dt(cs.end_local, off),
        }
        sub = []
        for f in cs.fuels:
            m = f["machines"]
            main = m.get("propulsion", 0.0)
            aux = round(sum(m.get(k, 0.0) for k in _CHANGEOVER_AUX), 3)
            fr = {"fuelType": f["label"]}
            if f["rob_start"] is not None:
                fr["robstart"] = _fmt(f["rob_start"])      # ROB Start
            if f["rob_end"] is not None:
                fr["remaining"] = _fmt(f["rob_end"])       # ROB End
            for use in ("propulsion", "generator", "boiler", "igs", "incinerator", "others"):
                if m.get(use):
                    fr[use] = _fmt(m[use])
            if main:
                fr["mainEngineConsumption"] = _fmt(main)   # Main = propulsion (Me)
            if aux:
                fr["auxEngineConsumption"] = _fmt(aux)     # Aux = all non-propulsion
            total = round(main + aux, 3)
            if total:
                fr["consumption"] = _fmt(total)            # Total = Main + Aux
            if len(fr) > 1:
                sub.append(fr)
        if sub:
            parent["ChangeOverROBs"] = sub
        out.append({k: v for k, v in parent.items() if v is not None})
    return out


def to_form_tables(agg: ReportAggregate, table_names: set[str], location: str) -> dict[str, list]:
    out: dict[str, list] = {}
    at_sea = location == "At Sea"

    def pick(atsea_name: str, inport_name: str) -> str | None:
        if atsea_name in table_names and inport_name in table_names:
            return atsea_name if at_sea else inport_name
        if atsea_name in table_names:
            return atsea_name
        if inport_name in table_names:
            return inport_name
        return None

    bunker = pick("atseabunkerrobdetails", "inportbunkerrobdetails")
    if bunker and (rows := _bunker_rows(agg)):
        out[bunker] = rows
    event = pick("atseaeventrobdetails", "inporteventrobdetails")
    if event and (rows := _event_rows(agg, at_sea=event == "atseaeventrobdetails")):
        out[event] = rows
    if "fuelchangeoverrob" in table_names and (rows := _changeover_rows(agg)):
        out["fuelchangeoverrob"] = rows
    return out
