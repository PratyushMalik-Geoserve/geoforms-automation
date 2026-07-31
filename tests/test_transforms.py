from geoforms import transforms as t


def test_latlon_dms():
    assert t.decimal_deg_to_lat(-0.40924773) == "00 24' 33\" S"
    assert t.decimal_deg_to_lon(-0.7655276) == "000 45' 56\" W"
    assert t.decimal_deg_to_lat(1.5) == "01 30' 00\" N"
    assert t.decimal_deg_to_lon(100.25) == "100 15' 00\" E"


def test_unit_conversions():
    assert t.meters_to_nm(1852) == "1.00"
    assert t.meters_to_nm(166680) == "90.00"
    assert t.seconds_to_hours(3600) == "1.00"
    assert t.seconds_to_hours(31320) == "8.70"
    assert t.kg_to_mt(1000) == "1.00"
    assert t.kg_to_mt(1721203) == "1721.20"


def test_directions_and_numbers():
    # 4.920083 rad -> ~281.9 deg
    assert float(t.radians_to_degrees(4.920083)) == 281.9
    assert t.scale(0.24839859, factor=100, precision=2) == "24.84"
    assert t.extract_int("02762CPZ-2") == "2762"          # leading zero stripped
    assert t.extract_digits("02762CPZ-2") == "02762"      # leading zero KEPT
    assert t.to_int(52.4) == "52"


def test_weather_units():
    assert t.kelvin_to_celsius(296.15) == "23.0"
    assert t.kelvin_to_celsius(301.1499938964844, precision=1) == "28.0"
    assert t.pa_to_bar(101600.0) == "1.016"
    assert t.pa_to_mbar(101600.0) == "1016.0"


def test_product_and_percent():
    assert t.product([0.5, 100], precision=0) == "50"
    assert t.product([2, 3, 4]) == "24"
    assert t.product([2, None]) is None
    assert t.extract_percent("ME1 : 32%") == "32"
    assert t.extract_percent("no pct 5 here") == "5"     # fallback: last number
    assert t.extract_percent("") is None


ENGINES = [
    {"EngineKey": "...Part.AE_AE1", "RunningHours": 31320.0, "AveragePower": 806000.0},
    {"EngineKey": "...Part.AE_AE2", "RunningHours": None, "AveragePower": None},
    {"EngineKey": "...Part.ME_ME1", "RunningHours": 31320.0, "AveragePower": 5210000.0},
]


def test_engine_transforms():
    assert t.engine_hours(ENGINES, engine="AE_AE1") == "8.70"          # 31320 s -> h
    assert t.engine_kwh(ENGINES, engine="AE_AE1", precision=1) == "7012.2"  # W*s/3.6e6
    assert t.engine_hours(ENGINES, engine="AE_AE2") is None            # idle -> None
    assert t.engine_power_kw(ENGINES, engine="ME_ME1") == "5210.0"
    assert t.ae_load_kw(ENGINES) == "806.0"                            # sum of A/E kW
    assert t.engine_hours([], engine="AE_AE1") is None


def test_sum_and_maps():
    assert t.sum_values([1.0, 2.0, None, 0.0]) == "3.00"
    assert t.sum_values([None, None]) is None
    assert t.map_values("Sea", values={"Sea": "At Sea", "Port": "In Port"}) == "At Sea"
    assert t.map_values("port", values={"Port": "In Port"}) == "In Port"  # case-insensitive
    assert t.bool_to_yesno("True") == "Yes"
    assert t.bool_to_yesno("false") == "No"


def test_datetime_local_offset():
    # local noon 12:00, utc 15:00 -> offset -03:00
    out = t.iso_datetime_from_local_utc(
        ["2026-07-13 12:00:00+00:00", "2026-07-13 15:00:00+00:00"]
    )
    assert out == "2026-07-13T12:00:00-03:00"
    # positive offset
    out2 = t.iso_datetime_from_local_utc(
        ["2026-07-13 17:30:00+00:00", "2026-07-13 12:00:00+00:00"]
    )
    assert out2 == "2026-07-13T17:30:00+05:30"


def test_speed_from_m_s():
    # 18520 m over 10440 s -> 3.45 kn (Excel Obs Speed 3.448)
    assert t.speed_from_m_s([18520.0, 10440.0]) == "3.45"
    assert t.speed_from_m_s([173162.0, 30600.0]) == "11.00"
    assert t.speed_from_m_s([100.0, 0]) is None          # no duration
    assert t.speed_from_m_s([None, 3600]) is None


def test_null_safety():
    for fn in (t.kg_to_mt, t.meters_to_nm, t.decimal_deg_to_lat, t.to_decimal,
               t.radians_to_degrees, t.extract_int, t.bool_to_yesno):
        assert fn("") is None
        assert fn(None) is None
        assert fn("nan") is None
