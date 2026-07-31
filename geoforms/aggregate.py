"""Event-aggregation + proration engine (user point 10).

For a report row, the reporting window is (previous report, this report]. Within
it, per-fuel consumption is the drop in ROB (verified against the analyst Excel),
and that consumption is split across the events that tile the window,
proportional to each event's duration in hours. The report row's totals are the
sum of the event pieces.

Produces a ReportAggregate the serializer turns into the form's bunker-ROB and
event-ROB tables. Fuel definitions are configurable (see FUEL_SPEC / mapping).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from . import classification as C
from . import transforms as T

# Per-fuel ROB column + per-use consumption columns (kg in the source -> MT).
# Override per vessel via the mapping's `fuels:` block if the fuel set differs.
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
    rob_start: float | None            # MT (opening ROB, at previous report)
    rob_end: float | None              # MT (closing ROB, "Remaining")
    uses: dict[str, float] = field(default_factory=dict)   # {propulsion: MT, ...}
    consumption: float = 0.0           # total MT


@dataclass
class EventLine:
    name: str                          # Geoforms event name
    csv_event_type: str
    start_dt: datetime | None
    end_dt: datetime | None
    start_lat: str | None = None
    start_lon: str | None = None
    end_lat: str | None = None
    end_lon: str | None = None
    obs_distance: float | None = None  # nm
    duration_h: float = 0.0
    fuels: list[FuelLine] = field(default_factory=list)


@dataclass
class ReportAggregate:
    report_row: dict
    prev_report_row: dict | None
    coverage_start: datetime | None
    coverage_end: datetime | None
    fuels: list[FuelLine]              # report totals per fuel
    events: list[EventLine]
    offset_min: int = 0                # tz offset (LocalTime - UTC) in minutes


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


def _fuel_lines_from_window(window_rows: list[dict], fuel_spec: list[dict],
                            start_row: dict | None, end_row: dict) -> list[FuelLine]:
    """Report-level per-fuel totals: ROB drop over the window + per-use sums."""
    lines = []
    for fs in fuel_spec:
        rob_start = _mt(start_row, fs["rob"]) if start_row else None
        rob_end = _mt(end_row, fs["rob"])
        uses = {}
        for use, col in fs["uses"].items():
            s = sum(_mt(r, col) for r in window_rows)
            if s:
                uses[use] = round(s, 3)
        total = round((rob_start - rob_end), 3) if rob_start is not None else round(sum(uses.values()), 3)
        # keep the fuel only if something happened
        if rob_end or total or uses:
            lines.append(FuelLine(fs["type"], rob_start, rob_end, uses, total))
    return lines


def _prorate(total: float, frac: float) -> float:
    return round(total * frac, 3)


def aggregate_report(report_row: dict, all_rows: list[dict],
                     fuel_spec: list[dict] | None = None) -> ReportAggregate:
    """Build the prorated aggregate for one report row.

    all_rows: this vessel's logabstractentries rows (any order); we sort here.
    """
    fuel_spec = fuel_spec or FUEL_SPEC
    rows = sorted(all_rows, key=lambda r: (str(r.get("LocalTime", "")), str(r.get("SortNumber", ""))))

    # locate this report row and the previous report row
    def key(r):
        return (str(r.get("LocalTime", "")), str(r.get("SortNumber", "")), str(r.get("Id", "")))
    try:
        idx = next(i for i, r in enumerate(rows) if key(r) == key(report_row))
    except StopIteration:
        idx = len(rows) - 1

    prev_report = None
    for j in range(idx - 1, -1, -1):
        if C.is_report(rows[j].get("EventType", "")):
            prev_report = rows[j]
            break

    cov_end = _local_dt(report_row)
    cov_start = _local_dt(prev_report) if prev_report else None

    # window rows = strictly after prev report, up to and including this report
    window_rows = [r for r in rows[(rows.index(prev_report) + 1 if prev_report in rows else 0):idx + 1]]

    fuels = _fuel_lines_from_window(window_rows, fuel_spec, prev_report, report_row)

    # events that tile the window (event-kind rows), sorted by time
    ev_rows = [r for r in window_rows if C.is_event(r.get("EventType", ""))]
    # cargo op derived from the report row (Loading/Discharging)
    cargo = C.cargo_op_name(report_row.get("AeConsumptionUsedFor"), _num(report_row, "TotalCargoWeight"))

    events: list[EventLine] = []
    boundary = cov_start
    total_secs = ((cov_end - cov_start).total_seconds() if (cov_start and cov_end) else 0) or 1

    def fmt_dt(dt, off):
        return dt.strftime("%Y-%m-%dT%H:%M:%S") + T._offset_str(off) if dt else None

    seq = list(ev_rows)
    for i, er in enumerate(seq):
        et = er.get("EventType", "")
        e_end = _local_dt(er)
        e_start = boundary
        # the last event stretches to the report time so the window is fully covered
        if i == len(seq) - 1 and cargo is None:
            e_end = cov_end
        dur = ((e_end - e_start).total_seconds() if (e_start and e_end) else 0)
        frac = max(dur, 0) / total_secs
        off = _offset_min(er)
        ev = EventLine(
            name=C.geoforms_name(et) or et, csv_event_type=et,
            start_dt=e_start, end_dt=e_end,
            start_lat=T.radians_to_lat(_num(er, "Latitude"), style="dms") if e_start else None,
            start_lon=T.radians_to_lon(_num(er, "Longitude"), style="dms"),
            end_lat=T.radians_to_lat(_num(er, "Latitude"), style="dms"),
            end_lon=T.radians_to_lon(_num(er, "Longitude"), style="dms"),
            obs_distance=(_num(er, "DistanceOverGround") or 0) / 1852.0 or None,
            duration_h=round(dur / 3600.0, 2),
        )
        for fl in fuels:
            ev.fuels.append(FuelLine(
                fl.fuel_type, None, None,
                {u: _prorate(v, frac) for u, v in fl.uses.items()},
                _prorate(fl.consumption, frac),
            ))
        events.append(ev)
        boundary = e_end

    # final cargo event covers [boundary, cov_end]
    if cargo and cov_end and boundary and cov_end > boundary:
        dur = (cov_end - boundary).total_seconds()
        frac = max(dur, 0) / total_secs
        off = _offset_min(report_row)
        ev = EventLine(
            name=cargo, csv_event_type=cargo, start_dt=boundary, end_dt=cov_end,
            start_lat=T.radians_to_lat(_num(report_row, "Latitude"), style="dms"),
            start_lon=T.radians_to_lon(_num(report_row, "Longitude"), style="dms"),
            end_lat=T.radians_to_lat(_num(report_row, "Latitude"), style="dms"),
            end_lon=T.radians_to_lon(_num(report_row, "Longitude"), style="dms"),
            duration_h=round(dur / 3600.0, 2),
        )
        for fl in fuels:
            ev.fuels.append(FuelLine(fl.fuel_type, None, None,
                                     {u: _prorate(v, frac) for u, v in fl.uses.items()},
                                     _prorate(fl.consumption, frac)))
        events.append(ev)

    return ReportAggregate(report_row, prev_report, cov_start, cov_end, fuels, events,
                           offset_min=_offset_min(report_row))


# --------------------------------------------------------------------------- #
# Serialize the aggregate into the HTML form's bunker-ROB + event-ROB tables.
# --------------------------------------------------------------------------- #
def _fmt(x: float | None) -> str | None:
    if x is None:
        return None
    return f"{x:.2f}"


def _fmt_dt(dt: datetime | None, off: int) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + T._offset_str(off) if dt else None


def _bunker_rows(agg: ReportAggregate) -> list[dict]:
    rows = []
    for f in agg.fuels:
        row = {"fuelType": f.fuel_type}
        if f.rob_start is not None:
            row["robstart"] = _fmt(f.rob_start)
        if f.rob_end is not None:
            row["remaining"] = _fmt(f.rob_end)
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
        obj = {
            "gsatseaeventtypes": e.name,
            "startTime": _fmt_dt(e.start_dt, off),
            "endTime": _fmt_dt(e.end_dt, off),
        }
        if e.obs_distance:
            obj["observeddistance"] = _fmt(e.obs_distance)
        if e.start_lat:
            obj["startlatitude"] = e.start_lat
        if e.start_lon:
            obj["startlongitude"] = e.start_lon
        if e.end_lat:
            obj["endlatitude"] = e.end_lat
        if e.end_lon:
            obj["endlongitude"] = e.end_lon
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
    """Return {form_table_field: rows} for the bunker-ROB and event-ROB tables
    that exist in this form, choosing the at-sea vs in-port variant by location."""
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
    if bunker:
        rows = _bunker_rows(agg)
        if rows:
            out[bunker] = rows
    event = pick("atseaeventrobdetails", "inporteventrobdetails")
    if event:
        rows = _event_rows(agg)
        if rows:
            out[event] = rows
    return out
