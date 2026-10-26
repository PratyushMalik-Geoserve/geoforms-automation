"""The ports master: a cached copy of the GeoPerform prod `Ports` table, used to
verify every form's port (UNLOCODE -> name, or an exact name match).

Model: the WHOLE table (live rows, IsDeleted = 0) is pulled from the DB and cached
to state/ports_cache.json — `python -m geoforms ports --refresh`, or `poll
--fetch-ports` at the start of a run. Every lookup then reads that cache only, so a
run needs no DB connectivity at all. A refresh REPLACES the cache (renamed or
deleted ports do not linger); the previous file is kept as ports_cache.json.bak.

Cache format (v3):
    {"format": 3, "refreshed": "...", "rows": N,
     "by_code": {"BRSSO": ["SAO SEBASTIAO"], "NOAGO": ["AAGOTNES", "AGOTNES"], ...},
     "names":   ["SAO SEBASTIAO", "FPSO P-77 (FPSO)", ...],
     "positions": [["SAO SEBASTIAO", -23.5, -45.3833, 25053], ...]}
`by_code` holds real 5-character UNLOCODEs only (country-only codes like "BR" and
the "XZXXX" placeholder are not codes), names in master order (lowest PortId
first). `names` holds EVERY live master name, including the ~2,000 ports that
have no UNLOCODE (most FPSOs / STS areas) — the old code->name cache dropped them,
so they could never match by name. `positions` = [NAME, lat, lon, PortId] (decimal
degrees, PortId order) for every port whose master Latitude/Longitude parses (the
DB stores degrees + whole minutes, e.g. "23 30' S"); used by `nearest` for the
port-call fallback (portcalls.py). v1 ({code: name}) and v2 caches still load (no
positions until the next refresh).

Uses **pymssql** — a pure-Python driver (FreeTDS bundled in the wheels), so there
is NO dependency on a system ODBC driver. Credentials come from .env (SQL_SERVER /
SQL_DATABASE / SQL_USERNAME / SQL_PASSWORD / SQL_PORT, and optional
SQL_PORTS_TABLE / _CODE_COLUMN / _NAME_COLUMN).

`GEOFORMS_SKIP_PORT_DB` is a hard offline guard: when set, the ports DB is NEVER
contacted, so even `--fetch-ports` becomes a no-op that reuses the existing cache
(used by the test suite / calibration and any offline host). Leave it UNSET in
production so `--fetch-ports` can refresh the table.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .config import REPO_ROOT, env, env_bool

_UNLOCODE = re.compile(r"^[A-Z]{2}[A-Z0-9]{3}$")
_PLACEHOLDER_CODES = {"XZXXX"}       # "unknown location" — shared by ~600 offshore points
# Master coordinates: degrees, minutes, optional seconds, hemisphere ("23 30' S",
# "23 30 S", "23 30' 15\" S"; the degree sign is sometimes garbled). Bare numbers
# ("0", "1.5") carry no hemisphere and are not trusted.
_DM = re.compile(r"^(\d{1,3})\D{0,2}\s+(\d{1,2}(?:\.\d+)?)'?\s*(?:(\d{1,2}(?:\.\d+)?)\"?)?\s*([NSEW])$")
_EARTH_RADIUS_NM = 6371.0088 / 1.852


def parse_dm(value) -> float | None:
    """Master Latitude/Longitude text -> signed decimal degrees (None if unparseable)."""
    m = _DM.match(str(value or "").strip().upper())
    if not m:
        return None
    deg = int(m.group(1)) + float(m.group(2)) / 60 + float(m.group(3) or 0) / 3600
    return -deg if m.group(4) in "SW" else deg


def format_dm(value: float, is_lat: bool) -> str:
    """Signed decimal degrees -> the master's Latitude/Longitude text, whole minutes
    ("27 45' N", "96 21' W") — what to type when adding a port; parse_dm reads it back."""
    hemi = ("N" if value >= 0 else "S") if is_lat else ("E" if value >= 0 else "W")
    deg, mins = divmod(round(abs(value) * 60), 60)
    return f"{deg:02d} {mins:02d}' {hemi}"


def distance_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in nautical miles between two points in degrees."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * _EARTH_RADIUS_NM * math.asin(min(1.0, math.sqrt(a)))


def name_key(value: str | None) -> str:
    """A port name as compared with the master: upper case, each comma (with the
    spaces around it) replaced by one space ("FPSO, PIONEIRO DE LIBRA" -> "FPSO
    PIONEIRO DE LIBRA"). Nothing else is normalised."""
    return re.sub(r"\s*,\s*", " ", str(value or "").strip().upper()).strip()


def is_unlocode(value: str | None) -> bool:
    v = (value or "").strip().upper()
    return bool(_UNLOCODE.match(v)) and v not in _PLACEHOLDER_CODES


class PortsDBError(RuntimeError):
    """The ports master could not be read from the DB (refresh not done)."""


class PortResolver:
    def __init__(self, cache_path: Path | None = None):
        self.cache_path = cache_path or (REPO_ROOT / "state" / "ports_cache.json")
        self.by_code: dict[str, list[str]] = {}
        self.names: set[str] = set()
        self.by_key: dict[str, str] = {}     # name_key -> master name (lowest PortId first)
        self.positions: list[tuple[str, float, float]] = []
        self.meta: dict = {}
        if self.cache_path.exists():
            try:
                self._load(json.loads(self.cache_path.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, OSError):
                pass
        self._conn = None
        self._conn_tried = False

    def _load(self, data: dict) -> None:
        if isinstance(data, dict) and data.get("format") in (2, 3):
            self.by_code = {k.upper(): [str(n).upper() for n in v] for k, v in data["by_code"].items()}
            self.names = {str(n).upper() for n in data["names"]}
            self.positions = [(str(p[0]).upper(), float(p[1]), float(p[2]))
                              for p in data.get("positions") or []]
            self.meta = {k: data.get(k) for k in ("refreshed", "rows")}
        elif isinstance(data, dict):                       # v1: {code: name}
            self.by_code = {str(k).upper(): [str(v).upper()] for k, v in data.items() if v}
            self.names = {n for v in self.by_code.values() for n in v}
            self.meta = {"refreshed": None, "rows": None}
        ordered = ([str(n).upper() for n in data.get("names") or []]
                   if isinstance(data, dict) and data.get("format") in (2, 3) else sorted(self.names))
        self.by_key = {}
        for n in ordered:
            self.by_key.setdefault(name_key(n), n)

    # -- DB connection ------------------------------------------------------ #
    def _connect(self, strict: bool = False):
        """pymssql connection, or None. strict=True raises PortsDBError with the
        reason instead of returning None (used by an explicit refresh)."""
        if self._conn_tried and not strict:
            return self._conn
        self._conn_tried = True
        # Hard offline guard: when truthy the ports DB is NEVER contacted (even by
        # --fetch-ports). env_bool so "0"/"false"/"" all mean OFF.
        if env_bool("GEOFORMS_SKIP_PORT_DB", False):
            if strict:
                raise PortsDBError("GEOFORMS_SKIP_PORT_DB is set — the ports DB is not contacted")
            return None
        server = env("SQL_SERVER")
        database = env("SQL_DATABASE")
        user = env("SQL_USERNAME")
        pwd = env("SQL_PASSWORD")
        if not (server and database and user and pwd) or server.startswith("your-"):
            if strict:
                raise PortsDBError("SQL_SERVER / SQL_DATABASE / SQL_USERNAME / SQL_PASSWORD not set in .env")
            return None
        try:
            import pymssql  # pure-Python driver, no system ODBC needed
        except ImportError as e:
            if strict:
                raise PortsDBError("pymssql is not installed") from e
            return None
        try:
            port = int(env("SQL_PORT", "1433") or "1433")
        except ValueError:
            port = 1433
        try:
            self._conn = pymssql.connect(
                server=server, user=user, password=pwd, database=database,
                port=port, login_timeout=10, timeout=60,
            )
        except Exception as e:
            self._conn = None
            if strict:
                raise PortsDBError(f"cannot connect to {server}/{database}: {e}") from e
        return self._conn

    def refresh(self) -> dict:
        """Pull the ENTIRE live ports table from the DB and REPLACE the cache
        (previous file -> ports_cache.json.bak). Raises PortsDBError on any failure,
        leaving the existing cache untouched. Returns summary counts."""
        conn = self._connect(strict=True)
        table = env("SQL_PORTS_TABLE", "Ports")
        code_col = env("SQL_PORTS_CODE_COLUMN", "UNCode")
        name_col = env("SQL_PORTS_NAME_COLUMN", "Name")
        try:
            cur = conn.cursor()
            cur.execute(f"SELECT [{code_col}], [{name_col}], [PortId], [Latitude], [Longitude] "
                        f"FROM [{table}] WHERE ISNULL([IsDeleted], 0) = 0 ORDER BY [PortId]")
            rows = cur.fetchall()
        except Exception as e:
            raise PortsDBError(f"query on {table} failed: {e}") from e
        by_code: dict[str, list[str]] = {}
        names: list[str] = []
        positions: list[list] = []
        seen: set[str] = set()
        for code, name, port_id, lat, lon in rows:
            nm = str(name or "").strip().upper()
            if not nm:
                continue
            la, lo = parse_dm(lat), parse_dm(lon)
            if la is not None and lo is not None and abs(la) <= 90 and abs(lo) <= 180:
                positions.append([nm, round(la, 6), round(lo, 6), port_id])
            if nm not in seen:
                seen.add(nm)
                names.append(nm)
            c = str(code or "").strip().upper()
            if is_unlocode(c) and nm not in by_code.setdefault(c, []):
                by_code[c].append(nm)
        if not names:
            raise PortsDBError(f"{table} returned no ports — cache left unchanged")
        data = {"format": 3, "refreshed": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "rows": len(rows), "by_code": by_code, "names": names, "positions": positions}
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        if self.cache_path.exists():
            shutil.copy2(self.cache_path, self.cache_path.with_suffix(".json.bak"))
        tmp = self.cache_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.cache_path)
        self._load(data)
        return {"rows": len(rows), "names": len(names), "codes": len(by_code),
                "no_code": sum(1 for r in rows if not is_unlocode(str(r[0] or ""))),
                "positions": len(positions)}

    def load_all(self) -> int:
        """`poll --fetch-ports`: refresh the cache from the DB once, up front.
        Returns the number of live ports loaded, or 0 when the DB is unavailable /
        skipped (the existing cache is then kept, so the run still works)."""
        try:
            return self.refresh()["rows"]
        except PortsDBError:
            return 0

    # -- Public API -------------------------------------------------------- #
    def match(self, unlocode: str | None, name: str | None) -> tuple[str | None, str]:
        """STRICT lookup against the ports master. Accepted when the UNLOCODE is in
        the master, or when the API port NAME equals a master name after name_key
        (upper case, commas removed; nothing else). Returns
        (MASTER NAME as in the master, "") or (None, reason) — the caller HOLDS the
        form until the port is added to the master, instead of sending an
        unverified code/name."""
        code = (unlocode or "").strip().upper()
        nm = (name or "").strip().upper()
        if is_unlocode(code) and code in self.by_code:
            options = self.by_code[code]
            # one code can carry several master names (aliases); prefer the one the
            # vessel reported, else the master's first (lowest PortId) entry
            return (nm if nm in options else options[0]), ""
        # exact name match: the source PortName, then the "code" value itself when
        # it is a NAME (the source sometimes carries a location name in its code
        # fields, e.g. "FPSO P-77 (FPSO)"). A code-shaped value is never matched as
        # a name — the master has ~90 junk rows named like codes ("BRPYF").
        for cand in (nm, "" if _UNLOCODE.match(code) else code):
            if cand and name_key(cand) in self.by_key:
                return self.by_key[name_key(cand)], ""
        if not code and not nm:
            return None, "no port UNLOCODE or name in the source data"
        return None, (f"port {nm or '-'} ({code or 'no UNLOCODE'}) is not in the ports master "
                      f"- add it, then run with --fetch-ports")

    def nearest(self, lat: float, lon: float, max_nm: float) -> tuple[str | None, float | None]:
        """Closest master port to (lat, lon) in decimal degrees: (NAME, distance nm)
        when within `max_nm`, else (None, distance to the closest, or None when the
        cache has no positions). Ties go to the lowest PortId (cache order)."""
        best, best_d = None, None
        for name, plat, plon in self.positions:
            d = distance_nm(lat, lon, plat, plon)
            if best_d is None or d < best_d:
                best, best_d = name, d
        if best_d is None or best_d > max_nm:
            return None, best_d
        return best, best_d

    def closest(self, lat: float, lon: float, n: int = 3) -> list[tuple[str, float]]:
        """The `n` closest master ports to (lat, lon), any distance: [(NAME, nm), ...]
        (one entry per name) — the hint shown for a port that must be added."""
        best: dict[str, float] = {}
        for name, plat, plon in self.positions:
            d = distance_nm(lat, lon, plat, plon)
            if d < best.get(name, math.inf):
                best[name] = d
        return sorted(best.items(), key=lambda kv: kv[1])[:n]

    def resolve(self, unlocode: str | None, fallback: str | None = None) -> str | None:
        """Lenient lookup (legacy): the master name for a code, else the fallback
        or the raw code. The form pipeline uses `match` (strict) instead."""
        code = (unlocode or "").strip().upper()
        if not code:
            return fallback
        hit = self.by_code.get(code)
        return (hit[0] if hit else None) or fallback or code


_RESOLVER: PortResolver | None = None


def get_resolver() -> PortResolver:
    global _RESOLVER
    if _RESOLVER is None:
        _RESOLVER = PortResolver()
    return _RESOLVER
