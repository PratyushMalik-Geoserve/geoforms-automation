"""Parsing the eventreports EventReportData blob (Python-repr and JSON forms)."""
from geoforms.eventdata import get_path, parse_event_report_data

# A Python-repr blob like pandas writes for a struct column: single quotes,
# datetime(...), numpy array([...], dtype=object), nan, None.
REPR_BLOB = (
    "{'Id': 2333608, 'ShipId': 121, 'EventId': '798003', "
    "'Weather': {'AirTemperature': 296.15, 'BarometricPressure': 101600.0, "
    "'WindSpeedBft': 6.688, 'WindDir': 3.49, 'SeaWaterTemperature': None}, "
    "'BoilerOperations': array([{'RunningHours': 36960.0, "
    "'LastChangedOn': datetime.datetime(2026, 7, 14, 18, 45, 19, "
    "tzinfo=zoneinfo.ZoneInfo(key='UTC'))}], dtype=object), "
    "'Missing': nan}"
)


def test_parse_python_repr_with_dtype_object():
    d = parse_event_report_data(REPR_BLOB)
    assert d["EventId"] == "798003"
    assert d["Weather"]["AirTemperature"] == 296.15
    assert isinstance(d["BoilerOperations"], list)           # array([...]) -> list
    assert d["BoilerOperations"][0]["RunningHours"] == 36960.0


def test_parse_json_form():
    d = parse_event_report_data('{"Weather": {"AirTemperature": 300.0}}')
    assert d["Weather"]["AirTemperature"] == 300.0


def test_parse_empty_and_bad():
    assert parse_event_report_data("") == {}
    assert parse_event_report_data(None) == {}
    assert parse_event_report_data("nan") == {}
    assert parse_event_report_data("<garbage>") == {}


def test_get_path():
    d = parse_event_report_data(REPR_BLOB)
    assert get_path(d, "Weather.AirTemperature") == 296.15
    assert get_path(d, "BoilerOperations.0.RunningHours") == 36960.0
    assert get_path(d, "Weather.Nope") is None
    assert get_path(d, "Nope.Deeper") is None
