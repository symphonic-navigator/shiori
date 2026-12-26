"""The local cache: one SQLite file, safe for parallel use. It can be deleted at any time."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from .config import Config
from .errors import ShioriError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS vectors (
    space TEXT, hash TEXT, provider TEXT, vector TEXT, PRIMARY KEY (space, hash)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS queries (
    name TEXT PRIMARY KEY, question TEXT, date TEXT, provider TEXT, vector TEXT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
"""


class Cache:
    def __init__(self, config: Config):
        self.path: Path = config.dir / "cache" / "cache.sqlite"

    def _run(self, sql: str, rows: Iterable[tuple] | None = None, args: tuple = ()) -> list[tuple]:
        """One short transaction per call, so that parallel searches and a sync don't wait for each other long."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
                db.executescript(_SCHEMA)
                if rows is not None:
                    db.executemany(sql, rows)
                    return []
                return db.execute(sql, args).fetchall()
        except (sqlite3.Error, OSError) as e:
            raise ShioriError(
                f"The local cache {self.path} can't be used: {e}",
                "Delete the directory .shiori/cache/ and check that it is writable; nothing in it is lost for good.",
            ) from None

    def vectors(self, space: str) -> dict[str, tuple[str, str]]:
        """hash: (vector, provider)"""
        if not self.path.exists():
            return {}
        return {
            h: (v, p)
            for h, v, p in self._run("SELECT hash, vector, provider FROM vectors WHERE space = ?", None, (space,))
        }

    def add_vectors(self, space: str, rows: Iterable[tuple[str, str, str]]) -> None:
        """Rows of (hash, provider, vector)."""
        self._run("INSERT OR REPLACE INTO vectors VALUES (?, ?, ?, ?)", [(space, *r) for r in rows])

    def clear_vectors(self, space: str) -> None:
        self._run("DELETE FROM vectors WHERE space = ?", None, (space,))

    def get(self, key: str) -> str | None:
        if not self.path.exists():
            return None
        rows = self._run("SELECT value FROM meta WHERE key = ?", None, (key,))
        return rows[0][0] if rows else None

    def set(self, key: str, value: str | None) -> None:
        if value is None:
            self._run("DELETE FROM meta WHERE key = ?", None, (key,))
        else:
            self._run("INSERT OR REPLACE INTO meta VALUES (?, ?)", None, (key, value))

    def query(self, name: str) -> tuple[str, str] | None:
        """(vector, provider)"""
        if not self.path.exists():
            return None
        rows = self._run("SELECT vector, provider FROM queries WHERE name = ?", None, (name,))
        return rows[0] if rows else None

    def add_query(self, row: tuple[str, str, str, str, str], limit: int) -> None:
        self._run("INSERT OR REPLACE INTO queries VALUES (?, ?, ?, ?, ?)", None, row)
        self._run(
            "DELETE FROM queries WHERE name NOT IN (SELECT name FROM queries ORDER BY date DESC, name LIMIT ?)",
            None,
            (limit,),
        )
