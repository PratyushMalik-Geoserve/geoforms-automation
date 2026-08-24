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

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import classification as C
from . import transforms as T
from .eventdata import parse_event_report_data

# Per-fuel ROB column (validation) + per-use consumption columns (kg -> MT).
# Consumption reads the GRADE-TOTAL column per consumer (MeHfoConsumptionMass,
# not MeVlsHfoConsumptionMass): the vessel's single heavy / light grade is set in
# config, so summing the grade-total guarantees nothing is missed whichever
# sulphur grade the vessel physically burns. ROB likewise reads the Total*Rob
# roll-up. The consumer breakdown (propulsion=Me, generator=Ae, boiler, igs) is
# kept because the form asks for it.
FUEL_SPEC = [
    {
        "type": "VLSFO",
        "category": "heavy",
        "rob": "TotalHfoRob",
        "uses": {
            "propulsion": "MeHfoConsumptionMass",
            "generator": "AeHfoConsumptionMass",
            "boiler": "BoilerHfoConsumptionMass",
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
        },
    },
]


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


# --------------------------------------------------------------------------- #
def _num(row: dict, col: str) -> float | None:
    v = row.get(col)
    return None if T.is_empty(v) else T._to_float(v)


def _mt(row: dict, col: str) -> float:
    v = _num(row, col)
    return 0.0 if v is None else v / 1000.0


def _local_dt(row: dict) -> datetime | None:
    return T._parse_dt(row.get("LocalTime"))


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
    """Reported per-fuel per-use consumption (MT) for one row/segment."""
    out: dict[str, dict[str, float]] = {}
    for fs in fuel_spec:
        uses = {}
        for use, col in fs["uses"].items():
            mt = _mt(row, col)
            if mt:
                uses[use] = round(mt, 3)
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
        et = end_ev.get("EventType")
        if et == "Arrival":
            return "Shifting to Berth", end_ev
        if et == "StoppageArrival":
            return "Shifting to Anchorage", end_ev
    start_ev = event_at.get(a)
    if start_ev is not None:
        et = start_ev.get("EventType")
        if et == "Departure":
            return "Shifting from Last Berth to Sea", start_ev
        if et in ("Arrival", "StoppageDeparture"):     # sitting in port after arriving
            return "Idle In Port", None
    return None, None


def aggregate_report(report_row: dict, all_rows: list[dict],
                     fuel_spec: list[dict] | None = None,
                     cargo_ops: list[CargoOp] | None = None) -> ReportAggregate:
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
        for r in window:
            if C.is_event(r.get("EventType", "")):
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
            acc: dict[str, dict[str, float]] = {}
            for r in window:
                rt = _local_dt(r)
                if rt is not None and a < rt <= b:
                    for ftype, uses in _row_uses(r, fuel_spec).items():
                        for use, mt in uses.items():
                            d = acc.setdefault(ftype, {})
                            d[use] = round(d.get(use, 0.0) + mt, 3)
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
    obs_distance_nm = round(og_m / 1852.0, 2) if og_m else None
    engine_distance_nm = round(tw_m / 1852.0, 2) if tw_m else None
    obs_speed_kn = round((og_m / dur_s) * 3600.0 / 1852.0, 2) if (og_m and dur_s) else None

    return ReportAggregate(report_row, prev_report, cov_start, cov_end, fuels, events,
                           offset_min=offset, rob_check=rob_check,
                           obs_distance_nm=obs_distance_nm, engine_distance_nm=engine_distance_nm,
                           obs_speed_kn=obs_speed_kn,
                           duration_h=round(dur_s / 3600.0, 2) if dur_s else None)


# --------------------------------------------------------------------------- #
# Serialize the aggregate into the HTML form's bunker-ROB + event-ROB tables.
# --------------------------------------------------------------------------- #
def _fmt(x: float | None) -> str | None:
    return None if x is None else f"{x:.2f}"


def _fmt_dt(dt: datetime | None, off: int) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + T._offset_str(off) if dt else None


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
        if f.uses.get("propulsion"):
            row["mainEngineConsumption"] = _fmt(f.uses["propulsion"])
        if f.uses.get("generator"):
            row["auxEngineConsumption"] = _fmt(f.uses["generator"])
        if f.consumption:
            row["consumption"] = _fmt(f.consumption)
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
            if f.consumption:
                fr["consumption"] = _fmt(f.consumption)
            if len(fr) > 1:
                sub.append(fr)
        if sub:
            obj[sub_key] = sub
        out.append({k: v for k, v in obj.items() if v is not None})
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
    return out
