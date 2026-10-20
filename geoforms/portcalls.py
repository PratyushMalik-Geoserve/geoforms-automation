"""Port-call fallback for a port that is not in the ports master.

A form's port is first matched by the source UNLOCODE / name (ports.match). When
that fails, the port comes from the vessel's POSITION, decided ONCE per port call
and reused by every report of the call:

  call = the Arrival report (EndOfSeaPassage) + every row after it up to and
         including the Departure report (BeginOfSeaPassage).

  1. A port already decided for this call (cached) -> use it.
  2. Otherwise the closest ports-master port within MAX_DISTANCE_NM of, in order:
       a. the call's all-fast event (the first 'Arrival' row = alongside / moored),
       b. the call's in-port noons (NoonPort / NoonRiver / NoonStoppage), in time
          order - the first one within the limit decides,
       c. the call's unberthing event (the last 'Departure' row) - only once the
          call is finished (its Departure report is in the data) and a + b failed.
     The first hit is cached for the call.
  3. Nothing within the limit -> the report is HELD. While the call is still open
     a later in-port report may decide it (a held Arrival then goes out with it);
     once the call is finished the port must be added to the master
     (then `poll --fetch-ports`).

Arrival / Departure REPORT positions are not used: they are taken 2-10 nm out at
the approach / departure point and point at the wrong port (tested on 2026 data).
Beyond ~3 nm the closest master entry is usually a neighbouring FPSO, terminal or
anchorage, hence the limit.

The cache lives in state/<vessel>.port_calls.json, keyed by the Arrival report's
EventId, and is written only on real (non dry-run) runs.
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path

from . import transforms as T
from .classification import NOON_TYPES, ORIGINAL_EVENT_TYPE
from .state import STATE_DIR

MAX_DISTANCE_NM = 3.0
ARRIVAL_REPORT, DEPARTURE_REPORT = "EndOfSeaPassage", "BeginOfSeaPassage"
ALL_FAST_EVENT, UNBERTH_EVENT = "Arrival", "Departure"


class CallPortCache:
    """Ports decided per port call, keyed by the Arrival report's EventId."""

    def __init__(self, vessel_key: str | None = None, persist: bool = False,
                 state_dir: Path | None = None):
        self.path = (Path(state_dir or STATE_DIR) / f"{vessel_key}.port_calls.json"
                     if vessel_key else None)
        self.persist = bool(persist and self.path)
        self.calls: dict[str, dict] = {}
        if self.path and self.path.exists():
            try:
                self.calls = json.loads(self.path.read_text(encoding="utf-8")) or {}
            except (json.JSONDecodeError, OSError):
                self.calls = {}

    def get(self, key: str) -> dict | None:
        return self.calls.get(key)

    def put(self, key: str, entry: dict) -> None:
        self.calls[key] = entry
        if self.persist:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = Path(str(self.path) + ".tmp")
            tmp.write_text(json.dumps(self.calls, indent=1, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)


def cache_for(store) -> CallPortCache:
    """The cache the pipeline attached to the store, else an in-memory one."""
    cache = getattr(store, "port_calls", None)
    if cache is None:
        cache = CallPortCache()
        store.port_calls = cache
    return cache


def _etype(r: dict) -> str:
    # a 12:00 event promoted to the day's noon keeps its own type here
    return str(r.get(ORIGINAL_EVENT_TYPE) or r.get("EventType") or "")


def _index(row: dict, rows: list[dict]) -> int | None:
    rid, rlt = str(row.get("Id")), str(row.get("LocalTime"))
    return next((k for k, r in enumerate(rows)
                 if str(r.get("Id")) == rid and str(r.get("LocalTime")) == rlt), None)


def find_call(row: dict, rows: list[dict]) -> list[dict] | None:
    """The port call `row` belongs to (Arrival report ... Departure report or the
    end of the data), or None when it is not inside a call in the data."""
    i = _index(row, rows)
    if i is None:
        return None
    start = None
    if row.get("EventType") == ARRIVAL_REPORT:
        start = i
    else:
        for k in range(i - 1, -1, -1):
            et = rows[k].get("EventType")
            if et == ARRIVAL_REPORT:
                start = k
                break
            if et == DEPARTURE_REPORT:
                return None                       # sailed before this row: not in a call
    if start is None:
        return None
    end = len(rows)
    for k in range(start + 1, len(rows)):
        if rows[k].get("EventType") == DEPARTURE_REPORT:
            end = k + 1
            break
        if rows[k].get("EventType") == ARRIVAL_REPORT:
            end = k
            break
    return rows[start:end]


def _position(r: dict) -> tuple[float, float] | None:
    """Row position in decimal degrees (logabstractentries stores radians)."""
    try:
        lat, lon = float(r.get("Latitude")), float(r.get("Longitude"))
    except (TypeError, ValueError):
        return None
    if T.is_empty(r.get("Latitude")) or math.isnan(lat) or math.isnan(lon):
        return None
    return math.degrees(lat), math.degrees(lon)


def _candidates(call: list[dict]) -> list[tuple[str, dict]]:
    """Positions to try, in order: all-fast, in-port noons, unberthing (finished call)."""
    out: list[tuple[str, dict]] = []
    all_fast = next((r for r in call if _etype(r) == ALL_FAST_EVENT and _position(r)), None)
    if all_fast:
        out.append(("all-fast event", all_fast))
    out += [("in-port noon", r) for r in call
            if r.get("EventType") in NOON_TYPES and _etype(r) != ALL_FAST_EVENT and _position(r)]
    finished = call[-1].get("EventType") == DEPARTURE_REPORT
    unberth = [r for r in call if _etype(r) == UNBERTH_EVENT and _position(r)]
    if finished and unberth:
        out.append(("unberthing event", unberth[-1]))
    return out


def resolve_by_position(row: dict, rows: list[dict], resolver, cache: CallPortCache,
                        why: str, max_nm: float = MAX_DISTANCE_NM) -> tuple[str | None, str]:
    """(MASTER NAME, "") from the call's cached/decided port, or (None, hold reason).
    `why` is the name/code match failure, kept in the hold reason."""
    call = find_call(row, rows)
    if not call:
        return None, why
    key = str(call[0].get("EventId") or call[0].get("Id"))
    hit = cache.get(key)
    if hit:
        return hit["port"], ""
    if not resolver.positions:
        return None, f"{why} (ports master cache has no positions - run ports --refresh)"
    closest: float | None = None
    for label, r in _candidates(call):
        name, dist = resolver.nearest(*_position(r), max_nm)
        if name:
            cache.put(key, {
                "port": name, "distance_nm": round(dist, 2), "from": label,
                "event_id": str(r.get("EventId") or r.get("Id")),
                "at": str(r.get("UniversalTimeCoordinated") or r.get("LocalTime")),
                "arrival": str(call[0].get("UniversalTimeCoordinated") or call[0].get("LocalTime")),
                "source_port": why,
                "decided": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            })
            return name, ""
        if dist is not None and (closest is None or dist < closest):
            closest = dist
    near = f"; closest master port {closest:.1f} nm" if closest is not None else ""
    if call[-1].get("EventType") == DEPARTURE_REPORT:
        return None, (f"{why}; no master port within {max_nm:g} nm of the call's all-fast, "
                      f"in-port noon or unberthing positions{near}")
    return None, (f"{why}; no master port within {max_nm:g} nm of the call's positions yet{near} "
                  f"- waiting for the all-fast event / next in-port noon")
