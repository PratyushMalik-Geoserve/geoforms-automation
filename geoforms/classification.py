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
    "StoppageDeparture":       ("Idle in Port",                     "event"),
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
