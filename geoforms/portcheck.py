"""Which ports must be added to the ports master before the API vessels' forms
can be sent: every port a form would carry (in-port reports + bunkers) that fails
the strict master match (`PortResolver.match`).

    python -m geoforms ports --missing [--vessel all] [--history]

`--history` also scans the archived fetches (data/<vessel>/_archive/), not just the
current window. Writes output/ports_missing_<date>.csv and prints a summary.
"""
from __future__ import annotations

import csv
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd

from . import classification as C
from .config import load_vessel
from .datastore import _clean
from .eventdata import parse_event_report_data
from .formobject import _current_port_code
from .ports import _UNLOCODE, PortResolver, get_resolver


@dataclass
class MissingPort:
    unlocode: str                 # as the API sends it (code-shaped values only)
    name: str                     # as the API sends it (upper case = what must be in the master)
    vessels: set = field(default_factory=set)
    reports: int = 0
    first: str = ""
    last: str = ""
    in_current_window: bool = False
    kinds: set = field(default_factory=set)   # report / bunker
    api_name: str = ""            # name the API pairs with this code in its event data

    def seen(self, vessel: str, when: str, kind: str, current: bool) -> None:
        self.vessels.add(vessel)
        self.kinds.add(kind)
        self.reports += 1
        self.first = min(self.first or when, when)
        self.last = max(self.last, when)
        self.in_current_window |= current


def _read(path: Path) -> list[dict]:
    try:
        df = pd.read_csv(path, dtype=str, low_memory=False)
    except Exception:
        return []
    return [{k: _clean(v) for k, v in r.items()} for r in df.to_dict("records")]


def _tables(vdir: Path, table: str, history: bool) -> tuple[list[dict], set[str]]:
    """Rows of `table` for a vessel (current file + optionally every archive copy),
    de-duplicated by Id (current wins); also the Ids in the CURRENT file."""
    cur = _read(vdir / f"deltashare_prod.silver_slog_{table}.csv")
    rows = {str(r.get("Id")): r for r in cur}
    if history:
        for p in sorted((vdir / "_archive").glob(f"*/*silver_slog_{table}__*.csv")):
            for r in _read(p):
                rows.setdefault(str(r.get("Id")), r)
    return list(rows.values()), {str(r.get("Id")) for r in cur}


def _walk_locations(obj, out: dict) -> None:
    """Collect {UNLOCODE: Counter(name)} from every nested location record
    ({'Unlocode': ..., 'PortName': ...}) in an EventReportData blob."""
    if isinstance(obj, dict):
        code = str(obj.get("Unlocode") or "").strip().upper()
        name = str(obj.get("PortName") or "").strip()
        if code and name:
            out.setdefault(code, Counter())[name.upper()] += 1
        for v in obj.values():
            _walk_locations(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _walk_locations(v, out)


def api_names_by_code(vessel_keys: list[str], data_dir: Path, history: bool = False) -> dict:
    """The port NAME the API pairs with each UNLOCODE (from the event data), most
    common first — the report rows themselves often carry only the code."""
    out: dict[str, Counter] = {}
    for vkey in vessel_keys:
        rows, _ = _tables(data_dir / vkey, "eventreports", history)
        for r in rows:
            _walk_locations(parse_event_report_data(r.get("EventReportData")), out)
        fuels, _ = _tables(data_dir / vkey, "fuels", history)
        for f in fuels:
            _walk_locations(parse_event_report_data(f.get("BdnLocation")), out)
    return out


def find_missing(vessel_keys: list[str], data_dir: Path, history: bool = False,
                 resolver: PortResolver | None = None) -> list[MissingPort]:
    res = resolver or get_resolver()
    out: dict[tuple[str, str], MissingPort] = {}

    def add(vkey, code, name, when, kind, current):
        code_u = (code or "").strip().upper()
        name_u = (name or "").strip().upper()
        if res.match(code_u, name_u)[0]:
            return
        uncode = code_u if _UNLOCODE.match(code_u) else ""
        # the name the master needs: the API PortName, else a NAME carried in the
        # code field (e.g. "FPSO P-77 (FPSO)")
        nm = name_u or ("" if uncode else code_u)
        out.setdefault((uncode, nm), MissingPort(uncode, nm)).seen(vkey, when, kind, current)

    for vkey in vessel_keys:
        vdir = data_dir / vkey
        rows, current_ids = _tables(vdir, "logabstractentries", history)
        ship = str(load_vessel(vkey).ship_id)
        rows = [r for r in rows if str(r.get("ShipId", "")).split(".")[0] == ship]
        C.promote_missing_noons(rows)
        rows.sort(key=lambda r: (str(r.get("LocalTime", "")), str(r.get("SortNumber", ""))))
        for r in rows:
            et = r.get("EventType", "")
            if not C.is_report(et) or C.location_for(et) == "At Sea":
                continue                       # noon at sea carries no port
            add(vkey, _current_port_code(r, rows), r.get("PortName"),
                str(r.get("LocalTime", ""))[:10], "report", str(r.get("Id")) in current_ids)
        fuels, cur_f = _tables(vdir, "fuels", history)
        for f in fuels:
            if str(f.get("ShipId", "")).split(".")[0] != ship:
                continue
            loc = parse_event_report_data(f.get("BdnLocation"))
            loc = loc if isinstance(loc, dict) else {}
            add(vkey, loc.get("Unlocode"), loc.get("PortName"),
                str(f.get("BdnDateTime", ""))[:10], "bunker", str(f.get("Id")) in cur_f)
    names = api_names_by_code(vessel_keys, data_dir, history)
    for m in out.values():
        if m.unlocode and m.unlocode in names:
            m.api_name = names[m.unlocode].most_common(1)[0][0]
    return sorted(out.values(), key=lambda m: (not m.in_current_window, sorted(m.vessels), m.name))


def similar(name: str, resolver: PortResolver, n: int = 3) -> list[str]:
    """Master names that look like the same place (a hint for the analyst only —
    matching stays exact): the name's distinctive part, e.g. 'P-77' or 'SAQUAREMA'."""
    core = re.sub(r"\([^()]*\)", " ", name.upper())
    tokens = [t for t in re.split(r"[^A-Z0-9-]+", core)
              if t and t not in {"FPSO", "FSO", "CIDADE", "DE", "DO", "DA", "STS", "AREA",
                                 "TERMINAL", "PORT", "UNSPECIFIED"} and len(t) >= 3]
    if not tokens:
        return []
    keys = [t for t in tokens if any(ch.isdigit() for ch in t)] or tokens
    hits = [m for m in sorted(resolver.names) if all(k in m for k in keys)]
    return hits[:n]


def master_codes(resolver: PortResolver) -> dict[str, list[str]]:
    """master name -> the UNLOCODE(s) it is listed under."""
    out: dict[str, list[str]] = {}
    for code, names in resolver.by_code.items():
        for n in names:
            out.setdefault(n, []).append(code)
    return out


def action_for(m: MissingPort, resolver: PortResolver) -> str:
    """What to do in the ports master so this port matches."""
    name = m.name or m.api_name
    if not name and not m.unlocode:
        return "no port at all in the API data - not fixable in the master; check the vessel's report"
    if not name:
        return f"add UNLOCODE {m.unlocode} to the master port it belongs to (API gives no name)"
    if name in resolver.names:
        if not m.unlocode:
            return f"'{name}' is already in the master (re-run after refresh)"
        held = master_codes(resolver).get(name)
        return (f"master already has '{name}' but under UNLOCODE {', '.join(held)} - "
                f"decide which code it should carry" if held
                else f"master already has '{name}' (no UNLOCODE) - set its UNLOCODE to {m.unlocode}")
    return (f"add port '{name}' with UNLOCODE {m.unlocode}" if m.unlocode
            else f"add port '{name}' (the API sends no UNLOCODE for it)")


def write_report(missing: list[MissingPort], path: Path, resolver: PortResolver) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["UNLOCODE (from API)", "Port name on the report (from API)",
                    "Port name for this code in API event data", "Master UNLOCODE for that name",
                    "Action in ports master",
                    "Vessels", "Kind", "Reports", "First seen", "Last seen",
                    "Blocks current reports", "Similar names already in master (hint only)"])
        for m in missing:
            nm = m.name or m.api_name
            w.writerow([m.unlocode, m.name, m.api_name,
                        ", ".join(master_codes(resolver).get(nm, [])) if nm else "",
                        action_for(m, resolver),
                        ", ".join(sorted(m.vessels)), "+".join(sorted(m.kinds)), m.reports,
                        m.first, m.last, "yes" if m.in_current_window else "no",
                        " | ".join(similar(nm, resolver)) if nm else ""])
    return path


def default_report_path(output_dir: Path) -> Path:
    return output_dir / f"ports_missing_{date.today().isoformat()}.csv"
