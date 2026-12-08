"""SQLite session/turn storage."""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

from .config import DB_PATH, DEFAULT_VOICE
from .md import render_report

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT 'Untitled debate',
    phase INTEGER NOT NULL DEFAULT 1,
    voice TEXT NOT NULL,
    final_report TEXT
);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    user_phase INTEGER NOT NULL,
    ai_phase INTEGER NOT NULL,
    audio_file TEXT NOT NULL,
    mime TEXT NOT NULL,
    transcript TEXT NOT NULL,
    reply_text TEXT NOT NULL,
    reply_audio TEXT,
    feedback_json TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _conn():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init_db() -> None:
    with _conn() as con:
        con.executescript(SCHEMA)
        cols = {r["name"] for r in con.execute("PRAGMA table_info(sessions)")}
        if "pending_json" not in cols:  # manual-mode turn waiting for Gemini's reply
            con.execute("ALTER TABLE sessions ADD COLUMN pending_json TEXT")
        if "scores_json" not in cols:  # final scores of a finished session, for the progress view
            con.execute("ALTER TABLE sessions ADD COLUMN scores_json TEXT")
        # Every launch starts fresh: drop sessions that never got a turn, a prompt or a report.
        con.execute(
            "DELETE FROM sessions WHERE pending_json IS NULL AND (final_report IS NULL OR final_report = '') "
            "AND NOT EXISTS (SELECT 1 FROM turns t WHERE t.session_id = sessions.id)"
        )


def create_session(voice: str | None = None) -> dict[str, Any]:
    sid = uuid.uuid4().hex[:12]
    with _conn() as con:
        con.execute(
            "INSERT INTO sessions (id, created_at, voice) VALUES (?, ?, ?)",
            (sid, _now(), voice or DEFAULT_VOICE),
        )
    return get_session(sid)  # type: ignore[return-value]


def list_sessions() -> list[dict[str, Any]]:
    with _conn() as con:
        rows = con.execute(
            "SELECT s.id, s.created_at, s.title, s.phase, "
            "(SELECT COUNT(*) FROM turns t WHERE t.session_id = s.id) AS turn_count, "
            "(s.pending_json IS NOT NULL) AS has_pending "
            "FROM sessions s ORDER BY s.created_at DESC LIMIT 200"
        ).fetchall()
    # Hide empty sessions (opened but never used).
    return [dict(r) for r in rows if r["turn_count"] or r["has_pending"]][:100]


def get_session(sid: str) -> dict[str, Any] | None:
    with _conn() as con:
        row = con.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
        if not row:
            return None
        turns = con.execute(
            "SELECT * FROM turns WHERE session_id = ? ORDER BY idx", (sid,)
        ).fetchall()
    session = dict(row)
    pj = session.pop("pending_json", None)
    session["pending"] = json.loads(pj) if pj else None
    sj = session.pop("scores_json", None)
    session["scores"] = json.loads(sj) if sj else None
    session["final_report_html"] = render_report(session["final_report"]) if session.get("final_report") else None
    session["turns"] = [_turn_out(t) for t in turns]
    return session


def _turn_out(row: sqlite3.Row) -> dict[str, Any]:
    t = dict(row)
    t["feedback"] = json.loads(t.pop("feedback_json"))
    t["metrics"] = json.loads(t.pop("metrics_json"))
    return t


def update_session(sid: str, **fields: Any) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    with _conn() as con:
        con.execute(f"UPDATE sessions SET {cols} WHERE id = ?", (*fields.values(), sid))


def finished_session_ids() -> list[str]:
    """Sessions with a final report, oldest first."""
    with _conn() as con:
        rows = con.execute(
            "SELECT id FROM sessions WHERE final_report IS NOT NULL AND final_report != '' ORDER BY created_at"
        ).fetchall()
    return [r["id"] for r in rows]


def set_pending(sid: str, pending: dict[str, Any] | None) -> None:
    with _conn() as con:
        con.execute(
            "UPDATE sessions SET pending_json = ? WHERE id = ?",
            (json.dumps(pending) if pending else None, sid),
        )


def delete_session(sid: str) -> list[str]:
    """Delete a session; returns audio filenames so the caller can remove them."""
    with _conn() as con:
        row = con.execute("SELECT pending_json FROM sessions WHERE id = ?", (sid,)).fetchone()
        pending_file = (json.loads(row["pending_json"]) or {}).get("audio_file") if row and row["pending_json"] else None
        files = [
            f
            for r in con.execute(
                "SELECT audio_file, reply_audio FROM turns WHERE session_id = ?", (sid,)
            )
            for f in (r["audio_file"], r["reply_audio"])
            if f
        ]
        con.execute("DELETE FROM turns WHERE session_id = ?", (sid,))
        con.execute("DELETE FROM sessions WHERE id = ?", (sid,))
    return files + ([pending_file] if pending_file else [])


def add_turn(
    sid: str,
    *,
    user_phase: int,
    ai_phase: int,
    audio_file: str,
    mime: str,
    transcript: str,
    reply_text: str,
    reply_audio: str | None,
    feedback: dict[str, Any],
    metrics: dict[str, Any],
) -> dict[str, Any]:
    with _conn() as con:
        idx = con.execute(
            "SELECT COALESCE(MAX(idx), -1) + 1 FROM turns WHERE session_id = ?", (sid,)
        ).fetchone()[0]
        cur = con.execute(
            "INSERT INTO turns (session_id, idx, user_phase, ai_phase, audio_file, mime, "
            "transcript, reply_text, reply_audio, feedback_json, metrics_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sid, idx, user_phase, ai_phase, audio_file, mime, transcript, reply_text,
                reply_audio, json.dumps(feedback), json.dumps(metrics), _now(),
            ),
        )
        row = con.execute("SELECT * FROM turns WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _turn_out(row)
