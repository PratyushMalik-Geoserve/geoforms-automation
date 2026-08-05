"""Complete-or-hold: a report is complete only when the timeline back to the
previous report is contiguous (no missing predecessor/events)."""
from geoforms.completeness import report_completeness, sort_timeline


def _row(et, lt, dur_h, rid):
    return {"Id": rid, "EventType": et, "LocalTime": lt, "SortNumber": "1",
            "DurationSinceLastReport": str(dur_h * 3600)}


# NoonPort(prev) 12:00 -> event 17:54 -> NoonPort(this) next 12:00, all contiguous.
FULL = [
    _row("NoonPort", "2025-12-01 12:00:00", 24, "1"),
    _row("StoppageArrival", "2025-12-01 17:54:00", 5.9, "2"),
    _row("NoonPort", "2025-12-02 12:00:00", 18.1, "3"),
]


def test_complete_when_contiguous():
    tl = sort_timeline(FULL)
    ok, _ = report_completeness(FULL[-1], tl)
    assert ok


def test_incomplete_when_event_missing():
    # drop the 17:54 event; the noon's 18.1h duration no longer matches the
    # 24h gap back to the previous noon -> a row is missing.
    tl = sort_timeline([FULL[0], FULL[2]])
    ok, reason = report_completeness(FULL[2], tl)
    assert not ok
    assert "missing" in reason


def test_incomplete_when_predecessor_report_missing():
    # Only this report present, but its DurationSinceLastReport says a predecessor
    # existed 18.1h earlier. Even though it's the sole row (window start), it must
    # be HELD — its predecessor simply hasn't arrived (cold-start / backfill hole).
    tl = sort_timeline([FULL[2]])
    ok, reason = report_completeness(FULL[2], tl)
    assert not ok and "not arrived" in reason
    # With the previous noon present-but-far it must also be flagged:
    tl2 = sort_timeline([_row("NoonPort", "2025-11-20 12:00:00", 24, "9"), FULL[2]])
    ok2, reason2 = report_completeness(FULL[2], tl2)
    assert not ok2 and "missing" in reason2


def test_held_until_cargo_op_closes():
    # Vessel berths (Arrival) then a noon while still alongside: its Loading/
    # Discharging can't be known until the closing Departure is reported -> hold.
    rows = [
        _row("EndOfSeaPassage", "2025-12-01 16:00:00", 24, "1"),
        _row("Arrival",         "2025-12-01 20:00:00", 4,  "2"),
        _row("NoonPort",        "2025-12-02 12:00:00", 16, "3"),
    ]
    ok, reason = report_completeness(rows[-1], sort_timeline(rows))
    assert not ok and "cargo op" in reason
    # once the berth call closes (Departure reported), the report is complete.
    closed = rows + [_row("Departure", "2025-12-02 18:00:00", 6, "4")]
    ok2, _ = report_completeness(rows[-1], sort_timeline(closed))
    assert ok2


def test_genuine_first_report_is_complete():
    # A true first-ever report has no predecessor -> null/zero DurationSinceLastReport.
    # It is allowed through (nothing to wait for) even as the sole row.
    first = _row("NoonPort", "2025-12-01 12:00:00", 0, "1")
    first["DurationSinceLastReport"] = ""      # no predecessor recorded
    ok, _ = report_completeness(first, sort_timeline([first]))
    assert ok
