"""Proration engine: synthetic report+events, verifying the point-10 model."""
from geoforms.aggregate import aggregate_report


def _row(et, lt, utc, hfo_rob, me=0.0, ae=0.0, rid="0"):
    return {
        "Id": rid, "EventType": et, "SortNumber": "1",
        "LocalTime": lt, "UniversalTimeCoordinated": utc,
        "TotalHfoRob": str(hfo_rob), "TotalMdoMgoRob": "380637",
        "MeVlsHfoConsumptionMass": str(me), "AeVlsHfoConsumptionMass": str(ae),
        "Latitude": "-0.404", "Longitude": "-0.775", "DistanceOverGround": "1852",
    }


# prev report at 17:00, one event at 17:54, this report at 12:00 next day (19 h).
ROWS = [
    _row("EndOfSeaPassage", "2025-12-01 17:00:00+00:00", "2025-12-01 20:00:00+00:00", 521680, rid="1"),
    _row("StoppageArrival", "2025-12-01 17:54:00+00:00", "2025-12-01 20:54:00+00:00", 521280, me=200, ae=200, rid="2"),
    _row("Arrival", "2025-12-02 08:30:00+00:00", "2025-12-02 11:30:00+00:00", 514380, me=2400, ae=1900, rid="3"),
    _row("NoonPort", "2025-12-02 12:00:00+00:00", "2025-12-02 15:00:00+00:00", 512680, me=0, ae=1500, rid="4"),
]


def test_report_total_is_rob_drop():
    agg = aggregate_report(ROWS[-1], ROWS)
    vlsfo = next(f for f in agg.fuels if f.fuel_type == "VLSFO")
    assert vlsfo.rob_start == 521.68           # prev report ROB (MT)
    assert vlsfo.rob_end == 512.68             # this report ROB
    assert vlsfo.consumption == 9.0            # 521.68 - 512.68


def test_events_tile_and_sum_to_total():
    agg = aggregate_report(ROWS[-1], ROWS)
    # events are the event-kind rows (StoppageArrival, Arrival) tiling the window
    assert [e.csv_event_type for e in agg.events][:2] == ["StoppageArrival", "Arrival"]
    hfo_pieces = [next(f.consumption for f in e.fuels if f.fuel_type == "VLSFO") for e in agg.events]
    # prorated pieces sum back to the report total (within rounding)
    assert abs(sum(hfo_pieces) - 9.0) < 0.05


def test_offset_from_local_minus_utc():
    agg = aggregate_report(ROWS[-1], ROWS)
    assert agg.offset_min == -180             # 12:00 local vs 15:00 UTC -> -3h
