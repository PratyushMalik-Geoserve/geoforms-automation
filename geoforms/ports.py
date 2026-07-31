"""Resolve UNLOCODE -> port name via the GeoPerform prod SQL Server (point 6).

Credentials come from .env (SQL_SERVER / SQL_DATABASE / SQL_USERNAME /
SQL_PASSWORD / SQL_DRIVER, and optional SQL_PORTS_TABLE / _CODE_COLUMN /
_NAME_COLUMN). Results are cached to state/ports_cache.json so we hit the DB at
most once per code.

Everything degrades gracefully: if pyodbc isn't installed, the creds are unset,
or a lookup fails, we fall back to the caller-supplied name (PortName) or the
raw UNLOCODE. So the pipeline always runs, with or without the DB.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .config import REPO_ROOT, env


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
        server = env("SQL_SERVER")
        database = env("SQL_DATABASE")
        user = env("SQL_USERNAME")
        pwd = env("SQL_PASSWORD")
        if not (server and database and user and pwd) or server.startswith("your-"):
            return None
        try:
            import pyodbc  # optional dependency
        except ImportError:
            return None
        driver = env("SQL_DRIVER", "ODBC Driver 17 for SQL Server")
        try:
            self._conn = pyodbc.connect(
                f"DRIVER={{{driver}}};SERVER={server};DATABASE={database};"
                f"UID={user};PWD={pwd};Encrypt=yes;TrustServerCertificate=yes;",
                timeout=10,
            )
        except Exception:
            self._conn = None
        return self._conn

    def _db_lookup(self, code: str) -> str | None:
        conn = self._connect()
        if conn is None:
            return None
        table = env("SQL_PORTS_TABLE", "ports")
        code_col = env("SQL_PORTS_CODE_COLUMN", "unlocode")
        name_col = env("SQL_PORTS_NAME_COLUMN", "name")
        try:
            cur = conn.cursor()
            cur.execute(f"SELECT TOP 1 [{name_col}] FROM [{table}] WHERE [{code_col}] = ?", code)
            row = cur.fetchone()
            return str(row[0]) if row and row[0] is not None else None
        except Exception:
            return None

    # -- Public API -------------------------------------------------------- #
    def resolve(self, unlocode: str | None, fallback: str | None = None) -> str | None:
        code = (unlocode or "").strip()
        if not code:
            return fallback
        if code in self.cache:
            return self.cache[code]
        name = self._db_lookup(code)
        if name:
            self.cache[code] = name
            return name
        # don't cache misses (creds may arrive later); use fallback
        return fallback or code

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
