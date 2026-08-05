"""Proration engine: reported consumption is the source of truth; ROB validates."""
from geoforms.aggregate import CargoOp, aggregate_report
from geoforms.transforms import _parse_dt


def _row(et, lt, utc, hfo_rob, me=0.0, ae=0.0, rid="0", used_for=None):
    r = {
        "Id": rid, "EventType": et, "SortNumber": "1",
        "LocalTime": lt, "UniversalTimeCoordinated": utc,
        "TotalHfoRob": str(hfo_rob), "TotalMdoMgoRob": "380637",
        "MeVlsHfoConsumptionMass": str(me), "AeVlsHfoConsumptionMass": str(ae),
        "Latitude": "-0.404", "Longitude": "-0.775", "DistanceOverGround": "1852",
    }
    if used_for:
        r["AeConsumptionUsedFor"] = used_for
    return r


# prev report 17:00; StoppageArrival 17:54 (0.4); Arrival 08:30 (4.3);
# NoonPort 12:00 (1.5, Discharging tail).
ROWS = [
    _row("EndOfSeaPassage", "2025-12-01 17:00:00+00:00", "2025-12-01 20:00:00+00:00", 521680, rid="1"),
    _row("StoppageArrival", "2025-12-01 17:54:00+00:00", "2025-12-01 20:54:00+00:00", 521280, me=200, ae=200, rid="2"),
    _row("Arrival", "2025-12-02 08:30:00+00:00", "2025-12-02 11:30:00+00:00", 514380, me=2400, ae=1900, rid="3"),
    _row("NoonPort", "2025-12-02 12:00:00+00:00", "2025-12-02 15:00:00+00:00", 512680, ae=1500, rid="4", used_for="Discharging"),
]


def test_total_is_reported_consumption_not_rob():
    agg = aggregate_report(ROWS[-1], ROWS)
    vlsfo = next(f for f in agg.fuels if f.fuel_type == "VLSFO")
    # reported = 0.4 + 4.3 + 1.5 = 6.2  (NOT the 9.0 ROB drop)
    assert vlsfo.consumption == 6.2
    assert agg.rob_check["VLSFO"]["reported"] == 6.2
    assert agg.rob_check["VLSFO"]["rob_drop"] == 9.0        # ROB kept as validation
    assert vlsfo.rob_start == 521.68 and vlsfo.rob_end == 512.68


def test_events_are_a_continuous_partition_with_cargo():
    # a discharging op reported later, covering the in-port tail [08:30 -> 12:00]
    ops = [CargoOp(name="Discharging",
                   commence=_parse_dt("2025-12-02 08:30:00+00:00"),
                   completion=_parse_dt("2025-12-02 12:00:00+00:00"))]
    agg = aggregate_report(ROWS[-1], ROWS, cargo_ops=ops)
    names = [e.name for e in agg.events]
    # gaps are labelled from the bounding events; the cargo slice is Discharging
    assert names == ["Shifting to Anchorage", "Shifting to Berth", "Discharging"]
    hfo = {e.name: next((f.consumption for f in e.fuels if f.fuel_type == "VLSFO"), 0.0)
           for e in agg.events}
    assert hfo["Shifting to Anchorage"] == 0.4     # its OWN reported value
    assert hfo["Shifting to Berth"] == 4.3
    assert hfo["Discharging"] == 1.5
    assert round(sum(hfo.values()), 2) == 6.2      # events sum to the report total
    # the events tile the window with no gaps or overlaps
    for a, b in zip(agg.events, agg.events[1:]):
        assert a.end_dt == b.start_dt


def test_events_without_cargo_are_maneuvering_only():
    agg = aggregate_report(ROWS[-1], ROWS)               # no cargo ops supplied
    names = [e.name for e in agg.events]
    # the tail with no cargo op is idle, not a cargo op
    assert names == ["Shifting to Anchorage", "Shifting to Berth", "Idle In Port"]


def test_offset_from_local_minus_utc():
    agg = aggregate_report(ROWS[-1], ROWS)
    assert agg.offset_min == -180
