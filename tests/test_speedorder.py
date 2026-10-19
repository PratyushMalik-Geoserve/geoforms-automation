"""CP / Ordered Speed lookup (geoforms/speedorder.py). Fixtures mirror real 2026
rows: Hamilton voyage '16' (Ballast 13.5 kn / Laden 12.5 kn with a TurnPort
stage), Paulinia '02752' (two orders whose names don't say ballast/laden)."""
import pandas as pd

from geoforms.datastore import Datastore
from geoforms.eventdata import parse_struct_list
from geoforms.speedorder import ordered_speed

KN_13_5, KN_12_5, KN_11, KN_13 = 6.945, 6.430556, 5.658889, 6.687778   # m/s


def _order(oid, name, speed):
    return (f"{{'Id': {oid}, 'ShipId': 24, 'IdVoyage': 1, 'Name': '{name}', "
            f"'LastChangedOn': None, 'Speed': {speed}}}")


def _orders(*items):
    # numpy-array repr: items on separate lines, NO comma between them
    return "[" + "\n ".join(items) + "]"


def _stage(key, typ, begin):
    return (f"{{'Key': '{key}', 'Type': '{typ}', 'BeginUtc': "
            f"datetime.datetime({begin}, tzinfo=zoneinfo.ZoneInfo(key='UTC'))}}")


VOYAGES = pd.DataFrame([
    {"Id": 1, "ShipId": 24, "Name": "16", "BeginUtc": "2026-03-09 22:30:00+00:00",
     "BeginLt": "2026-03-09 15:30:00+00:00",
     "SpeedOrders": _orders(_order(61984, "Ballast", KN_13_5), _order(61985, "Laden", KN_12_5)),
     "Stages": "[" + ", ".join([_stage("ballast", "Start", "2026, 3, 9, 22, 30"),
                                _stage("laden", "TurnPort", "2026, 3, 22, 13, 48")]) + "]"},
    {"Id": 2, "ShipId": 24, "Name": "02752 ", "BeginUtc": "2026-02-16 05:30:00+00:00",
     "BeginLt": "2026-02-16 02:30:00+00:00",
     "SpeedOrders": _orders(_order(61882, "Petrobras", KN_11), _order(61883, "Petrobras I", KN_13)),
     "Stages": "[" + _stage("ballast", "Start", "2026, 2, 16, 5, 30") + "]"},
    {"Id": 3, "ShipId": 24, "Name": "2620D ", "BeginUtc": "2026-10-07 05:12:00+00:00",
     "BeginLt": "2026-10-07 13:12:00+00:00",
     "SpeedOrders": _orders(_order(62955, "UNIPEC", KN_12_5)), "Stages": "[]"},
    {"Id": 4, "ShipId": 24, "Name": "VOY 03252 CEN", "BeginUtc": "2026-10-14 05:00:00+00:00",
     "BeginLt": "2026-10-14 02:00:00+00:00", "SpeedOrders": "[]", "Stages": "[]"},
    {"Id": 5, "ShipId": 24, "Name": "X1", "BeginUtc": "2026-05-01 00:00:00+00:00",
     "BeginLt": "2026-05-01 00:00:00+00:00",
     "SpeedOrders": _orders(_order(70001, "Shell", KN_11), _order(70002, "BP", KN_13)),
     "Stages": "[]"},
])


def _event(eid, aso):
    return {"Id": eid, "ShipId": 24, "EventReportData": f"{{'Id': 1, 'ApplicableSpeedOrder': {aso}}}"}


EVENTS = pd.DataFrame([
    _event(1001, "{'IsNoOrder': False, 'SpeedOrderId': 61984.0}"),   # linked: Ballast 13.5
    _event(1002, "{'IsNoOrder': True, 'SpeedOrderId': None}"),       # "no order"
    _event(1003, "{'IsNoOrder': False, 'SpeedOrderId': 99999.0}"),   # order not fetched
    _event(1004, "{'Id': None, 'IsNoOrder': None, 'SpeedOrderId': None}"),
    _event(1005, "{'Id': None, 'IsNoOrder': None, 'SpeedOrderId': None}"),
    _event(1006, "{'IsNoOrder': False, 'SpeedOrderId': 61882.0}"),   # Paulinia noon -> 11.0
    _event(1007, "{'Id': None, 'IsNoOrder': None, 'SpeedOrderId': None}"),
    _event(1008, "{'Id': None, 'IsNoOrder': None, 'SpeedOrderId': None}"),
    _event(1009, "{'Id': None, 'IsNoOrder': None, 'SpeedOrderId': None}"),
    _event(1010, "{'Id': None, 'IsNoOrder': None, 'SpeedOrderId': None}"),
    _event(1011, "{'Id': None, 'IsNoOrder': None, 'SpeedOrderId': None}"),
])


def _row(eid, et, utc, voyage, begin):
    return {"Id": str(eid), "EventId": str(eid), "EventType": et, "LocalTime": utc,
            "UniversalTimeCoordinated": utc, "VoyageName": voyage, "VoyageBegin": begin}


H16 = ("16", "2026-03-09 22:30:00+00:00")
P = ("02752", "2026-02-16 05:30:00+00:00")
ROWS = {
    "linked": _row(1001, "NoonSea", "2026-03-11 19:00:00+00:00", *H16),
    "noorder": _row(1002, "NoonSea", "2026-03-12 19:00:00+00:00", *H16),
    "missing_order": _row(1003, "NoonSea", "2026-03-13 19:00:00+00:00", *H16),
    "arr_ballast": _row(1004, "EndOfSeaPassage", "2026-03-20 17:06:00+00:00", *H16),
    "dep_turnport": _row(1005, "BeginOfSeaPassage", "2026-03-22 13:48:00+00:00", *H16),
    "p_noon": _row(1006, "NoonSea", "2026-02-16 15:00:00+00:00", *P),
    "p_dep": _row(1007, "BeginOfSeaPassage", "2026-02-18 11:42:00+00:00", *P),
    # trailing space in voyages + report VoyageBegin in local time (8 h off)
    "single": _row(1008, "EndOfSeaPassage", "2026-10-08 10:00:00+00:00", "2620D", "2026-10-07 13:12:00+00:00"),
    "no_orders": _row(1009, "NoonSea", "2026-10-14 15:00:00+00:00", "VOY 03252 CEN", "2026-10-14 05:00:00+00:00"),
    "no_voyage": _row(1010, "BeginOfSeaPassage", "2026-10-15 01:00:00+00:00", "VOY 9999", "2026-10-15 00:00:00+00:00"),
    "undecided": _row(1011, "BeginOfSeaPassage", "2026-05-01 06:00:00+00:00", "X1", "2026-05-01 00:00:00+00:00"),
    "no_event": _row(4242, "NoonSea", "2026-03-14 19:00:00+00:00", *H16),
    "in_port": _row(1001, "NoonPort", "2026-03-11 19:00:00+00:00", *H16),
}


def _store(voyages=VOYAGES):
    log = pd.DataFrame(list(ROWS.values())).astype(str)
    frames = {"logabstractentries": log, "eventreports": EVENTS.astype(str)}
    if voyages is not None:
        frames["voyages"] = voyages.astype(str)
    return Datastore(frames)


def test_linked_speed_order_in_knots():
    r = ordered_speed(ROWS["linked"], _store())
    assert (r.knots, r.hold) == ("13.50", None)


def test_no_order_flag_is_blank_and_sent():
    r = ordered_speed(ROWS["noorder"], _store())
    assert (r.knots, r.hold) == (None, None)


def test_link_to_an_order_not_fetched_holds():
    r = ordered_speed(ROWS["missing_order"], _store())
    assert r.knots is None and "99999" in r.hold


def test_missing_event_row_holds():
    assert "4242" in ordered_speed(ROWS["no_event"], _store()).hold


def test_missing_voyages_table_holds():
    assert "voyages" in ordered_speed(ROWS["linked"], _store(voyages=None)).hold


def test_two_orders_follow_the_stage_from_stages():
    s = _store()
    assert ordered_speed(ROWS["arr_ballast"], s).knots == "13.50"    # before TurnPort
    assert ordered_speed(ROWS["dep_turnport"], s).knots == "12.50"   # at TurnPort -> laden


def test_two_orders_without_stage_names_take_the_previous_linked_report():
    assert ordered_speed(ROWS["p_dep"], _store()).knots == "11.00"


def test_single_order_voyage_matches_trimmed_name_and_local_begin():
    assert ordered_speed(ROWS["single"], _store()).knots == "12.50"


def test_voyage_without_orders_is_blank_and_sent():
    r = ordered_speed(ROWS["no_orders"], _store())
    assert (r.knots, r.hold) == (None, None)


def test_voyage_row_not_fetched_holds():
    assert "VOY 9999" in ordered_speed(ROWS["no_voyage"], _store()).hold


def test_two_orders_nothing_decides_is_blank_with_warning():
    r = ordered_speed(ROWS["undecided"], _store())
    assert (r.knots, r.hold) == (None, None) and r.warnings


def test_in_port_noon_gets_no_ordered_speed():
    r = ordered_speed(ROWS["in_port"], _store())
    assert (r.knots, r.hold) == (None, None)


def test_parse_struct_list_handles_numpy_array_repr():
    items = parse_struct_list(VOYAGES.SpeedOrders[0])
    assert [o["Id"] for o in items] == [61984, 61985]
    assert parse_struct_list("[]") == [] and parse_struct_list(None) == []
