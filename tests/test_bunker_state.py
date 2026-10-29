"""Per-bunker state (state.sent_bunkers) and the one-off migration of a state that
only had the old bunker watermark (pipeline._seed_sent_bunkers)."""
import json
import os
import time
from types import SimpleNamespace

import geoforms.state as S
from geoforms.pipeline import _seed_sent_bunkers


def _settings(out):
    return SimpleNamespace(path=lambda key: out)


def _source(out, stem, bdn, mtime):
    d = out / "eagle_halifax" / "source"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{stem}.csv"
    p.write_text(f"Id,BdnDateTime,TypeKey\n1,{bdn},DMA\n", encoding="utf-8")
    os.utime(p, (mtime, mtime))


def test_sent_bunkers_round_trips_and_old_states_load_as_none(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "STATE_DIR", tmp_path)
    S.save_state("v", S.VesselState(sent_bunkers=["2025-01-28 06:36:00+00:00"]))
    assert S.load_state("v").sent_bunkers == ["2025-01-28 06:36:00+00:00"]
    (tmp_path / "old.json").write_text(json.dumps({"sent_ids": [], "last_bdn_time": "x"}), encoding="utf-8")
    assert S.load_state("old").sent_bunkers is None                          # -> seeded once


def test_seed_counts_only_bunkers_a_live_send_left_behind(tmp_path, monkeypatch):
    out, states = tmp_path / "output", tmp_path / "state"
    monkeypatch.setattr(S, "STATE_DIR", states)
    st = S.VesselState(last_bdn_time="2026-10-15 00:00:00+00:00")
    S.save_state("eagle_halifax", st)
    saved = (states / "eagle_halifax.json").stat().st_mtime
    _source(out, "bunker_2025-12-16T2116", "2025-12-17 03:16:00+00:00", saved - 100)   # sent
    _source(out, "bunker_2026-10-14T1900", "2026-10-15 00:00:00+00:00", saved - 10)    # sent (= watermark)
    _source(out, "bunker_2026-10-20T0800", "2026-10-20 08:00:00+00:00", saved - 10)    # dry run past watermark
    _source(out, "bunker_2024-12-01T1742", "2024-12-01 17:42:00+00:00", saved + 100)   # built after the save
    assert _seed_sent_bunkers(_settings(out), "eagle_halifax", st) == [
        "2025-12-17 03:16:00+00:00", "2026-10-15 00:00:00+00:00"]


def test_no_watermark_or_no_state_file_seeds_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "STATE_DIR", tmp_path / "state")
    out = tmp_path / "output"
    _source(out, "bunker_2025-12-16T2116", "2025-12-17 03:16:00+00:00", time.time() - 100)
    assert _seed_sent_bunkers(_settings(out), "eagle_halifax", S.VesselState()) == []
    assert _seed_sent_bunkers(_settings(out), "eagle_halifax",
                              S.VesselState(last_bdn_time="2026-10-15")) == []      # no state file
