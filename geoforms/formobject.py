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
from . import enrich, portcalls, speedorder
from . import transforms as T
from .aggregate import (aggregate_report, changeover_labels, collect_cargo_ops,
                        collect_changeovers, fuel_spec_for, to_form_tables)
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

# Cargo actually onboard above this (kg) => Laden, at/below => Ballast. Laden
# legs here carry 60k+ MT while ballast legs are exactly 0, so any threshold in
# between separates them; 1000 MT guards against small onboard constants.
_LADEN_THRESHOLD_KG = 1_000_000.0


@dataclass
class BuildResult:
    form_object: dict[str, Any]
    filled: int
    verify_notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unmapped_fields: list[str] = field(default_factory=list)
    tables_filled: dict[str, int] = field(default_factory=dict)
    # set when the form must NOT be sent yet (e.g. its port is not in the ports
    # master); the poller holds it and re-checks on every run
    hold_reason: str | None = None
    # (port call key, port) when the form carries a port call's port: the poller
    # locks it once the form is sent (portcalls.CallPortCache.lock)
    port_call: tuple[str, str] | None = None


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
    if T.is_empty(val) and fm.fallback is not None:
        val = _resolve_value(fm.fallback, ftype, row, store, ship_id, eventdata)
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
def _master_at(store: Datastore, report_utc) -> dict | None:
    """The officers row of the Master in command at `report_utc`: the latest
    ActiveFromUtc on or before it. The officers table keeps only some crew
    history (often just the current Master), so a report older than every
    Master's ActiveFromUtc gets None -> the vessel-config fallback, never a
    Master who joined after the report."""
    import pandas as pd

    when = pd.to_datetime(report_utc, errors="coerce", utc=True)
    best, best_from = None, None
    for r in store.rows("officers"):
        if str(r.get("Rank", "")).lower() not in ("master", "captain"):
            continue
        since = pd.to_datetime(r.get("ActiveFromUtc"), errors="coerce", utc=True)
        if pd.isna(since) or (not pd.isna(when) and since > when):
            continue
        if best_from is None or since > best_from:
            best, best_from = r, since
    return best


def _fill_master(form_object: dict, spec: FormSpec, store: Datastore, vessel: VesselConfig,
                 row: dict | None = None) -> None:
    if "firstname" not in spec.fields and "lastname" not in spec.fields:
        return
    first = form_object.get("firstname")
    last = form_object.get("lastname")
    if not first and not last and store.has("officers"):
        r = _master_at(store, (row or {}).get("UniversalTimeCoordinated"))
        if r is not None:
            first, last = r.get("FirstName"), r.get("LastName")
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


def _report_lookback_value(row: dict, rows: list[dict], column: str):
    """`column` from the most recent REPORT row (noon / arrival / departure)
    strictly before this one with a non-empty value — the position reference the
    analyst carries forward for in-port reports. Intervening NON-report events
    (stoppage/shifting arrivals, bunkering) carry minor position drift and are
    skipped: e.g. a berth noon takes the arrival fix, not a later shifting fix,
    while a noon after a river transit takes the river fix. Falls back to the
    plain most-recent non-empty value if no prior report carries one."""
    rid, rlt = str(row.get("Id")), str(row.get("LocalTime"))
    try:
        i = next(k for k, r in enumerate(rows)
                 if str(r.get("Id")) == rid and str(r.get("LocalTime")) == rlt)
    except StopIteration:
        i = len(rows) - 1
    for k in range(i - 1, -1, -1):
        if C.is_report(rows[k].get("EventType", "")) and not T.is_empty(rows[k].get(column)):
            return rows[k].get(column)
    return _lookback_value(row, rows, column)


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
    hold_reason: str | None = None
    port_call: tuple[str, str] | None = None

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
    _fill_master(fo, spec, store, vessel, row)

    # 3b. port name. A port a form of this port call was already SENT with stays
    # the call's port (portcalls step 0), even if the source changed since. Else the
    # CURRENT port must be in the ports master (the cached
    # GeoPerform ports table): its UNLOCODE, or the source port NAME, must match a
    # master entry, and the MASTER's name is sent. Otherwise the port call's port is
    # taken from the vessel's position (closest master port within
    # ports.max_distance_nm of the all-fast event / first in-port noon / unberthing
    # event, decided once per call: portcalls.py), else the analyst's accepted
    # nearest port (config/port_decisions); failing that the form is HELD until
    # the port is added to the
    # master (then a run with --fetch-ports sends it) — an unverified code/name is
    # never sent. Never use PortToPortUnlocode (that's a
    # from-to route, not a port). Port is blank for a noon at sea.
    # Only for the performance reports (built from logabstractentries): a BUNKER
    # form is built from a fuels row, which has no PortUnlocode/PortTo/PortName —
    # its port comes from fuels.BdnLocation and is checked by pipeline._bdn_port.
    _src_sorted = None
    if any(f in spec.fields for f in ("port", "cargoonboard", "vesselcondition",
                                      "latitude", "longitude", "dwt", "displacement")):
        _src_sorted = sorted(store.rows(mapping.source_table),
                             key=lambda r: (str(r.get("LocalTime", "")), str(r.get("SortNumber", ""))))
    if "port" in spec.fields and mapping.source_table == "logabstractentries":
        if fo.get("location") == "At Sea":
            fo.pop("port", None)
        else:
            code = _current_port_code(row, _src_sorted)
            resolver = get_resolver()
            calls = portcalls.cache_for(store)
            resolved, why = portcalls.sent_port(row, _src_sorted, calls), ""
            if not resolved:
                resolved, why = resolver.match(code, row.get("PortName"))
            if not resolved:
                # not in the master by code/name: the port decided for this port
                # call from the vessel's position (portcalls.py), else HELD
                resolved, why = portcalls.resolve_by_position(
                    row, _src_sorted, resolver, calls, why,
                    code=code, name=row.get("PortName"))
            if resolved:
                fo["port"] = resolved
                key = portcalls.call_key(row, _src_sorted)
                port_call = (key, resolved) if key else None
            else:
                fo.pop("port", None)
                hold_reason = why

    # 3c. cargo onboard: the report row's TotalCargoWeight is usually blank (it
    # lives on the cargo-op / shifting row), so carry forward the most recent
    # non-empty TotalCargoWeight at/before this report (0 = ballast, >0 = laden).
    if "cargoonboard" in spec.fields:
        cargo = _lookback_value(row, _src_sorted, "TotalCargoWeight")
        if cargo is not None:
            fo["cargoonboard"] = T.kg_to_mt(cargo)

    # 3d. Vessel condition (Laden/Ballast) from cargo actually onboard. The
    # source VoyageStage is sometimes wrong (e.g. left at "ballast" while 134k MT
    # is still aboard at month-end), so the analyst keys condition off cargo.
    # Use the carried-forward TotalCargoWeight when known (>threshold -> Laden,
    # else Ballast); fall back to the VoyageStage/NextVoyageStage value already
    # in `fo` when no cargo figure has appeared yet in the fetch window.
    if "vesselcondition" in spec.fields and _src_sorted is not None:
        cargo = _lookback_value(row, _src_sorted, "TotalCargoWeight")
        if not T.is_empty(cargo):
            try:
                laden = float(str(cargo).strip()) > _LADEN_THRESHOLD_KG
            except (TypeError, ValueError):
                laden = None
            if laden is not None:
                cond = "Laden" if laden else "Ballast"
                fspec = spec.fields["vesselcondition"]
                fo["vesselcondition"] = (snap_to_option(cond, fspec.options)
                                         if fspec.is_select else cond)

    # 3e. Position carry-forward for in-port reports. At berth/anchor the log row
    # often has no Latitude/Longitude of its own (blank in the extract); the
    # analyst repeats the arrival fix (the berth position). When the row's own
    # position is blank, carry forward the most recent ARRIVAL position at/before
    # this report. At sea the row always carries its own fix, so `fld in fo` is
    # already true there and this is a no-op.
    if _src_sorted is not None:
        for fld, col, fn in (("latitude", "Latitude", T.radians_to_lat),
                             ("longitude", "Longitude", T.radians_to_lon)):
            if fld in spec.fields and fld not in fo:
                raw = _report_lookback_value(row, _src_sorted, col)
                if raw is not None:
                    fm = mapping.fields.get(fld)
                    style = (fm.params.get("style") if fm and fm.params else None) or "dms"
                    val = fn(raw, style=style)
                    if val is not None:
                        fo[fld] = val

    # 3f. DWT, Displacement and the drafts are recorded on cargo-op / passage rows,
    # not the report row, so an in-port noon's own value is usually blank. Carry the
    # most recent non-empty value forward and apply the field's own transform
    # (kg -> MT for dwt/displacement; round for the drafts).
    if _src_sorted is not None:
        for fld, col in (("dwt", "Deadweight"), ("displacement", "Displacement"),
                         ("fwddraft", "DraftFore"), ("aftdraft", "DraftAft"),
                         ("meandraft", "MeanDraft")):
            if fld not in spec.fields or fo.get(fld):
                continue
            raw = _lookback_value(row, _src_sorted, col)
            if raw is None:
                continue
            fm = mapping.fields.get(fld)
            tname = (fm.transform if fm else None) or _AUTO_TRANSFORM.get(spec.fields[fld].type, "identity")
            val = T.apply_transform(tname, raw, fm.params if fm else None)
            if not T.is_empty(val):
                fo[fld] = val

    # 3g. CP / Ordered Speed: the report's linked speed order, else its voyage
    # row's order (speedorder.py). A missing data row HOLDS the report; a row
    # that simply has no order leaves the field blank.
    if "cpspeed" in spec.fields and mapping.source_table == "logabstractentries":
        fo.pop("cpspeed", None)
        if speedorder.applies(row):
            osp = speedorder.ordered_speed(row, store)
            warnings.extend(osp.warnings)
            if osp.hold:
                hold_reason = f"{hold_reason}; {osp.hold}" if hold_reason else osp.hold
            elif osp.knots is not None:
                fo["cpspeed"] = osp.knots

    # 3h. Values recorded on OTHER rows of the report's window (enrich.py): a
    # departure's fresh water / sludge / bilge / IGS / shore power / SBE come from
    # the Departure event before the start of sea passage; an arrival's heading /
    # sludge / bilge from the last reading before the end of sea passage.
    if mapping.source_table == "logabstractentries":
        if _src_sorted is None:
            _src_sorted = sorted(store.rows(mapping.source_table),
                                 key=lambda r: (str(r.get("LocalTime", "")), str(r.get("SortNumber", ""))))

        def _resolve_other(fm: FieldMapping, ftype: str, other: dict):
            uses_blob = fm.table == "eventdata" or (fm.fallback and fm.fallback.table == "eventdata")
            ed = enrich.event_data(store, other) if uses_blob else None
            try:
                return _resolve_value(fm, ftype, other, store, vessel.ship_id, ed)
            except Exception:
                return None

        filled += len(enrich.fill_from_window(fo, spec, mapping, row, _src_sorted, _resolve_other))

        # 3i. Main-engine gauge readings from the EnginePerformanceStatus event
        # logged at (within an hour of) the report.
        if any(f in spec.fields for f in ("scavengeairpressuremmwg", "metchrgrrpm", "metorque")):
            for name, val in enrich.engine_performance(row, store).items():
                if name in spec.fields and name not in fo:
                    fo[name] = val
                    filled += 1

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
            # builders that need the store / the whole row list (enrich.py)
            if builder == "upcoming_ports":
                rows = enrich.upcoming_ports(row, store, fo.get("port"))
            elif builder == "berthing_details":
                rows = enrich.berthing_details(row, _src_sorted or [], store)
            else:
                rows = build_table(builder, row, params)
        except Exception as e:
            warnings.append(f"table '{tname}': {e}")
            continue
        if rows:
            fo[tname] = rows
            tables_filled[tname] = len(rows)

    # 4b. Event proration -> bunker-ROB + event-ROB + fuel-changeover tables.
    if mapping.source_table == "logabstractentries" and C.is_report(row.get("EventType", "")):
        try:
            fspec = fuel_spec_for(vessel.raw.get("bunker_fuel_types"))
            co_labels = changeover_labels(str(vessel.form_html), fspec)
            agg = aggregate_report(row, store.rows(mapping.source_table) + (extra_rows or []),
                                   fuel_spec=fspec,
                                   cargo_ops=collect_cargo_ops(store),
                                   changeovers=collect_changeovers(store, fspec, co_labels))
            table_names = {n for n, f in spec.fields.items() if f.is_table}
            for tname, rows in to_form_tables(agg, table_names, fo.get("location", "")).items():
                fo[tname] = rows
                tables_filled[tname] = len(rows)
            # "Since last report" cumulative distances = window sums (they span the
            # intervening event rows); a zero distance is left blank.
            #   * Observed Distance (over ground): at BERTH the window still sums the
            #     approach passage, but the analyst attributes that to the passage
            #     reports and blanks the berth noon — so suppress it for in-port berth
            #     noons (NoonPort/NoonStoppage). A river/canal transit (NoonRiver)
            #     keeps it.
            #   * Dist By Speed Log (through water) is filled WHENEVER the vessel made
            #     way in the window, including in port (e.g. a shift to berth).
            #   * Engine Distance needs propeller pitch x the rpm counter, which the
            #     extract lacks, so it is never set (left for the crew).
            berth = fo.get("location") == "In Port" and row.get("EventType") != "NoonRiver"
            od = agg.obs_distance_nm
            if "observeddistancesincelastreport" in spec.fields:
                if berth or not od or od <= 0.05:
                    fo.pop("observeddistancesincelastreport", None)
                else:
                    fo["observeddistancesincelastreport"] = f"{od:.2f}"
            # Hours for the window, replacing the row's own value from the mapping:
            #   Steaming Hrs    = total time at sea INCLUDING events and stoppages
            #                     (SeaPassageTime + time stopped / drifting)
            #   Main Engine Hrs = Steaming Hrs minus stoppage / drifting time
            #                     (SeaPassageTime only)
            # Only reported on noon-at-sea and arrival reports; blank elsewhere.
            hrs_report = (fo.get("location") == "At Sea"
                          or C.report_key(row.get("EventType", "")) == "arrival")
            hrs = {"mainenginehrs": agg.sea_passage_h,
                   "steaminghours": (None if agg.sea_passage_h is None
                                     else round(agg.sea_passage_h + (agg.stoppage_h or 0.0), 2))}
            for fld, val in hrs.items():
                if fld not in spec.fields:
                    continue
                if hrs_report and val is not None:
                    fo[fld] = f"{val:.2f}"
                else:
                    fo.pop(fld, None)
            dl = agg.engine_distance_nm
            if "distbyspeedlognm" in spec.fields:
                if not dl or dl <= 0.05:
                    fo.pop("distbyspeedlognm", None)
                else:
                    fo["distbyspeedlognm"] = f"{dl:.2f}"
            # A noon-at-sea's Obs Speed is the PERIOD AVERAGE (window distance /
            # window duration). Arrivals/departures keep their own segment speed
            # (a window average would wrongly include port idle time).
            if fo.get("location") == "At Sea" and "reportedspeed" in spec.fields \
                    and agg.obs_speed_kn is not None:
                fo["reportedspeed"] = f"{agg.obs_speed_kn:.2f}"
            # Arrival/departure Obs Speed = the segment's own reported average
            # speed (AverageSpeedSinceLastReport, m/s -> kn). Prefer it over the
            # _common distance/duration binding: the crew sometimes leave
            # DistanceOverGround at a placeholder (e.g. exactly 10 nm) while the
            # reported average speed is correct, and the analyst keys Obs Speed
            # off the reported average.
            if C.report_key(row.get("EventType", "")) in ("arrival", "departure") \
                    and "reportedspeed" in spec.fields:
                kn = T.knots_from_m_s(row.get("AverageSpeedSinceLastReport"))
                if kn is not None:
                    fo["reportedspeed"] = kn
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
        hold_reason=hold_reason,
        port_call=port_call,
    )
