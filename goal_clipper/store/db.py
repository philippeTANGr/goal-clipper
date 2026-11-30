"""SQLite 存储：项目/素材/任务/命中/成片的可追溯记录。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS source (
    id          INTEGER PRIMARY KEY,
    path        TEXT UNIQUE NOT NULL,
    size        INTEGER NOT NULL DEFAULT 0,
    mtime_ns    INTEGER NOT NULL DEFAULT 0,
    duration    REAL NOT NULL DEFAULT 0,
    fingerprint TEXT NOT NULL DEFAULT '',
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job (
    id          INTEGER PRIMARY KEY,
    source_id   INTEGER NOT NULL REFERENCES source(id),
    config      TEXT NOT NULL,
    stage       TEXT NOT NULL,
    error       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS hit (
    id          INTEGER PRIMARY KEY,
    job_id      INTEGER NOT NULL REFERENCES job(id),
    team        TEXT NOT NULL DEFAULT '',
    phrase      TEXT NOT NULL DEFAULT '',
    start       REAL NOT NULL,
    end         REAL NOT NULL,
    kept        INTEGER NOT NULL DEFAULT 1,
    drop_reason TEXT NOT NULL DEFAULT '',
    context     TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS clip (
    id          INTEGER PRIMARY KEY,
    hit_id      INTEGER NOT NULL REFERENCES hit(id),
    path        TEXT NOT NULL,
    start       REAL NOT NULL,
    end         REAL NOT NULL,
    duration    REAL NOT NULL DEFAULT 0,
    size        INTEGER NOT NULL DEFAULT 0,
    tail_db     REAL,
    verified    INTEGER NOT NULL DEFAULT 0
);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Database:
    """极简仓储：每次调用开一个连接，避免跨线程共享。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            yield conn
            conn.commit()
        finally:
            conn.close()

    def upsert_source(self, path: str, size: int, mtime_ns: int, duration: float,
                      fingerprint: str) -> int:
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO source(path, size, mtime_ns, duration, fingerprint, updated_at)
                   VALUES(?,?,?,?,?,?)
                   ON CONFLICT(path) DO UPDATE SET
                     size=excluded.size, mtime_ns=excluded.mtime_ns,
                     duration=excluded.duration, fingerprint=excluded.fingerprint,
                     updated_at=excluded.updated_at""",
                (path, size, mtime_ns, duration, fingerprint, _now()),
            )
            row = conn.execute("SELECT id FROM source WHERE path=?", (path,)).fetchone()
            return int(row["id"])

    def start_job(self, source_id: int, config: dict) -> int:
        payload = json.dumps(config, ensure_ascii=False, sort_keys=True)
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO job(source_id, config, stage, created_at, updated_at) VALUES(?,?,?,?,?)",
                (source_id, payload, "queued", _now(), _now()),
            )
            return int(cur.lastrowid)

    def set_stage(self, job_id: int, stage: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE job SET stage=?, updated_at=? WHERE id=?", (stage, _now(), job_id))

    def finish_job(self, job_id: int, stage: str = "done", error: str = "") -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE job SET stage=?, error=?, updated_at=? WHERE id=?",
                (stage, error, _now(), job_id),
            )

    def add_hit(self, job_id: int, team: str, phrase: str, start: float, end: float,
                kept: bool, drop_reason: str, context: str) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                """INSERT INTO hit(job_id, team, phrase, start, end, kept, drop_reason, context)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (job_id, team, phrase, start, end, int(kept), drop_reason, context),
            )
            return int(cur.lastrowid)

    def add_clip(self, hit_id: int, path: str, start: float, end: float, duration: float,
                 size: int, tail_db: float | None, verified: bool) -> None:
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO clip(hit_id, path, start, end, duration, size, tail_db, verified)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (hit_id, path, start, end, duration, size, tail_db, int(verified)),
            )

    def list_hits(self) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return list(conn.execute("SELECT * FROM hit ORDER BY start"))
