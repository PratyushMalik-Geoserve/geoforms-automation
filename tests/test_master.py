"""Master's name (formobject._master_at): the Master in command at the report's
UTC time, never one who joined later. Fixture mirrors EAGLE HANOVER's officers
rows (several Masters, file order != ActiveFromUtc order)."""
import pandas as pd

from geoforms.datastore import Datastore
from geoforms.formobject import _master_at

OFFICERS = pd.DataFrame([
    {"FirstName": "XU", "LastName": "WUSONG", "Rank": "Master",
     "ActiveFromUtc": "2025-09-03 10:30:00+00:00"},
    {"FirstName": "DASTUR", "LastName": "PORAS", "Rank": "Master",
     "ActiveFromUtc": "2024-07-13 05:00:00+00:00"},
    {"FirstName": "RASHID", "LastName": "MAMUNUR", "Rank": "Master",
     "ActiveFromUtc": "2024-11-23 09:00:00+00:00"},
    {"FirstName": "ROMAN", "LastName": "P", "Rank": "ChiefEngineer",
     "ActiveFromUtc": "2025-01-01 00:00:00+00:00"},
])


def _store(df=OFFICERS):
    return Datastore({"officers": df})


def _name(r):
    return r and (r["FirstName"], r["LastName"])


def test_picks_the_latest_master_active_at_the_report_time():
    assert _name(_master_at(_store(), "2025-01-02 12:00:00+00:00")) == ("RASHID", "MAMUNUR")
    assert _name(_master_at(_store(), "2024-08-01 12:00:00+00:00")) == ("DASTUR", "PORAS")
    assert _name(_master_at(_store(), "2025-10-01 12:00:00+00:00")) == ("XU", "WUSONG")


def test_report_before_every_master_gets_none_not_a_later_master():
    # EAGLE PASSOS: only the current Master (joined 2026-09) is in the table, so a
    # 2025 report must fall back to the vessel config instead of naming him.
    passos = pd.DataFrame([{"FirstName": "KLIMEK", "LastName": "KONRAD", "Rank": "Master",
                            "ActiveFromUtc": "2026-09-01 18:00:00+00:00"}])
    assert _master_at(_store(passos), "2025-01-02 12:00:00+00:00") is None


def test_no_report_time_takes_the_latest_master():
    assert _name(_master_at(_store(), None)) == ("XU", "WUSONG")
