"""Read the rich nested `EventReportData` blob from silver_slog_eventreports.

`logabstractentries` is the flat, analysis-ready view; `eventreports` is the raw
event behind it and carries detail the flat view lacks (full weather, per-engine
data, speed orders, berthings). They join 1:1 on
    eventreports.Id  ==  logabstractentries.EventId

The blob is stored in the CSV either as clean JSON (if fetched by this project,
which json-encodes it) or as a Python-repr string (pandas' default when a struct
column is written with to_csv — e.g. the original sample extracts). Both are
handled. Mappings read from it with `table: eventdata` and a dotted path, e.g.
    airtemp: {source: Weather.AirTemperature, table: eventdata, transform: kelvin_to_celsius}
"""
from __future__ import annotations

import datetime
import json
import re
import zoneinfo
from functools import lru_cache
from typing import Any

# Restricted namespace for eval-ing the Python-repr form (no real builtins, but
# the type/dtype names that appear inside numpy array(..., dtype=object) etc.).
_REPR_NS = {
    "__builtins__": {},
    "datetime": datetime,
    "zoneinfo": zoneinfo,
    "array": lambda x=(), dtype=None: list(x),   # numpy array([...]) -> list
    "nan": float("nan"),
    "NaN": float("nan"),
    "inf": float("inf"),
    "Timestamp": lambda *a, **k: None,           # pandas Timestamp(...) -> drop
    "NaT": None,
    # Python builtin type names used as dtype= values / constructors.
    "object": object, "bool": bool, "int": int, "float": float, "str": str,
    "bytes": bytes, "complex": complex, "list": list, "dict": dict,
    "tuple": tuple, "set": set,
}
# numpy dtype tokens (object of dtype=...) -> harmless placeholders.
for _t in ("float64", "float32", "float16", "int64", "int32", "int16", "int8",
           "uint64", "uint32", "uint16", "uint8", "bool_", "datetime64",
           "object_", "str_", "bytes_"):
    _REPR_NS.setdefault(_t, None)


@lru_cache(maxsize=2048)
def _parse_str(s: str) -> dict:
    """Parse one blob string -> dict. Memoized: the same ~100 event blobs are
    read many times per run (once per report build), and eval-ing a 30 KB Python-
    repr each time is the bottleneck. Callers must treat the result as read-only."""
    # 1. clean JSON (what this project's fetch writes)
    if s[0] in "{[":
        try:
            obj = json.loads(s)
            return obj if isinstance(obj, dict) else {}
        except (json.JSONDecodeError, ValueError):
            pass
    # 2. Python-repr fallback (pandas' str(struct))
    try:
        obj = eval(s, _REPR_NS)  # noqa: S307 - trusted local data, no builtins
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


# A numpy array of structs prints its items on separate lines with NO comma
# between them ("[{...}\n {...}]"), which is not valid Python. Seen on voyages
# rows with more than one speed order.
_ARRAY_GAP = re.compile(r"\}\s*\n\s*\{")


@lru_cache(maxsize=4096)
def _parse_list_str(s: str) -> tuple:
    if s[0] == "[":
        try:
            obj = json.loads(s)
            return tuple(obj) if isinstance(obj, list) else ()
        except (json.JSONDecodeError, ValueError):
            pass
    for text in (s, _ARRAY_GAP.sub("}, {", s)):
        try:
            obj = eval(text, _REPR_NS)  # noqa: S307 - trusted local data, no builtins
            return tuple(obj) if isinstance(obj, (list, tuple)) else ()
        except Exception:
            continue
    return ()


def parse_struct_list(raw: Any) -> list[dict]:
    """A list-of-structs column (voyages.SpeedOrders, voyages.Stages) as a list of
    dicts. Accepts JSON or the Python/numpy repr; [] on failure/empty. Read-only."""
    if raw is None or isinstance(raw, float):
        return []
    if isinstance(raw, (list, tuple)):
        return [x for x in raw if isinstance(x, dict)]
    s = str(raw).strip()
    if not s or s.lower() in ("nan", "none", "null", "[]"):
        return []
    return [x for x in _parse_list_str(s) if isinstance(x, dict)]


def parse_event_report_data(raw: Any) -> dict:
    """Return the blob as a dict. Accepts a dict (already parsed), a JSON string,
    or a Python-repr string. Returns {} on failure/empty. Read-only result."""
    if raw is None or (isinstance(raw, float)):
        return {}
    if isinstance(raw, dict):
        return raw
    s = str(raw).strip()
    if not s or s.lower() in ("nan", "none", "null"):
        return {}
    return _parse_str(s)


def get_path(obj: Any, path: str) -> Any:
    """Resolve a dotted path into nested dicts/lists.
    'Weather.AirTemperature' or 'BoilerOperations.0.RunningHours'."""
    cur = obj
    for part in str(path).split("."):
        if cur is None:
            return None
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _norm_id(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    # '816545.0' -> '816545'
    try:
        return str(int(float(s)))
    except ValueError:
        return s


def load_event_data_for_row(store, row: dict) -> dict:
    """Parse the EventReportData of the eventreports row whose Id matches this
    logabstractentries row's EventId. {} if not linkable."""
    eid = _norm_id(row.get("EventId"))
    if eid is None or not store.has("eventreports"):
        return {}
    for er in store.rows("eventreports"):
        if _norm_id(er.get("Id")) == eid:
            return parse_event_report_data(er.get("EventReportData"))
    return {}
