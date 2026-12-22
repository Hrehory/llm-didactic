"""Teachers' requests to load a specific model (SQLite)."""

from __future__ import annotations

import contextlib
import datetime as dt
import sqlite3
from collections.abc import Iterator
from pathlib import Path

STATUSES = ("new", "approved", "rejected", "deployed", "done")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS model_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    teacher_email TEXT NOT NULL,
    course TEXT NOT NULL,
    model TEXT NOT NULL,
    date_from TEXT NOT NULL,
    date_to TEXT NOT NULL,
    justification TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    admin_note TEXT NOT NULL DEFAULT ''
)
"""


class RequestsDB:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        with self._conn() as c:
            c.execute(_SCHEMA)

    @contextlib.contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        """Transaction (commit/rollback) and closing the connection – `with sqlite3.connect()` alone does not close it."""
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def add(self, teacher_email: str, course: str, model: str, date_from: dt.date, date_to: dt.date,
            justification: str) -> int:
        if date_to < date_from:
            raise ValueError("end date is before start date")
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO model_requests (created_at, teacher_email, course, model, date_from, date_to, justification)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), teacher_email, course,
                 model.strip(), date_from.isoformat(), date_to.isoformat(), justification.strip()),
            )
            return int(cur.lastrowid)

    def list(self, teacher_email: str | None = None, status: str | None = None) -> list[dict]:
        q, args = "SELECT * FROM model_requests WHERE 1=1", []
        if teacher_email:
            q += " AND teacher_email = ?"
            args.append(teacher_email)
        if status:
            q += " AND status = ?"
            args.append(status)
        with self._conn() as c:
            return [dict(r) for r in c.execute(q + " ORDER BY id DESC", args)]

    def set_status(self, req_id: int, status: str, note: str = "") -> None:
        if status not in STATUSES:
            raise ValueError(f"status must be one of: {', '.join(STATUSES)}")
        with self._conn() as c:
            cur = c.execute("UPDATE model_requests SET status = ?, admin_note = ? WHERE id = ?",
                            (status, note, req_id))
            if cur.rowcount == 0:
                raise KeyError(f"no request #{req_id}")
