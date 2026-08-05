from geoforms import classification as C


def test_report_vs_event_vs_ignore():
    assert C.is_report("NoonSea") and C.is_report("EndOfSeaPassage") and C.is_report("BeginOfSeaPassage")
    assert C.is_event("StoppageArrival") and C.is_event("Arrival") and C.is_event("Departure")
    assert C.kind_of("Maintenance") == "ignore"
    assert C.kind_of("Bunkering") == "ignore"       # bunker comes from fuels, not here


def test_report_key():
    assert C.report_key("EndOfSeaPassage") == "arrival"
    assert C.report_key("BeginOfSeaPassage") == "departure"
    assert C.report_key("NoonPort") == "noon"
    assert C.report_key("Arrival") is None          # an event, not a report


def test_location():
    assert C.location_for("NoonSea") == "At Sea"
    assert C.location_for("NoonPort") == "In Port"
    assert C.location_for("EndOfSeaPassage") == ""   # arrival/departure -> blank


def test_geoforms_names():
    assert C.geoforms_name("StoppageArrival") == "Shifting to Anchorage"
    assert C.geoforms_name("Arrival") == "Shifting to Berth"
    assert C.geoforms_name("StoppageDeparture") == "Idle In Port"


def test_cargo_op():
    assert C.cargo_op_name("Discharging") == "Discharging"
    assert C.cargo_op_name("Loading operations") == "Loading"
    assert C.cargo_op_name(None, total_cargo_weight=0) == "Discharging"
    assert C.cargo_op_name(None, total_cargo_weight=135000) == "Loading"
    assert C.cargo_op_name("Positioning") is None
