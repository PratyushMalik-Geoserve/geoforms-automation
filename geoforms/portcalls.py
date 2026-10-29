"""The port of a port call: one port for every form of the call.

  call = the Arrival report (EndOfSeaPassage) + every row after it up to and
         including the Departure report (BeginOfSeaPassage).

Order, for the Arrival, the in-port noons and the Departure alike:

  0. A port a form of this call was already SENT with (CallPortCache.lock, set
     after each live send) -> use it, whatever the source says now: the vessel
     may edit the Arrival's PortTo later, but what was sent stays the call's port.
  1. The source UNLOCODE / name (ports.match): the Arrival's PortTo, carried
     forward to the noons and Departure (formobject._current_port_code).
  When that fails, the port comes from the vessel's POSITION, decided ONCE per
  port call and reused by every report of the call (resolve_by_position):

  a. A port already decided for this call (cached) -> use it.
  b. Otherwise the closest ports-master port within MAX_DISTANCE_NM of, in order:
       a. the call's all-fast event (the first 'Arrival' row = alongside / moored),
       b. the call's in-port noons (NoonPort / NoonRiver / NoonStoppage), in time
          order - the first one within the limit decides,
       c. the call's unberthing event (the last 'Departure' row) - only once the
          call is finished (its Departure report is in the data) and a + b failed.
     The first hit is cached for the call.
  c. Nothing within the limit, call finished -> the analyst's decision for the
     call (PortDecisions, config/port_decisions/<vessel>.json, written by `ports
     --apply-review` from the port_review CSV): accept -> its port for the whole
     call; reject -> HELD.
  d. Otherwise the report is HELD. While the call is still open
     a later in-port report may decide it (a held Arrival then goes out with it);
     once the call is finished the port must be added to the master
     (then `poll --fetch-ports`) or accepted in the review CSV. Every such call is
     recorded for the run (CallPortCache.unresolved: reported name, the position a
     master port must cover, nearest master ports, held forms) and `poll` lists
     them in output/ports_to_add_<date>.csv (one row per place) and
     output/port_review_<date>.csv (one row per finished call, to accept/reject).

Arrival / Departure REPORT positions are not used: they are taken 2-10 nm out at
the approach / departure point and point at the wrong port (tested on 2026 data).
The limit is settings `ports.max_distance_nm` (default 5). Campos / Santos FPSOs
sit 2.6-5 nm apart, so an FPSO missing from the master can match its neighbour.

A BUNKER report's port comes from its own BDN location, not the call
(resolve_bunkering): the BDN UNLOCODE / name, else the nearest master port within
the limit of the bunkering position, else the review decision keyed
"bunker:<BdnDateTime>" in the same port_review CSV / port_decisions file.

The cache lives in state/<vessel>.port_calls.json, keyed by the Arrival report's
EventId, and is written only on real (non dry-run) runs. Entries with "sent" are
locks (step 0); calls sent before locks existed are seeded once from the sent
forms' JSON (`ports --seed-locks`, seed_locks).
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path

from . import transforms as T
from .classification import ORIGINAL_EVENT_TYPE, is_report
from .config import REPO_ROOT
from .ports import distance_nm
from .state import STATE_DIR

MAX_DISTANCE_NM = 5.0
DECISIONS_DIR = REPO_ROOT / "config" / "port_decisions"
ARRIVAL_REPORT, DEPARTURE_REPORT = "EndOfSeaPassage", "BeginOfSeaPassage"
ALL_FAST_EVENT, UNBERTH_EVENT = "Arrival", "Departure"
IN_PORT_NOONS = ("NoonPort", "NoonRiver", "NoonStoppage")


class CallPortCache:
    """Ports decided per port call, keyed by the Arrival report's EventId."""

    def __init__(self, vessel_key: str | None = None, persist: bool = False,
                 state_dir: Path | None = None):
        self.path = (Path(state_dir or STATE_DIR) / f"{vessel_key}.port_calls.json"
                     if vessel_key else None)
        self.persist = bool(persist and self.path)
        self.max_nm = MAX_DISTANCE_NM
        self.decisions: PortDecisions | None = None   # attached by the pipeline
        self.calls: dict[str, dict] = {}
        # calls no master port could be found for, this run only (never persisted):
        # what must be added to the master — see unresolved_entry
        self.unresolved: dict[str, dict] = {}
        if self.path and self.path.exists():
            try:
                self.calls = json.loads(self.path.read_text(encoding="utf-8")) or {}
            except (json.JSONDecodeError, OSError):
                self.calls = {}

    def get(self, key: str) -> dict | None:
        return self.calls.get(key)

    def lock(self, key: str, port: str, form: str) -> None:
        """Record the port a form of call `key` was SENT with — from then on every
        form of the call carries it (step 0). The first send wins."""
        entry = dict(self.calls.get(key) or {})
        if entry.get("sent"):
            return
        entry.setdefault("from", "name/code match")
        entry.update(port=port, sent=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     sent_form=form)
        self.put(key, entry)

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


class PortDecisions:
    """The analyst's accept / reject for finished calls with no master port within
    the limit, keyed like the call cache (the Arrival report's EventId). Lives in
    config/port_decisions/<vessel>.json, not state/, so it survives a state reset.
    Written by `ports --apply-review` from the port_review CSV (portcheck); the runs
    only read it. Plain JSON, safe to edit by hand: "decision" is "accept" (the call
    is sent with "port") or "reject" (the call stays held)."""

    def __init__(self, vessel_key: str, decisions_dir: Path | None = None):
        self.vessel_key = vessel_key
        self.path = Path(decisions_dir or DECISIONS_DIR) / f"{vessel_key}.json"
        self.entries: dict[str, dict] = {}
        if self.path.exists():
            try:
                self.entries = json.loads(self.path.read_text(encoding="utf-8")) or {}
            except (json.JSONDecodeError, OSError):
                self.entries = {}

    def get(self, key: str) -> dict | None:
        return self.entries.get(key)

    def set(self, key: str, entry: dict) -> None:
        self.entries[key] = entry

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(self.path) + ".tmp")
        tmp.write_text(json.dumps(self.entries, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)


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


def _key(call: list[dict]) -> str:
    return str(call[0].get("EventId") or call[0].get("Id"))


def call_key(row: dict, rows: list[dict]) -> str | None:
    """The cache key of the port call `row` belongs to, or None outside a call."""
    call = find_call(row, rows)
    return _key(call) if call else None


def sent_port(row: dict, rows: list[dict], cache: CallPortCache) -> str | None:
    """Step 0: the port a form of this row's call was already sent with."""
    key = call_key(row, rows)
    hit = cache.get(key) if key else None
    return hit["port"] if hit and hit.get("sent") else None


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
            if r.get("EventType") in IN_PORT_NOONS and _etype(r) != ALL_FAST_EVENT and _position(r)]
    finished = call[-1].get("EventType") == DEPARTURE_REPORT
    unberth = [r for r in call if _etype(r) == UNBERTH_EVENT and _position(r)]
    if finished and unberth:
        out.append(("unberthing event", unberth[-1]))
    return out


def _time(r: dict) -> str:
    return str(r.get("UniversalTimeCoordinated") or r.get("LocalTime") or "")[:16]


def unresolved_entry(call: list[dict], resolver, code: str = "", name: str = "") -> dict:
    """What the master needs for a call no master port is within reach of: the
    reported port, and the position the fallback tries FIRST (all-fast, else the
    first in-port noon, else unberthing) — a master port within MAX_DISTANCE_NM of
    it resolves the call. `spread_nm` = how far the call's other candidate
    positions lie from it (a drifting stoppage: no single position covers it)."""
    pos = [_position(r) for _, r in _candidates(call)]
    ref = pos[0] if pos else None
    return {
        "code": (code or "").strip().upper(), "name": (name or "").strip().upper(),
        "arrival": _time(call[0]),
        "departure": _time(call[-1]) if call[-1].get("EventType") == DEPARTURE_REPORT else "",
        "position": ref,
        "position_from": _candidates(call)[0][0] if pos else "",
        "spread_nm": round(max(distance_nm(*ref, *p) for p in pos), 1) if ref else None,
        "nearest": [(n, round(d, 1)) for n, d in resolver.closest(*ref)] if ref else [],
        "held": [],
    }


def resolve_by_position(row: dict, rows: list[dict], resolver, cache: CallPortCache,
                        why: str, max_nm: float | None = None,
                        code: str = "", name: str = "") -> tuple[str | None, str]:
    """(MASTER NAME, "") from the call's cached/decided port, or (None, hold reason).
    `why` is the name/code match failure, kept in the hold reason; `code` / `name`
    are the reported port, recorded in cache.unresolved when nothing resolves.
    `max_nm` defaults to the cache's limit (settings ports.max_distance_nm)."""
    max_nm = max_nm or cache.max_nm
    call = find_call(row, rows)
    if not call:
        return None, why
    key = _key(call)
    hit = cache.get(key)
    if hit:
        return hit["port"], ""
    if not resolver.positions:
        return None, f"{why} (ports master cache has no positions - run ports --refresh)"
    closest: float | None = None
    for label, r in _candidates(call):
        port, dist = resolver.nearest(*_position(r), max_nm)
        if port:
            cache.put(key, {
                "port": port, "distance_nm": round(dist, 2), "from": label,
                "event_id": str(r.get("EventId") or r.get("Id")),
                "at": str(r.get("UniversalTimeCoordinated") or r.get("LocalTime")),
                "arrival": str(call[0].get("UniversalTimeCoordinated") or call[0].get("LocalTime")),
                "source_port": why,
                "decided": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            })
            return port, ""
        if dist is not None and (closest is None or dist < closest):
            closest = dist
    finished = call[-1].get("EventType") == DEPARTURE_REPORT
    dec = cache.decisions.get(key) if cache.decisions and finished else None
    if dec and dec.get("decision") == "accept" and dec.get("port"):
        cache.put(key, {
            "port": dec["port"], "distance_nm": dec.get("distance_nm"),
            "from": "accepted in the port review", "source_port": why,
            "decided": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        return dec["port"], ""
    if dec:
        why = (f"{why}; nearest master port {dec.get('port') or '-'} was rejected in the port "
               f"review (config/port_decisions/{cache.decisions.vessel_key}.json)")
    if key not in cache.unresolved:
        cache.unresolved[key] = unresolved_entry(call, resolver, code, name)
    entry = cache.unresolved[key]
    form = f"{row.get('EventType')} {str(row.get('LocalTime'))[:16]}"
    if form not in entry["held"]:
        entry["held"].append(form)
    near =f"; closest master port {closest:.1f} nm" if closest is not None else ""
    if call[-1].get("EventType") == DEPARTURE_REPORT:
        return None, (f"{why}; no master port within {max_nm:g} nm of the call's all-fast, "
                      f"in-port noon or unberthing positions{near}")
    return None, (f"{why}; no master port within {max_nm:g} nm of the call's positions yet{near} "
                  f"- waiting for the all-fast event / next in-port noon")


BUNKER_KEY = "bunker:"


def bunker_key(bdn_time: str) -> str:
    """Review / decision key of one bunkering (its fuels.BdnDateTime, the same key
    as state.sent_bunkers), next to the port calls' Arrival EventIds."""
    return f"{BUNKER_KEY}{bdn_time}"


def resolve_bunkering(key: str, places: list[tuple[str, dict | None]], resolver,
                      cache: CallPortCache, why: str, *, at: str, form: str,
                      code: str = "", name: str = "",
                      max_nm: float | None = None) -> tuple[str | None, str]:
    """Port of a bunker report whose BDN location is not in the master by code /
    name: (MASTER NAME, "") or (None, hold reason). A bunkering is its own review
    item (keyed `key`, see bunker_key), not part of a port call: it happens at one
    place (often an STS / anchorage spot), and the call's carried-forward port can
    be stale (EAGLE HANOVER's Walvis Bay STS sits in a call reported as AUBNE).

      a. the closest master port within MAX_DISTANCE_NM of the bunkering's
         position: the first of `places` ((label, row) in order, e.g. the BDN
         location, then the Bunkering event) that has one;
      b. else the analyst's decision from the port review: accept -> its port;
         reject -> HELD;
      c. else HELD, recorded in cache.unresolved -> ports_to_add / port_review CSVs
         (arrival = departure = the bunkering time, so it is listed for review)."""
    max_nm = max_nm or cache.max_nm
    label, pos = next(((lb, _position(r)) for lb, r in places if r and _position(r)), ("", None))
    closest: float | None = None
    if pos and resolver.positions:
        port, closest = resolver.nearest(*pos, max_nm)
        if port:
            return port, ""
    dec = cache.decisions.get(key) if cache.decisions else None
    if dec and dec.get("decision") == "accept" and dec.get("port"):
        return dec["port"], ""
    if dec:
        why = (f"{why}; nearest master port {dec.get('port') or '-'} was rejected in the port "
               f"review (config/port_decisions/{cache.decisions.vessel_key}.json)")
    if key not in cache.unresolved:
        cache.unresolved[key] = {
            "code": (code or "").strip().upper(), "name": (name or "").strip().upper(),
            "arrival": at, "departure": at, "position": pos, "position_from": label,
            "spread_nm": 0.0 if pos else None,
            "nearest": [(n, round(d, 1)) for n, d in resolver.closest(*pos)] if pos else [],
            "held": [],
        }
    if form not in cache.unresolved[key]["held"]:
        cache.unresolved[key]["held"].append(form)
    if not pos:
        return None, f"{why}; no bunkering position in the data - accept a port in the port review"
    if not resolver.positions:
        return None, f"{why} (ports master cache has no positions - run ports --refresh)"
    return None, (f"{why}; no master port within {max_nm:g} nm of the bunkering position "
                  f"(closest {closest:.1f} nm)")


def seed_locks(rows: list[dict], sent_ids: set[str], form_port, cache: CallPortCache) -> list[dict]:
    """One-off: lock the calls whose forms were sent before locks existed. For
    each call in `rows` (time-sorted) without a lock that still has an UNSENT
    report (a fully sent call has nothing left to lock), the port of its EARLIEST
    sent form, read by `form_port(row)` (the sent form's JSON; None when not on
    disk), becomes the lock. Returns one line per call looked at."""
    out = []
    for r in rows:
        if r.get("EventType") != ARRIVAL_REPORT:
            continue
        call = find_call(r, rows)
        key = _key(call)
        if (cache.get(key) or {}).get("sent"):
            continue
        reports = [x for x in call if is_report(x.get("EventType", ""))]
        if all(str(x.get("Id")) in sent_ids for x in reports):
            continue
        sent = [(x, form_port(x)) for x in reports if str(x.get("Id")) in sent_ids]
        ports = [(x, p) for x, p in sent if p]
        line = {"call": key, "arrival": _time(call[0]), "sent_forms": len(sent),
                "unsent": [f"{x.get('EventType')} {str(x.get('LocalTime'))[:16]}" for x in reports
                           if str(x.get("Id")) not in sent_ids],
                "ports": sorted({p for _, p in ports}), "port": None}
        if ports:
            x, port = ports[0]
            cache.lock(key, port, f"{x.get('EventType')} {str(x.get('LocalTime'))[:16]}")
            line["port"] = port
        if sent:
            out.append(line)
    return out
