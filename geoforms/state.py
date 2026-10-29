"""Per-vessel local state, persisted to state/<vessel>.json.

Why we need it (answer to the user's question): a trigger fetches only the
NEW rows (incremental on ReportingTime), so:
  * we must remember the WATERMARK (max ReportingTime already processed) to know
    what's new and to avoid re-emailing the same report, and
  * we must remember the PREVIOUS report snapshot (its time + per-fuel ROB) so
    the proration coverage window and opening ROB can be computed even when the
    previous report is no longer in the current extract.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import REPO_ROOT

STATE_DIR = REPO_ROOT / "state"


@dataclass
class VesselState:
    last_reporting_time: str | None = None       # informational: max ReportingTime seen
    sent_ids: list[str] = field(default_factory=list)   # reports actually DELIVERED (never re-send)
    last_report: dict[str, Any] | None = None    # snapshot for proration continuity
    # Bunker reports DELIVERED, one key per bunkering (its fuels.BdnDateTime, the
    # group key of one bunker form) - checked like sent_ids. None = a state written
    # before per-bunker tracking: the pipeline seeds it once (pipeline._seed_sent_bunkers).
    sent_bunkers: list[str] | None = None
    # Legacy bunker watermark (max BdnDateTime sent before per-bunker tracking).
    # No longer advanced; only used to seed sent_bunkers.
    last_bdn_time: str | None = None

    def to_json(self) -> dict:
        return {
            "last_reporting_time": self.last_reporting_time,
            "sent_ids": self.sent_ids[-5000:],   # cap (years of daily reports)
            "last_report": self.last_report,
            "sent_bunkers": self.sent_bunkers,
            "last_bdn_time": self.last_bdn_time,
        }


def _path(vessel_key: str) -> Path:
    return STATE_DIR / f"{vessel_key}.json"


def load_state(vessel_key: str) -> VesselState:
    p = _path(vessel_key)
    if not p.exists():
        return VesselState()
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return VesselState()
    return VesselState(
        last_reporting_time=d.get("last_reporting_time"),
        sent_ids=d.get("sent_ids") or d.get("processed_ids") or [],   # back-compat
        last_report=d.get("last_report"),
        sent_bunkers=d.get("sent_bunkers"),
        last_bdn_time=d.get("last_bdn_time"),
    )


def save_state(vessel_key: str, state: VesselState) -> None:
    """Persist atomically (temp file + os.replace) and keep a .bak, so the frequent
    per-send incremental saves can never leave a half-written/corrupt state file."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    p = _path(vessel_key)
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(state.to_json(), indent=1), encoding="utf-8")
    if p.exists():
        try:
            os.replace(p, Path(str(p) + ".bak"))
        except OSError:
            pass
    os.replace(tmp, p)
