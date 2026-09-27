"""How a logabstractentries EventType maps to the Geoforms world (user point 1).

Three kinds:
  * report  -> triggers a Geoforms report (Noon / Arrival / Departure). Emails.
  * event   -> a MISC-client event that becomes PART of a report (prorated in).
  * ignore  -> not used at all.

Bunker is a report too, but it is driven by the fuels/BDN extract
(silver_slog_fuels.BdnDateTime), not by a logabstractentries EventType — the
'Bunkering' EventType here is ignored (user point 4).
"""
from __future__ import annotations

# EventType -> (Geoforms name, kind)
CLASSIFICATION: dict[str, tuple[str | None, str]] = {
    "Departure":               ("Shifting from Last Berth to Sea", "event"),
    "BeginOfSeaPassage":       ("Departure",                        "report"),
    "NoonSea":                 ("Noon At Sea",                      "report"),
    "EndOfSeaPassage":         ("Arrival",                          "report"),
    "StoppageArrival":         ("Shifting to Anchorage",            "event"),
    "StoppageDeparture":       ("Idle In Port",                     "event"),
    "Arrival":                 ("Shifting to Berth",                "event"),
    "NoonPort":                ("Noon In Port",                     "report"),
    "NoonRiver":               ("Noon In Port",                     "report"),
    "NoonStoppage":            ("Noon In Port",                     "report"),
    "BeginFuelChangeOver":     ("Fuel changeover",                  "event"),
    "EndFuelChangeOver":       ("Fuel changeover",                  "event"),
    "EnginePerformanceStatus": (None,                               "ignore"),
    "Maintenance":             (None,                               "ignore"),
    "FuelQuality":             (None,                               "ignore"),
    "Bunkering":               (None,                               "ignore"),
}

# report EventType -> pipeline report key
REPORT_KEY: dict[str, str] = {
    "NoonSea": "noon", "NoonPort": "noon", "NoonRiver": "noon", "NoonStoppage": "noon",
    "EndOfSeaPassage": "arrival",
    "BeginOfSeaPassage": "departure",
}

# report key -> the EventTypes that trigger it
REPORT_EVENT_TYPES: dict[str, list[str]] = {}
for _et, _rk in REPORT_KEY.items():
    REPORT_EVENT_TYPES.setdefault(_rk, []).append(_et)

# report EventType -> Location value (point 5); reports without an entry -> blank
LOCATION: dict[str, str] = {
    "NoonSea": "At Sea", "NoonPort": "In Port", "NoonRiver": "In Port", "NoonStoppage": "In Port",
}


# --- Missing-noon promotion ------------------------------------------------- #
# Every vessel must have a noon report at 12:00 local every day. When the crew log
# an EVENT at exactly 12:00 instead (e.g. a berth Departure or a StoppageArrival)
# and file no noon that day, that 12:00 event row is promoted to the day's noon:
# its EventType becomes a Noon* type (so it is a report everywhere) and the
# original type is kept in ORIGINAL_EVENT_TYPE so it still acts as an EVENT for
# segment labelling, changeover pairing and the berth-call (cargo-op) check.
# Not promoted: days that already have a noon, days whose 12:00 slot is an
# arrival/departure REPORT (Begin/EndOfSeaPassage — that report stands in for the
# noon), and ignored types (no report can be built from them).
ORIGINAL_EVENT_TYPE = "OriginalEventType"
NOON_TYPES = ("NoonSea", "NoonPort", "NoonRiver", "NoonStoppage")
_PORT_EVENTS = ("Departure", "Arrival", "StoppageArrival", "StoppageDeparture")


def source_type(row: dict) -> str:
    """The row's type as logged by the vessel (before any noon promotion)."""
    return str(row.get(ORIGINAL_EVENT_TYPE) or row.get("EventType") or "")


def _noon_type_for(row: dict, earlier: list[dict]) -> str:
    et = str(row.get("EventType", ""))
    if et == "StoppageArrival":
        return "NoonStoppage"                       # at anchorage
    if et in _PORT_EVENTS:
        return "NoonPort"                           # berth / harbour movement
    # anything else (e.g. a fuel changeover): at sea or in port from the most
    # recent noon / passage report before it
    for r in reversed(earlier):
        t = str(r.get("EventType", ""))
        if t in ("NoonSea", "BeginOfSeaPassage"):
            return "NoonSea"
        if t == "EndOfSeaPassage":
            return "NoonPort"
        if t in NOON_TYPES:
            return t
    return "NoonSea"


def promote_missing_noons(rows: list[dict]) -> list[dict]:
    """Promote, IN PLACE, the 12:00 local event row of each day that has no noon
    report (see the block comment above). Returns the promoted rows."""
    ordered = sorted(rows, key=lambda r: (str(r.get("LocalTime", "")), str(r.get("SortNumber", ""))))
    by_day: dict[str, list[dict]] = {}
    for r in ordered:
        by_day.setdefault(str(r.get("LocalTime", ""))[:10], []).append(r)
    promoted: list[dict] = []
    for day, day_rows in by_day.items():
        if any(source_type(r) in NOON_TYPES for r in day_rows):
            continue
        at_noon = [r for r in day_rows if str(r.get("LocalTime", ""))[11:16] == "12:00"]
        if not at_noon or any(is_report(source_type(r)) for r in at_noon):
            continue
        cands = [r for r in at_noon if is_event(source_type(r))]
        if not cands:
            continue
        # a port movement (the event that actually replaced the noon) wins over
        # incidental events logged at the same minute
        pick = next((r for r in cands if source_type(r) in _PORT_EVENTS), cands[0])
        if ORIGINAL_EVENT_TYPE not in pick:
            idx = ordered.index(pick)
            pick[ORIGINAL_EVENT_TYPE] = pick.get("EventType")
            pick["EventType"] = _noon_type_for(pick, ordered[:idx])
        promoted.append(pick)
    return promoted


def kind_of(event_type: str) -> str:
    """'report' | 'event' | 'ignore' | 'unknown'."""
    entry = CLASSIFICATION.get(str(event_type))
    return entry[1] if entry else "unknown"


def is_report(event_type: str) -> bool:
    return kind_of(event_type) == "report"


def is_event(event_type: str) -> bool:
    return kind_of(event_type) == "event"


def report_key(event_type: str) -> str | None:
    return REPORT_KEY.get(str(event_type))


def geoforms_name(event_type: str) -> str | None:
    entry = CLASSIFICATION.get(str(event_type))
    return entry[0] if entry else None


def location_for(event_type: str) -> str:
    return LOCATION.get(str(event_type), "")


# --- Cargo operations (user point 2) -------------------------------------- #
# CommenceCargoOps / CompletionCargoOps mark a Loading or Discharging event.
# AeConsumptionUsedFor tells which ('Discharging' / 'Loading'); TotalCargoWeight
# going to zero also indicates a completed discharge.
def cargo_op_name(ae_used_for: str | None, total_cargo_weight: float | None = None) -> str | None:
    s = (ae_used_for or "").strip().lower()
    if "discharg" in s:
        return "Discharging"
    if "load" in s:
        return "Loading"
    if total_cargo_weight is not None:
        try:
            return "Discharging" if float(total_cargo_weight) == 0 else "Loading"
        except (TypeError, ValueError):
            return None
    return None
