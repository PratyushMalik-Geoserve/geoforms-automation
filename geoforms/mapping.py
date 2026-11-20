"""Load and represent the field-mapping files (mappings/*.yaml).

A mapping file binds each *form field* to a *data source* (a CSV column, or a
list of columns) plus an optional transform. Files may `include:` another file
(e.g. `_common`) whose entries are the base; the including file overrides/extends.

Mapping entry forms (all valid):

    # shorthand: just a column name, transform auto-chosen from the field type
    steaminghours: SeaPassageTime

    # full form
    latitude:
      source: Latitude
      transform: decimal_deg_to_lat
      note: "decimal degrees -> DD MM' SS\" N/S"

    # a constant value (no data lookup)
    refugeportcall: {const: "No"}

    # multiple source columns fed to a transform expecting a list
    reporttime:
      source: [LocalTime, UniversalTimeCoordinated]
      transform: iso_datetime_from_local_utc

    # a second source tried when the first gives no value
    swelldirection:
      source: SwellDirection
      transform: radians_to_degrees
      fallback: {source: Weather.Swell1WaveDir, table: eventdata, transform: radians_to_degrees}

Reserved keys on a full entry: source, const, transform, note, verify, default,
table (from), fallback. Everything else (precision, factor, by, values, ...) is
passed to the transform as keyword arguments.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .config import REPO_ROOT

_RESERVED = {"source", "const", "transform", "note", "verify", "default", "table", "fallback"}


@dataclass
class FieldMapping:
    field_name: str
    source: Any = None                 # str | list[str] | None
    const: Any = None
    has_const: bool = False
    transform: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    default: Any = None
    note: str = ""
    verify: bool = False
    table: str | None = None           # override which CSV table to read source from
    fallback: "FieldMapping | None" = None   # tried when this entry yields no value


@dataclass
class ReportMapping:
    report: str
    form_id: str
    source_table: str
    event_types: list[str]
    fields: dict[str, FieldMapping]
    tables: dict[str, dict]            # form table field -> builder config
    raw: dict[str, Any]


def _mapping_path(name: str, mappings_dir: Path) -> Path:
    p = mappings_dir / f"{name}.yaml"
    if not p.exists():
        raise FileNotFoundError(f"Mapping file not found: {p}")
    return p


def _parse_entry(name: str, spec: Any) -> FieldMapping:
    if spec is None:
        return FieldMapping(name)
    if isinstance(spec, (str, int, float)):
        # shorthand -> a plain column name
        return FieldMapping(name, source=str(spec))
    if isinstance(spec, list):
        return FieldMapping(name, source=spec)
    if isinstance(spec, dict):
        has_const = "const" in spec
        params = {k: v for k, v in spec.items() if k not in _RESERVED}
        return FieldMapping(
            field_name=name,
            source=spec.get("source"),
            const=spec.get("const"),
            has_const=has_const,
            transform=spec.get("transform"),
            params=params,
            default=spec.get("default"),
            note=spec.get("note", ""),
            verify=bool(spec.get("verify", False)),
            table=spec.get("table"),
            fallback=(_parse_entry(name, spec["fallback"]) if spec.get("fallback") else None),
        )
    raise ValueError(f"Bad mapping entry for '{name}': {spec!r}")


def _load_raw(name: str, mappings_dir: Path, _seen: set[str] | None = None) -> dict:
    """Load a mapping file, resolving a single-level (or chained) `include`."""
    _seen = _seen or set()
    if name in _seen:
        raise ValueError(f"Circular include involving '{name}'")
    _seen.add(name)
    with _mapping_path(name, mappings_dir).open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}

    base_fields: dict[str, Any] = {}
    base_tables: dict[str, Any] = {}
    inc = data.get("include")
    if inc:
        for incname in ([inc] if isinstance(inc, str) else inc):
            base = _load_raw(incname, mappings_dir, _seen)
            base_fields.update(base.get("fields") or {})
            base_tables.update(base.get("tables") or {})

    merged_fields = {**base_fields, **(data.get("fields") or {})}
    merged_tables = {**base_tables, **(data.get("tables") or {})}
    data["fields"] = merged_fields
    data["tables"] = merged_tables
    return data


def load_mapping(report: str, mappings_dir: Path | None = None) -> ReportMapping:
    mappings_dir = mappings_dir or (REPO_ROOT / "mappings")
    data = _load_raw(report, mappings_dir)
    meta = data.get("meta") or {}
    fields = {name: _parse_entry(name, spec) for name, spec in (data["fields"]).items()}
    return ReportMapping(
        report=meta.get("report", report),
        form_id=meta.get("form_id", ""),
        source_table=meta.get("source_table", "logabstractentries"),
        event_types=meta.get("event_types", []) or [],
        fields=fields,
        tables=data.get("tables") or {},
        raw=data,
    )
