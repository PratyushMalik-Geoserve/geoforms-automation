"""Pre-2025 local-time correction (sourcefix) and the time-zone dropdown guard."""
from datetime import datetime

import pandas as pd

from geoforms import sourcefix
from geoforms.formspec import FormSpec, _timezone_offsets, enforce_timezone_offsets

TZ = frozenset([-720, -660, -600, -570, -540, -480, -420, -360, -300, -270, -240, -210, -180,
                -150, -120, -60, 0, 60, 120, 180, 210, 240, 270, 300, 330, 345, 360, 390, 420,
                480, 540, 570, 600, 630, 660, 690, 720, 765, 780, 825, 840])


def test_logabstract_local_times_before_2025_utc_get_8h():
    df = pd.DataFrame({
        "Id": ["1", "2", "3", "4"],
        "LocalTime": ["2024-12-31 04:00:00+00:00", "2024-12-31 15:48:00+00:00",
                      "2024-12-31 19:12:00+00:00", None],
        "UniversalTimeCoordinated": ["2024-12-31 20:00:00+00:00", "2024-12-31 23:48:00+00:00",
                                     "2025-01-01 03:12:00+00:00", "2024-01-01 00:00:00+00:00"],
        "StandByEngineLocal": ["2024-12-31 01:00:00+00:00", None, None, None],
        "StandByEngineUTC": ["2024-12-31 17:00:00+00:00", None, None, None],
    })
    sourcefix.apply("deltashare_prod.silver_slog_logabstractentries", df)
    assert list(df["LocalTime"][:3]) == ["2024-12-31 12:00:00+00:00",     # noon at 12:00, -08:00
                                         "2024-12-31 23:48:00+00:00",     # 23:48 UTC: still shifted
                                         "2024-12-31 19:12:00+00:00"]     # 2025 UTC: untouched
    assert pd.isna(df["LocalTime"][3])
    assert df["StandByEngineLocal"][0] == "2024-12-31 09:00:00+00:00"


def test_other_tables_untouched_and_disk_values_not_double_shifted():
    df = pd.DataFrame({"LocalTime": ["2024-01-01 04:00:00"], "UniversalTimeCoordinated": ["2024-01-01 20:00:00"]})
    sourcefix.apply("deltashare_prod.silver_slog_fuels", df)
    assert df["LocalTime"][0] == "2024-01-01 04:00:00"


def test_eventreport_blob_lt_values_shift_with_their_own_utc():
    blob = ("{'LineAshoreLt': datetime.datetime(2024, 12, 30, 23, 0), "
            "'LineAshoreUtc': datetime.datetime(2024, 12, 31, 15, 0), "
            "'EtaLt': datetime.datetime(2025, 1, 2, 2, 0, tzinfo=datetime.timezone.utc), "
            "'EtaUtc': datetime.datetime(2025, 1, 2, 10, 0, tzinfo=datetime.timezone.utc)}")
    out, n = sourcefix.shift_blob(blob, datetime(2024, 12, 31, 15))
    assert n == 1
    assert "'LineAshoreLt': datetime.datetime(2024, 12, 31, 7, 0)" in out
    assert "'EtaLt': datetime.datetime(2025, 1, 2, 2, 0, tzinfo=datetime.timezone.utc)" in out


def _spec():
    return FormSpec(form_id="x", metadata={}, fields={}, timezone_offsets=TZ)


def test_reporttime_outside_dropdown_holds():
    fo = {"reporttime": "2024-12-31T04:00:00-16:00"}
    hold, notes = enforce_timezone_offsets(fo, _spec())
    assert hold and "-16:00" in hold and not notes


def test_secondary_datetime_outside_dropdown_is_blanked():
    fo = {"reporttime": "2025-01-01T12:00:00-08:00", "eta": "2025-01-03T08:00:00-15:00",
          "tbl": [{"start": "2025-01-01T01:00:00+05:45", "end": "2025-01-01T02:00:00+14:30"}]}
    hold, notes = enforce_timezone_offsets(fo, _spec())
    assert hold is None
    assert "eta" not in fo and fo["tbl"][0]["start"] == "2025-01-01T01:00:00+05:45"
    assert "end" not in fo["tbl"][0]
    assert len(notes) == 2


def test_dropdown_list_is_read_from_the_form_html():
    html = 'x; window.TimeZoneList = [{"value":-720,"label":"GMT-12:00"},{"value":345,"label":"GMT+05:45"}];\n'
    assert _timezone_offsets(html) == frozenset([-720, 345])
    assert _timezone_offsets("no list here") is None
