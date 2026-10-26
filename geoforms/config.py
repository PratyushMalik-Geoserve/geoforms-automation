"""Configuration loading: repo paths, .env, global settings, per-vessel files.

Kept intentionally dependency-light (no python-dotenv). Precedence for runtime
values is: CLI flags > process env / .env > settings.yaml > built-in defaults.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# Repo root = the folder that contains this package.
REPO_ROOT = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------- #
# .env
# --------------------------------------------------------------------------- #
def load_dotenv(path: Path | None = None) -> dict[str, str]:
    """Read a .env file into os.environ (without overriding already-set vars).

    Returns the dict of values found in the file. Missing file -> {}.
    """
    path = path or (REPO_ROOT / ".env")
    found: dict[str, str] = {}
    if not path.exists():
        return found
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        found[key] = val
        os.environ.setdefault(key, val)
    return found


def env(name: str, default: str | None = None) -> str | None:
    val = os.environ.get(name, default)
    if val is not None:
        val = val.strip()
    return val or default


def env_bool(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None or val.strip() == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "y", "on")


# --------------------------------------------------------------------------- #
# YAML helpers
# --------------------------------------------------------------------------- #
def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


# Built-in defaults so the app still runs if settings.yaml is minimal.
_DEFAULT_SETTINGS: dict[str, Any] = {
    "paths": {
        "data_dir": "data",
        "output_dir": "output",
        "forms_dir": "forms",
        "mappings_dir": "mappings",
    },
    "fetch": {
        "lookback_days": 3,
        "ship_id_column": "ShipId",
        "max_concurrent_downloads": 1,
        "date_columns": {
            # ReportingTime = when the report was submitted/received -> the right
            # incremental key for detecting NEW reports on each trigger.
            "silver_slog_logabstractentries": ["ReportingTime", "timestamp"],
            "silver_slog_fuels": ["BdnDateTime", "timestamp"],
            # The event's own time, never LastChangedOn (a later edit would drop
            # the row out of a bounded --until window).
            "silver_slog_eventreports": ["Utc", "timestamp"],
            "silver_slog_billofladings": ["BillingDate", "timestamp"],
        },
        "full_export_tables": [
            "silver_slog_voyages",
            "silver_slog_ships",
            "silver_slog_managementdata",
            "silver_slog_operatingmaterials",
            "silver_slog_officers",
            "silver_slog_configurations",
        ],
        "export_unmapped_in_full": False,
        "archive": True,   # keep every fetch under data/<vessel>/_archive/<date>/
    },
    "selection": {
        "default_date": "yesterday",
        "time_column_local": "LocalTime",
        "time_column_utc": "UniversalTimeCoordinated",
        "prefer": "latest",
    },
    "completeness": {
        # Send a report only once its window is COMPLETE (predecessor + all
        # events present). Hold incomplete ones and re-check each run; after
        # hold_days, flag as 'stuck' for an analyst (never auto-send incomplete).
        "enabled": True,
        "hold_days": 21,
    },
    "email": {
        "trust_form_recipient": True,
        "subject_prefix": "Geoserve Forms",
        "body_format": "html",
        "source_copy_to": "",
        "source_copy_subject_prefix": "GeoForms source data",
    },
    "runtime": {"dry_run": True, "write_debug_json": True},
    "ports": {
        # A port not matched by code/name is taken from the vessel's position: the
        # closest master port within this many nm (portcalls.py).
        "max_distance_nm": 5.0,
    },
}


@dataclass
class Settings:
    raw: dict[str, Any]

    @property
    def paths(self) -> dict[str, str]:
        return self.raw["paths"]

    @property
    def fetch(self) -> dict[str, Any]:
        return self.raw["fetch"]

    @property
    def selection(self) -> dict[str, Any]:
        return self.raw["selection"]

    @property
    def completeness(self) -> dict[str, Any]:
        return self.raw.get("completeness", {"enabled": True, "hold_days": 21})

    @property
    def email(self) -> dict[str, Any]:
        return self.raw["email"]

    @property
    def runtime(self) -> dict[str, Any]:
        return self.raw["runtime"]

    @property
    def ports(self) -> dict[str, Any]:
        return self.raw.get("ports", {"max_distance_nm": 5.0})

    def path(self, key: str) -> Path:
        """Resolve a configured path (data_dir, output_dir, ...) to an absolute Path."""
        return (REPO_ROOT / self.paths[key]).resolve()


def load_settings(path: Path | None = None) -> Settings:
    """Load settings.yaml merged over built-in defaults. Falls back to the
    example file if settings.yaml is absent."""
    if path is None:
        cand = REPO_ROOT / "config" / "settings.yaml"
        path = cand if cand.exists() else REPO_ROOT / "config" / "settings.example.yaml"
    merged = _deep_merge(_DEFAULT_SETTINGS, _read_yaml(path)) if path.exists() else dict(_DEFAULT_SETTINGS)
    return Settings(merged)


# --------------------------------------------------------------------------- #
# Vessel config
# --------------------------------------------------------------------------- #
@dataclass
class VesselConfig:
    key: str
    ship_id: int
    imo: str
    vessel_name: str
    vessel_code: str
    client_name: str
    is_barge: bool
    form_html: Path
    reports: dict[str, str]
    master_first: str = ""
    master_last: str = ""
    delta_sharing_profile: Path | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_file(cls, path: Path) -> "VesselConfig":
        d = _read_yaml(path)
        reports = d.get("reports") or {}
        # Allow reports as a list (defaults to <Report>Form naming) or a dict.
        if isinstance(reports, list):
            reports = {r: None for r in reports}
        master = d.get("master") or {}
        profile = d.get("delta_sharing_profile")
        return cls(
            key=d["key"],
            ship_id=int(d["ship_id"]),
            imo=str(d["imo"]),
            vessel_name=d["vessel_name"],
            vessel_code=d.get("vessel_code", ""),
            client_name=d.get("client_name", "Geoserve"),
            is_barge=bool(d.get("is_barge", False)),
            form_html=(REPO_ROOT / d["form_html"]).resolve(),
            reports=reports,
            master_first=(master.get("first_name") or ""),
            master_last=(master.get("last_name") or ""),
            delta_sharing_profile=(REPO_ROOT / profile).resolve() if profile else None,
            raw=d,
        )


def load_vessel(key: str) -> VesselConfig:
    path = REPO_ROOT / "config" / "vessels" / f"{key}.yaml"
    return VesselConfig.from_file(path)


def list_vessels() -> list[str]:
    vdir = REPO_ROOT / "config" / "vessels"
    return sorted(p.stem for p in vdir.glob("*.yaml")) if vdir.exists() else []
