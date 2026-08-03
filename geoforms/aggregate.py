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

# Per-fuel ROB column (validation) + per-use consumption columns (kg -> MT).
FUEL_SPEC = [
    {
        "type": "VLSFO",
        "rob": "TotalHfoRob",
        "uses": {
            "propulsion": "MeVlsHfoConsumptionMass",
            "generator": "AeVlsHfoConsumptionMass",
            "boiler": "BoilerVslHfoConsumptionMass",
        },
    },
    {
        "type": "ULSMGO",
        "rob": "TotalMdoMgoRob",
        "uses": {
            "generator": "AeVlsMdoMgoConsumptionMass",
            "igs": "InertGasGeneratorMdoMgoConsumptionMass",
        },
    },
]


@dataclass
class FuelLine:
    fuel_type: str
    rob_start: float | None = None     # MT (validation: opening ROB)
    rob_end: float | None = None       # MT (validation: closing ROB / Remaining)
    uses: dict[str, float] = field(default_factory=dict)   # reported MT per use
    consumption: float = 0.0           # reported total MT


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


def aggregate_report(report_row: dict, all_rows: list[dict],
                     fuel_spec: list[dict] | None = None) -> ReportAggregate:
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

    # ---- events = each event-kind segment keeps its OWN reported cons ------ #
    def fmt_dt(dt):
        return dt.strftime("%Y-%m-%dT%H:%M:%S") + T._offset_str(offset) if dt else None

    events: list[EventLine] = []
    prev_row = prev_report
    prev_t = cov_start
    ev_segments = [r for r in window if C.is_event(r.get("EventType", ""))]
    have_events = bool(ev_segments)

    for r in window:
        t = _local_dt(r)
        et = r.get("EventType", "")
        is_ev = C.is_event(et)
        is_rep_tail = (r is report_row)
        # the report's own tail segment becomes a cargo event (Loading/Discharging)
        cargo = C.cargo_op_name(r.get("AeConsumptionUsedFor"), _num(r, "TotalCargoWeight")) if is_rep_tail else None
        include = is_ev or (is_rep_tail and cargo and have_events)
        if include:
            name = C.geoforms_name(et) if is_ev else cargo
            uses_by_fuel = _row_uses(r, fuel_spec)
            ev = EventLine(
                name=name or et, csv_event_type=et,
                start_dt=prev_t, end_dt=t,
                start_lat=T.radians_to_lat(_num(prev_row, "Latitude"), style="dms") if prev_row else None,
                start_lon=T.radians_to_lon(_num(prev_row, "Longitude"), style="dms") if prev_row else None,
                end_lat=T.radians_to_lat(_num(r, "Latitude"), style="dms"),
                end_lon=T.radians_to_lon(_num(r, "Longitude"), style="dms"),
                obs_distance=((_num(r, "DistanceOverGround") or 0) / 1852.0) or None,
                duration_h=round(((t - prev_t).total_seconds() / 3600.0), 2) if (t and prev_t) else 0.0,
            )
            for fs in fuel_spec:
                u = uses_by_fuel[fs["type"]]
                if u:
                    ev.fuels.append(FuelLine(fs["type"], uses=u, consumption=round(sum(u.values()), 3)))
            events.append(ev)
        prev_row, prev_t = r, t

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


def _event_rows(agg: ReportAggregate) -> list[dict]:
    off = agg.offset_min
    out = []
    for e in agg.events:
        obj = {"gsatseaeventtypes": e.name,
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
            for use, v in f.uses.items():
                if v:
                    fr[use] = _fmt(v)
            if f.consumption:
                fr["consumption"] = _fmt(f.consumption)
            if len(fr) > 1:
                sub.append(fr)
        if sub:
            obj["gsatseaeventtypesbunkerrobdetails"] = sub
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
    if event and (rows := _event_rows(agg)):
        out[event] = rows
    return out
