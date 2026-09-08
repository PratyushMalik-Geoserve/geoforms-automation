"""Resolve UNLOCODE -> port name from a cache of the GeoPerform prod ports table.

Model (point 6): the WHOLE ports table is pulled once per run and cached to
state/ports_cache.json (via `load_all()`, triggered by `poll --fetch-ports`,
analogous to `--fetch --fresh` for the API data). Every `resolve()` then reads
that cache only — no per-lookup DB round-trips. Between refreshes the cached
table is reused, so a run needs no DB connectivity at all.

Uses **pymssql** — a pure-Python driver (FreeTDS bundled in the wheels), so there
is NO dependency on a system ODBC driver. Credentials come from .env (SQL_SERVER /
SQL_DATABASE / SQL_USERNAME / SQL_PASSWORD / SQL_PORT, and optional
SQL_PORTS_TABLE / _CODE_COLUMN / _NAME_COLUMN).

`GEOFORMS_SKIP_PORT_DB` is a hard offline guard: when set, the ports DB is NEVER
contacted, so even `--fetch-ports` becomes a no-op that reuses the existing cache
(used by the test suite / calibration and any offline host). Leave it UNSET in
production so `--fetch-ports` can refresh the table.

Everything degrades gracefully: if the DB is unreachable/skipped or a code is not
in the cache, `resolve()` falls back to the caller-supplied name (PortName) or the
raw UNLOCODE. So the pipeline always runs, with or without a fresh table.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .config import REPO_ROOT, env, env_bool


class PortResolver:
    def __init__(self, cache_path: Path | None = None):
        self.cache_path = cache_path or (REPO_ROOT / "state" / "ports_cache.json")
        self.cache: dict[str, str] = {}
        if self.cache_path.exists():
            try:
                self.cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self.cache = {}
        self._conn = None
        self._conn_tried = False

    # -- DB connection (lazy, best-effort) --------------------------------- #
    def _connect(self):
        if self._conn_tried:
            return self._conn
        self._conn_tried = True
        # Hard offline guard: when truthy the ports DB is NEVER contacted (even by
        # --fetch-ports). env_bool so "0"/"false"/"" all mean OFF (the plain string
        # "0" is truthy, so the old `if env(...)` skipped even when set to 0).
        if env_bool("GEOFORMS_SKIP_PORT_DB", False):
            return None
        server = env("SQL_SERVER")
        database = env("SQL_DATABASE")
        user = env("SQL_USERNAME")
        pwd = env("SQL_PASSWORD")
        if not (server and database and user and pwd) or server.startswith("your-"):
            return None
        try:
            import pymssql  # pure-Python driver, no system ODBC needed
        except ImportError:
            return None
        try:
            port = int(env("SQL_PORT", "1433") or "1433")
        except ValueError:
            port = 1433
        try:
            self._conn = pymssql.connect(
                server=server, user=user, password=pwd, database=database,
                port=port, login_timeout=5, timeout=15,
            )
        except Exception:
            self._conn = None
        return self._conn

    def load_all(self) -> int:
        """Pull the ENTIRE ports table into the cache (UNLOCODE -> name) and save it.
        Called once at the start of a run when `--fetch-ports` is given. Returns the
        number of ports loaded; 0 when the DB is unavailable or skipped (existing
        cache is then left untouched, so the run still uses it)."""
        conn = self._connect()
        if conn is None:
            return 0
        table = env("SQL_PORTS_TABLE", "ports")
        code_col = env("SQL_PORTS_CODE_COLUMN", "unlocode")
        name_col = env("SQL_PORTS_NAME_COLUMN", "name")
        try:
            cur = conn.cursor()
            cur.execute(f"SELECT [{code_col}], [{name_col}] FROM [{table}]")
            loaded: dict[str, str] = {}
            for row in cur.fetchall():
                if row[0] is None or row[1] is None:
                    continue
                code = str(row[0]).strip().upper()
                if code:
                    loaded[code] = str(row[1]).strip()
        except Exception:
            return 0
        if loaded:
            self.cache.update(loaded)
            self.save()
        return len(loaded)

    # -- Public API -------------------------------------------------------- #
    def resolve(self, unlocode: str | None, fallback: str | None = None) -> str | None:
        """Cache-only resolve (no live DB round-trip): a name if the code is in the
        cached ports table (refresh it with `poll --fetch-ports`), else the
        caller's fallback (PortName) or the raw code."""
        code = (unlocode or "").strip()
        if not code:
            return fallback
        hit = self.cache.get(code) or self.cache.get(code.upper())
        return hit or fallback or code

    def save(self) -> None:
        if not self.cache:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(self.cache, indent=1), encoding="utf-8")


_RESOLVER: PortResolver | None = None


def get_resolver() -> PortResolver:
    global _RESOLVER
    if _RESOLVER is None:
        _RESOLVER = PortResolver()
    return _RESOLVER
