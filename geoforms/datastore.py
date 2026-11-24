"""Load the fetched CSVs for a vessel and expose them by a short table name.

Files may be named either the pipeline way
  deltashare_prod.silver_slog_logabstractentries.csv
or the original extract way
  deltashare_prod.silver_slog_logabstractentries_extract.csv
Both normalise to the short alias `logabstractentries` (and the medium alias
`silver_slog_logabstractentries`), so mappings can use whichever they like.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pandas as pd


def _aliases(stem: str) -> list[str]:
    """All lookup keys for a CSV file stem."""
    s = stem
    if "." in s:
        s = s.split(".")[-1]           # drop share/schema prefix
    if s.endswith("_extract"):
        s = s[: -len("_extract")]
    keys = {stem, s}
    if s.startswith("silver_slog_"):
        keys.add(s[len("silver_slog_"):])
    return list(keys)


def _clean(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


class Datastore:
    def __init__(self, frames: dict[str, pd.DataFrame]):
        self._frames = frames
        self._rows_cache: dict[str, list[dict]] = {}

    @classmethod
    def load(cls, data_dir: Path) -> "Datastore":
        frames: dict[str, pd.DataFrame] = {}
        for csv in sorted(Path(data_dir).glob("*.csv")):
            try:
                df = pd.read_csv(csv, dtype=str, keep_default_na=True, low_memory=False)
            except pd.errors.EmptyDataError:
                df = pd.DataFrame()
            # known source defects (pre-2025 local times 8 h early), in memory only
            from .sourcefix import apply as _fix_source
            df = _fix_source(csv.stem, df)
            for key in _aliases(csv.stem):
                frames[key] = df
        return cls(frames)

    def has(self, table: str) -> bool:
        return table in self._frames

    def table(self, table: str) -> pd.DataFrame:
        if table not in self._frames:
            raise KeyError(
                f"Table '{table}' not loaded. Available: {sorted(self._frames)}"
            )
        return self._frames[table]

    def rows(self, table: str) -> list[dict]:
        if table not in self._rows_cache:
            df = self.table(table)
            rows = [{k: _clean(v) for k, v in rec.items()} for rec in df.to_dict("records")]
            if self._frames.get("logabstractentries") is df:
                # fill days whose noon was replaced by a 12:00 event (any alias)
                from .classification import promote_missing_noons
                promote_missing_noons(rows)
            self._rows_cache[table] = rows
        return self._rows_cache[table]

    def ref_row(self, table: str, ship_id: int | None = None) -> dict:
        """First row of a reference/dimension table (optionally filtered by ShipId)."""
        if not self.has(table):
            return {}
        df = self.table(table)
        if df.empty:
            return {}
        if ship_id is not None and "ShipId" in df.columns:
            sub = df[pd.to_numeric(df["ShipId"], errors="coerce") == float(ship_id)]
            if not sub.empty:
                df = sub
        return {k: _clean(v) for k, v in df.iloc[0].to_dict().items()}
