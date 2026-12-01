
import sqlite3
import os
from datetime import datetime, timezone

DB_PATH = os.environ.get("DB_PATH", "glow_astro.db")


def connect_db():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    return db


def create_call_tables():
    db = connect_db()

    db.execute("""
        CREATE TABLE IF NOT EXISTS call_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            call_id TEXT UNIQUE NOT NULL,
            caller_id TEXT NOT NULL,
            caller_name TEXT NOT NULL,
            receiver_id TEXT NOT NULL,
            receiver_name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'ringing',
            started_at TEXT,
            ended_at TEXT,
            duration_seconds INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS call_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            call_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            event_details TEXT DEFAULT '',
            created_at TEXT NOT NULL,

import sqlite3
import os
from datetime import datetime, timezone

DB_PATH = os.environ.get("DB_PATH", "glow_astro.db")


def connect_db():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    return db


def create_call_tables():
    db = connect_db()

    db.execute("""
        CREATE TABLE IF NOT EXISTS call_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            call_id TEXT UNIQUE NOT NULL,
            caller_id TEXT NOT NULL,
            caller_name TEXT NOT NULL,
            receiver_id TEXT NOT NULL,
            receiver_name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'ringing',
            started_at TEXT,
            ended_at TEXT,
            duration_seconds INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS call_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            call_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            event_details TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY(call_id)
                REFERENCES call_records(call_id)
        )
    """)

    db.commit()
    db.close()


def add_call_record(call_id, caller_id, caller_name,
                    receiver_id, receiver_name):
    db = connect_db()
    now = datetime.now(timezone.utc).isoformat()

    db.execute("""
        INSERT INTO call_records (
            call_id, caller_id, caller_name,
            receiver_id, receiver_name, status, created_at
        )
        VALUES (?, ?, ?, ?, ?, 'ringing', ?)
    """, (
        call_id, caller_id, caller_name,
        receiver_id, receiver_name, now
    ))

    db.execute("""
        INSERT INTO call_events (
            call_id, event_type, event_details, created_at
        )
        VALUES (?, 'call_requested', 'Call request created', ?)
    """, (call_id, now))

    db.commit()
    db.close()


def add_call_event(call_id, event_type, details=""):
    db = connect_db()
    now = datetime.now(timezone.utc).isoformat()

    db.execute("""
        INSERT INTO call_events (
            call_id, event_type, event_details, created_at
        )
        VALUES (?, ?, ?, ?)
    """, (call_id, event_type, details, now))

    db.commit()
    db.close()


def update_call_status(call_id, status):
    allowed = {
        "ringing", "accepted", "rejected",
        "missed", "ended", "cancelled"
    }

    if status not in allowed:
        raise ValueError("Invalid call status")

    db = connect_db()
    now = datetime.now(timezone.utc).isoformat()

    if status == "accepted":
        db.execute("""
            UPDATE call_records
            SET status = ?, started_at = ?
            WHERE call_id = ?
        """, (status, now, call_id))

    elif status in {"ended", "rejected", "missed", "cancelled"}:
        db.execute("""
            UPDATE call_records
            SET status = ?, ended_at = ?,
                duration_seconds = CASE
                    WHEN started_at IS NOT NULL
                    THEN MAX(0, CAST(
                        (julianday(?) - julianday(started_at))
                        * 86400 AS INTEGER
                    ))
                    ELSE 0
                END
            WHERE call_id = ?
        """, (status, now, now, call_id))

    else:
        db.execute("""
            UPDATE call_records
            SET status = ?
            WHERE call_id = ?
        """, (status, call_id))

    db.commit()
    db.close()

    add_call_event(call_id, status, "Call status changed")


def get_call_history():
    db = connect_db()

    rows = db.execute("""
        SELECT *
        FROM call_records
        ORDER BY id DESC
    """).fetchall()

    db.close()
    return [dict(row) for row in rows]


def get_call_events(call_id):
    db = connect_db()

    rows = db.execute("""
        SELECT *
        FROM call_events
        WHERE call_id = ?
        ORDER BY id ASC
    """, (call_id,)).fetchall()

    db.close()
    return [dict(row) for row in rows]


create_call_tables()
            FOREIGN KEY(call_id)
                REFERENCES call_records(call_id)
        )
    """)

    db.commit()
    db.close()


def add_call_record(call_id, caller_id, caller_name,
                    receiver_id, receiver_name):
    db = connect_db()
    now = datetime.now(timezone.utc).isoformat()

    db.execute("""
        INSERT INTO call_records (
            call_id, caller_id, caller_name,
            receiver_id, receiver_name, status, created_at
        )
        VALUES (?, ?, ?, ?, ?, 'ringing', ?)
    """, (
        call_id, caller_id, caller_name,
        receiver_id, receiver_name, now
    ))

    db.execute("""
        INSERT INTO call_events (
            call_id, event_type, event_details, created_at
        )
        VALUES (?, 'call_requested', 'Call request created', ?)
    """, (call_id, now))

    db.commit()
    db.close()


def add_call_event(call_id, event_type, details=""):
    db = connect_db()
    now = datetime.now(timezone.utc).isoformat()

    db.execute("""
        INSERT INTO call_events (
            call_id, event_type, event_details, created_at
        )
        VALUES (?, ?, ?, ?)
    """, (call_id, event_type, details, now))

    db.commit()
    db.close()


def update_call_status(call_id, status):
    allowed = {
        "ringing", "accepted", "rejected",
        "missed", "ended", "cancelled"
    }

    if status not in allowed:
        raise ValueError("Invalid call status")

    db = connect_db()
    now = datetime.now(timezone.utc).isoformat()

