"""Fuel changeover: a Begin->End span sliced per report window, pro-rated by time,
with ROB start/end chained from the pro-rated consumption."""
from datetime import datetime, timezone

from geoforms.aggregate import (Changeover, _changeover_direction, _grade_family,
                                _slice_changeovers, changeover_labels)

UTC = timezone.utc
# One changeover VLSFO->LSMGO, 27h (2026-01-10 17:00 -> 2026-01-11 20:00).
CO = Changeover(
    begin_utc=datetime(2026, 1, 10, 17, tzinfo=UTC),
    end_utc=datetime(2026, 1, 11, 20, tzinfo=UTC),
    from_label="VLSFO (>20 CST)", to_label="LSMGO",
    fuels={
        "heavy": {"label": "VLSFO (>20 CST)", "rob_begin_mt": 172.5,
                  "machines": {"propulsion": 34.2}},
        "light": {"label": "LSMGO", "rob_begin_mt": 698.642,
                  "machines": {"propulsion": 7.3, "generator": 2.7, "boiler": 1.142}},
    },
    total_distance_nm=346.0, total_hours=27.0)


def _heavy(sl):
    return next(f for f in sl.fuels if f["label"] == "VLSFO (>20 CST)")


def test_slices_tile_and_prorate():
    # window 1 covers up to the 01-11 noon; window 2 covers the tail to End.
    s1 = _slice_changeovers([CO], datetime(2026, 1, 10, 12, tzinfo=UTC),
                            datetime(2026, 1, 11, 12, tzinfo=UTC), 0)[0]
    s2 = _slice_changeovers([CO], datetime(2026, 1, 11, 12, tzinfo=UTC),
                            datetime(2026, 1, 12, 10, 36, tzinfo=UTC), 0)[0]
    # distance is split 19h : 8h and sums back to the whole changeover
    assert s1.distance_nm == 243.48 and s2.distance_nm == 102.52
    assert round(s1.distance_nm + s2.distance_nm) == 346
    # heavy propulsion pro-rated (raw MT, 3dp), and ROB chains across the boundary
    assert _heavy(s1)["machines"]["propulsion"] == 24.067
    assert _heavy(s1)["rob_start"] == 172.50 and _heavy(s1)["rob_end"] == 148.43
    assert _heavy(s2)["rob_start"] == 148.43        # == slice 1's ROB end
    # and the chained end lands on the real EndFuelChangeOver reading (138.30 MT)
    assert _heavy(s2)["rob_end"] == 138.30


def test_slice_start_end_clip_to_window():
    s1 = _slice_changeovers([CO], datetime(2026, 1, 10, 12, tzinfo=UTC),
                            datetime(2026, 1, 11, 12, tzinfo=UTC), 0)[0]
    # first slice starts at the changeover begin, ends at the noon boundary
    assert s1.start_local == datetime(2026, 1, 10, 17, tzinfo=UTC)
    assert s1.end_local == datetime(2026, 1, 11, 12, tzinfo=UTC)


def test_no_overlap_returns_nothing():
    # a window entirely after the changeover yields no slice
    assert _slice_changeovers([CO], datetime(2026, 1, 12, tzinfo=UTC),
                             datetime(2026, 1, 13, tzinfo=UTC), 0) == []


def test_grade_family_and_direction():
    assert _grade_family("RMG180") == "heavy"
    assert _grade_family("DMA") == "light"
    labels = {"heavy": "VLSFO (>20 CST)", "light": "LSMGO"}
    frm, to = _changeover_direction({"MeFuelType": "RMG180"},
                                    {"MeFuelType": "DMA, RMG180"}, labels)
    assert frm == "VLSFO (>20 CST)" and to == "LSMGO"


def test_changeover_labels_from_form(tmp_path):
    form = tmp_path / "f.html"
    form.write_text('x "name":"fuelgradefrom","dataSource":"vesselFuelType","options":'
                    '[{"label":"VLSFO (>20 CST)","value":"VLSFO (>20 CST)"},'
                    '{"label":"VLSFO (<=20 CST)","value":"VLSFO (<=20 CST)"},'
                    '{"label":"LSMGO","value":"LSMGO"}] y', encoding="utf-8")
    spec = [{"category": "heavy", "type": "VLSFO"}, {"category": "light", "type": "LSMGO"}]
    labels = changeover_labels(str(form), spec)
    assert labels == {"heavy": "VLSFO (>20 CST)", "light": "LSMGO"}
