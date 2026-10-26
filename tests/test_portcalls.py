"""Port-call fallback (geoforms/portcalls.py): a port not in the master by code or
name is taken from the vessel's position, decided ONCE per port call. Positions
mirror the 2026 Campos/Santos FPSO calls (FPSO P-70 / Carioca 2.6 nm apart)."""
import csv
import json
import math

import pytest

from geoforms.portcalls import (CallPortCache, PortDecisions, find_call, resolve_by_position,
                                seed_locks, sent_port)
from geoforms.portcheck import (add_action, apply_port_review, group_ports_to_add,
                                write_port_review, write_ports_to_add)
from geoforms.ports import PortResolver, distance_nm, format_dm, parse_dm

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
FAR = (-24.70, -42.10)               # > 5 nm from everything (~24 nm from FPSO P-70)
NEAR_P70 = (-24.8833, -42.4667)      # 4 nm north of FPSO P-70: beyond 3 nm, within 5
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
    assert port is None and "no master port within 5 nm" in why and "closest master port" in why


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


def test_format_dm_round_trips_through_parse_dm():
    assert format_dm(27.75, True) == "27 45' N" and format_dm(-96.35, False) == "96 21' W"
    assert format_dm(-24.9999, True) == "25 00' S"                           # minute roll-over
    assert parse_dm(format_dm(-42.4667, False)) == pytest.approx(-42.4667, abs=1 / 60)


def test_unresolved_call_records_what_the_master_needs(resolver):
    rows = _call(_row(3, "Arrival", "2026-10-08 20:00", FAR), _row(4, "NoonPort", "2026-10-09 12:00", FAR))
    cache = CallPortCache()
    for i in (1, 4, 4):                                                      # arrival + departure (twice)
        resolve_by_position(rows[i], rows, resolver, cache, WHY, code="FPSO X (STS)", name=None)
    e = cache.unresolved["2"]
    assert e["position"] == pytest.approx(FAR) and e["position_from"] == "all-fast event"
    assert e["code"] == "FPSO X (STS)" and e["departure"] and e["spread_nm"] == 0
    assert e["held"] == ["EndOfSeaPassage 2026-10-08 17:30", "BeginOfSeaPassage 2026-10-10 11:30"]
    assert e["nearest"][0][0] == "FPSO P-70" and len(e["nearest"]) == 3      # one entry per name
    assert not CallPortCache().unresolved                                    # resolved calls: nothing


def _entry(vessel, arrival, pos, name, spread=0.0, departure="2026-10-10 11:30", src="all-fast event"):
    return {"vessel": vessel, "call": arrival, "code": name, "name": "", "arrival": arrival,
            "departure": departure, "position": pos, "position_from": src,
            "spread_nm": spread, "nearest": [("CORPUS CHRISTI LZ", 5.1)], "held": [f"NoonPort {arrival}"]}


def test_sts_calls_at_one_spot_are_one_port_to_add_by_position(tmp_path):
    entries = [_entry("eagle_halifax", "2026-10-07", (27.75, -96.35), "MARAN ATALANTA (STS)"),
               # an approach noon 5 nm off: the all-fast position still decides
               _entry("eagle_halifax", "2026-10-13", (27.75, -96.35), "HAKUSAN (STS)", spread=5.0),
               _entry("eagle_hamilton", "2026-10-03", (34.11, -126.01), "EEZ (UNSPECIFIED)", spread=214.0,
                      src="in-port noon")]
    groups = group_ports_to_add(entries)
    assert [len(g) for g in groups] == [1, 2]                                # sorted by arrival
    sts = add_action(groups[1])
    assert "add a port at 27 45' N, 96 21' W" in sts and "2 different names" in sts
    assert "CORPUS CHRISTI LZ (5.1 nm away)" in sts
    assert "by name" in add_action(groups[0]) and "'EEZ (UNSPECIFIED)'" in add_action(groups[0])
    path, _ = write_ports_to_add(entries, tmp_path)
    text = path.read_text(encoding="utf-8-sig")
    assert path.name.startswith("ports_to_add_") and "27 45' N" in text and "HAKUSAN (STS)" in text


def test_open_call_is_flagged_as_possibly_resolving_later():
    assert "still open" in add_action([_entry("v", "2026-10-07", (27.75, -96.35), "X", departure="")])


def test_a_sent_port_locks_the_call_whatever_the_source_says_later(tmp_path, resolver):
    rows = _call(_row(3, "Arrival", "2026-10-08 20:00", FAR), _row(4, "NoonPort", "2026-10-09 12:00", FAR))
    cache = CallPortCache("eagle_hamilton", persist=True, state_dir=tmp_path)
    assert sent_port(rows[3], rows, cache) is None                          # nothing sent yet
    cache.lock("2", "VALDEZ", "EndOfSeaPassage 2026-10-08 17:30")
    cache.lock("2", "OTHER", "NoonPort 2026-10-09 12:00")                   # first send wins
    later = CallPortCache("eagle_hamilton", persist=True, state_dir=tmp_path)
    assert sent_port(rows[4], rows, later) == "VALDEZ"                      # departure, next run
    assert sent_port(rows[0], rows, later) is None                          # at sea: no call
    assert _resolve(rows, 4, resolver, later) == ("VALDEZ", "")
    assert later.get("2")["from"] == "name/code match" and later.get("2")["sent_form"].startswith("EndOf")


def test_lock_keeps_how_a_position_decided_port_was_found(resolver):
    rows = _call(_row(3, "Arrival", "2026-10-08 20:00", AT_P70))
    cache = CallPortCache()
    _resolve(rows, 1, resolver, cache)
    cache.lock("2", "FPSO P-70", "EndOfSeaPassage 2026-10-08 17:30")
    assert cache.get("2")["from"] == "all-fast event" and cache.get("2")["sent"]


def test_seed_locks_takes_the_earliest_sent_form_of_each_call():
    rows = _call(_row(3, "Arrival", "2026-10-08 20:00", FAR), _row(4, "NoonPort", "2026-10-09 12:00", FAR))
    sent_ports = {"2": "VALDEZ", "4": "EEZ (UNSPECIFIED)"}
    cache = CallPortCache()
    lines = seed_locks(rows, {"2", "4"}, lambda r: sent_ports.get(r["Id"]), cache)
    assert cache.get("2")["port"] == "VALDEZ" and lines[0]["ports"] == ["EEZ (UNSPECIFIED)", "VALDEZ"]
    assert lines[0]["unsent"] == ["BeginOfSeaPassage 2026-10-10 11:30"]
    assert seed_locks(rows, {"2", "4"}, lambda r: "X", cache) == []          # already locked
    done = CallPortCache()
    assert seed_locks(rows, {"2", "4", "9"}, lambda r: "X", done) == [] and not done.calls  # all sent
    none = CallPortCache()
    assert seed_locks(rows, {"2"}, lambda r: None, none)[0]["port"] is None  # no JSON on disk
    assert not none.calls and seed_locks(rows, set(), lambda r: "X", none) == []


def test_a_noon_at_sea_inside_a_call_is_not_a_port_position(resolver):
    rows = _call(_row(4, "NoonSea", "2026-10-09 12:00", AT_P70), departed=False)
    assert _resolve(rows, 1, resolver)[0] is None


def test_unresolved_call_keeps_the_reported_port_name(resolver):
    rows = _call(_row(3, "Arrival", "2026-10-08 20:00", FAR))
    cache = CallPortCache()
    resolve_by_position(rows[1], rows, resolver, cache, WHY, code="", name="Maran Atalanta (STS)")
    assert cache.unresolved["2"]["name"] == "MARAN ATALANTA (STS)"


# ---- 5 nm limit + the port review (PortDecisions, write/apply_port_review) ---- #
def test_limit_is_5_nm_by_default_and_the_cache_carries_the_setting(resolver):
    rows = _call(_row(3, "Arrival", "2026-10-08 20:00", NEAR_P70))
    assert _resolve(rows, 1, resolver) == ("FPSO P-70", "")                  # 4 nm: matched
    tight = CallPortCache()
    tight.max_nm = 3.0
    assert _resolve(rows, 1, resolver, tight)[0] is None                     # settings at 3 nm


def _held_call():
    return _call(_row(3, "Arrival", "2026-10-08 20:00", FAR), _row(4, "NoonPort", "2026-10-09 12:00", FAR))


def _review(tmp_path, resolver, decision="", use_port="", vessel="eagle_hamilton"):
    """Run the held call through a poll-like pass, write the review CSV, fill it in."""
    rows = _held_call()
    cache = CallPortCache()
    cache.decisions = PortDecisions("eagle_hamilton", decisions_dir=tmp_path)
    resolve_by_position(rows[1], rows, resolver, cache, WHY, name="STS, SOMEWHERE")
    entries = [{"vessel": vessel, "call": k, **e} for k, e in cache.unresolved.items()]
    path, n = write_port_review(entries, tmp_path, decisions_dir=tmp_path)
    with path.open(encoding="utf-8-sig", newline="") as fh:
        table = list(csv.DictReader(fh))
    for r in table:
        r["Decision"], r["Use port"] = decision, use_port
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(table[0]))
        w.writeheader()
        w.writerows(table)
    return rows, path, n, table


def test_review_csv_has_one_row_per_finished_held_call(tmp_path, resolver):
    _, _, n, table = _review(tmp_path, resolver)
    assert n == 1 and table[0]["Call ID"] == "2" and table[0]["Reported port"] == "STS, SOMEWHERE"
    # the PortTo code field usually carries the NAME; only a real UNLOCODE is a code
    by_code = [{"vessel": "eagle_hamilton", "call": "8", "departure": "d", "arrival": "a",
                "code": "STS, SHADEN", "name": "", "held": [], "position": None,
                "position_from": "", "nearest": []},
               {"vessel": "eagle_hamilton", "call": "9", "departure": "d", "arrival": "b",
                "code": "THMTP", "name": "", "held": [], "position": None,
                "position_from": "", "nearest": []}]
    with write_port_review(by_code, tmp_path / "c")[0].open(encoding="utf-8-sig", newline="") as fh:
        got = [(r["Reported port"], r["Reported UNLOCODE"]) for r in csv.DictReader(fh)]
    assert got == [("STS, SHADEN", ""), ("THMTP", "THMTP")]
    assert table[0]["Nearest master port"] == "FPSO P-70" and float(table[0]["Distance (nm)"]) > 5
    open_call = [{"vessel": "eagle_hamilton", "call": "7", "departure": "", "arrival": "x"}]
    assert write_port_review(open_call, tmp_path / "o")[1] == 0              # open calls left out


def test_accepted_review_sends_the_whole_call_with_the_nearest_port(tmp_path, resolver):
    rows, path, _, _ = _review(tmp_path, resolver, decision="Accept")
    counts, errors = apply_port_review(path, resolver, decisions_dir=tmp_path)
    assert not errors and counts["eagle_hamilton"]["accept"] == 1
    saved = json.loads((tmp_path / "eagle_hamilton.json").read_text(encoding="utf-8"))
    assert saved["2"]["decision"] == "accept" and saved["2"]["port"] == "FPSO P-70"
    later = CallPortCache()                                                  # the next poll
    later.decisions = PortDecisions("eagle_hamilton", decisions_dir=tmp_path)
    assert _resolve(rows, 1, resolver, later) == ("FPSO P-70", "")
    assert _resolve(rows, 3, resolver, later) == ("FPSO P-70", "")           # every report of the call


def test_use_port_accepts_another_master_name(tmp_path, resolver):
    rows, path, _, _ = _review(tmp_path, resolver, use_port="carioca (fpso)")
    assert apply_port_review(path, resolver, decisions_dir=tmp_path)[1] == []
    later = CallPortCache()
    later.decisions = PortDecisions("eagle_hamilton", decisions_dir=tmp_path)
    assert _resolve(rows, 1, resolver, later) == ("CARIOCA (FPSO)", "")


def test_rejected_review_keeps_the_call_held_and_listed(tmp_path, resolver):
    rows, path, _, _ = _review(tmp_path, resolver, decision="reject")
    apply_port_review(path, resolver, decisions_dir=tmp_path)
    later = CallPortCache()
    later.decisions = PortDecisions("eagle_hamilton", decisions_dir=tmp_path)
    port, why = _resolve(rows, 1, resolver, later)
    assert port is None and "rejected in the port review" in why and "2" in later.unresolved
    entries = [{"vessel": "eagle_hamilton", "call": k, **e} for k, e in later.unresolved.items()]
    again = write_port_review(entries, tmp_path / "next", decisions_dir=tmp_path)[0]
    with again.open(encoding="utf-8-sig", newline="") as fh:
        assert next(csv.DictReader(fh))["Decision"] == "reject"              # pre-filled


def test_bad_rows_write_nothing(tmp_path, resolver):
    _, path, _, _ = _review(tmp_path, resolver, decision="maybe")
    counts, errors = apply_port_review(path, resolver, decisions_dir=tmp_path)
    assert errors and "not accept / reject" in errors[0] and not counts
    _, path, _, _ = _review(tmp_path, resolver, use_port="NOT A PORT")
    assert "not a ports-master name" in apply_port_review(path, resolver, decisions_dir=tmp_path)[1][0]
    _, path, _, _ = _review(tmp_path, resolver, decision="accept", vessel="eagle_nope")
    assert "unknown vessel" in apply_port_review(path, resolver, decisions_dir=tmp_path,
                                                 vessels={"eagle_hamilton"})[1][0]
    assert not (tmp_path / "eagle_hamilton.json").exists()
