"""Port-call fallback (geoforms/portcalls.py): a port not in the master by code or
name is taken from the vessel's position, decided ONCE per port call. Positions
mirror the 2026 Campos/Santos FPSO calls (FPSO P-70 / Carioca 2.6 nm apart)."""
import json
import math

import pytest

from geoforms.portcalls import CallPortCache, find_call, resolve_by_position
from geoforms.ports import PortResolver, distance_nm, parse_dm

V3 = {"format": 3, "refreshed": "2026-10-19T00:00:00+00:00", "rows": 4,
      "by_code": {"BRSSO": ["SAO SEBASTIAO"]}, "names": ["SAO SEBASTIAO", "FPSO P-70", "CARIOCA (FPSO)",
                                                          "P-70 DUPLICATE"],
      "positions": [["FPSO P-70", -24.95, -42.4667, 20553],
                    ["P-70 DUPLICATE", -24.95, -42.4667, 29305],      # same spot, higher PortId
                    ["CARIOCA (FPSO)", -24.9667, -42.5167, 29400],
                    ["SAO SEBASTIAO", -23.5, -45.3833, 25053]]}
WHY = "port - (FPSO P-70 (FPSO)) is not in the ports master - add it, then run with --fetch-ports"


@pytest.fixture
def resolver(tmp_path):
    p = tmp_path / "ports_cache.json"
    p.write_text(json.dumps(V3), encoding="utf-8")
    return PortResolver(cache_path=p)


def _row(n, et, at, deg=None, **extra):
    r = {"Id": str(n), "EventId": str(n), "EventType": et, "LocalTime": at,
         "UniversalTimeCoordinated": at, "Latitude": None, "Longitude": None}
    if deg:
        r["Latitude"], r["Longitude"] = str(math.radians(deg[0])), str(math.radians(deg[1]))
    r.update(extra)
    return r


AT_P70 = (-24.937, -42.458)          # 0.9 nm from FPSO P-70 (the 9 Oct noon)
FAR = (-24.70, -42.10)               # > 3 nm from everything
APPROACH = (-24.960, -42.635)        # arrival REPORT fix, 2-10 nm out


def _call(*mid, departed=True):
    rows = [_row(1, "NoonSea", "2026-10-08 12:00", FAR),
            _row(2, "EndOfSeaPassage", "2026-10-08 17:30", APPROACH), *mid]
    if departed:
        rows.append(_row(9, "BeginOfSeaPassage", "2026-10-10 11:30", APPROACH))
    return rows


def _resolve(rows, i, resolver, cache=None):
    return resolve_by_position(rows[i], rows, resolver, cache or CallPortCache(), WHY)


def test_parse_dm_and_distance():
    assert parse_dm("23 30' S") == -23.5 and parse_dm("04 29' E") == pytest.approx(4.4833, abs=1e-4)
    assert parse_dm("0") is None and parse_dm("1.5") is None and parse_dm("") is None
    assert distance_nm(0, 0, 0, 1) == pytest.approx(60.0, rel=1e-3)        # 1 deg of longitude


def test_nearest_respects_the_limit_and_prefers_the_lowest_port_id(resolver):
    assert resolver.nearest(*AT_P70, 3.0)[0] == "FPSO P-70"
    name, d = resolver.nearest(*FAR, 3.0)
    assert name is None and d > 3.0


def test_all_fast_event_decides_and_every_report_reuses_it(resolver):
    rows = _call(_row(3, "Arrival", "2026-10-08 20:00", AT_P70),
                 _row(4, "NoonPort", "2026-10-09 12:00", (-24.9667, -42.5167)))  # on top of CARIOCA
    cache = CallPortCache()
    assert _resolve(rows, 1, resolver, cache) == ("FPSO P-70", "")           # arrival report
    assert cache.get("2")["from"] == "all-fast event"
    assert _resolve(rows, 3, resolver, cache) == ("FPSO P-70", "")           # noon: cached, not CARIOCA
    assert _resolve(rows, 4, resolver, cache) == ("FPSO P-70", "")           # departure


def test_arrival_is_held_until_an_in_port_position_arrives(resolver):
    rows = _call(departed=False)                                             # only the arrival report
    port, why = _resolve(rows, 1, resolver)
    assert port is None and "waiting" in why and WHY in why


def test_first_in_port_noon_decides_when_the_all_fast_event_is_too_far(resolver):
    rows = _call(_row(3, "Arrival", "2026-10-08 20:00", FAR),
                 _row(4, "NoonPort", "2026-10-09 12:00", AT_P70),
                 _row(5, "NoonPort", "2026-10-10 12:00", (-24.9667, -42.5167)), departed=False)
    cache = CallPortCache()
    assert _resolve(rows, 1, resolver, cache) == ("FPSO P-70", "")           # held arrival now goes
    assert cache.get("2")["from"] == "in-port noon" and cache.get("2")["event_id"] == "4"


def test_unberthing_event_only_once_the_call_is_finished(resolver):
    mid = (_row(3, "Arrival", "2026-10-08 20:00", FAR), _row(4, "NoonPort", "2026-10-09 12:00", FAR),
           _row(5, "Departure", "2026-10-10 10:00", AT_P70))
    open_call = _call(*mid, departed=False)
    assert _resolve(open_call, 1, resolver)[0] is None                       # call still open
    done = _call(*mid)
    assert _resolve(done, 5, resolver) == ("FPSO P-70", "")


def test_nothing_within_the_limit_holds_for_the_master(resolver):
    rows = _call(_row(3, "Arrival", "2026-10-08 20:00", FAR), _row(4, "NoonPort", "2026-10-09 12:00", FAR))
    port, why = _resolve(rows, 4, resolver)
    assert port is None and "no master port within 3 nm" in why and "closest master port" in why


def test_report_positions_of_arrival_and_departure_are_never_used(resolver):
    rows = [_row(2, "EndOfSeaPassage", "2026-10-08 17:30", AT_P70),
            _row(9, "BeginOfSeaPassage", "2026-10-10 11:30", AT_P70)]
    assert _resolve(rows, 1, resolver)[0] is None


def test_rows_after_departure_are_not_in_the_call():
    rows = _call()
    assert find_call(rows[0], rows) is None
    assert [r["Id"] for r in find_call(rows[-1], rows)] == ["2", "9"]


def test_cache_is_written_only_when_persisting(tmp_path, resolver):
    rows = _call(_row(3, "Arrival", "2026-10-08 20:00", AT_P70))
    _resolve(rows, 1, resolver, CallPortCache("eagle_petrolina", persist=False, state_dir=tmp_path))
    assert not (tmp_path / "eagle_petrolina.port_calls.json").exists()        # dry run
    _resolve(rows, 1, resolver, CallPortCache("eagle_petrolina", persist=True, state_dir=tmp_path))
    saved = json.loads((tmp_path / "eagle_petrolina.port_calls.json").read_text(encoding="utf-8"))
    assert saved["2"]["port"] == "FPSO P-70"
    # a later run reads it back and never re-decides
    later = CallPortCache("eagle_petrolina", persist=True, state_dir=tmp_path)
    assert _resolve(_call(_row(3, "Arrival", "2026-10-08 20:00", FAR)), 1, resolver, later)[0] == "FPSO P-70"


def test_old_cache_without_positions_holds_with_a_refresh_hint(tmp_path):
    p = tmp_path / "ports_cache.json"
    p.write_text(json.dumps({**V3, "format": 2, "positions": None}), encoding="utf-8")
    port, why = _resolve(_call(_row(3, "Arrival", "2026-10-08 20:00", AT_P70)), 1, PortResolver(cache_path=p))
    assert port is None and "ports --refresh" in why
