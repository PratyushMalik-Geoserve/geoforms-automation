"""Build a form object (the dict that gets encrypted) from a template report or a
bunker row. Mirrors the exact table/field shapes the API path emits, so the
resulting code is identical to a browser submission.

All template columns are addressed by HEADER NAME via the workbook's resolved
`TemplateLayout` (see reader.py) — never by position.

Consumption rule (per requirement):
    main  = Propulsion + Manoeuvring
    aux   = sum of every other "used for" column
    total = main + aux
    adjustment is NOT emitted (the form computes it on load).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .. import transforms as T
from ..formobject import snap_to_option
from ..formspec import FormSpec
from .reader import BunkerRow, FuelBlock, ReportGroup, TemplateLayout, _norm

# ---- Report routing --------------------------------------------------------
# The HTML form id each Excel `Form Identifier` fills is PER VESSEL — form builds
# name their forms differently (NoonReportForm vs
# NoonReportPerformanceReportingLNGForm) — so it comes from the vessel YAML's
# `form_types`. Only the report KIND is fixed here: it drives the hold gate and
# the artifact file names.
REPORT_KINDS = {
    "noon at sea": "noon",
    "noon in port": "noon",
    "arrival": "arrival",
    "departure": "departure",
}


def report_kind(form_identifier: str, form_id: str) -> str:
    """Kind of a report: from the known identifiers, else inferred from the form id
    (so a vessel-specific identifier added only in YAML still routes)."""
    kind = REPORT_KINDS.get(str(form_identifier or "").strip().lower())
    if kind:
        return kind
    low = form_id.lower()
    for k in ("noon", "arrival", "departure"):
        if k in low:
            return k
    return "report"


def route_report(form_identifier: str, vessel) -> tuple[str, str] | None:
    """(form_id, kind) for a report on this vessel, or None if its YAML has no
    `form_types` entry for the identifier."""
    form_id = vessel.form_type_for(form_identifier)
    if not form_id:
        return None
    return form_id, report_kind(form_identifier, form_id)


def html_form_ids(form_html: str) -> list[str]:
    """Every <form id="..."> in a form HTML, in document order."""
    return list(dict.fromkeys(re.findall(r'<form id="([^"]+)"', form_html)))

_MAIN_USES = ("propulsion", "maneuver")
_EVENT_POS_FIELDS = ("startlatitude", "startlongitude", "endlatitude", "endlongitude")

# The bunker form comes in two builds across the fleet, with the same row schema
# (fuelType, quantitylifted, bdnnumber, fueldensity, fuelsulphurcontent,
# fuelviscosity) but a different form id and table name:
#   * "Bunker Report"  -> BunkerReportForm  / gsfueltypeandquantity (+ bdnbiofuel)
#   * "Bunkering Form" -> BunkeringFormForm / fueltypeandquantity
# Whichever the vessel's HTML carries is used.
BUNKER_FORM_IDS = ("BunkerReportForm", "BunkeringFormForm")
BUNKER_TABLE_FIELDS = ("gsfueltypeandquantity", "fueltypeandquantity")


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


def _first_value(cols, cells: dict[int, Any], label: Any,
                 exact: frozenset[str] = frozenset()) -> Any:
    """The cell under `label`; a LIST of labels is tried in order and the first
    non-empty cell wins (workbook layouts that name the same field differently,
    e.g. 'MID Draft (m)' vs 'Mean Draft'). A label listed in `exact` must match a
    header exactly: no containment fallback, so a missing 'Average KW (ME2)'
    does not pick up the 'Average KW' column."""
    for lab in (label if isinstance(label, list) else [label]):
        if lab in exact:
            c = cols.by_label.get(_norm(lab))
            v = None if c is None else cells.get(c)
        else:
            v = cols.value(cells, lab)
        if v is not None:
            return v
    return None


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
@dataclass
class FuelResolution:
    """How one Excel fuel name resolved against a vessel's form."""
    source: str
    value: str | None = None     # what to write into fuelType
    ok: bool = True              # False -> the report must NOT be sent
    manual: bool = False         # True -> biofuel / manual text entry (not a dropdown option)
    candidates: list[str] = field(default_factory=list)   # what the alias table offered
    reason: str = ""

    def describe(self, form_name: str = "") -> str:
        if self.ok:
            return f"{self.source!r} -> {self.value!r}" + ("  [manual text]" if self.manual else "")
        return (f"fuel column {self.source!r}: none of its mapped form types "
                f"{self.candidates} exist in {form_name or 'the vessel form'}")


def form_offers(form_html: str, option: str) -> bool:
    """Is `option` an actual selectable fuel type in this vessel's form?

    The fuelType dropdowns are built by the form's own JS, so the options aren't
    in the static markup as <option> tags. They ARE present as exact quoted
    literals, so an exact-literal lookup is both precise and robust (safer than
    trying to scrape/guess the whole option list)."""
    return f'"{option}"' in form_html


def resolve_fuel_detailed(name: Any, vessel_fuel_types: list[str], aliases: list[dict],
                          form_html: str | None = None) -> FuelResolution:
    """Resolve an Excel fuel name to the fuelType string to put on the form.

    Rules:
      1. If the name is in an alias group, the winner must be one of that group's
         form_types that the VESSEL'S FORM ACTUALLY OFFERS. Among those, a type
         listed in the vessel's `fuel_types` wins (that's what the config is for).
      2. If the alias group matched but NONE of its form_types exist in the form,
         that is an ERROR -- we do not force the first candidate onto a form that
         cannot accept it. The report is blocked so it can be fixed first.
      3. A name in no alias group is a manual text entry (biofuel: the fuel type
         is typed by hand on the form, e.g. BEZE-LIS-091120252020) and passes
         through verbatim.
    """
    if name is None or str(name).strip() == "":
        return FuelResolution(source=str(name), value=None, ok=True)
    src = str(name).strip()
    key = src.lower()

    for grp in aliases:
        srcs = [str(s).strip().lower() for s in (grp.get("source") or [])]
        if key not in srcs:
            continue
        cands = [str(c) for c in (grp.get("form_types") or [])]
        # Without the form we can't verify; keep the old preference order.
        available = [c for c in cands if form_html is None or form_offers(form_html, c)]
        if not available:
            return FuelResolution(source=src, value=None, ok=False, candidates=cands,
                                  reason="no mapped form type is available in the form")
        for c in available:                  # config picks among what the form offers
            if c in vessel_fuel_types:
                return FuelResolution(source=src, value=c, candidates=cands)
        return FuelResolution(source=src, value=available[0], candidates=cands)

    for ft in vessel_fuel_types:             # already a form fuel type
        if ft.lower() == key:
            return FuelResolution(source=src, value=ft)
    if form_html is not None and form_offers(form_html, src):
        return FuelResolution(source=src, value=src)
    # not a known fuel at all -> manual text entry (biofuel)
    return FuelResolution(source=src, value=src, manual=True)


def resolve_fuel(name: Any, vessel_fuel_types: list[str], aliases: list[dict],
                 form_html: str | None = None) -> str | None:
    """Back-compatible helper: just the resolved value (None when unresolvable)."""
    return resolve_fuel_detailed(name, vessel_fuel_types, aliases, form_html).value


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


def _fuel_row(cells: dict[int, Any], block: FuelBlock, fuel_type: str,
              fb: dict, *, nested: bool) -> dict | None:
    """One fuel-grade row. Report-level uses `remaining`; nested event rows use
    `robend`. Consumption via the main/aux rule; no adjustment."""
    start = _num(block.cols.value(cells, fb.get("robstart", "Start (MT)")))
    end = _num(block.cols.value(cells, fb.get("remaining", "Remaining (MT)")))
    uses: dict[str, float] = {}
    for fld, label in (fb.get("uses") or {}).items():
        v = _num(block.cols.value(cells, label))
        if v is not None:
            uses[fld] = v

    row: dict[str, Any] = {"fuelType": fuel_type}
    if start is not None:
        row["robstart"] = _fmt2(start)
    if end is not None:
        row["robend" if nested else "remaining"] = _fmt2(end)
    for fld, v in uses.items():
        if v:
            row[fld] = _fmt2(v)
    row.update(_consumption(uses))
    return row if len(row) > 1 else None


def _fuel_rows(cells: dict[int, Any], layout: TemplateLayout, fb: dict,
               fuel_types: list[str], aliases: list[dict], *, nested: bool,
               resolutions: dict[str, FuelResolution] | None = None,
               unresolved: set[str] | None = None) -> list[dict]:
    """Fuel rows for one record. A block whose fuel name could not be resolved to
    a form option is recorded in `unresolved` (and its row omitted) so the caller
    can refuse to send the report."""
    rows = []
    for block in layout.fuel_blocks:
        res = (resolutions or {}).get(block.grade)
        if res is None:
            res = resolve_fuel_detailed(block.grade, fuel_types, aliases)
        if not res.ok:
            # only a problem for THIS record if the block actually carries data
            if _fuel_row(cells, block, "?", fb, nested=nested) and unresolved is not None:
                unresolved.add(block.grade)
            continue
        if not res.value:
            continue
        row = _fuel_row(cells, block, res.value, fb, nested=nested)
        if row:
            rows.append(row)
    return rows


def match_option(value: str, options: list[str]) -> str | None:
    """The form option equal to `value` ignoring case/surrounding space, else None."""
    want = str(value).strip().lower()
    return next((o for o in options if o.strip().lower() == want), None)


def _apply_fuel_row_scalars(rows: list[dict], cells: dict[int, Any], cols,
                            specs: list[dict], table_columns: list[str]) -> None:
    """Write single-column values that belong to ONE fuel grade's row (e.g. the
    LNG LCV) onto the report-level rows whose fuelType is listed for it. Skipped
    when this form's fuel table has no such column."""
    for s in specs:
        fld = s.get("field")
        if fld not in table_columns:
            continue
        n = _num(cols.value(cells, s.get("column")))
        if n is None:
            continue
        dec = s.get("decimals")
        val = f"{n:.{int(dec)}f}" if dec is not None else _scalar_str(n)
        want = {str(t) for t in (s.get("fuel_types") or [])}
        for row in rows:
            if row.get("fuelType") in want:
                row[fld] = val


def resolve_workbook_fuels(layout: TemplateLayout, bunker_grades, vessel,
                           aliases: list[dict], form_html: str) -> dict[str, FuelResolution]:
    """Resolve every distinct fuel name in a workbook once, up front."""
    out: dict[str, FuelResolution] = {}
    for name in [b.grade for b in layout.fuel_blocks] + list(bunker_grades):
        if name and name not in out:
            out[name] = resolve_fuel_detailed(name, vessel.fuel_types, aliases, form_html)
    return out


# --------------------------------------------------------------------------- #
# Tables
# --------------------------------------------------------------------------- #
def _pick_table(spec: FormSpec, atsea: str, inport: str, at_sea: bool) -> str | None:
    has_a, has_i = atsea in spec.fields, inport in spec.fields
    if has_a and has_i:
        return atsea if at_sea else inport
    return atsea if has_a else (inport if has_i else None)


def _event_rows(events: list[dict], at_sea: bool, layout: TemplateLayout, colmap: dict,
                fuel_types: list[str], aliases: list[dict],
                resolutions: dict[str, FuelResolution] | None = None,
                unresolved: set[str] | None = None) -> list[dict]:
    ev = colmap.get("events") or {}
    fb = colmap.get("fuel_block") or {}
    cols = layout.cols
    type_key = "gsatseaeventtypes" if at_sea else "gsinporteventtypes"
    sub_key = type_key + "bunkerrobdetails"
    out = []
    for row in events:
        name = cols.value(row, ev.get("event_type"))
        # The event-type column is a SELECT whose options are UPPERCASE
        # ("IDLE IN PORT", "SHIFTING TO BERTH"); emit that casing or it renders blank.
        obj: dict[str, Any] = {
            type_key: str(name).upper() if name else None,
            "startTime": to_form_iso(parse_excel_dt(cols.value(row, ev.get("startTime")))),
            "endTime": to_form_iso(parse_excel_dt(cols.value(row, ev.get("endTime")))),
        }
        dist = _fmt2(cols.value(row, ev.get("observeddistance")))
        if dist:
            obj["observeddistance"] = dist
        for fld in _EVENT_POS_FIELDS:
            val = _scalar_str(cols.value(row, ev.get(fld)))
            if val:
                obj[fld] = val
        sub = _fuel_rows(row, layout, fb, fuel_types, aliases, nested=True,
                         resolutions=resolutions, unresolved=unresolved)
        if sub:
            obj[sub_key] = sub
        out.append({k: v for k, v in obj.items() if v is not None})
    return out


# --------------------------------------------------------------------------- #
# Report form object
# --------------------------------------------------------------------------- #
def build_report_form_object(spec: FormSpec, vessel, report: ReportGroup, colmap: dict,
                             aliases: list[dict], layout: TemplateLayout,
                             resolutions: dict[str, FuelResolution] | None = None
                             ) -> tuple[dict, str, set[str]]:
    """Return (form_object, location, unresolved_fuels). A non-empty
    unresolved_fuels means this report must NOT be sent: one of its populated fuel
    columns has no valid fuel type on this vessel's form."""
    unresolved: set[str] = set()
    main = report.main
    cols = layout.cols
    fo: dict[str, Any] = dict(spec.metadata)

    # location
    location = ""
    loc_label = (colmap.get("key_columns") or {}).get("location")
    if loc_label and "location" in spec.fields:
        raw = str(cols.value(main, loc_label) or "").strip().upper()
        location = {"N": "At Sea", "S": "In Port"}.get(raw, "")
        if location:
            fo["location"] = location

    # scalars
    scale = colmap.get("scalar_scale") or {}
    exact = frozenset(colmap.get("exact_columns") or [])
    for fld, label in (colmap.get("scalars") or {}).items():
        if fld not in spec.fields:
            continue
        cell = _first_value(cols, main, label, exact)
        if fld in scale:                        # unit conversion (e.g. bar -> mmWg)
            n = _num(cell)
            val = None if n is None else _scalar_str(round(n * scale[fld], 1))
        else:
            val = _scalar_str(cell)
        if val is None:
            continue
        fspec = spec.fields[fld]
        if fspec.is_select:
            val = snap_to_option(val, fspec.options)
        fo[fld] = val

    # coded scalars: a column whose value is translated through a lookup, e.g.
    # 'NBOG (source flag)' Yes/No -> typeofboiloff. Blank / unknown -> `default`.
    for fld, m in (colmap.get("value_maps") or {}).items():
        fspec = spec.fields.get(fld)
        if fspec is None:
            continue
        raw = _scalar_str(_first_value(cols, main, m.get("column"), exact))
        lookup = {str(k).strip().lower(): v for k, v in (m.get("values") or {}).items()}
        val = lookup.get(raw.lower()) if raw else None
        val = val if val is not None else m.get("default")
        if val is None:
            continue
        fo[fld] = match_option(val, fspec.options) if fspec.is_select else val

    # per-vessel constants (vessel YAML `constants`), e.g. LNG mode of operation
    for fld, val in (getattr(vessel, "constants", None) or {}).items():
        fspec = spec.fields.get(fld)
        if fspec is None:
            continue
        fo[fld] = match_option(val, fspec.options) if fspec.is_select else val

    # datetime scalars
    for fld, label in (colmap.get("datetimes") or {}).items():
        if fld not in spec.fields:
            continue
        iso = to_form_iso(parse_excel_dt(_first_value(cols, main, label)))
        if iso:
            fo[fld] = iso

    # upcoming ports (single row). 'eta' is a datetime -> ISO like reporttime.
    up = colmap.get("upcoming_ports") or {}
    if "upcomingPorts" in spec.fields and up:
        row: dict[str, Any] = {}
        for k, label in up.items():
            cell = cols.value(main, label)
            v = (to_form_iso(parse_excel_dt(cell)) or _scalar_str(cell)) if k == "eta" \
                else _scalar_str(cell)
            if v is not None:
                row[k] = v
        if row:
            fo["upcomingPorts"] = [row]

    # report-level fuel table (from the main row)
    at_sea = location == "At Sea"
    fb = colmap.get("fuel_block") or {}
    bunker_tbl = _pick_table(spec, "atseabunkerrobdetails", "inportbunkerrobdetails", at_sea)
    if bunker_tbl:
        rows = _fuel_rows(main, layout, fb, vessel.fuel_types, aliases, nested=False,
                          resolutions=resolutions, unresolved=unresolved)
        _apply_fuel_row_scalars(rows, main, cols, colmap.get("fuel_row_scalars") or [],
                                spec.fields[bunker_tbl].table_columns)
        if rows:
            fo[bunker_tbl] = rows

    # per-event table (from the event rows)
    event_tbl = _pick_table(spec, "atseaeventrobdetails", "inporteventrobdetails", at_sea)
    if event_tbl and report.events:
        rows = _event_rows(report.events, event_tbl == "atseaeventrobdetails",
                           layout, colmap, vessel.fuel_types, aliases,
                           resolutions=resolutions, unresolved=unresolved)
        if rows:
            fo[event_tbl] = rows

    return fo, location, unresolved


# --------------------------------------------------------------------------- #
# Bunker form object
# --------------------------------------------------------------------------- #
def build_bunker_form_object(spec: FormSpec, vessel, bunker: BunkerRow,
                             aliases: list[dict],
                             resolutions: dict[str, FuelResolution] | None = None
                             ) -> tuple[dict, FuelResolution]:
    fo: dict[str, Any] = dict(spec.metadata)
    if "reporttime" in spec.fields:
        iso = to_form_iso(parse_excel_dt(bunker.delivery_dt_raw))
        if iso:
            fo["reporttime"] = iso
    if "port" in spec.fields and bunker.port:
        fo["port"] = _scalar_str(bunker.port)
    if "mainremarks" in spec.fields:
        fo["mainremarks"] = ""

    res = ((resolutions or {}).get(str(bunker.fuel_grade).strip())
           or resolve_fuel_detailed(bunker.fuel_grade, vessel.fuel_types, aliases))
    ftype = res.value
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
    for tbl in BUNKER_TABLE_FIELDS:          # whichever build this vessel's form is
        if tbl in spec.fields:
            fo[tbl] = [row]
            break
    return fo, res


# --------------------------------------------------------------------------- #
# Event-time tiling verification (Departure / Noon-In-Port hold gate)
# --------------------------------------------------------------------------- #
def check_tiling(report: ReportGroup, prev_report_dt: Any, layout: TemplateLayout,
                 colmap: dict, tol_s: float = 60.0) -> tuple[bool, str]:
    """Events, sorted by start, must be contiguous, start at the previous report's
    time (when known) and end at this report's Report Date/Time."""
    events = report.events
    if not events:
        return False, "no events (a Departure/Noon-In-Port must have events)"

    ev = colmap.get("events") or {}
    cols = layout.cols
    spans = []
    for row in events:
        s = _epoch(parse_excel_dt(cols.value(row, ev.get("startTime"))))
        e = _epoch(parse_excel_dt(cols.value(row, ev.get("endTime"))))
        if s is None or e is None:
            return False, "an event is missing a start/end time"
        spans.append((s, e))
    spans.sort()

    for (_s0, e0), (s1, _e1) in zip(spans, spans[1:]):
        if abs(e0 - s1) > tol_s:
            return False, "events are not contiguous (gap/overlap between events)"

    report_end = _epoch(parse_excel_dt(report.report_dt_raw))
    if report_end is not None and abs(spans[-1][1] - report_end) > tol_s:
        return False, "last event does not end at the report time"

    prev = _epoch(parse_excel_dt(prev_report_dt))
    if prev is not None and abs(spans[0][0] - prev) > tol_s:
        return False, "first event does not start at the previous report time"
    return True, ""
