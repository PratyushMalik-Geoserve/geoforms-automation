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


def _utc(row: dict) -> datetime | None:
    """Real (UTC) instant of a row. DurationSinceLastReport is measured against
    this, so gaps must be too. Falls back to LocalTime if UTC is absent."""
    return _parse_dt(row.get("UniversalTimeCoordinated")) or _parse_dt(row.get("LocalTime"))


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

    A report is complete only when BOTH hold:
      1. its predecessor chain is contiguous (no missing predecessor report/event);
      2. every cargo operation overlapping its window has been reported — a cargo op
         is only reported on its closing Departure event, so an open berth call means
         the Loading/Discharging events aren't final yet.
    Either failing -> hold (never send incomplete, since 'send once' would drop the
    late events)."""
    ok, reason = _timeline_contiguous(report_row, timeline, tolerance_s)
    if not ok:
        return ok, reason
    return _cargo_op_complete(report_row, timeline)


def _cargo_op_complete(report_row: dict, timeline: list[dict]) -> tuple[bool, str]:
    """A berth call's cargo operation (Loading/Discharging) is reported only on the
    closing Departure event that carries its commence/completion. So if the most
    recent berth Arrival at/before this report has no Departure after it anywhere in
    the timeline, the op is still open -> the report's cargo events would be missing
    or mis-typed -> hold until that Departure arrives."""
    rt = _dt(report_row)
    if rt is None:
        return (True, "")
    last_arrival = None
    for r in timeline:
        t = _dt(r)
        if t is not None and t <= rt and r.get("EventType") == "Arrival":
            if last_arrival is None or t > last_arrival:
                last_arrival = t
    if last_arrival is None:
        return (True, "")                     # not on a berth call
    for r in timeline:
        t = _dt(r)
        if t is not None and t > last_arrival and r.get("EventType") == "Departure":
            return (True, "")                 # the call closed -> cargo op reported
    return (False,
            f"cargo op for the berth call since {last_arrival:%Y-%m-%d %H:%M} is not "
            f"yet reported (its closing Departure hasn't arrived)")


def _timeline_contiguous(report_row: dict, timeline: list[dict],
                         tolerance_s: int = TOLERANCE_S) -> tuple[bool, str]:
    """Walks the chain BACKWARD from the report using each row's DurationSinceLastReport
    (the true gap to its immediate predecessor). At every step the immediate
    predecessor must actually be present (gap == duration). This catches a missing
    predecessor REPORT as well as a missing event — a gap means the row that
    should sit there hasn't arrived yet. The walk stops when it reaches the
    previous report (window complete) or the start of the fetched data with no
    gaps (predecessor simply older than the window).

    Gaps are measured in UTC (UniversalTimeCoordinated), because
    DurationSinceLastReport is real elapsed time. A vessel on an ocean passage
    advances/retards its clock as it crosses longitudes, and the source can even
    stamp adjacent rows with different offsets, so a LocalTime gap disagrees with
    the duration on every offset change and would spuriously read as a missing
    row. Ordering is by UTC for the same reason."""
    timeline = sorted(timeline, key=lambda r: (
        str(r.get("UniversalTimeCoordinated") or r.get("LocalTime") or ""),
        str(r.get("SortNumber", ""))))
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
        a, b, dur = _utc(prev), _utc(cur), _dur(cur)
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
    # Reached the earliest fetched row (k == 0) without hitting a preceding
    # report. If that earliest row still has an unsatisfied predecessor — a
    # positive DurationSinceLastReport with nothing before it — the report's
    # window is anchored to a predecessor that HASN'T ARRIVED yet, so hold. This
    # closes the cold-start / backfill hole where the first row seen looks like a
    # genesis report but its real predecessor (and the in-window events) land in
    # a later batch (e.g. a departure whose "shifting to sea" event and previous
    # noon are submitted days later — sending early would drop that event's
    # consumption forever). In steady state the pipeline seeds the timeline with
    # the last SENT report (state snapshot), so the walk stops at that report
    # above and never reaches here; a genuine first-ever report has a null/zero
    # DurationSinceLastReport and is allowed through.
    earliest = timeline[0]
    dur0 = _dur(earliest)
    if dur0 is not None and dur0 > tolerance_s:
        return (False,
                f"predecessor before {earliest.get('EventType')} @ "
                f"{str(earliest.get('LocalTime'))[:16]} has not arrived "
                f"(no earlier report anchors the window start)")
    return (True, "reached start of fetched window (no gaps)")
