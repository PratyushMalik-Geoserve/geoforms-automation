"""Incremental data fetch from Databricks Delta Sharing, per vessel.

Refactor of the original DataDownloaderParallelFiltered.py into a callable
module. Same proven behaviour:
  * clear SSL_CERT_FILE/DIR so the Rust engine uses the OS trust store,
  * route Python TLS through truststore (corporate proxy CA),
  * push down a [date-range AND ShipId] predicate, then re-filter client-side,
  * write one CSV per table into data/<vessel>/.

The window is [end - lookback_days, end] inclusive. A small trailing overlap
means a late-arriving / edited report for the target day is still captured.
"""
from __future__ import annotations

import gc
import inspect
import json
import os
import re
from datetime import date, timedelta
from pathlib import Path

# --- TLS setup MUST happen before delta_sharing loads the Rust engine --------
for _var in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
    os.environ.pop(_var, None)
import truststore  # noqa: E402

truststore.inject_into_ssl()

import delta_sharing  # noqa: E402

from .config import Settings, VesselConfig  # noqa: E402


def _supports_predicate() -> bool:
    return "jsonPredicateHints" in inspect.signature(delta_sharing.load_as_pandas).parameters


def _resolve_date_column(table: str, date_columns: dict):
    """date_columns keyed by table name (e.g. silver_slog_logabstractentries) or
    a suffix of it. Value: "Col" or [Col, type]."""
    for key, spec in date_columns.items():
        if table == key or table.endswith(key) or key.endswith(table):
            if isinstance(spec, (list, tuple)):
                return spec[0], (spec[1] if len(spec) > 1 else "date")
            return spec, "date"
    return None, None


def _is_full_export(table: str, full_tables) -> bool:
    return any(table == t or table.endswith(t) or t.endswith(table) for t in full_tables)


def _date_children(column, col_type, start_str, end_excl_str):
    if col_type == "timestamp":
        start_val, end_val = f"{start_str} 00:00:00", f"{end_excl_str} 00:00:00"
    else:
        start_val, end_val = start_str, end_excl_str
    col = {"op": "column", "name": column, "valueType": col_type}
    return [
        {"op": "greaterThanOrEqual",
         "children": [col, {"op": "literal", "value": start_val, "valueType": col_type}]},
        {"op": "lessThan",
         "children": [col, {"op": "literal", "value": end_val, "valueType": col_type}]},
    ]


def _shipid_child(column, ship_ids, ship_type):
    def eq(v):
        return {"op": "equal", "children": [
            {"op": "column", "name": column, "valueType": ship_type},
            {"op": "literal", "value": str(v), "valueType": ship_type}]}
    return eq(ship_ids[0]) if len(ship_ids) == 1 else {"op": "or", "children": [eq(v) for v in ship_ids]}


def _build_predicate(date_col, date_type, ship_col, ship_ids, ship_type, start_str, end_excl_str):
    children = []
    if date_col is not None:
        children.extend(_date_children(date_col, date_type, start_str, end_excl_str))
    if ship_col is not None and ship_ids:
        children.append(_shipid_child(ship_col, ship_ids, ship_type))
    if not children:
        return None
    return json.dumps(children[0] if len(children) == 1 else {"op": "and", "children": children})


def _safe_name(schema, table) -> str:
    return re.sub(r'[<>:"/\\|?*]', "_", f"{schema}.{table}.csv")


def fetch_vessel_data(
    vessel: VesselConfig,
    settings: Settings,
    end: date | None = None,
    fresh: bool = False,
    profile_path: Path | None = None,
    start: date | None = None,
    quiet: bool = False,
) -> dict[str, Path]:
    """Download the tables this vessel needs into data/<vessel>/ and return
    {table_name: csv_path}.

    `start` overrides the window start (else end - lookback_days). The poller
    passes a watermark-derived start so a long API outage can't leave a gap.
    """
    import pandas as pd

    end = end or date.today()
    lookback = int(settings.fetch.get("lookback_days", 3))
    default_start = end - timedelta(days=lookback)
    start = min(start, default_start) if start else default_start
    end_excl = end + timedelta(days=1)
    start_str, end_excl_str = start.isoformat(), end_excl.isoformat()

    ship_col_name = settings.fetch.get("ship_id_column", "ShipId")
    ship_ids = [vessel.ship_id]
    date_columns = settings.fetch.get("date_columns", {})
    full_tables = settings.fetch.get("full_export_tables", [])
    export_unmapped = bool(settings.fetch.get("export_unmapped_in_full", False))

    profile = str(profile_path or vessel.delta_sharing_profile
                  or os.environ.get("DELTA_SHARING_PROFILE", "credentials/delta_sharing_profile.json"))
    if not Path(profile).exists():
        raise FileNotFoundError(f"Delta Sharing profile not found: {profile}")

    out_dir = settings.path("data_dir") / vessel.key
    out_dir.mkdir(parents=True, exist_ok=True)

    client = delta_sharing.SharingClient(profile)
    supports_pred = _supports_predicate()
    written: dict[str, Path] = {}

    print(f"[fetch] {vessel.key}: window {start_str}..{end.isoformat()} (ShipId {ship_ids})")

    for share in client.list_shares():
        for schema in client.list_schemas(share):
            for table in client.list_tables(schema):
                tname = table.name
                date_col, col_type = _resolve_date_column(tname, date_columns)
                full = _is_full_export(tname, full_tables)
                if date_col is None and not full and not export_unmapped:
                    continue

                out_path = out_dir / _safe_name(schema.name, tname)
                if out_path.exists() and not fresh:
                    written[tname] = out_path
                    if not quiet:
                        print(f"[fetch]   skip (exists): {out_path.name}")
                    continue

                url = f"{profile}#{share.name}.{schema.name}.{tname}"

                # Probe for the ShipId column + type.
                ship_col, ship_type = None, "int"
                try:
                    probe = delta_sharing.load_as_pandas(url, limit=1)
                    if ship_col_name in probe.columns:
                        ship_col = ship_col_name
                        ship_type = "string" if probe[ship_col_name].dtype == object else "int"
                    del probe
                except Exception:
                    pass

                attempts = []
                if supports_pred:
                    combined = _build_predicate(date_col, col_type, ship_col, ship_ids, ship_type, start_str, end_excl_str)
                    date_only = _build_predicate(date_col, col_type, None, [], ship_type, start_str, end_excl_str)
                    for p in (combined, date_only):
                        if p and p not in attempts:
                            attempts.append(p)
                attempts.append(None)

                df, last_err = None, None
                for p in attempts:
                    try:
                        df = (delta_sharing.load_as_pandas(url, jsonPredicateHints=p)
                              if p else delta_sharing.load_as_pandas(url))
                        break
                    except Exception as e:
                        last_err = e
                if df is None:
                    print(f"[fetch]   ERROR {tname}: {last_err}")
                    continue

                # exact client-side filters
                if date_col and date_col in df.columns:
                    parsed = pd.to_datetime(df[date_col], errors="coerce", utc=True)
                    df = df[(parsed >= pd.Timestamp(start, tz="UTC")) & (parsed < pd.Timestamp(end_excl, tz="UTC"))]
                if ship_col and ship_col in df.columns:
                    numeric = pd.to_numeric(df[ship_col], errors="coerce")
                    if numeric.notna().any():
                        df = df[numeric.isin([float(x) for x in ship_ids])]
                    else:
                        df = df[df[ship_col].astype(str).isin({str(x) for x in ship_ids})]

                df.to_csv(out_path, index=False)
                written[tname] = out_path
                if not quiet:
                    print(f"[fetch]   saved {out_path.name}: {len(df)} rows")

                # Historical archive: keep every fetch, day-wise, tagged with the
                # trigger date and the window it covered (never overwritten).
                if settings.fetch.get("archive", True):
                    import shutil
                    trigger = date.today().isoformat()
                    arch_dir = out_dir / "_archive" / trigger
                    arch_dir.mkdir(parents=True, exist_ok=True)
                    arch_name = f"{schema.name}.{tname}__trig{trigger}__{start_str}_to_{end.isoformat()}.csv"
                    shutil.copy2(out_path, arch_dir / re.sub(r'[<>:"/\\|?*]', "_", arch_name))

                del df
                gc.collect()

    return written
