"""Bunker reports held for their port go through the same port review as port
calls (portcalls.resolve_bunkering, pipeline._bdn_port): BDN code / name, else the
nearest master port to the bunkering position, else the analyst's decision keyed
"bunker:<BdnDateTime>" in the port_review CSV / config/port_decisions."""
import csv
import json
import math

import pytest

import geoforms.ports as ports_mod
from geoforms.pipeline import _bdn_port
from geoforms.portcalls import CallPortCache, PortDecisions, bunker_key, resolve_bunkering
from geoforms.portcheck import apply_port_review, write_port_review
from geoforms.ports import PortResolver

V3 = {"format": 3, "refreshed": "2026-10-19T00:00:00+00:00", "rows": 2,
      "by_code": {"USHOU": ["HOUSTON"]}, "names": ["HOUSTON", "GALVESTON"],
      "positions": [["HOUSTON", 29.75, -95.10, 1], ["GALVESTON", 29.30, -94.80, 2]]}
BDN = "2025-03-06 16:48:00+00:00"
KEY = bunker_key(BDN)
NEAR_HOU = (29.7383, -95.1255)       # the EAGLE HALIFAX Houston STS: ~1.4 nm from HOUSTON
FAR = (28.50, -93.50)                # Gulf, > 5 nm from both


@pytest.fixture
def resolver(tmp_path, monkeypatch):
    p = tmp_path / "ports_cache.json"
    p.write_text(json.dumps(V3), encoding="utf-8")
    r = PortResolver(cache_path=p)
    monkeypatch.setattr(ports_mod, "get_resolver", lambda: r)
    return r


def _rad(deg):
    return {"Latitude": math.radians(deg[0]), "Longitude": math.radians(deg[1])}


def _fuels(deg=None, **loc):
    """A fuels row whose BdnLocation is an STS spot (no UNLOCODE / PortName)."""
    bl = {"Kind": "NamedGeographic", "OtherLocationName": "HOUSTON", "OtherLocationType": "STS",
          "PortName": None, "Unlocode": None, **(_rad(deg) if deg else {}), **loc}
    return {"BdnDateTime": BDN, "BdnLocation": json.dumps(bl)}


def _cache(tmp_path):
    c = CallPortCache()
    c.decisions = PortDecisions("eagle_halifax", decisions_dir=tmp_path)
    return c


def test_bdn_unlocode_still_wins(tmp_path, resolver):
    assert _bdn_port(_fuels(FAR, Unlocode="USHOU"), cache=_cache(tmp_path)) == ("HOUSTON", "")


def test_sts_spot_within_the_limit_takes_the_nearest_master_port(tmp_path, resolver):
    assert _bdn_port(_fuels(NEAR_HOU), cache=_cache(tmp_path)) == ("HOUSTON", "")
    # no position in BdnLocation: the matched Bunkering event's position is used
    ev = {"EventType": "Bunkering", **{k: str(v) for k, v in _rad(NEAR_HOU).items()}}
    assert _bdn_port(_fuels(), ev, _cache(tmp_path)) == ("HOUSTON", "")


def test_without_a_cache_the_old_hold_is_kept(resolver):
    port, why = _bdn_port(_fuels(NEAR_HOU))
    assert port is None and "no port UNLOCODE or name" in why


def test_far_bunkering_is_held_and_listed_for_review(tmp_path, resolver):
    cache = _cache(tmp_path)
    port, why = _bdn_port(_fuels(FAR), cache=cache, form="Bunker 2025-03-06 10:48")
    assert port is None and "bunkering position" in why
    e = cache.unresolved[KEY]
    assert e["name"] == "HOUSTON" and e["arrival"] == e["departure"] == BDN[:16]
    assert e["position_from"] == "bunkering location (BDN)" and e["held"] == ["Bunker 2025-03-06 10:48"]
    path, n = write_port_review([{"vessel": "eagle_halifax", "call": KEY, **e}], tmp_path)
    with path.open(encoding="utf-8-sig", newline="") as fh:
        row = next(csv.DictReader(fh))
    assert n == 1 and row["Call ID"] == KEY and row["Nearest master port"] == "GALVESTON"


def _review(tmp_path, resolver, decision="", use_port="", deg=FAR):
    cache = _cache(tmp_path)
    _bdn_port(_fuels(deg), cache=cache, form="Bunker x")
    entries = [{"vessel": "eagle_halifax", "call": k, **e} for k, e in cache.unresolved.items()]
    path, _ = write_port_review(entries, tmp_path, decisions_dir=tmp_path)
    with path.open(encoding="utf-8-sig", newline="") as fh:
        table = list(csv.DictReader(fh))
    for r in table:
        r["Decision"], r["Use port"] = decision, use_port
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(table[0]))
        w.writeheader()
        w.writerows(table)
    counts, errors = apply_port_review(path, resolver, decisions_dir=tmp_path)
    assert not errors
    return counts


def test_accepted_bunker_is_sent_with_the_nearest_port(tmp_path, resolver):
    assert _review(tmp_path, resolver, decision="accept")["eagle_halifax"]["accept"] == 1
    saved = json.loads((tmp_path / "eagle_halifax.json").read_text(encoding="utf-8"))
    assert saved[KEY]["port"] == "GALVESTON"
    assert _bdn_port(_fuels(FAR), cache=_cache(tmp_path)) == ("GALVESTON", "")      # next poll


def test_use_port_and_no_position(tmp_path, resolver):
    _review(tmp_path, resolver, use_port="houston", deg=None)
    port, _ = _bdn_port(_fuels(), cache=_cache(tmp_path))
    assert port == "HOUSTON"


def test_rejected_bunker_stays_held_and_listed(tmp_path, resolver):
    _review(tmp_path, resolver, decision="reject")
    cache = _cache(tmp_path)
    port, why = _bdn_port(_fuels(FAR), cache=cache, form="Bunker x")
    assert port is None and "rejected in the port review" in why and KEY in cache.unresolved


def test_resolve_bunkering_without_any_position(resolver):
    cache = CallPortCache()
    port, why = resolve_bunkering(KEY, [("bunkering event", None)], resolver, cache, "why",
                                  at=BDN[:16], form="Bunker x")
    assert port is None and "no bunkering position" in why
    assert cache.unresolved[KEY]["position"] is None and cache.unresolved[KEY]["nearest"] == []
