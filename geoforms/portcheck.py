"""Which ports must be added to the ports master before the API vessels' forms
can be sent: every port a form would carry (in-port reports + bunkers) that fails
the strict master match (`PortResolver.match`).

    python -m geoforms ports --missing [--vessel all] [--history]

`--history` also scans the archived fetches (data/<vessel>/_archive/), not just the
current window. Writes output/ports_missing_<date>.csv and prints a summary.

That list includes ports the position fallback (portcalls.py) already resolves.
The ones that really block forms — no master port within ports.max_distance_nm of
the call either, and no accepted nearest port —
are written by every `poll` to output/ports_to_add_<date>.csv, one row per place
(write_ports_to_add); `poll --dry-run` without --fetch rebuilds it offline.
"""
from __future__ import annotations

import csv
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from . import classification as C
from .config import load_vessel
from .datastore import _clean
from .eventdata import parse_event_report_data
from .formobject import _current_port_code
from .portcalls import MAX_DISTANCE_NM, PortDecisions
from .ports import (_UNLOCODE, PortResolver, distance_nm, format_dm, get_resolver, is_unlocode,
                    name_key)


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


# --------------------------------------------------------------------------- #
# Port calls the position fallback could not resolve (portcalls.py): every form of
# the call is HELD and the only fix is a ports-master entry. `poll` collects them
# (CallPortCache.unresolved) and lists one row per PLACE in
# output/ports_to_add_<date>.csv, so the analyst sees exactly what to add.
# --------------------------------------------------------------------------- #
SAME_PLACE_HINT_NM = 10.0    # nearest master port this close may be the same place, mis-positioned


def _reported(e: dict) -> str:
    return e.get("name") or e.get("code") or ""


def group_ports_to_add(entries: list[dict], max_nm: float = MAX_DISTANCE_NM) -> list[list[dict]]:
    """Unresolved calls grouped by place: a call whose position is within `max_nm`
    of a group's first call is the same port to add (an STS spot is reported under
    each partner vessel's name). Calls with no position group by reported name."""
    groups: list[list[dict]] = []
    for e in sorted(entries, key=lambda e: e["arrival"]):
        for g in groups:
            head = g[0]
            same = (distance_nm(*e["position"], *head["position"]) <= max_nm
                    if e["position"] and head["position"]
                    else not e["position"] and not head["position"] and _reported(e) == _reported(head))
            if same:
                g.append(e)
                break
        else:
            groups.append([e])
    return groups


def add_action(group: list[dict], max_nm: float = MAX_DISTANCE_NM) -> str:
    """What to add to the ports master so every call in `group` resolves."""
    names = sorted({_reported(e) for e in group} - {""})
    named = " / ".join(f"'{n}'" for n in names)
    pos = group[0]["position"]
    # a port at the all-fast position always resolves its call (tried first);
    # movement only matters for calls without one (anchorage / stoppage)
    drift = max((e["spread_nm"] or 0 for e in group if e["position_from"] != "all-fast event"),
                default=0)
    if not pos:
        act = (f"add port {named} by name (the call has no all-fast or in-port position)" if names
               else "no port name and no in-port position in the data - check the vessel's reports")
    elif drift > max_nm:
        act = (f"the vessel moved {drift:g} nm during the call (drifting / stoppage), so no single "
               f"position covers it - add {named or 'the reported port'} by name")
    else:
        act = f"add a port at {format_dm(pos[0], True)}, {format_dm(pos[1], False)}"
        if len(names) > 1:
            act += (f" - reported under {len(names)} different names (e.g. STS partner vessels), "
                    f"so add it by position, not by name")
        elif names:
            act += f" (reported as '{names[0]}')"
        near = group[0]["nearest"][0] if group[0]["nearest"] else None
        if near and near[1] <= SAME_PLACE_HINT_NM:
            act += f"; or, if it is {near[0]} ({near[1]:g} nm away), correct that port's Latitude/Longitude"
    if all(not e["departure"] for e in group):
        act += " [call still open - a later in-port noon may still resolve it]"
    return act


def write_ports_to_add(entries: list[dict], output_dir: Path) -> tuple[Path, list[list[dict]]]:
    groups = group_ports_to_add(entries)
    path = output_dir / f"ports_to_add_{date.today().isoformat()}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Location", "Action in ports master", "Latitude (master format)",
                    "Longitude (master format)", "Latitude", "Longitude", "Position from",
                    "Reported port name(s)", "Reported UNLOCODE(s)", "Vessels",
                    "Port calls (UTC arrival -> departure)", "Forms held", "Held forms",
                    "Movement during call (nm)", "Nearest master ports"])
        for i, g in enumerate(groups, 1):
            pos = g[0]["position"]
            w.writerow([
                i, add_action(g),
                format_dm(pos[0], True) if pos else "", format_dm(pos[1], False) if pos else "",
                f"{pos[0]:.4f}" if pos else "", f"{pos[1]:.4f}" if pos else "", g[0]["position_from"],
                " | ".join(sorted({_reported(e) for e in g} - {""})),
                " | ".join(sorted({e["code"] for e in g if is_unlocode(e["code"])})),
                ", ".join(sorted({e["vessel"] for e in g})),
                " | ".join(f"{e['vessel']} {e['arrival']} -> {e['departure'] or 'open'}" for e in g),
                sum(len(e["held"]) for e in g),
                " | ".join(f"{e['vessel']} {h}" for e in g for h in e["held"]),
                max(e["spread_nm"] or 0 for e in g) if pos else "",
                " | ".join(f"{n} {d:g} nm" for n, d in g[0]["nearest"]),
            ])
    return path, groups


# --------------------------------------------------------------------------- #
# Port review: accept / reject the nearest master port per held call, in bulk.
# `poll` writes output/port_review_<date>.csv (one row per FINISHED call still held
# for its port); the analyst fills Decision (and optionally Use port) and runs
# `ports --apply-review <csv>`, which saves config/port_decisions/<vessel>.json.
# The next poll sends the accepted calls. Open calls are left out: a later in-port
# noon may still resolve them. A held bunker report is a row of its own, Call ID
# "bunker:<BdnDateTime>" (portcalls.resolve_bunkering), applied the same way.
# --------------------------------------------------------------------------- #
REVIEW_COLUMNS = ["Vessel", "Call ID", "Arrival (UTC)", "Departure (UTC)", "Reported port",
                  "Reported UNLOCODE", "Forms held", "Held forms", "Latitude", "Longitude",
                  "Position from", "Nearest master port", "Distance (nm)",
                  "Other nearby master ports", "Decision", "Use port", "Note"]
_ACCEPT, _REJECT = {"accept", "a", "yes", "y"}, {"reject", "r", "no", "n"}


def write_port_review(entries: list[dict], output_dir: Path,
                      decisions_dir: Path | None = None) -> tuple[Path, int]:
    """One row per finished, still-held call; Decision is pre-filled from any
    earlier review (a rejected call stays held, so it is listed again)."""
    rows = [e for e in sorted(entries, key=lambda e: (e["vessel"], e["arrival"])) if e["departure"]]
    decisions: dict[str, PortDecisions] = {}
    path = output_dir / f"port_review_{date.today().isoformat()}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(REVIEW_COLUMNS)
        for e in rows:
            d = decisions.setdefault(e["vessel"], PortDecisions(e["vessel"], decisions_dir))
            prev = d.get(e["call"]) or {}
            pos, near = e["position"], e["nearest"]
            # the reported port's code field often carries a NAME ("STS, SHADEN")
            code = e["code"] if is_unlocode(e["code"]) else ""
            w.writerow([
                e["vessel"], e["call"], e["arrival"], e["departure"], _reported(e), code,
                len(e["held"]), " | ".join(e["held"]),
                format_dm(pos[0], True) if pos else "", format_dm(pos[1], False) if pos else "",
                e["position_from"],
                near[0][0] if near else "", f"{near[0][1]:g}" if near else "",
                " | ".join(f"{n} {dist:g} nm" for n, dist in near[1:]),
                prev.get("decision", ""), "",
                "" if near else "no position in the data - add the port to the master by name",
            ])
    return path, len(rows)


def apply_port_review(path: Path, resolver: PortResolver, decisions_dir: Path | None = None,
                      vessels: set[str] | None = None) -> tuple[dict[str, Counter], list[str]]:
    """Read a filled port_review CSV into config/port_decisions/<vessel>.json.
    Decision: accept / reject (also a/y/yes, r/n/no); blank = no decision (skipped)
    unless Use port is filled, which means accept with that master port instead of
    the nearest. All rows are checked first; on any error nothing is written.
    Returns ({vessel: Counter(accept=, reject=)}, errors)."""
    with Path(path).open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    missing = [c for c in ("Vessel", "Call ID", "Nearest master port", "Decision", "Use port")
               if rows and c not in rows[0]]
    if missing:
        return {}, [f"not a port review CSV - missing column(s): {', '.join(missing)}"]
    errors: list[str] = []
    pending: list[tuple[str, str, dict]] = []
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for i, r in enumerate(rows, 2):                    # row 1 = header
        dec = (r.get("Decision") or "").strip().lower()
        use = (r.get("Use port") or "").strip()
        if not dec and not use:
            continue
        vessel, call = (r.get("Vessel") or "").strip(), (r.get("Call ID") or "").strip()
        if not vessel or not call:
            errors.append(f"row {i}: Vessel / Call ID is blank")
            continue
        if vessels is not None and vessel not in vessels:
            errors.append(f"row {i}: unknown vessel '{vessel}'")
            continue
        if dec in _REJECT and not use:
            entry = {"decision": "reject", "port": (r.get("Nearest master port") or "").strip()}
        elif dec in _ACCEPT or (use and not dec):
            want = use or (r.get("Nearest master port") or "").strip()
            port = resolver.by_key.get(name_key(want))
            if not want:
                errors.append(f"row {i}: accept with no Nearest master port - fill Use port")
                continue
            if port is None:
                errors.append(f"row {i}: '{want}' is not a ports-master name")
                continue
            entry = {"decision": "accept", "port": port}
            if not use:
                entry["distance_nm"] = (r.get("Distance (nm)") or "").strip()
        else:
            errors.append(f"row {i}: Decision '{r.get('Decision')}' is not accept / reject"
                          + (" (Use port means accept)" if use else ""))
            continue
        entry.update(reported=(r.get("Reported port") or r.get("Reported UNLOCODE") or "").strip(),
                     arrival=(r.get("Arrival (UTC)") or "").strip(),
                     departure=(r.get("Departure (UTC)") or "").strip(),
                     source=Path(path).name, decided=stamp)
        pending.append((vessel, call, entry))
    if errors:
        return {}, errors
    counts: dict[str, Counter] = {}
    stores: dict[str, PortDecisions] = {}
    for vessel, call, entry in pending:
        stores.setdefault(vessel, PortDecisions(vessel, decisions_dir)).set(call, entry)
        counts.setdefault(vessel, Counter())[entry["decision"]] += 1
    for d in stores.values():
        d.save()
    return counts, []


def print_ports_to_add(path: Path, groups: list[list[dict]]) -> None:
    forms = sum(len(e["held"]) for g in groups for e in g)
    print(f"\n PORTS TO ADD TO THE MASTER: {len(groups)} location(s), {forms} form(s) held "
          f"-> {path}")
    for i, g in enumerate(groups, 1):
        vessels = ", ".join(sorted({e["vessel"] for e in g}))
        print(f"   [{i}] {vessels}: {len(g)} call(s), {sum(len(e['held']) for e in g)} form(s); "
              f"reported: {' | '.join(sorted({_reported(e) for e in g} - {''})) or '-'}")
        print(f"       -> {add_action(g)}", flush=True)
