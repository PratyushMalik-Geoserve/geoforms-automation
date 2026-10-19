"""CP / Ordered Speed (form field `cpspeed`) for Noon At Sea, Arrival and Departure.

The ordered speed lives in the voyages table: every voyages row (one passage,
e.g. '2620' / '2620D') carries a `SpeedOrders` list, each order with an `Id`,
a `Name` and a `Speed` in METRES PER SECOND. A report finds its order like this:

  1. Link. The report's event (eventreports.Id == logabstractentries.EventId)
     carries `ApplicableSpeedOrder` = {IsNoOrder, SpeedOrderId}.
       * IsNoOrder True       -> no ordered speed (blank). Such events never carry
                                 a SpeedOrderId.
       * SpeedOrderId present -> that exact order, wherever it is in voyages.
  2. Voyage row (no link: departures never have one, some noons/arrivals don't).
     The report's voyages row = same Name (trimmed) + start time (VoyageBegin vs
     BeginUtc/BeginLt, nearest within 2 days - start times get corrected later).
       * no orders  -> blank
       * one order  -> that order
       * two orders -> the stage running at the report time (voyages.Stages: the
         'Start' stage, then a 'TurnPort' stage switches ballast -> laden at its
         BeginUtc) matched to the order Name (Ballast / Laden); if the names don't
         say, the order of the most recent earlier linked report in the same row;
         else blank + warning.
  3. m/s -> knots, 2 decimals.

When a needed data row is MISSING (the event row, the linked order, the voyage
row) the report is HELD: the next fetch normally brings it. When the rows are all
there and simply carry no order, the report goes out with the field blank.

LastChangedOn is NOT used: voyages rows are re-saved without any change, so it is
not the date an order was given.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from . import transforms as T
from .eventdata import _norm_id, parse_event_report_data, parse_struct_list

# Report EventTypes whose form gets the ordered speed: Noon At Sea, Arrival
# (EndOfSeaPassage) and Departure (BeginOfSeaPassage). In-port noons stay blank.
APPLIES_TO = ("NoonSea", "EndOfSeaPassage", "BeginOfSeaPassage")

_VOYAGE_BEGIN_TOLERANCE = pd.Timedelta(days=2)
_STAGE_WORDS = {"ballast": ("ballast",), "laden": ("laden", "ladden", "loaded")}


@dataclass
class OrderedSpeed:
    knots: str | None = None          # value for the form, e.g. '12.50'
    hold: str | None = None           # set -> do not send yet (data row missing)
    how: str = ""                     # how it was derived (for explain/logs)
    warnings: list[str] = field(default_factory=list)


def applies(row: dict) -> bool:
    return str(row.get("EventType", "")) in APPLIES_TO


def _ts(v: Any):
    if T.is_empty(v):
        return None
    try:
        t = pd.to_datetime(str(v), utc=True)
    except (ValueError, TypeError):
        return None
    return None if pd.isna(t) else t


def _event_index(store) -> dict[str, dict]:
    """eventreports Id -> parsed EventReportData (cached on the store)."""
    idx = getattr(store, "_speedorder_events", None)
    if idx is None:
        idx = {}
        if store.has("eventreports"):
            for er in store.rows("eventreports"):
                eid = _norm_id(er.get("Id"))
                if eid is not None:
                    idx[eid] = er
        store._speedorder_events = idx
    return idx


def _voyage_rows(store) -> list[dict]:
    """voyages rows with their parsed orders and stages (cached on the store)."""
    rows = getattr(store, "_speedorder_voyages", None)
    if rows is None:
        rows = []
        if store.has("voyages"):
            for v in store.rows("voyages"):
                rows.append({
                    "name": str(v.get("Name") or "").strip(),
                    "begin_utc": _ts(v.get("BeginUtc")),
                    "begin_lt": _ts(v.get("BeginLt")),
                    "orders": parse_struct_list(v.get("SpeedOrders")),
                    "stages": parse_struct_list(v.get("Stages")),
                })
        store._speedorder_voyages = rows
    return rows


def _link(store, row: dict) -> tuple[bool, dict]:
    """(event row found?, ApplicableSpeedOrder dict)."""
    er = _event_index(store).get(_norm_id(row.get("EventId")))
    if er is None:
        return False, {}
    data = parse_event_report_data(er.get("EventReportData"))
    return True, data.get("ApplicableSpeedOrder") or {}


def _find_order(store, order_id: str) -> dict | None:
    for v in _voyage_rows(store):
        for o in v["orders"]:
            if _norm_id(o.get("Id")) == order_id:
                return o
    return None


def _find_voyage(store, row: dict) -> dict | None:
    name = str(row.get("VoyageName") or "").strip()
    begin = _ts(row.get("VoyageBegin"))
    if not name or begin is None:
        return None
    best, best_gap = None, None
    for v in _voyage_rows(store):
        if v["name"] != name:
            continue
        gaps = [abs(b - begin) for b in (v["begin_utc"], v["begin_lt"]) if b is not None]
        if not gaps:
            continue
        gap = min(gaps)
        if gap <= _VOYAGE_BEGIN_TOLERANCE and (best_gap is None or gap < best_gap):
            best, best_gap = v, gap
    return best


def _stage_at(voyage: dict, when) -> str | None:
    """Key ('ballast' / 'laden') of the latest stage that began at/before `when`."""
    if when is None:
        return None
    started = [(b, st) for st in voyage["stages"]
               if (b := _ts(st.get("BeginUtc"))) is not None and b <= when]
    if not started:
        return None
    return str(max(started, key=lambda x: x[0])[1].get("Key") or "").strip().lower() or None


def _order_for_stage(orders: list[dict], stage: str | None) -> dict | None:
    words = _STAGE_WORDS.get(stage or "")
    if not words:
        return None
    hits = [o for o in orders if any(w in str(o.get("Name") or "").lower() for w in words)]
    return hits[0] if len(hits) == 1 else None


def _earlier_linked_order(store, row: dict, voyage: dict) -> dict | None:
    """The order linked by the most recent earlier report in the same voyages row."""
    ids = {_norm_id(o.get("Id")): o for o in voyage["orders"]}
    when = _ts(row.get("UniversalTimeCoordinated"))
    name, begin = str(row.get("VoyageName") or "").strip(), str(row.get("VoyageBegin") or "")
    earlier = []
    for r in store.rows("logabstractentries"):
        if str(r.get("VoyageName") or "").strip() != name or str(r.get("VoyageBegin") or "") != begin:
            continue
        t = _ts(r.get("UniversalTimeCoordinated"))
        if t is not None and when is not None and t < when:
            earlier.append((t, r))
    for _, r in sorted(earlier, key=lambda x: x[0], reverse=True):
        _, aso = _link(store, r)
        sid = _norm_id(aso.get("SpeedOrderId"))
        if sid in ids:
            return ids[sid]
    return None


def _knots(order: dict, how: str) -> OrderedSpeed:
    kn = T.knots_from_m_s(order.get("Speed"))
    if kn is None:
        return OrderedSpeed(how=f"{how}; order {_norm_id(order.get('Id'))} has no speed")
    return OrderedSpeed(knots=kn, how=f"{how}; order {_norm_id(order.get('Id'))} "
                                       f"'{order.get('Name')}' {order.get('Speed')} m/s")


def ordered_speed(row: dict, store) -> OrderedSpeed:
    """Ordered speed for one report row (see the module docstring)."""
    if not applies(row):
        return OrderedSpeed(how="not a noon-at-sea / arrival / departure report")
    if not store.has("voyages"):
        return OrderedSpeed(hold="ordered speed: voyages data not fetched")

    found, aso = _link(store, row)
    if not found:
        return OrderedSpeed(hold=f"ordered speed: event report {_norm_id(row.get('EventId'))} "
                                 f"not in the fetched data yet")
    if aso.get("IsNoOrder") is True:
        return OrderedSpeed(how="report says no speed order (IsNoOrder)")
    sid = _norm_id(aso.get("SpeedOrderId"))
    if sid is not None:
        order = _find_order(store, sid)
        if order is None:
            return OrderedSpeed(hold=f"ordered speed: speed order {sid} not in the fetched voyages data yet")
        return _knots(order, "linked SpeedOrderId")

    voyage = _find_voyage(store, row)
    if voyage is None:
        return OrderedSpeed(hold=f"ordered speed: voyage '{str(row.get('VoyageName') or '').strip()}' "
                                 f"(start {row.get('VoyageBegin')}) not in the fetched voyages data yet")
    orders = voyage["orders"]
    if not orders:
        return OrderedSpeed(how=f"voyage '{voyage['name']}' has no speed order")
    if len(orders) == 1:
        return _knots(orders[0], f"voyage '{voyage['name']}'")

    stage = _stage_at(voyage, _ts(row.get("UniversalTimeCoordinated")))
    order = _order_for_stage(orders, stage)
    if order is not None:
        return _knots(order, f"voyage '{voyage['name']}' {stage} stage")
    order = _earlier_linked_order(store, row, voyage)
    if order is not None:
        return _knots(order, f"voyage '{voyage['name']}' order of the previous linked report")
    names = ", ".join(f"'{o.get('Name')}'" for o in orders)
    return OrderedSpeed(how=f"voyage '{voyage['name']}' has {len(orders)} orders",
                        warnings=[f"ordered speed left blank: voyage '{voyage['name']}' has "
                                  f"{len(orders)} speed orders ({names}) and neither the "
                                  f"{stage or 'unknown'} stage nor an earlier report says which applies"])
