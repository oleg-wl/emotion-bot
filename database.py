"""Хранение ответов и расписания в SQLite."""

import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone


def utcnow_iso():
    """Текущее время в UTC в виде ISO-строки."""
    return datetime.now(timezone.utc).isoformat()


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    run_id INTEGER,
    scheduled_at TEXT NOT NULL,
    sent_at TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    FOREIGN KEY (run_id) REFERENCES runs (id)
);

CREATE TABLE IF NOT EXISTS responses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    reminder_id INTEGER,
    emotion TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL,
    reason_at TEXT,
    FOREIGN KEY (reminder_id) REFERENCES reminders (id)
);

CREATE TABLE IF NOT EXISTS api_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL UNIQUE,
    token TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reminders_chat ON reminders (chat_id, scheduled_at);
CREATE INDEX IF NOT EXISTS idx_responses_chat ON responses (chat_id, created_at);
"""


class Database:
    def __init__(self, path="emotions.db"):
        self.path = path
        self._init()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA journal_mode = WAL")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init(self):
        with self._conn() as conn:
            conn.executescript(SCHEMA)

    # ---- runs ----

    def start_run(self, chat_id, start_date, end_date):
        """Завершает предыдущую серию и создаёт новую. Возвращает id серии."""
        now = utcnow_iso()
        with self._conn() as conn:
            conn.execute(
                "UPDATE runs SET active = 0 WHERE chat_id = ? AND active = 1",
                (chat_id,),
            )
            conn.execute(
                "UPDATE reminders SET status = 'cancelled' "
                "WHERE chat_id = ? AND status = 'pending'",
                (chat_id,),
            )
            cur = conn.execute(
                "INSERT INTO runs (chat_id, start_date, end_date, active, created_at) "
                "VALUES (?, ?, ?, 1, ?)",
                (chat_id, start_date.isoformat(), end_date.isoformat(), now),
            )
            return cur.lastrowid

    def stop_run(self, chat_id):
        """Останавливает активную серию и отменяет её напоминания."""
        with self._conn() as conn:
            conn.execute(
                "UPDATE runs SET active = 0 WHERE chat_id = ? AND active = 1",
                (chat_id,),
            )
            conn.execute(
                "UPDATE reminders SET status = 'cancelled' "
                "WHERE chat_id = ? AND status IN ('pending', 'sent')",
                (chat_id,),
            )

    # ---- reminders ----

    def create_reminder(self, chat_id, run_id, scheduled_at):
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO reminders (chat_id, run_id, scheduled_at, status) "
                "VALUES (?, ?, ?, 'pending')",
                (chat_id, run_id, scheduled_at),
            )
            return cur.lastrowid

    def mark_sent(self, reminder_id, sent_at):
        with self._conn() as conn:
            conn.execute(
                "UPDATE reminders SET sent_at = ?, status = 'sent' WHERE id = ?",
                (sent_at, reminder_id),
            )

    def get_pending_reminders(self):
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, chat_id, run_id, scheduled_at, sent_at, status "
                "FROM reminders WHERE status = 'pending'"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_latest_unanswered_reminder_id(self, chat_id, now):
        """Самое раннее напоминание, на которое ещё не сохранён ответ."""
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT id FROM reminders
                WHERE chat_id = ?
                  AND status IN ('pending', 'sent')
                  AND scheduled_at < ?
                  AND id NOT IN (
                      SELECT reminder_id FROM responses WHERE reminder_id IS NOT NULL
                  )
                ORDER BY scheduled_at ASC
                LIMIT 1
                """,
                (chat_id, now),
            ).fetchone()
        return row["id"] if row else None

    def get_missed_reminders(self, chat_id, now):
        """Все пропущенные напоминания (время наступило, ответа нет)."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT id, scheduled_at FROM reminders
                WHERE chat_id = ?
                  AND status IN ('pending', 'sent')
                  AND scheduled_at < ?
                  AND id NOT IN (
                      SELECT reminder_id FROM responses WHERE reminder_id IS NOT NULL
                  )
                ORDER BY scheduled_at ASC
                """,
                (chat_id, now),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---- responses ----

    def save_emotion(self, chat_id, reminder_id, emotion):
        now = utcnow_iso()
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO responses (chat_id, reminder_id, emotion, created_at) "
                "VALUES (?, ?, ?, ?)",
                (chat_id, reminder_id, emotion, now),
            )
            return cur.lastrowid

    def save_reason(self, response_id, reason):
        now = utcnow_iso()
        with self._conn() as conn:
            conn.execute(
                "UPDATE responses SET reason = ?, reason_at = ? WHERE id = ?",
                (reason, now, response_id),
            )

    def get_last_responses(self, chat_id, limit=3):
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, chat_id, reminder_id, emotion, reason, created_at, reason_at "
                "FROM responses WHERE chat_id = ? ORDER BY created_at DESC LIMIT ?",
                (chat_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---- api tokens ----

    def get_or_create_api_token(self, chat_id):
        """Возвращает существующий токен для чата или создаёт новый."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT token FROM api_tokens WHERE chat_id = ?",
                (chat_id,),
            ).fetchone()
            if row:
                return row["token"]
            token = secrets.token_urlsafe(32)
            conn.execute(
                "INSERT INTO api_tokens (chat_id, token, created_at) VALUES (?, ?, ?)",
                (chat_id, token, utcnow_iso()),
            )
            return token

    def get_chat_id_by_token(self, token):
        """Возвращает chat_id по токену или None."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT chat_id FROM api_tokens WHERE token = ?",
                (token,),
            ).fetchone()
        return row["chat_id"] if row else None


    def get_responses(self, limit=100, since=None, chat_id=None):
        """Выборка ответов для API: фильтры по дате и чату."""
        query = "SELECT id, emotion, reason, created_at FROM responses"
        conditions = []
        params = []
        if chat_id is not None:
            conditions.append("chat_id = ?")
            params.append(chat_id)
        if since:
            conditions.append("created_at >= ?")
            params.append(since)
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def get_last_run_days(self, chat_id):
        """Длительность последней серии в днях или None."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT start_date, end_date FROM runs WHERE chat_id = ? ORDER BY id DESC LIMIT 1",
                (chat_id,),
            ).fetchone()
        if not row:
            return None
        start = date.fromisoformat(row["start_date"])
        end = date.fromisoformat(row["end_date"])
        return (end - start).days + 1
