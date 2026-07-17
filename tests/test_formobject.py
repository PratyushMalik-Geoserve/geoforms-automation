from geoforms.formobject import snap_to_option

WIND_DIR = [
    "0.0 NA Not Applicable", "0.0 N North", "22.5 NNE North, North-East",
    "45.0 NE North-East", "270.0 W West", "292.5 WNW West, North-West",
    "315.0 NW North-West", "337.5 NNW North, North-West",
]
BEAUFORT = ["00 CALM", "01 LIGHT AIR", "08 FRESH GALE", "09 STRONG GALE", "12 HURRICANE"]


def test_snap_direction_numeric_circular():
    assert snap_to_option("281.9", WIND_DIR) == "292.5 WNW West, North-West"
    assert snap_to_option("0", WIND_DIR) == "0.0 N North"      # skips the NA option
    assert snap_to_option("359", WIND_DIR) == "0.0 N North"    # wraps around


def test_snap_beaufort_linear():
    assert snap_to_option("9", BEAUFORT) == "09 STRONG GALE"
    assert snap_to_option("9.35", BEAUFORT) == "09 STRONG GALE"
    assert snap_to_option("0", BEAUFORT) == "00 CALM"


def test_snap_exact_and_text():
    opts = ["Ballast", "Laden"]
    assert snap_to_option("Laden", opts) == "Laden"
    assert snap_to_option("laden", opts) == "Laden"           # case-insensitive substring
    assert snap_to_option("WNW", WIND_DIR) == "292.5 WNW West, North-West"  # token match


def test_snap_passthrough_when_no_options():
    assert snap_to_option("anything", []) == "anything"
    assert snap_to_option(None, WIND_DIR) is None
