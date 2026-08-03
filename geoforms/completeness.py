"""Decide whether a report's coverage window is COMPLETE — i.e. its predecessor
report and every event in between have actually arrived.

Why this is needed: the source stamps a whole submission batch with one
`ReportingTime`, and batches arrive out of order by event date (an event for
July-10 can be submitted July-27, after July-17's events are already in). So at
the moment a report's `ReportingTime` is first seen, its predecessor and/or some
of its window events may still be missing. Sending then — with "send once" — would
permanently drop those events.

The signal: every row carries `DurationSinceLastReport` = the true gap to its
immediately-preceding row in the timeline. Sorting the fetched rows by LocalTime,
if `gap_to_previous_row > DurationSinceLastReport` for any row, a row between them
hasn't arrived yet. Verified against real data: a fully-settled timeline shows
zero such gaps; a mid-backfill snapshot correctly flags the hole.
"""
from __future__ import annotations

from datetime import datetime

from . import classification as C
from .transforms import _parse_dt

TOLERANCE_S = 1800   # 30 min: ignore sub-event rounding


def _dt(row: dict) -> datetime | None:
    return _parse_dt(row.get("LocalTime"))


def _dur(row: dict) -> float | None:
    v = row.get("DurationSinceLastReport")
    try:
        return None if v in (None, "", "None") else float(v)
    except (TypeError, ValueError):
        return None


def sort_timeline(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: (str(r.get("LocalTime", "")), str(r.get("SortNumber", ""))))


def report_completeness(report_row: dict, timeline: list[dict],
                        tolerance_s: int = TOLERANCE_S) -> tuple[bool, str]:
    """`timeline` = ALL fetched logabstract rows (any EventType, incl. the state
    snapshot) sorted by LocalTime. Returns (complete, reason).

    Walks the chain BACKWARD from the report using each row's DurationSinceLastReport
    (the true gap to its immediate predecessor). At every step the immediate
    predecessor must actually be present (gap == duration). This catches a missing
    predecessor REPORT as well as a missing event — a gap means the row that
    should sit there hasn't arrived yet. The walk stops when it reaches the
    previous report (window complete) or the start of the fetched data with no
    gaps (predecessor simply older than the window)."""
    rid, rlt = str(report_row.get("Id")), str(report_row.get("LocalTime"))
    try:
        idx = next(i for i, r in enumerate(timeline)
                   if str(r.get("Id")) == rid and str(r.get("LocalTime")) == rlt)
    except StopIteration:
        return (False, "report row not found in the timeline")

    k = idx
    steps = 0
    while k > 0:
        cur, prev = timeline[k], timeline[k - 1]
        a, b, dur = _dt(prev), _dt(cur), _dur(cur)
        if a is None or b is None or dur is None:
            k -= 1
            continue
        gap = (b - a).total_seconds()
        if gap - dur > tolerance_s:
            return (False,
                    f"~{(gap - dur) / 3600:.1f}h missing before "
                    f"{cur.get('EventType')} @ {str(cur.get('LocalTime'))[:16]} "
                    f"(a predecessor report/event has not arrived)")
        if C.is_report(prev.get("EventType", "")):
            return (True, "")            # reached the previous report — window intact
        k -= 1
        steps += 1
        if steps > 2000:
            break
    # reached the start of the fetched window with no gaps: the predecessor is
    # simply older than the window; the window's own events are all present.
    return (True, "reached start of fetched window (no gaps)")
