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


class FetchError(RuntimeError):
    """A table could not be fetched or restricted to the vessel. The vessel's run
    stops (nothing is built or sent from partial / other-ship data)."""


def _only_ship(df, ship_col: str, ship_ids):
    """Keep only rows whose ShipId is one of `ship_ids` (numeric or string ids)."""
    import pandas as pd

    numeric = pd.to_numeric(df[ship_col], errors="coerce")
    keep = numeric.isin([float(x) for x in ship_ids]) | \
        df[ship_col].astype(str).str.strip().isin({str(x) for x in ship_ids})
    out = df[keep].copy()
    # normalise to the plain id so the post-filter check compares like with like
    out[ship_col] = [str(int(n)) if pd.notna(n) else str(v).strip()
                     for n, v in zip(pd.to_numeric(out[ship_col], errors="coerce"), out[ship_col])]
    return out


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
    {table_name: csv_path}. Same code path as the fleet fetch, for one vessel.

    `start` overrides the window start (else end - lookback_days). The poller
    passes a watermark-derived start so a long API outage can't leave a gap.
    """
    return fetch_fleet_data([vessel], settings, end=end, fresh=fresh, profile_path=profile_path,
                            start=start, quiet=quiet)[vessel.key]


def fetch_fleet_data(
    vessels: list[VesselConfig],
    settings: Settings,
    end: date | None = None,
    fresh: bool = False,
    profile_path: Path | None = None,
    start: date | None = None,
    quiet: bool = False,
) -> dict[str, dict[str, Path]]:
    """Download each table ONCE for all `vessels` and split it into each vessel's
    data/<vessel>/ folder. Returns {vessel_key: {table_name: csv_path}}.

    Why once: the provider stores each table as 1-3 unpartitioned whole-fleet
    files, so every per-vessel request downloads the whole table anyway (~300 MB);
    a 9-vessel run downloaded it 9 times. The request still carries the fleet's
    ShipId predicate, so it gets smaller by itself if the provider ever partitions.

    All-or-nothing: every vessel's files are STAGED first and moved into place only
    after every table downloaded and validated. Any failure raises FetchError and
    leaves every vessel's folder untouched (no half-new / half-stale data folder,
    which is how 2026-09-30's EAGLE PARAISO forms were built from a stale
    eventreports file). Vessels are grouped by Delta Sharing profile.
    """
    import shutil

    import pandas as pd

    end = end or date.today()
    lookback = int(settings.fetch.get("lookback_days", 3))
    default_start = end - timedelta(days=lookback)
    start = min(start, default_start) if start else default_start
    end_excl = end + timedelta(days=1)
    start_str, end_excl_str = start.isoformat(), end_excl.isoformat()

    ship_col_name = settings.fetch.get("ship_id_column", "ShipId")
    date_columns = settings.fetch.get("date_columns", {})
    full_tables = settings.fetch.get("full_export_tables", [])
    export_unmapped = bool(settings.fetch.get("export_unmapped_in_full", False))
    data_dir = Path(settings.path("data_dir"))

    keys = [v.key for v in vessels]
    if len(set(keys)) != len(keys):
        raise FetchError(f"duplicate vessel keys in fleet fetch: {keys}")
    by_profile: dict[str, list[VesselConfig]] = {}
    for v in vessels:
        profile = str(profile_path or v.delta_sharing_profile
                      or os.environ.get("DELTA_SHARING_PROFILE", "credentials/delta_sharing_profile.json"))
        if not Path(profile).exists():
            raise FileNotFoundError(f"Delta Sharing profile not found: {profile}")
        by_profile.setdefault(profile, []).append(v)

    staging = data_dir / f"_staging_fetch_{os.getpid()}"
    shutil.rmtree(staging, ignore_errors=True)
    staged: dict[str, dict[str, tuple[str, Path]]] = {k: {} for k in keys}
    kept: dict[str, dict[str, Path]] = {k: {} for k in keys}
    supports_pred = _supports_predicate()
    try:
        for profile, group in by_profile.items():
            ship_ids = sorted({v.ship_id for v in group})
            if len(ship_ids) != len(group):
                raise FetchError(f"two vessels share a ShipId: {[(v.key, v.ship_id) for v in group]}")
            names = ", ".join(f"{v.key}({v.ship_id})" for v in group)
            print(f"[fetch] window {start_str}..{end.isoformat()} - one download per table for "
                  f"{len(group)} vessel(s): {names}", flush=True)
            client = delta_sharing.SharingClient(profile)
            for share in client.list_shares():
                for schema in client.list_schemas(share):
                    for table in client.list_tables(schema):
                        tname = table.name
                        date_col, col_type = _resolve_date_column(tname, date_columns)
                        full = _is_full_export(tname, full_tables)
                        if full:
                            # Full export = every row of OUR ships, no date window
                            # (the ShipId predicate + _only_ship below still apply).
                            date_col = col_type = None
                        if date_col is None and not full and not export_unmapped:
                            continue
                        fname = _safe_name(schema.name, tname)
                        if not fresh and all((data_dir / v.key / fname).exists() for v in group):
                            for v in group:
                                kept[v.key][tname] = data_dir / v.key / fname
                            if not quiet:
                                print(f"[fetch]   skip (exists): {fname}")
                            continue

                        url = f"{profile}#{share.name}.{schema.name}.{tname}"
                        # The ShipId column + type come from the table's METADATA (one
                        # small call). This used to be a `load_as_pandas(url, limit=1)`
                        # probe, but these tables use deletion vectors, so the connector
                        # reads them via delta-kernel, which ignores `limit` and downloads
                        # the WHOLE table just to return one row. That doubled every fetch,
                        # and when that huge unfiltered read failed, the error was
                        # swallowed and the table was saved with NO ShipId filter
                        # (2026-09-30: EAGLE PASSOS got all 79 ships). Every failure below
                        # now stops the fetch, so an unfiltered or stale table is never used.
                        try:
                            fields = json.loads(
                                delta_sharing.get_table_metadata(url, use_delta_format=True).schema_string
                            )["fields"]
                        except Exception as e:
                            raise FetchError(f"cannot read the schema of {tname}: {e}") from e
                        ship_field = next((f for f in fields if f.get("name") == ship_col_name), None)
                        if ship_field is None:
                            raise FetchError(f"{tname} has no '{ship_col_name}' column, so it cannot "
                                             f"be restricted to ShipIds {ship_ids}")
                        ship_type = "string" if ship_field.get("type") == "string" else "int"

                        # Ask the server for the fleet's rows only (a file-skipping hint);
                        # the exact date + ShipId filters below do the row selection.
                        predicate = (_build_predicate(date_col, col_type, ship_col_name, ship_ids,
                                                      ship_type, start_str, end_excl_str)
                                     if supports_pred else None)
                        try:
                            df = (delta_sharing.load_as_pandas(url, jsonPredicateHints=predicate)
                                  if predicate else delta_sharing.load_as_pandas(url))
                        except Exception as e:
                            raise FetchError(f"download of {tname} failed: {e}") from e
                        if date_col and date_col in df.columns:
                            parsed = pd.to_datetime(df[date_col], errors="coerce", utc=True)
                            df = df[(parsed >= pd.Timestamp(start, tz="UTC"))
                                    & (parsed < pd.Timestamp(end_excl, tz="UTC"))]
                        df = _only_ship(df, ship_col_name, ship_ids)   # fleet rows only
                        gc.collect()

                        counts = []
                        for v in group:
                            vdf = df[df[ship_col_name] == str(v.ship_id)]
                            extra = set(vdf[ship_col_name].dropna().astype(str)) - {str(v.ship_id)}
                            if extra:
                                raise FetchError(f"{v.key}: {tname} still has rows for other ShipIds "
                                                 f"{sorted(extra)[:5]} after filtering - not saved")
                            p = staging / v.key / fname
                            p.parent.mkdir(parents=True, exist_ok=True)
                            vdf.to_csv(p, index=False)
                            staged[v.key][tname] = (schema.name, p)
                            counts.append(f"{v.key}={len(vdf)}")
                        if not quiet:
                            print(f"[fetch]   {tname}: {', '.join(counts)}", flush=True)
                        del df
                        gc.collect()

        # Every table succeeded for every vessel -> move into place (+ archive).
        written: dict[str, dict[str, Path]] = {k: dict(kept[k]) for k in keys}
        trigger = date.today().isoformat()
        for v in vessels:
            out_dir = data_dir / v.key
            out_dir.mkdir(parents=True, exist_ok=True)
            for tname, (sname, p) in staged[v.key].items():
                dest = out_dir / p.name
                os.replace(p, dest)
                written[v.key][tname] = dest
                # Historical archive: keep every fetch, day-wise, tagged with the
                # trigger date and the window it covered (never overwritten).
                if settings.fetch.get("archive", True):
                    arch_dir = out_dir / "_archive" / trigger
                    arch_dir.mkdir(parents=True, exist_ok=True)
                    arch_name = f"{sname}.{tname}__trig{trigger}__{start_str}_to_{end.isoformat()}.csv"
                    shutil.copy2(dest, arch_dir / re.sub(r'[<>:"/\\|?*]', "_", arch_name))
        return written
    finally:
        shutil.rmtree(staging, ignore_errors=True)
