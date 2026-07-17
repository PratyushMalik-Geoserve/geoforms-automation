"""Pick the one source row that becomes a report for a given day.

For Noon/Arrival/Departure the source is silver_slog_logabstractentries, filtered
by ShipId, the mapping's event_types, and the LOCAL date of the entry. For
Bunker the source is silver_slog_fuels and the match is on the BDN date.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from .config import Settings, VesselConfig
from .datastore import Datastore
from .mapping import ReportMapping


@dataclass
class SelectionResult:
    row: dict[str, Any] | None
    candidates: int
    reason: str


def resolve_target_date(arg: str | None, settings: Settings) -> date:
    """--date value ('YYYY-MM-DD' | 'today' | 'yesterday') or the settings default."""
    val = (arg or settings.selection.get("default_date", "yesterday")).strip().lower()
    if val == "today":
        return date.today()
    if val == "yesterday":
        return date.today() - timedelta(days=1)
    return date.fromisoformat(val)


def _parse_date(value: Any) -> date | None:
    if value is None:
        return None
    txt = str(value).strip()
    if not txt:
        return None
    # date is the first 10 chars of an ISO-ish timestamp
    head = txt[:10]
    try:
        return date.fromisoformat(head)
    except ValueError:
        try:
            return datetime.fromisoformat(txt.replace(" ", "T")).date()
        except ValueError:
            return None


def _sort_key(row: dict, time_col: str):
    dt = row.get(time_col)
    try:
        return datetime.fromisoformat(str(dt).replace(" ", "T"))
    except (ValueError, TypeError):
        # fall back to SortNumber
        try:
            return datetime.min.replace() and float(row.get("SortNumber", 0))
        except (ValueError, TypeError):
            return 0


def select_report_row(
    store: Datastore,
    mapping: ReportMapping,
    vessel: VesselConfig,
    settings: Settings,
    target: date,
) -> SelectionResult:
    table = mapping.source_table
    if not store.has(table):
        return SelectionResult(None, 0, f"source table '{table}' not present in data/")

    rows = store.rows(table)
    time_local = settings.selection.get("time_column_local", "LocalTime")
    # Bunker uses a different date column.
    date_col = time_local if any(time_local in r for r in rows[:1]) else None
    if date_col is None:
        for cand in ("LocalTime", "BdnDateTime", "UniversalTimeCoordinated"):
            if rows and cand in rows[0]:
                date_col = cand
                break

    # 1. ShipId
    def same_ship(r):
        v = r.get("ShipId")
        try:
            return int(float(v)) == int(vessel.ship_id)
        except (TypeError, ValueError):
            return True  # no ShipId column -> don't exclude

    cands = [r for r in rows if same_ship(r)]

    # 2. event type
    if mapping.event_types:
        et = set(mapping.event_types)
        cands = [r for r in cands if str(r.get("EventType", "")) in et]

    # 3. same local date
    if date_col:
        cands = [r for r in cands if _parse_date(r.get(date_col)) == target]

    if not cands:
        et = f" of type {mapping.event_types}" if mapping.event_types else ""
        return SelectionResult(None, 0, f"no {mapping.report} entry{et} for {target.isoformat()}")

    # 4. prefer Complete over Warning/Draft
    complete = [r for r in cands if str(r.get("EventReportStatus", "")).lower() == "complete"]
    pool = complete or cands

    # 5. latest / earliest
    prefer = settings.selection.get("prefer", "latest")
    pool.sort(key=lambda r: _sort_key(r, date_col or "LocalTime"))
    chosen = pool[-1] if prefer == "latest" else pool[0]

    return SelectionResult(
        chosen, len(cands),
        f"selected 1 of {len(cands)} {mapping.report} candidate(s) for {target.isoformat()}"
        f" (EventType={chosen.get('EventType','-')}, status={chosen.get('EventReportStatus','-')})",
    )
