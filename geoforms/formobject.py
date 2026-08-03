"""Assemble the form object (the dict that gets JSON-encoded and encrypted).

Inputs:
  * FormSpec  — field names, types, select options, hidden metadata (from HTML)
  * ReportMapping — field -> data-source bindings (from mappings/*.yaml)
  * the selected data row (+ reference tables) and the vessel config

Output: a dict keyed by the form field `name`, mirroring what the browser form
would hand to getEncryptedFormData — metadata + filled scalar fields (selects
snapped to valid options) + nested table arrays.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from . import classification as C
from . import transforms as T
from .aggregate import aggregate_report, to_form_tables
from .config import VesselConfig
from .datastore import Datastore
from .eventdata import get_path, load_event_data_for_row
from .formspec import FormSpec
from .ports import get_resolver
from .mapping import FieldMapping, ReportMapping
from .tablebuilders import build_table

# Auto transform by form field type when a mapping gives only a column name.
_AUTO_TRANSFORM = {
    "decimal": "decimal",
    "integer": "integer",
    "datetime": "iso_datetime",
    "text": "string",
    "textarea": "string",
    "select": "identity",
    "checkbox": "bool_to_yesno",
}

# Vessel-identity metadata we assert matches the vessel config.
_IDENTITY = {"imo": "imo", "vesselName": "vessel_name", "vesselCode": "vessel_code",
             "clientName": "client_name"}


@dataclass
class BuildResult:
    form_object: dict[str, Any]
    filled: int
    verify_notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unmapped_fields: list[str] = field(default_factory=list)
    tables_filled: dict[str, int] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Select-option snapping
# --------------------------------------------------------------------------- #
def snap_to_option(value: Any, options: list[str]) -> Any:
    """Snap a mapped value to the nearest allowed <option> value."""
    if value is None or not options:
        return value
    sval = str(value).strip()
    if sval in options:
        return sval

    try:
        num = float(sval)
    except ValueError:
        num = None

    if num is not None:
        numbered = []
        for o in options:
            if "not applicable" in o.lower():
                continue
            m = re.match(r"\s*(-?\d+(?:\.\d+)?)", o)
            if m:
                numbered.append((float(m.group(1)), o))
        if numbered:
            circular = any(x > 12 for x, _ in numbered)

            def dist(x: float) -> float:
                if circular:
                    d = abs((x - num) % 360.0)
                    return min(d, 360.0 - d)
                return abs(x - num)

            return min(numbered, key=lambda t: dist(t[0]))[1]

    low = sval.lower()
    for o in options:                       # substring either direction
        if low and (low in o.lower() or o.lower() in low):
            return o
    for o in options:                       # token match (e.g. 'WNW')
        if sval.upper() in [t.upper() for t in o.split()]:
            return o
    return value


# --------------------------------------------------------------------------- #
# Value resolution
# --------------------------------------------------------------------------- #
def _get_source(fm: FieldMapping, row: dict, store: Datastore, ship_id: int,
                eventdata: dict | None = None) -> Any:
    """Fetch the raw source value(s) for a field mapping.

    `table:` selects where each `source` is read from:
      (default)   -> the selected primary row
      eventdata   -> a dotted path into the linked eventreports EventReportData
      <other>     -> the first row of that reference table (by ShipId)
    """
    src = fm.source
    if src is None:
        return None
    eventdata = eventdata or {}

    def one(col: str):
        if fm.table == "eventdata":
            return get_path(eventdata, col)
        if fm.table:
            return store.ref_row(fm.table, ship_id).get(col)
        return row.get(col)

    if isinstance(src, (list, tuple)):
        return [one(c) for c in src]
    return one(src)


def _resolve_value(fm: FieldMapping, ftype: str, row: dict, store: Datastore,
                   ship_id: int, eventdata: dict | None = None) -> Any:
    if fm.has_const:
        return fm.const
    raw = _get_source(fm, row, store, ship_id, eventdata)
    tname = fm.transform or _AUTO_TRANSFORM.get(ftype, "identity")
    val = T.apply_transform(tname, raw, fm.params)
    if T.is_empty(val) and fm.default is not None:
        return fm.default
    return None if T.is_empty(val) else val


# --------------------------------------------------------------------------- #
# Field-by-field trace (for the `explain` command — verifying the mapping)
# --------------------------------------------------------------------------- #
def trace_fields(spec: FormSpec, mapping: ReportMapping, row: dict,
                 store: Datastore, vessel: VesselConfig) -> list[dict]:
    """Return one record per mapped field showing exactly how it was derived:
    source column(s) -> raw value(s) -> transform -> final (post-snap) value."""
    out: list[dict] = []
    eventdata = load_event_data_for_row(store, row)
    for name, fm in mapping.fields.items():
        fspec = spec.fields.get(name)
        if fspec is None:
            continue  # mapping entry not applicable to this form
        ftype = fspec.type
        if fm.has_const:
            source_desc, raw = "(const)", fm.const
        else:
            source_desc = (", ".join(fm.source) if isinstance(fm.source, (list, tuple))
                           else (fm.source or "-"))
            if fm.table:
                source_desc = f"{fm.table}:{source_desc}"
            raw = _get_source(fm, row, store, vessel.ship_id, eventdata)
        tname = "(const)" if fm.has_const else (fm.transform or _AUTO_TRANSFORM.get(ftype, "identity"))
        try:
            value = _resolve_value(fm, ftype, row, store, vessel.ship_id, eventdata)
        except Exception as e:
            value = f"<ERROR: {e}>"
        snapped_from = None
        if fspec and fspec.is_select and value is not None:
            snapped = snap_to_option(value, fspec.options)
            if str(snapped) != str(value):
                snapped_from = value
                value = snapped
        out.append({
            "field": name, "type": ftype, "source": source_desc,
            "raw": raw, "transform": tname, "value": value,
            "snapped_from": snapped_from, "verify": fm.verify, "note": fm.note,
        })
    return out


# --------------------------------------------------------------------------- #
# Master name
# --------------------------------------------------------------------------- #
def _fill_master(form_object: dict, spec: FormSpec, store: Datastore, vessel: VesselConfig) -> None:
    if "firstname" not in spec.fields and "lastname" not in spec.fields:
        return
    first = form_object.get("firstname")
    last = form_object.get("lastname")
    if not first and not last and store.has("officers"):
        for r in store.rows("officers"):
            if str(r.get("Rank", "")).lower() in ("master", "captain"):
                first, last = r.get("FirstName"), r.get("LastName")
                break
    if not first and not last:
        first, last = vessel.master_first, vessel.master_last
    if first:
        form_object["firstname"] = first
    if last:
        form_object["lastname"] = last


# --------------------------------------------------------------------------- #
# Tables
# --------------------------------------------------------------------------- #
def _current_port_code(row: dict, rows: list[dict]) -> str:
    """Code/name for the report's CURRENT port, resilient to stale voyage-plan
    fields. PortUnlocode/PortName are usually blank, and PortFrom is often stale
    on in-port noons, so:
      * Arrival (EndOfSeaPassage) -> its own PortTo (the port just arrived at).
      * Departure / in-port Noon  -> CARRY FORWARD the port of the most recent
        Arrival at/before this report (the vessel stays there until it sails).
    The value may be a UNLOCODE (resolved to a name via the DB) or already a name.
    A handful of rows are genuinely stale in the source and can't be corrected."""
    code = (row.get("PortUnlocode") or "").strip()
    if code:
        return code
    if C.report_key(row.get("EventType", "")) == "arrival":
        return (row.get("PortTo") or "").strip()
    # departure / in-port noon: last arrival's port, carried forward
    rid, rlt = str(row.get("Id")), str(row.get("LocalTime"))
    try:
        i = next(k for k, r in enumerate(rows)
                 if str(r.get("Id")) == rid and str(r.get("LocalTime")) == rlt)
    except StopIteration:
        i = len(rows) - 1
    for k in range(i, -1, -1):
        if rows[k].get("EventType") == "EndOfSeaPassage":
            return (rows[k].get("PortUnlocode") or rows[k].get("PortTo") or "").strip()
    return (row.get("PortFrom") or "").strip()


def _lookback_value(row: dict, rows: list[dict], column: str):
    """Most recent non-empty value of `column` at/before this report row
    (for fields recorded on an earlier event row, e.g. TotalCargoWeight)."""
    rid, rlt = str(row.get("Id")), str(row.get("LocalTime"))
    try:
        i = next(k for k, r in enumerate(rows)
                 if str(r.get("Id")) == rid and str(r.get("LocalTime")) == rlt)
    except StopIteration:
        i = len(rows) - 1
    for k in range(i, -1, -1):
        v = rows[k].get(column)
        if not T.is_empty(v):
            return v
    return None


def _when_ok(cfg: dict, row: dict) -> bool:
    when = cfg.get("when")
    if not when:
        return True
    col = when.get("column")
    actual = str(row.get(col, "")).strip()
    if "equals" in when:
        return actual == str(when["equals"])
    if "in" in when:
        return actual in [str(x) for x in when["in"]]
    return True


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #
def build_form_object(
    spec: FormSpec,
    mapping: ReportMapping,
    row: dict,
    store: Datastore,
    vessel: VesselConfig,
    extra_rows: list[dict] | None = None,
) -> BuildResult:
    fo: dict[str, Any] = {}
    verify_notes: list[str] = []
    warnings: list[str] = []

    # 1. metadata straight from the form HTML.
    fo.update(spec.metadata)
    # assert vessel identity matches config
    for meta_key, cfg_attr in _IDENTITY.items():
        cfg_val = str(getattr(vessel, cfg_attr, "") or "")
        html_val = str(spec.metadata.get(meta_key, "") or "")
        if cfg_val and html_val and cfg_val != html_val:
            warnings.append(
                f"metadata {meta_key}='{html_val}' (HTML) != '{cfg_val}' (vessel config)"
            )

    # 2. scalar fields.
    eventdata = load_event_data_for_row(store, row)
    filled = 0
    for name, fm in mapping.fields.items():
        fspec = spec.fields.get(name)
        if fspec is None:
            # Shared (_common) mapping entry for a field this particular form
            # doesn't have — don't inject it into this form's object.
            continue
        ftype = fspec.type
        try:
            val = _resolve_value(fm, ftype, row, store, vessel.ship_id, eventdata)
        except Exception as e:  # a bad transform shouldn't kill the whole run
            warnings.append(f"field '{name}': {e}")
            continue
        if val is None:
            continue
        if fspec and fspec.is_select:
            snapped = snap_to_option(val, fspec.options)
            if snapped != val and str(snapped) not in fspec.options:
                warnings.append(f"select '{name}': '{val}' did not match any option")
            val = snapped
        fo[name] = val
        filled += 1
        if fm.verify:
            verify_notes.append(f"{name} = {val!r}  ({fm.note or 'verify binding'})")

    # 3. master's name.
    _fill_master(fo, spec, store, vessel)

    # 3b. port name. Resolve the CURRENT-port UNLOCODE -> name via SQL Server;
    # fall back to PortName (matches the analyst names) then the raw code. Never
    # use PortToPortUnlocode (that's a from-to route, not a port). Port is
    # optional/blank for a noon at sea.
    _src_sorted = None
    if "port" in spec.fields or "cargoonboard" in spec.fields:
        _src_sorted = sorted(store.rows(mapping.source_table),
                             key=lambda r: (str(r.get("LocalTime", "")), str(r.get("SortNumber", ""))))
    if "port" in spec.fields:
        if fo.get("location") == "At Sea":
            fo.pop("port", None)
        else:
            code = _current_port_code(row, _src_sorted)
            resolved = get_resolver().resolve(code, fallback=row.get("PortName"))
            if resolved:
                fo["port"] = resolved
            else:
                fo.pop("port", None)

    # 3c. cargo onboard: the report row's TotalCargoWeight is usually blank (it
    # lives on the cargo-op / shifting row), so carry forward the most recent
    # non-empty TotalCargoWeight at/before this report (0 = ballast, >0 = laden).
    if "cargoonboard" in spec.fields:
        cargo = _lookback_value(row, _src_sorted, "TotalCargoWeight")
        if cargo is not None:
            fo["cargoonboard"] = T.kg_to_mt(cargo)

    # 4. tables.
    tables_filled: dict[str, int] = {}
    for tname, cfg in mapping.tables.items():
        if tname not in spec.fields:
            continue
        if not _when_ok(cfg, row):
            continue
        builder = cfg.get("builder", "manual")
        params = {k: v for k, v in cfg.items() if k not in ("builder", "when")}
        try:
            rows = build_table(builder, row, params)
        except Exception as e:
            warnings.append(f"table '{tname}': {e}")
            continue
        if rows:
            fo[tname] = rows
            tables_filled[tname] = len(rows)

    # 4b. Event proration -> bunker-ROB + event-ROB tables (point 10).
    if mapping.source_table == "logabstractentries" and C.is_report(row.get("EventType", "")):
        try:
            agg = aggregate_report(row, store.rows(mapping.source_table) + (extra_rows or []))
            table_names = {n for n, f in spec.fields.items() if f.is_table}
            for tname, rows in to_form_tables(agg, table_names, fo.get("location", "")).items():
                fo[tname] = rows
                tables_filled[tname] = len(rows)
            # "Since last report" cumulative distance/speed = window sums (they
            # span the intervening event rows, not just the report row's segment).
            # In port the vessel isn't making way, so the analyst leaves distance
            # and speed blank — suppress them there.
            # Distance is cumulative (window sum); speed stays the report
            # segment's own value (from the _common mapping) — a window-average
            # speed would wrongly include port idle time on departures.
            if fo.get("location") == "In Port":
                for fld in ("observeddistancesincelastreport", "enginedistance"):
                    fo.pop(fld, None)
            else:
                if "observeddistancesincelastreport" in spec.fields and agg.obs_distance_nm is not None:
                    fo["observeddistancesincelastreport"] = f"{agg.obs_distance_nm:.2f}"
                if "enginedistance" in spec.fields and agg.engine_distance_nm is not None:
                    fo["enginedistance"] = f"{agg.engine_distance_nm:.2f}"
                # A noon-at-sea's Obs Speed is the PERIOD AVERAGE (window distance
                # / window duration). Arrivals/departures keep their own segment
                # speed (a window average would wrongly include port idle time).
                if fo.get("location") == "At Sea" and "reportedspeed" in spec.fields \
                        and agg.obs_speed_kn is not None:
                    fo["reportedspeed"] = f"{agg.obs_speed_kn:.2f}"
        except Exception as e:
            warnings.append(f"proration/aggregate: {e}")

    # 5. which form fields ended up with no value (informational).
    unmapped = [n for n, f in spec.fields.items()
                if not f.is_table and n not in fo and n not in _AUTO_TRANSFORM.get("_skip", [])]

    return BuildResult(
        form_object=fo,
        filled=filled,
        verify_notes=verify_notes,
        warnings=warnings,
        unmapped_fields=unmapped,
        tables_filled=tables_filled,
    )
