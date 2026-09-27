"""Missing-noon promotion: a day with no noon whose 12:00 slot holds an EVENT gets
that event promoted to the day's noon, while it still acts as the event for the
segments either side of it (EAGLE PAULINIA 12 Sep / EAGLE HALIFAX 13 Sep)."""
import copy

from geoforms import classification as C
from geoforms.aggregate import CargoOp, aggregate_report
from geoforms.completeness import _cargo_op_complete, sort_timeline
from geoforms.transforms import _parse_dt


def _row(et, lt, rid, dur_h=1.0, rob=500000):
    return {"Id": rid, "EventType": et, "SortNumber": "1",
            "LocalTime": f"{lt}:00+00:00", "UniversalTimeCoordinated": f"{lt}:00+00:00",
            "DurationSinceLastReport": str(dur_h * 3600),
            "TotalHfoRob": str(rob), "TotalMdoMgoRob": "380000",
            "Latitude": "-0.40", "Longitude": "-0.77", "DistanceOverGround": "0"}


# Paulinia: berth noon 11th -> Departure 08:54 -> StoppageArrival 12:00 (no noon on
# the 12th) -> NoonStoppage 13th.
PAULINIA = [
    _row("EndOfSeaPassage", "2026-09-10 11:00", "0"),
    _row("NoonPort", "2026-09-11 12:00", "1"),
    _row("Departure", "2026-09-12 08:54", "2"),
    _row("StoppageArrival", "2026-09-12 12:00", "3"),
    _row("NoonStoppage", "2026-09-13 12:00", "4"),
]

# Halifax: berth noon 12th -> Departure at 12:00 on the 13th (no noon) -> BOSP 14:42.
HALIFAX = [
    _row("Arrival", "2026-09-11 16:24", "0"),
    _row("NoonPort", "2026-09-12 12:00", "1", dur_h=19.6),
    _row("Departure", "2026-09-13 12:00", "2", dur_h=24),
    _row("BeginOfSeaPassage", "2026-09-13 14:42", "3", dur_h=2.7),
]


def _promoted(rows):
    rows = copy.deepcopy(rows)
    C.promote_missing_noons(rows)
    return rows


def test_stoppage_arrival_at_noon_becomes_the_noon():
    rows = _promoted(PAULINIA)
    r = rows[3]
    assert r["EventType"] == "NoonStoppage" and C.source_type(r) == "StoppageArrival"
    assert C.is_report(r["EventType"]) and C.location_for(r["EventType"]) == "In Port"
    assert all(C.ORIGINAL_EVENT_TYPE not in x for i, x in enumerate(rows) if i != 3)


def test_paulinia_windows_are_one_day_each():
    rows = _promoted(PAULINIA)
    ops = [CargoOp("Discharging", _parse_dt("2026-09-11 12:00:00+00:00"),
                   _parse_dt("2026-09-11 20:54:00+00:00"))]
    noon12 = aggregate_report(rows[3], rows, cargo_ops=ops)
    assert [e.name for e in noon12.events] == ["Discharging", "Idle In Port", "Shifting to Anchorage"]
    noon13 = aggregate_report(rows[4], rows, cargo_ops=ops)
    assert [e.name for e in noon13.events] == ["Idle In Port"]
    assert noon13.coverage_start == _parse_dt("2026-09-12 12:00:00+00:00")


def test_departure_at_noon_is_noon_and_still_starts_the_shift_to_sea():
    rows = _promoted(HALIFAX)
    assert rows[2]["EventType"] == "NoonPort" and C.source_type(rows[2]) == "Departure"
    dep = aggregate_report(rows[3], rows)
    assert [e.name for e in dep.events] == ["Shifting from Last Berth to Sea"]
    assert dep.coverage_start == _parse_dt("2026-09-13 12:00:00+00:00")


def test_promoted_departure_still_closes_the_berth_call():
    rows = _promoted(HALIFAX)
    # the berth call (Arrival 11th) is closed by the 12:00 Departure, now a noon
    ok, reason = _cargo_op_complete(rows[1], sort_timeline(rows))
    assert ok, reason


def test_not_promoted_when_the_day_has_a_noon():
    rows = copy.deepcopy(HALIFAX) + [_row("NoonPort", "2026-09-13 12:00", "9")]
    C.promote_missing_noons(rows)
    assert rows[2]["EventType"] == "Departure"


def test_not_promoted_when_a_passage_report_is_at_noon():
    rows = [_row("NoonSea", "2026-09-11 12:00", "1"),
            _row("Departure", "2026-09-12 12:00", "2"),
            _row("BeginOfSeaPassage", "2026-09-12 12:00", "3")]
    C.promote_missing_noons(rows)
    assert [r["EventType"] for r in rows] == ["NoonSea", "Departure", "BeginOfSeaPassage"]


def test_ignored_types_and_off_noon_events_are_never_promoted():
    rows = [_row("NoonSea", "2026-09-11 12:00", "1"),
            _row("EnginePerformanceStatus", "2026-09-12 12:00", "2"),
            _row("Departure", "2026-09-13 12:30", "3")]
    C.promote_missing_noons(rows)
    assert [r["EventType"] for r in rows] == ["NoonSea", "EnginePerformanceStatus", "Departure"]


def test_non_port_event_takes_location_from_context():
    rows = [_row("BeginOfSeaPassage", "2026-09-11 06:00", "1"),
            _row("EndFuelChangeOver", "2026-09-12 12:00", "2")]
    C.promote_missing_noons(rows)
    assert rows[1]["EventType"] == "NoonSea"


def test_promotion_is_idempotent():
    rows = _promoted(HALIFAX)
    C.promote_missing_noons(rows)
    assert rows[2]["EventType"] == "NoonPort" and rows[2][C.ORIGINAL_EVENT_TYPE] == "Departure"
