"""Weather-scale transforms, mapping fallback, and the cross-row enrichment
(departure/arrival window values, engine performance, upcoming port, berthing)."""
import json

import pandas as pd

from geoforms import enrich
from geoforms import transforms as t
from geoforms.datastore import Datastore
from geoforms.formobject import _resolve_value
from geoforms.mapping import _parse_entry, load_mapping


# --------------------------------------------------------------------------- #
# Transforms
# --------------------------------------------------------------------------- #
def test_ms_to_beaufort_inverts_the_source_class_speeds():
    # every distinct WindSpeedBft value seen in the Eagle data -> its force
    seen = {0.0: 0, 0.836: 1, 2.3646: 2, 4.344: 3, 4.3487: 3, 6.688: 4, 6.6952: 4,
            9.3468: 5, 12.2866: 6, 15.4829: 7, 18.9165: 8, 22.572: 9, 26.4366: 10,
            34.7519: 12}
    for ms, bft in seen.items():
        assert t.ms_to_beaufort(ms) == str(bft), ms
    assert t.ms_to_beaufort(60) == "12"          # clamped
    assert t.ms_to_beaufort(None) is None


def test_douglas_sea_state():
    assert t.douglas_sea_state(0) == "0"
    assert t.douglas_sea_state(0.3) == "2"
    assert t.douglas_sea_state(1.0) == "3"
    assert t.douglas_sea_state(2.0) == "4"
    assert t.douglas_sea_state(3.0) == "5"
    assert t.douglas_sea_state(20) == "9"
    assert t.douglas_sea_state(None) is None


def test_swell_code():
    assert t.swell_code([1.0, 6]) == "1"         # low, short
    assert t.swell_code([1.0, 13]) == "2"        # low, long
    assert t.swell_code([3.0, 6]) == "3"         # moderate, short
    assert t.swell_code([3.0, 9]) == "4"         # moderate, average
    assert t.swell_code([3.0, 13]) == "5"        # moderate, long
    assert t.swell_code([5.0, 9]) == "7"         # heavy, average
    assert t.swell_code([0, None]) == "0"        # no swell
    assert t.swell_code([2.5, None]) is None     # length unknown without a period


def test_mapping_fallback_used_only_when_primary_empty():
    fm = _parse_entry("swelldirection", {
        "source": "SwellDirection", "transform": "radians_to_degrees",
        "fallback": {"source": "Weather.Swell1WaveDir", "table": "eventdata",
                     "transform": "radians_to_degrees"}})
    blob = {"Weather": {"Swell1WaveDir": 3.14159265}}
    assert _resolve_value(fm, "select", {"SwellDirection": "1.5707963"}, None, 0, blob) == "90.0"
    assert _resolve_value(fm, "select", {}, None, 0, blob) == "180.0"
    assert _resolve_value(fm, "select", {}, None, 0, {}) is None


def test_wind_and_oil_bindings():
    m = load_mapping("noon_report")
    assert m.fields["mainwindforce"].transform == "ms_to_beaufort"
    for f in ("robhightbncylinderoilltr", "roblowtbncylinderoilltr",
              "robmecrankcaseluboil", "robaeluboilltr"):
        assert m.fields[f].params.get("factor") == 1000, f
    assert m.tables["upcomingPorts"]["builder"] == "upcoming_ports"
    assert load_mapping("departure_notice").tables["berthingdetails"]["builder"] == "berthing_details"


# --------------------------------------------------------------------------- #
# Window values
# --------------------------------------------------------------------------- #
def _r(et, lt, utc, rid, **cols):
    return {"Id": rid, "EventType": et, "SortNumber": "1", "LocalTime": lt,
            "UniversalTimeCoordinated": utc, **{k: str(v) for k, v in cols.items()}}


PORT_CALL = [
    _r("EndOfSeaPassage", "2025-05-17 20:00:00+00:00", "2025-05-17 10:00:00+00:00", "1",
       GeneralCourse="", FreshWaterRob="300"),
    _r("Arrival", "2025-05-17 23:30:00+00:00", "2025-05-17 13:30:00+00:00", "2",
       EventId="900", NoOfTugs="2"),
    _r("NoonPort", "2025-05-18 12:00:00+00:00", "2025-05-18 02:00:00+00:00", "3",
       FreshWaterRob="290", FreshWaterProduced="4", SludgeRob="10"),
    _r("Departure", "2025-05-19 07:12:00+00:00", "2025-05-18 21:12:00+00:00", "4",
       EventId="901", FreshWaterRob="285", FreshWaterProduced="3", SludgeRob="11.5",
       InertGasGeneratorOperatingHours="7200", NoOfTugs="1",
       StandByEngineLocal="2025-05-19 05:00:00+00:00", StandByEngineUTC="2025-05-18 19:00:00+00:00"),
    _r("BeginOfSeaPassage", "2025-05-19 09:00:00+00:00", "2025-05-18 23:00:00+00:00", "5",
       GeneralCourse="1.5707963", Destination="SGSIN", DistanceToGo="185200",
       Eta="2025-05-21 02:00:00+00:00", UtcOffsetEta="28800", IntendedSpeedNext24Hrs="6.1728"),
]


class _Spec:
    def __init__(self, names):
        self.fields = {n: type("F", (), {"type": "decimal"})() for n in names}


def _resolver(fm, ftype, row):
    return _resolve_value(fm, ftype, row, None, 0, {})


def test_departure_takes_levels_latest_and_flows_summed_over_window():
    m = load_mapping("departure_notice")
    spec = _Spec(["freshwaterrob", "dailyfwproduction", "totalsludgetankrobcubm",
                  "igsrunninghours", "sbeengineatberth"])
    fo = {}
    enrich.fill_from_window(fo, spec, m, PORT_CALL[-1], PORT_CALL, _resolver)
    assert fo["freshwaterrob"] == "285.00"           # latest (Departure event)
    assert fo["totalsludgetankrobcubm"] == "11.5"
    assert fo["dailyfwproduction"] == "3.00"         # window = after the NoonPort report
    assert fo["igsrunninghours"] == "2.00"
    assert fo["sbeengineatberth"] == "2025-05-19T05:00:00+10:00"


def test_departure_never_overwrites_the_report_rows_own_value():
    m = load_mapping("departure_notice")
    fo = {"freshwaterrob": "999.00"}
    enrich.fill_from_window(fo, _Spec(["freshwaterrob"]), m, PORT_CALL[-1], PORT_CALL, _resolver)
    assert fo["freshwaterrob"] == "999.00"


def test_arrival_heading_from_last_reading_before_it():
    rows = [_r("NoonSea", "2025-05-17 12:00:00+00:00", "2025-05-17 02:00:00+00:00", "a",
               GeneralCourse="3.14159265", SludgeRob="9"),
            _r("EndOfSeaPassage", "2025-05-17 20:00:00+00:00", "2025-05-17 10:00:00+00:00", "b")]
    m = load_mapping("arrival_notice")
    fo = {}
    enrich.fill_from_window(fo, _Spec(["heading", "totalsludgetankrobcubm"]), m, rows[-1], rows, _resolver)
    assert fo == {"heading": "180", "totalsludgetankrobcubm": "9"}


# --------------------------------------------------------------------------- #
# Event-report driven: engine performance + berthing
# --------------------------------------------------------------------------- #
def _store(events, logrows=()):
    er = pd.DataFrame([{"Id": i, "Type": typ, "Utc": utc, "EventReportData": json.dumps(d)}
                       for i, typ, utc, d in events])
    return Datastore({"eventreports": er, "logabstractentries": pd.DataFrame(list(logrows))})


def test_engine_performance_main_engine_only_with_sanity_bounds():
    blob = {
        "EnginePerformances": [
            {"EngineKey": "AE1", "ChargeAirTemp": 320.15, "Power": 500000.0},       # aux: no RPM
            {"EngineKey": "ME1", "RPM": 1.0, "Power": 6283185.3, "ScavAirPressure": 147099.75,
             "ScavAirTemp": 313.15, "AirCoolantTemp": 307.15},
        ],
        "TurboChargerPerformances": [
            {"EngineKey": "ME1", "Speed": 150.0, "ExhaustTempAfter": 573.15, "PressureDrop": 1078.7},
            {"EngineKey": "ME1", "Speed": 170.0, "ExhaustTempAfter": 305403.0},      # typo dropped
            {"EngineKey": "AE1", "Speed": 400.0},
        ],
    }
    store = _store([("10", "EnginePerformanceStatus", "2025-05-28 03:30:00+00:00", blob)])
    out = enrich.engine_performance({"UniversalTimeCoordinated": "2025-05-28 03:00:00+00:00"}, store)
    assert out == {"scavengeairpressuremmwg": "15000", "meaircoolerairtempoutdegc": "40.0",
                   "meaircoolerwatertempin": "34.0", "metorque": "1000000",
                   "metchrgrrpm": "9600", "egbexhgastempin": "300.0", "dropafteraircooler": "110"}
    # more than an hour away -> nothing
    assert enrich.engine_performance({"UniversalTimeCoordinated": "2025-05-28 05:00:00+00:00"}, store) == {}


def test_berthing_details_from_the_port_call_events():
    store = _store([
        ("900", "Arrival", "2025-05-17 13:30:00+00:00",
         {"LineAshore": {"IsFirstLineAshore": True, "LineAshoreLt": "2025-05-17 23:30:00+00:00",
                         "LineAshoreUtc": "2025-05-17 13:30:00+00:00"},
          "Berthings": [{"TerminalBerthFreeText": "Daesan"}]}),
        ("901", "Departure", "2025-05-18 21:12:00+00:00",
         {"LineAshore": {"IsFirstLineAshore": False, "LineAshoreLt": "2025-05-19 07:12:00+00:00",
                         "LineAshoreUtc": "2025-05-18 21:12:00+00:00"}}),
    ])
    rows = enrich.berthing_details(PORT_CALL[-1], PORT_CALL, store)
    assert rows == [{"ltfirstlineashore": "2025-05-17T23:30:00+10:00", "terminalnamests": "Daesan",
                     "nooftugsarrival": "2", "ltallclearberth": "2025-05-19T07:12:00+10:00",
                     "nooftugsdeparture": "1"}]


def test_local_iso_rejects_impossible_offsets():
    assert enrich.local_iso("2024-12-01 04:00:00", "2024-12-01 20:00:00") is None   # -16:00
    assert enrich.local_iso("2024-12-01 08:00:00", "2024-12-01 20:00:00") == "2024-12-01T08:00:00-12:00"


def test_upcoming_port(monkeypatch):
    class R:
        def match(self, code, name):
            return ("SINGAPORE", "") if code == "SGSIN" else (None, "not in master")
    monkeypatch.setattr("geoforms.ports.get_resolver", lambda: R())
    rows = enrich.upcoming_ports(PORT_CALL[-1], None, None)
    assert rows == [{"upcomingport": "SINGAPORE", "eta": "2025-05-21T10:00:00+08:00",
                     "distancetogo": "100", "projectedspeed": "12.00"}]
    # in port at the destination itself / unknown port -> no table
    assert enrich.upcoming_ports(PORT_CALL[-1], None, "SINGAPORE") == []
    assert enrich.upcoming_ports({**PORT_CALL[-1], "Destination": "XXABC"}, None, None) == []
    # an ETA already in the past is dropped, the rest kept
    late = {**PORT_CALL[-1], "Eta": "2025-05-18 00:00:00+00:00"}
    assert "eta" not in enrich.upcoming_ports(late, None, None)[0]


def test_tank_sounding_volume_sums_one_tank_type():
    ts = [{"Type": "Bilge", "Volume": 2.3}, {"Type": "Bilge", "Volume": 5.5},
          {"Type": "Bilge", "Volume": None}, {"Type": "Sludge", "Volume": 9.0}]
    assert t.tank_sounding_volume(ts) == "7.80"
    assert t.tank_sounding_volume(ts, tank_type="Sludge") == "9.00"
    assert t.tank_sounding_volume([{"Type": "Bilge", "Volume": None}]) is None
    assert t.tank_sounding_volume(None) is None


def test_bilge_rob_binding_and_window_fill():
    m = load_mapping("noon_report")
    fm = m.fields["totalbilgewatertankrobcubm"]
    assert (fm.table, fm.transform, fm.params.get("tank_type")) == ("eventdata", "tank_sounding_volume", "Bilge")
    blob = {"TankSoundings": [{"Type": "Bilge", "Volume": 4.0}, {"Type": "Bilge", "Volume": 1.25}]}
    assert _resolve_value(fm, "decimal", {}, None, 0, blob) == "5.25"
    assert "totalbilgewatertankrobcubm" in enrich.DEPARTURE_LEVELS
    assert "totalbilgewatertankrobcubm" in enrich.ARRIVAL_LEVELS
