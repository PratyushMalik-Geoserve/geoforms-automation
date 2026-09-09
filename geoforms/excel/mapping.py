"""Build a form object (the dict that gets encrypted) from a template report or a
bunker row. Mirrors the exact table/field shapes the API path emits, so the
resulting code is identical to a browser submission.

Consumption rule (per requirement):
    main  = Propulsion + Manoeuvring
    aux   = sum of every other "used for" column
    total = main + aux
    adjustment is NOT emitted (the form computes it on load).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .. import transforms as T
from ..formobject import snap_to_option
from ..formspec import FormSpec
from . import reader as R

# ---- Report routing --------------------------------------------------------
FORM_ROUTING = {
    "noon at sea": ("NoonReportForm", "noon"),
    "noon in port": ("NoonReportForm", "noon"),
    "arrival": ("ArrivalNoticeForm", "arrival"),
    "departure": ("DepartureNoticeForm", "departure"),
}

# "used for" block offsets -> form field name (report-level + nested event rows)
_USE_OFFSETS = [
    (2, "propulsion"), (3, "maneuver"), (4, "generator"), (5, "loaddischarge"),
    (6, "deballast"), (7, "igs"), (8, "boiler"), (9, "incinerator"),
    (10, "cargoheating"), (11, "tankcleaning"), (12, "others"),
]
_OFF_START, _OFF_REMAINING = 0, 1
_MAIN_USES = ("propulsion", "maneuver")

# Event block columns
_EV_OBS_DIST, _EV_START_LAT, _EV_START_LON = 81, 82, 83
_EV_START_DT, _EV_END_DT, _EV_END_LAT, _EV_END_LON = 84, 85, 86, 87


# --------------------------------------------------------------------------- #
# Scalars / numbers / datetimes
# --------------------------------------------------------------------------- #
def _num(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _fmt2(x: Any) -> str | None:
    n = _num(x)
    return None if n is None else f"{n:.2f}"


def _scalar_str(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, str):
        return v.strip() or None
    n = _num(v)
    if n is None:
        return str(v).strip() or None
    if float(n).is_integer():
        return str(int(n))
    return f"{n:.6f}".rstrip("0").rstrip(".")


def parse_excel_dt(v: Any) -> datetime | None:
    """Parse 'dd-mm-yyyy HH:MM[:SS][+HH:MM]' (or a pandas Timestamp/datetime)."""
    if v is None:
        return None
    if hasattr(v, "to_pydatetime"):
        try:
            v = v.to_pydatetime()
        except Exception:
            pass
    if isinstance(v, datetime):
        return v
    s = str(v).strip()
    if not s:
        return None
    for fmt in ("%d-%m-%Y %H:%M:%S%z", "%d-%m-%Y %H:%M%z",
                "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M",
                "%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
                "%d/%m/%Y %H:%M:%S%z", "%d/%m/%Y %H:%M%z", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s.replace(" ", "T"))
    except ValueError:
        return None


def to_form_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        off = dt.utcoffset()
        offmin = round(off.total_seconds() / 60.0) if off is not None else 0
    else:
        offmin = 0
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + T._offset_str(offmin)


def _epoch(dt: datetime | None) -> float | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


# --------------------------------------------------------------------------- #
# Fuel-grade resolution
# --------------------------------------------------------------------------- #
def resolve_fuel(name: Any, vessel_fuel_types: list[str], aliases: list[dict]) -> str | None:
    if name is None or str(name).strip() == "":
        return None
    key = str(name).strip().lower()
    for grp in aliases:
        srcs = [str(s).strip().lower() for s in (grp.get("source") or [])]
        if key in srcs:
            cands = list(grp.get("form_types") or [])
            for c in cands:
                if c in vessel_fuel_types:
                    return c
            return cands[0] if cands else None
    for ft in vessel_fuel_types:            # name already a form fuel type
        if ft.lower() == key:
            return ft
    return str(name).strip()                 # last resort: pass through


# --------------------------------------------------------------------------- #
# Fuel rows
# --------------------------------------------------------------------------- #
def _consumption(uses: dict[str, float]) -> dict[str, str]:
    main = round(sum(uses.get(k, 0.0) or 0.0 for k in _MAIN_USES), 3)
    aux = round(sum(v or 0.0 for k, v in uses.items() if k not in _MAIN_USES), 3)
    total = round(main + aux, 3)
    out: dict[str, str] = {}
    if main:
        out["mainEngineConsumption"] = _fmt2(main)
    if aux:
        out["auxEngineConsumption"] = _fmt2(aux)
    if total:
        out["consumption"] = _fmt2(total)
    return out


def _fuel_row(cells: dict[int, Any], base: int, fuel_type: str, *, nested: bool) -> dict | None:
    """One fuel-grade row. Report-level uses `remaining`; nested event rows use
    `robend`. Consumption via the main/aux rule; no adjustment."""
    start = _num(cells.get(base + _OFF_START))
    end = _num(cells.get(base + _OFF_REMAINING))
    uses = {name: _num(cells.get(base + off)) for off, name in _USE_OFFSETS
            if _num(cells.get(base + off)) is not None}
    row: dict[str, Any] = {"fuelType": fuel_type}
    if start is not None:
        row["robstart"] = _fmt2(start)
    if end is not None:
        row["robend" if nested else "remaining"] = _fmt2(end)
    for name, v in uses.items():
        if v:
            row[name] = _fmt2(v)
    row.update(_consumption(uses))
    return row if len(row) > 1 else None


def _fuel_rows(cells: dict[int, Any], fuel_blocks, fuel_types, aliases, *, nested: bool) -> list[dict]:
    rows = []
    for base, grade_label in fuel_blocks:
        ftype = resolve_fuel(grade_label, fuel_types, aliases)
        if not ftype:
            continue
        row = _fuel_row(cells, base, ftype, nested=nested)
        if row:
            rows.append(row)
    return rows


# --------------------------------------------------------------------------- #
# Tables
# --------------------------------------------------------------------------- #
def _pick_table(spec: FormSpec, atsea: str, inport: str, at_sea: bool) -> str | None:
    has_a, has_i = atsea in spec.fields, inport in spec.fields
    if has_a and has_i:
        return atsea if at_sea else inport
    return atsea if has_a else (inport if has_i else None)


def _event_rows(events, at_sea: bool, fuel_blocks, fuel_types, aliases) -> list[dict]:
    type_key = "gsatseaeventtypes" if at_sea else "gsinporteventtypes"
    sub_key = type_key + "bunkerrobdetails"
    out = []
    for ev in events:
        name = ev.get(R.EVENT_TYPE_COL)
        obj: dict[str, Any] = {
            type_key: str(name).upper() if name else None,
            "startTime": to_form_iso(parse_excel_dt(ev.get(_EV_START_DT))),
            "endTime": to_form_iso(parse_excel_dt(ev.get(_EV_END_DT))),
        }
        dist = _fmt2(ev.get(_EV_OBS_DIST))
        if dist:
            obj["observeddistance"] = dist
        for fld, col in (("startlatitude", _EV_START_LAT), ("startlongitude", _EV_START_LON),
                         ("endlatitude", _EV_END_LAT), ("endlongitude", _EV_END_LON)):
            val = _scalar_str(ev.get(col))
            if val:
                obj[fld] = val
        sub = _fuel_rows(ev, fuel_blocks, fuel_types, aliases, nested=True)
        if sub:
            obj[sub_key] = sub
        out.append({k: v for k, v in obj.items() if v is not None})
    return out


# --------------------------------------------------------------------------- #
# Report form object
# --------------------------------------------------------------------------- #
def build_report_form_object(spec: FormSpec, vessel, report: R.ReportGroup,
                             colmap: dict, aliases: list[dict], fuel_blocks) -> tuple[dict, str]:
    """Return (form_object, location). location is '' when the form has no
    location field (arrival/departure)."""
    main = report.main
    fo: dict[str, Any] = dict(spec.metadata)

    # location
    location = ""
    loc_col = colmap.get("location_col")
    if loc_col is not None and "location" in spec.fields:
        raw = str(main.get(loc_col) or "").strip().upper()
        location = {"N": "At Sea", "S": "In Port"}.get(raw, "")
        if location:
            fo["location"] = location

    # scalars
    scale = colmap.get("scalar_scale") or {}
    for fld, col in (colmap.get("scalars") or {}).items():
        if fld not in spec.fields:
            continue
        if fld in scale:                        # unit conversion (e.g. bar -> mmWg)
            n = _num(main.get(col))
            val = None if n is None else _scalar_str(round(n * scale[fld], 1))
        else:
            val = _scalar_str(main.get(col))
        if val is None:
            continue
        fspec = spec.fields[fld]
        if fspec.is_select:
            val = snap_to_option(val, fspec.options)
        fo[fld] = val

    # datetime scalars
    for fld, col in (colmap.get("datetimes") or {}).items():
        if fld not in spec.fields:
            continue
        iso = to_form_iso(parse_excel_dt(main.get(col)))
        if iso:
            fo[fld] = iso

    # upcoming ports (single row). 'eta' is a datetime -> ISO like reporttime.
    up = colmap.get("upcoming_ports") or {}
    if "upcomingPorts" in spec.fields and up:
        row: dict[str, Any] = {}
        for k, c in up.items():
            if k == "eta":
                v = to_form_iso(parse_excel_dt(main.get(c))) or _scalar_str(main.get(c))
            else:
                v = _scalar_str(main.get(c))
            if v is not None:
                row[k] = v
        if row:
            fo["upcomingPorts"] = [row]

    # report-level fuel table (from the main row)
    at_sea = location == "At Sea"
    bunker_tbl = _pick_table(spec, "atseabunkerrobdetails", "inportbunkerrobdetails", at_sea)
    if bunker_tbl:
        rows = _fuel_rows(main, fuel_blocks, vessel.fuel_types, aliases, nested=False)
        if rows:
            fo[bunker_tbl] = rows

    # per-event table (from the event rows)
    event_tbl = _pick_table(spec, "atseaeventrobdetails", "inporteventrobdetails", at_sea)
    if event_tbl and report.events:
        rows = _event_rows(report.events, event_tbl == "atseaeventrobdetails",
                           fuel_blocks, vessel.fuel_types, aliases)
        if rows:
            fo[event_tbl] = rows

    return fo, location


# --------------------------------------------------------------------------- #
# Bunker form object
# --------------------------------------------------------------------------- #
def build_bunker_form_object(spec: FormSpec, vessel, bunker: R.BunkerRow,
                             aliases: list[dict]) -> dict:
    fo: dict[str, Any] = dict(spec.metadata)
    if "reporttime" in spec.fields:
        iso = to_form_iso(parse_excel_dt(bunker.delivery_dt_raw))
        if iso:
            fo["reporttime"] = iso
    if "port" in spec.fields and bunker.port:
        fo["port"] = _scalar_str(bunker.port)
    if "mainremarks" in spec.fields:
        fo["mainremarks"] = ""

    ftype = resolve_fuel(bunker.fuel_grade, vessel.fuel_types, aliases)
    row: dict[str, Any] = {"fuelType": ftype}
    qty = _fmt2(bunker.qty_bdn)                 # BDN figure
    if qty:
        row["quantitylifted"] = qty
    if _num(bunker.density) is not None:
        row["fueldensity"] = _scalar_str(_num(bunker.density) * 1000)   # MT/m3 -> kg/m3
    if _num(bunker.sulphur) is not None:
        row["fuelsulphurcontent"] = _scalar_str(bunker.sulphur)  # %
    if _num(bunker.viscosity) is not None:
        row["fuelviscosity"] = _scalar_str(bunker.viscosity)     # cSt (mm2/s)
    row = {k: v for k, v in row.items() if v not in (None, "")}
    if "gsfueltypeandquantity" in spec.fields:
        fo["gsfueltypeandquantity"] = [row]
    return fo


# --------------------------------------------------------------------------- #
# Event-time tiling verification (Departure / Noon-In-Port hold gate)
# --------------------------------------------------------------------------- #
def check_tiling(report: R.ReportGroup, prev_report_dt: Any,
                 tol_s: float = 60.0) -> tuple[bool, str]:
    """Events, sorted by start, must be contiguous, start at the previous report's
    time (when known) and end at this report's Report Date/Time."""
    events = report.events
    if not events:
        return False, "no events (a Departure/Noon-In-Port must have events)"

    spans = []
    for ev in events:
        s = _epoch(parse_excel_dt(ev.get(_EV_START_DT)))
        e = _epoch(parse_excel_dt(ev.get(_EV_END_DT)))
        if s is None or e is None:
            return False, "an event is missing a start/end time"
        spans.append((s, e))
    spans.sort()

    for (s0, e0), (s1, e1) in zip(spans, spans[1:]):
        if abs(e0 - s1) > tol_s:
            return False, "events are not contiguous (gap/overlap between events)"

    report_end = _epoch(parse_excel_dt(report.report_dt_raw))
    if report_end is not None and abs(spans[-1][1] - report_end) > tol_s:
        return False, "last event does not end at the report time"

    prev = _epoch(parse_excel_dt(prev_report_dt))
    if prev is not None and abs(spans[0][0] - prev) > tol_s:
        return False, "first event does not start at the previous report time"
    return True, ""
