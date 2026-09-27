"""Per-vessel config + shared mapping files for the Excel ingestion path.

A vessel is described by a small YAML in config/excel_vessels/. An incoming
workbook is routed to a config by matching its IMO column to `imo`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from ..config import REPO_ROOT

EXCEL_VESSELS_DIR = REPO_ROOT / "config" / "excel_vessels"
EXCEL_MAPPINGS_DIR = REPO_ROOT / "mappings" / "excel"
INBOX_DIR = REPO_ROOT / "excel_new"
INGESTED_DIR = REPO_ROOT / "excel_ingested"

# Excel `Form Identifier` -> HTML form id, used when a vessel YAML has no
# `form_types` block. These are the standard form build's ids; other builds (e.g.
# the LNG performance-reporting forms) name them differently, so set
# `form_types` in the vessel YAML to match its own form HTML.
DEFAULT_FORM_TYPES = {
    "Noon At Sea": "NoonReportForm",
    "Noon In Port": "NoonReportForm",
    "Arrival": "ArrivalNoticeForm",
    "Departure": "DepartureNoticeForm",
}


def _read_yaml(path: Path) -> Any:
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@dataclass
class ExcelVesselConfig:
    key: str
    imo: str
    vessel_name: str
    vessel_code: str
    client_name: str
    form_html: Path
    fuel_types: list[str] = field(default_factory=list)
    # Excel Form Identifier (lower-cased) -> form id in this vessel's HTML.
    form_types: dict[str, str] = field(default_factory=dict)
    # Bunker form id in this vessel's HTML; None = auto-detect (see mapping.py).
    bunker_form_type: str | None = None
    # Report form field -> fixed value written on every report (when the form has it).
    constants: dict[str, str] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    def form_type_for(self, form_identifier: str) -> str | None:
        return self.form_types.get(str(form_identifier or "").strip().lower())

    @classmethod
    def from_file(cls, path: Path) -> "ExcelVesselConfig":
        d = _read_yaml(path) or {}
        return cls(
            key=d["key"],
            imo=str(d["imo"]).strip(),
            vessel_name=d.get("vessel_name", ""),
            vessel_code=d.get("vessel_code", ""),
            client_name=d.get("client_name", "Geoserve"),
            form_html=(REPO_ROOT / d["form_html"]).resolve(),
            fuel_types=[str(x) for x in (d.get("fuel_types") or [])],
            form_types={str(k).strip().lower(): str(v).strip()
                        for k, v in (d.get("form_types") or DEFAULT_FORM_TYPES).items()},
            bunker_form_type=(str(d["bunker_form_type"]).strip()
                              if d.get("bunker_form_type") else None),
            constants={str(k): str(v) for k, v in (d.get("constants") or {}).items()},
            raw=d,
        )


def list_excel_vessels() -> list[ExcelVesselConfig]:
    if not EXCEL_VESSELS_DIR.exists():
        return []
    return [ExcelVesselConfig.from_file(p) for p in sorted(EXCEL_VESSELS_DIR.glob("*.yaml"))]


def vessel_for_imo(imo: str) -> ExcelVesselConfig | None:
    want = str(imo).strip()
    # tolerate a trailing '.0' from a numeric IMO cell
    if want.endswith(".0"):
        want = want[:-2]
    for v in list_excel_vessels():
        if v.imo == want:
            return v
    return None


@lru_cache(maxsize=1)
def load_column_map() -> dict[str, Any]:
    return _read_yaml(EXCEL_MAPPINGS_DIR / "columns.yaml") or {}


@lru_cache(maxsize=1)
def load_fuel_aliases() -> list[dict]:
    return _read_yaml(EXCEL_MAPPINGS_DIR / "fuel_aliases.yaml") or []
