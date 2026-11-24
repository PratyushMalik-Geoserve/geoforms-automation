"""Corrections for known defects in the Delta Sharing source, applied when a vessel's
CSVs are loaded (Datastore.load), so a fresh download can never bring a defect back.

Pre-2025 local times are 8 h early
----------------------------------
In the MISC export, every LOCAL time of an entry whose UTC time is before
2025-01-01 00:00 UTC is exactly 8 h early; the UTC times are right. Found 2026-11-04
and re-checked 2026-11-24 on all 10 Eagle vessels:
  * every noon report up to 31 Dec 2024 has LocalTime 04:00, every one from
    1 Jan 2025 has 12:00;
  * the jump happens at 2025-01-01 00:00 UTC on every vessel (an entry at 23:48 UTC
    on 31 Dec is shifted, one at 00:42 UTC on 1 Jan is not);
  * the same holds for every local column (StandByEngine/FinishedWithEngine local,
    eventreports LocalTime, voyage Begin/EstimatedEnd Lt) and the ...Lt datetimes
    inside eventreports.EventReportData.
Uncorrected, the forms carry offsets such as -13:00 to -16:00 (none of them exist in
the form's time-zone dropdown) and wrong local dates. Malaysian MISC = UTC+8, so the
export most likely converted local times as if they were UTC+8 wall-clock.

The correction adds 8 h to the local value of each (local, UTC) pair whose UTC is
before the cut-off. It is applied in memory only: the CSVs on disk stay exactly as
downloaded, so loading twice never shifts twice.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

import pandas as pd

LOCAL_SHIFT_BEFORE_UTC = datetime(2025, 1, 1)
LOCAL_SHIFT = timedelta(hours=8)

# table (alias without the share prefix) -> [(local column, its UTC column)]
LOCAL_UTC_PAIRS: dict[str, list[tuple[str, str]]] = {
    "logabstractentries": [("LocalTime", "UniversalTimeCoordinated"),
                           ("StandByEngineLocal", "StandByEngineUTC"),
                           ("FinishedWithEngineLocal", "FinishedWithEngineUTC")],
    "eventreports": [("LocalTime", "Utc")],
    "voyages": [("BeginLt", "BeginUtc"), ("EstimatedEndLt", "EstimatedEndUtc")],
}
# 'XLt': datetime.datetime(2024, 12, 31, 4, 0[, tzinfo=...]) inside EventReportData
_BLOB_DT = re.compile(r"'(\w*?)(Lt|Utc)': datetime\.datetime\(([\d, ]+?)((?:, tzinfo=[^)]*\))?)\)")


def _table_of(stem: str) -> str | None:
    s = stem.split(".")[-1]
    s = s[len("silver_slog_"):] if s.startswith("silver_slog_") else s
    s = s[: -len("_extract")] if s.endswith("_extract") else s
    return s if s in LOCAL_UTC_PAIRS else None


def _shift_column(df: pd.DataFrame, local: str, utc: str) -> int:
    if local not in df.columns or utc not in df.columns:
        return 0
    lt_raw = df[local].astype("string")
    ut = pd.to_datetime(df[utc].astype("string").str[:19], errors="coerce")
    lt = pd.to_datetime(lt_raw.str[:19], errors="coerce")
    m = (ut < LOCAL_SHIFT_BEFORE_UTC) & lt.notna() & ut.notna()
    if not m.any():
        return 0
    new = lt[m] + LOCAL_SHIFT
    sep = lt_raw[m].str[10]                       # keep ' ' or 'T' as written
    df.loc[m, local] = (new.dt.strftime("%Y-%m-%d") + sep + new.dt.strftime("%H:%M:%S")
                        + lt_raw[m].str[19:].fillna(""))
    return int(m.sum())


def _dt(args: str) -> datetime:
    return datetime(*[int(x) for x in args.split(",") if x.strip()][:6])


def shift_blob(blob: str, row_utc: datetime | None) -> tuple[str, int]:
    """Add 8 h to every ...Lt datetime in one EventReportData text whose UTC is before
    the cut-off. Each 'XLt' is paired with the 'XUtc' at the same position among the
    blob's X values (a blob can hold several X, e.g. one per line ashore); without a
    partner the event row's own UTC decides."""
    if not blob or "Lt'" not in blob:
        return blob, 0
    lts: dict[str, int] = {}
    utcs: dict[str, list[datetime]] = {}
    for m in _BLOB_DT.finditer(blob):
        if m.group(2) == "Utc":
            utcs.setdefault(m.group(1), []).append(_dt(m.group(3)))
    n = 0

    def sub(m: re.Match) -> str:
        nonlocal n
        key, kind = m.group(1), m.group(2)
        if kind != "Lt":
            return m.group(0)
        i = lts[key] = lts.get(key, -1) + 1
        partner = utcs.get(key, [])
        u = partner[i] if i < len(partner) else row_utc
        if u is None or u >= LOCAL_SHIFT_BEFORE_UTC:
            return m.group(0)
        v = _dt(m.group(3)) + LOCAL_SHIFT
        parts = [v.year, v.month, v.day, v.hour, v.minute] + ([v.second] if v.second else [])
        n += 1
        return f"'{key}Lt': datetime.datetime({', '.join(map(str, parts))}{m.group(4)})"

    return _BLOB_DT.sub(sub, blob), n


def apply(stem: str, df: pd.DataFrame) -> pd.DataFrame:
    """Correct one loaded table in place (returns it)."""
    table = _table_of(stem)
    if table is None or df.empty:
        return df
    # blob first: its fallback uses the row's UTC, which this never changes
    if table == "eventreports" and "EventReportData" in df.columns and "Utc" in df.columns:
        ut = pd.to_datetime(df["Utc"].astype("string").str[:19], errors="coerce")
        pre = ut < LOCAL_SHIFT_BEFORE_UTC
        blobs = df["EventReportData"]
        for idx in df.index[pre.fillna(False) | blobs.astype("string").str.contains("Lt'", na=False)]:
            b = blobs.at[idx]
            if isinstance(b, str):
                u = ut.at[idx]
                new, k = shift_blob(b, None if pd.isna(u) else u.to_pydatetime())
                if k:
                    df.at[idx, "EventReportData"] = new
    for local, utc in LOCAL_UTC_PAIRS[table]:
        _shift_column(df, local, utc)
    return df
