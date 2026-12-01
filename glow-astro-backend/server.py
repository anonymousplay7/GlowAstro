
import os
import json
import uuid
import sqlite3
from datetime import datetime, timezone
from functools import wraps

from flask import Flask, jsonify, request
from flask_cors import CORS
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests

app = Flask(__name__)

CORS(
    app,
    origins=[
        "https://glow-astro.onrender.com",
        "https://glowastroadmin.onrender.com"
    ],
    allow_headers=["Content-Type", "Authorization"],
    methods=["GET", "POST", "DELETE", "OPTIONS"]
)

SECRET_KEY = os.environ.get("FLASK_SECRET_KEY")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID")

if not SECRET_KEY:
    raise RuntimeError("FLASK_SECRET_KEY environment variable is required")

serializer = URLSafeTimedSerializer(SECRET_KEY)

DB_PATH = os.environ.get("DB_PATH", "glow_astro.db")
os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)


def now():
    return datetime.now(timezone.utc).isoformat()


def db():
    connection = sqlite3.connect(DB_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS ga_users (
            id TEXT PRIMARY KEY,
            email TEXT UNIQUE NOT NULL,
            name TEXT,
            token_version INTEGER DEFAULT 0,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS ga_profiles (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            full_name TEXT NOT NULL,
            birth_date TEXT,
            birth_time TEXT,
            country TEXT,
            state TEXT,
            city TEXT,
            birth_place TEXT,
            created_at TEXT,
            FOREIGN KEY(user_id) REFERENCES ga_users(id)
        );

        CREATE TABLE IF NOT EXISTS ga_messages (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            profile_key TEXT NOT NULL,
            sender TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT,
            FOREIGN KEY(user_id) REFERENCES ga_users(id)
        );

        CREATE TABLE IF NOT EXISTS ga_calls (
            id TEXT PRIMARY KEY,
            caller_id TEXT NOT NULL,
            caller_name TEXT,
            receiver_id TEXT NOT NULL,
            receiver_name TEXT,
            status TEXT NOT NULL,
            created_at TEXT,
            accepted_at TEXT,
            ended_at TEXT,
            duration_seconds INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS ga_call_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            call_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            details TEXT,
            created_at TEXT,
            FOREIGN KEY(call_id) REFERENCES ga_calls(id)
        );

        CREATE TABLE IF NOT EXISTS ga_call_signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            call_id TEXT NOT NULL,
            sender_id TEXT NOT NULL,
            signal_type TEXT NOT NULL,
            payload TEXT NOT NULL,
            created_at TEXT,
            FOREIGN KEY(call_id) REFERENCES ga_calls(id)
        );

        CREATE INDEX IF NOT EXISTS ga_messages_user_idx
        ON ga_messages(user_id, profile_key);

        CREATE INDEX IF NOT EXISTS ga_signals_call_idx
        ON ga_call_signals(call_id, id);
        """)


initialize_database()


def make_token(data):
    return serializer.dumps(data)


def read_token(token):
    return serializer.loads(token, max_age=60 * 60 * 24 * 30)


def current_user():
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None

    try:
        data = read_token(header[7:])

        if data.get("role") == "admin":
            return data

        with db() as con:
            user = con.execute(
                "SELECT token_version FROM ga_users WHERE id = ?",
                (data.get("user_id"),)
            ).fetchone()

        if not user:
            return None

        if user["token_version"] != data.get("token_version"):
            return None

        return data

    except (BadSignature, SignatureExpired, TypeError):
        return None


def require_user(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        user = current_user()

        if not user or user.get("role") != "user":
            return jsonify({"error": "Unauthorized"}), 401

        request.user_data = user
        return function(*args, **kwargs)

    return wrapper


def require_admin(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        user = current_user()

        if not user or user.get("role") != "admin":
            return jsonify({"error": "Admin login required"}), 401

        return function(*args, **kwargs)

    return wrapper


def get_user_id():
    return request.user_data["user_id"]


def add_event(con, call_id, event_type, details=""):
    con.execute(
        """INSERT INTO ga_call_events
        (call_id, event_type, details, created_at)
        VALUES (?, ?, ?, ?)""",
        (call_id, event_type, details, now())
    )


def get_call_for_participant(call_id, user_id):
    with db() as con:
        return con.execute(
            """SELECT * FROM ga_calls
            WHERE id = ? AND (caller_id = ? OR receiver_id = ?)""",
            (call_id, user_id, user_id)
        ).fetchone()


# ---------------- HEALTH ----------------

@app.get("/api/health")
def health():
    return jsonify({
        "status": "online",
        "project": "Glow Astro",
        "service": "Backend"
    })


# ---------------- GOOGLE LOGIN ----------------

@app.post("/api/google-login")
def google_login():
    if not GOOGLE_CLIENT_ID:
        return jsonify({"error": "Google Client ID is not configured"}), 503

    body = request.get_json(silent=True) or {}
    credential = body.get("credential") or body.get("id_token")

    if not credential:
        return jsonify({"error": "Google credential is required"}), 400

    try:
        google_user = id_token.verify_oauth2_token(
            credential,
            google_requests.Request(),
            GOOGLE_CLIENT_ID
        )

        email = google_user.get("email")
        name = google_user.get("name", "User")
        google_id = google_user.get("sub")

        if not email or not google_id:
            return jsonify({"error": "Invalid Google account"}), 401

        with db() as con:
            user = con.execute(
                "SELECT * FROM ga_users WHERE email = ?",
                (email,)
            ).fetchone()

            if user:
                user_id = user["id"]
            else:
                user_id = str(uuid.uuid4())
                con.execute(
                    """INSERT INTO ga_users
                    (id, email, name, token_version, created_at)
                    VALUES (?, ?, ?, 0, ?)""",
                    (user_id, email, name, now())
                )

            user = con.execute(
                "SELECT * FROM ga_users WHERE id = ?",
                (user_id,)
            ).fetchone()

        token = make_token({
            "role": "user",
            "user_id": user_id,
            "token_version": user["token_version"]
        })

        return jsonify({
            "success": True,
            "token": token,
            "user": {
                "id": user_id,
                "email": email,
                "name": name
            }
        })

    except Exception:
        app.logger.exception("Google login failed")
        return jsonify({"error": "Google login failed"}), 401


@app.post("/api/logout")
@require_user
def logout():
    with db() as con:
        con.execute(
            "UPDATE ga_users SET token_version = token_version + 1 WHERE id = ?",
            (get_user_id(),)
        )

    return jsonify({"success": True})


# ---------------- BIRTH PROFILES ----------------

@app.get("/api/profiles")
@require_user
def get_profiles():
    with db() as con:
        rows = con.execute(
            """SELECT * FROM ga_profiles
            WHERE user_id = ? ORDER BY created_at DESC""",
            (get_user_id(),)
        ).fetchall()

    return jsonify({
        "success": True,
        "profiles": [dict(row) for row in rows]
    })


@app.post("/api/profiles")
@require_user
def create_profile():
    body = request.get_json(silent=True) or {}

    name = (body.get("full_name") or body.get("name") or "").strip()

    if not name:
        return jsonify({"error": "Enter the person's name."}), 400

    profile_id = str(uuid.uuid4())

    with db() as con:
        con.execute(
            """INSERT INTO ga_profiles
            (id, user_id, full_name, birth_date, birth_time,
             country, state, city, birth_place, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                profile_id,
                get_user_id(),
                name,
                body.get("birth_date", ""),
                body.get("birth_time", ""),
                body.get("country", ""),
                body.get("state", ""),
                body.get("city", ""),
                body.get("birth_place", ""),
                now()
            )
        )

    return jsonify({
        "success": True,
        "message": "Profile saved successfully.",
        "profile": {
            "id": profile_id,
            "full_name": name
        }
    }), 201


@app.delete("/api/profiles/<profile_id>")
@require_user
def delete_profile(profile_id):
    with db() as con:
        result = con.execute(
            "DELETE FROM ga_profiles WHERE id = ? AND user_id = ?",
            (profile_id, get_user_id())
        )

    if result.rowcount == 0:
        return jsonify({"error": "Profile not found"}), 404

    return jsonify({"success": True})


# ---------------- PERSONAL MESSAGE CHAT ----------------

@app.get("/api/messages/<profile_id>")
@require_user
def get_messages(profile_id):
    with db() as con:
        profile = con.execute(
            "SELECT id FROM ga_profiles WHERE id = ? AND user_id = ?",
            (profile_id, get_user_id())
        ).fetchone()

        if not profile:
            return jsonify({"error": "Profile not found"}), 404

        rows = con.execute(
            """SELECT * FROM ga_messages
            WHERE user_id = ? AND profile_key = ?
            ORDER BY created_at ASC""",
            (get_user_id(), profile_id)
        ).fetchall()

    return jsonify({
        "success": True,
        "messages": [dict(row) for row in rows]
    })


@app.post("/api/messages/<profile_id>")
@require_user
def send_message(profile_id):
    body = request.get_json(silent=True) or {}
    message = (body.get("message") or body.get("text") or "").strip()

    if not message:
        return jsonify({"error": "Message cannot be empty"}), 400

    with db() as con:
        profile = con.execute(
            "SELECT id FROM ga_profiles WHERE id = ? AND user_id = ?",
            (profile_id, get_user_id())
        ).fetchone()

        if not profile:
            return jsonify({"error": "Profile not found"}), 404

        message_id = str(uuid.uuid4())
        created = now()

        con.execute(
            """INSERT INTO ga_messages
            (id, user_id, profile_key, sender, message, created_at)
            VALUES (?, ?, ?, 'user', ?, ?)""",
            (message_id, get_user_id(), profile_id, message, created)
        )

    return jsonify({
        "success": True,
        "message": {
            "id": message_id,
            "sender": "user",
            "message": message,
            "created_at": created
        }
    }), 201


# ---------------- SUPPORT CHAT ----------------

@app.get("/api/support")
@require_user
def get_support():
    with db() as con:
        rows = con.execute(
            """SELECT * FROM ga_messages
            WHERE user_id = ? AND profile_key = 'support'
            ORDER BY created_at ASC""",
            (get_user_id(),)
        ).fetchall()

    return jsonify({
        "success": True,
        "messages": [dict(row) for row in rows]
    })


@app.post("/api/support")
@require_user
def send_support():
    body = request.get_json(silent=True) or {}
    message = (body.get("message") or body.get("text") or "").strip()

    if not message:
        return jsonify({"error": "Message cannot be empty"}), 400

    message_id = str(uuid.uuid4())
    created = now()

    with db() as con:
        con.execute(
            """INSERT INTO ga_messages
            (id, user_id, profile_key, sender, message, created_at)
            VALUES (?, ?, 'support', 'user', ?, ?)""",
            (message_id, get_user_id(), message, created)
        )

    return jsonify({
        "success": True,
        "message": {
            "id": message_id,
            "sender": "user",
            "message": message,
            "created_at": created
        }
    }), 201


# ---------------- ADMIN LOGIN ----------------

@app.post("/api/admin-login")
def admin_login():
    if not ADMIN_PASSWORD:
        return jsonify({"error": "ADMIN_PASSWORD is not configured"}), 503

    body = request.get_json(silent=True) or {}

    if body.get("password") != ADMIN_PASSWORD:
        return jsonify({"error": "Incorrect admin password"}), 401

    token = make_token({"role": "admin"})

    return jsonify({
        "success": True,
        "token": token
    })


# ---------------- ADMIN CONVERSATIONS ----------------

@app.get("/api/admin/conversations")
@require_admin
def admin_conversations():
    with db() as con:
        rows = con.execute("""
            SELECT
                m.user_id,
                m.profile_key,
                u.name,
                u.email,
                p.full_name AS profile_name,
                MAX(m.created_at) AS last_message
            FROM ga_messages m
            JOIN ga_users u ON u.id = m.user_id
            LEFT JOIN ga_profiles p
                ON p.id = m.profile_key AND m.profile_key != 'support'
            GROUP BY m.user_id, m.profile_key
            ORDER BY last_message DESC
        """).fetchall()

    return jsonify({
        "success": True,
        "conversations": [dict(row) for row in rows]
    })


@app.route(
    "/api/admin/messages/<user_id>/<profile_key>",
    methods=["GET", "POST"]
)
@require_admin
def admin_messages(user_id, profile_key):
    with db() as con:
        user = con.execute(
            "SELECT id FROM ga_users WHERE id = ?",
            (user_id,)
        ).fetchone()

        if not user:
            return jsonify({"error": "User not found"}), 404

        if request.method == "GET":
            rows = con.execute(
                """SELECT * FROM ga_messages
                WHERE user_id = ? AND profile_key = ?
                ORDER BY created_at ASC""",
                (user_id, profile_key)
            ).fetchall()

            return jsonify({
                "success": True,
                "messages": [dict(row) for row in rows]
            })

        body = request.get_json(silent=True) or {}
        message = (body.get("message") or body.get("text") or "").strip()

        if not message:
            return jsonify({"error": "Message cannot be empty"}), 400

        message_id = str(uuid.uuid4())
        created = now()

        con.execute(
            """INSERT INTO ga_messages
            (id, user_id, profile_key, sender, message, created_at)
            VALUES (?, ?, ?, 'admin', ?, ?)""",
            (message_id, user_id, profile_key, message, created)
        )

    return jsonify({
        "success": True,
        "message": {
            "id": message_id,
            "sender": "admin",
            "message": message,
            "created_at": created
        }
    }), 201


@app.delete("/api/admin/messages/<message_id>")
@require_admin
def admin_delete_message(message_id):
    with db() as con:
        result = con.execute(
            "DELETE FROM ga_messages WHERE id = ?",
            (message_id,)
        )

    if result.rowcount == 0:
        return jsonify({"error": "Message not found"}), 404

    return jsonify({"success": True})


# ---------------- VOICE CALLS ----------------

@app.post("/api/calls")
@require_user
def create_call():
    body = request.get_json(silent=True) or {}
    receiver_id = (body.get("receiver_id") or "").strip()

    if not receiver_id or receiver_id == get_user_id():
        return jsonify({"error": "A valid receiver is required"}), 400

    with db() as con:
        receiver = con.execute(
            "SELECT id, name FROM ga_users WHERE id = ?",
            (receiver_id,)
        ).fetchone()

        if not receiver:
            return jsonify({"error": "Receiver not found"}), 404

        active = con.execute(
            """SELECT id FROM ga_calls
            WHERE status IN ('ringing', 'accepted')
            AND (caller_id = ? OR receiver_id = ?)""",
            (get_user_id(), get_user_id())
        ).fetchone()

        if active:
            return jsonify({"error": "You already have an active call"}), 409

        caller = con.execute(
            "SELECT name FROM ga_users WHERE id = ?",
            (get_user_id(),)
        ).fetchone()

        call_id = str(uuid.uuid4())
        created = now()

        con.execute(
            """INSERT INTO ga_calls
            (id, caller_id, caller_name, receiver_id,
             receiver_name, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'ringing', ?)""",
            (
                call_id,
                get_user_id(),
                caller["name"],
                receiver_id,
                receiver["name"],
                created
            )
        )

        add_event(con, call_id, "requested")

    return jsonify({
        "success": True,
        "call_id": call_id,
        "status": "ringing"
    }), 201


@app.post("/api/calls/<call_id>/accept")
@require_user
def accept_call(call_id):
    with db() as con:
        call = con.execute(
            """SELECT * FROM ga_calls
            WHERE id = ? AND receiver_id = ?""",
            (call_id, get_user_id())
        ).fetchone()

        if not call or call["status"] != "ringing":
            return jsonify({"error": "Call cannot be accepted"}), 404

        accepted = now()

        con.execute(
            """UPDATE ga_calls
            SET status = 'accepted', accepted_at = ?
            WHERE id = ?""",
            (accepted, call_id)
        )

        add_event(con, call_id, "accepted")

    return jsonify({"success": True, "status": "accepted"})


@app.post("/api/calls/<call_id>/reject")
@require_user
def reject_call(call_id):
    with db() as con:
        call = con.execute(
            """SELECT * FROM ga_calls
            WHERE id = ? AND receiver_id = ?""",
            (call_id, get_user_id())
        ).fetchone()

        if not call or call["status"] != "ringing":
            return jsonify({"error": "Call cannot be rejected"}), 404

        con.execute(
            "UPDATE ga_calls SET status = 'rejected', ended_at = ? WHERE id = ?",
            (now(), call_id)
        )

        add_event(con, call_id, "rejected")

    return jsonify({"success": True, "status": "rejected"})


@app.post("/api/calls/<call_id>/end")
@require_user
def end_call(call_id):
    with db() as con:
        call = con.execute(
            """SELECT * FROM ga_calls
            WHERE id = ? AND (caller_id = ? OR receiver_id = ?)""",
            (call_id, get_user_id(), get_user_id())
        ).fetchone()

        if not call:
            return jsonify({"error": "Call not found"}), 404

        if call["status"] not in ("ringing", "accepted"):
            return jsonify({"error": "Call has already ended"}), 409

        ended = datetime.now(timezone.utc)
        duration = 0

        if call["accepted_at"]:
            start = datetime.fromisoformat(call["accepted_at"])
            duration = max(0, int((ended - start).total_seconds()))

        con.execute(
            """UPDATE ga_calls
            SET status = 'ended', ended_at = ?, duration_seconds = ?
            WHERE id = ?""",
            (ended.isoformat(), duration, call_id)
        )

        add_event(con, call_id, "ended", str(duration))

    return jsonify({
        "success": True,
        "status": "ended",
        "duration_seconds": duration
    })


# WebRTC signaling: stores offer, answer and ICE messages only.
# It never stores voice audio.

@app.post("/api/calls/<call_id>/signals")
@require_user
def send_call_signal(call_id):
    body = request.get_json(silent=True) or {}
    signal_type = body.get("signal_type")
    payload = body.get("payload")

    if signal_type not in ("offer", "answer", "ice"):
        return jsonify({"error": "Invalid signal type"}), 400

    if payload is None:
        return jsonify({"error": "Signal payload is required"}), 400

    call = get_call_for_participant(call_id, get_user_id())

    if not call or call["status"] not in ("ringing", "accepted"):
        return jsonify({"error": "Active call not found"}), 404

    with db() as con:
        con.execute(
            """INSERT INTO ga_call_signals
            (call_id, sender_id, signal_type, payload, created_at)
            VALUES (?, ?, ?, ?, ?)""",
            (
                call_id,
                get_user_id(),
                signal_type,
                json.dumps(payload),
                now()
            )
        )

        add_event(con, call_id, "signal_" + signal_type)

    return jsonify({"success": True}), 201


@app.get("/api/calls/<call_id>/signals")
@require_user
def get_call_signals(call_id):
    call = get_call_for_participant(call_id, get_user_id())

    if not call:
        return jsonify({"error": "Call not found"}), 404

    try:
        after_id = max(0, int(request.args.get("after", 0)))
    except ValueError:
        return jsonify({"error": "Invalid after value"}), 400

    with db() as con:
        rows = con.execute(
            """SELECT id, sender_id, signal_type, payload, created_at
            FROM ga_call_signals
            WHERE call_id = ? AND sender_id != ? AND id > ?
            ORDER BY id ASC LIMIT 100""",
            (call_id, get_user_id(), after_id)
        ).fetchall()

    signals = []

    for row in rows:
        item = dict(row)
        item["payload"] = json.loads(item["payload"])
        signals.append(item)

    return jsonify({"success": True, "signals": signals})


# ---------------- ADMIN CALL HISTORY ----------------

@app.get("/api/admin/call-history")
@require_admin
def admin_call_history():
    with db() as con:
        rows = con.execute(
            "SELECT * FROM ga_calls ORDER BY created_at DESC"
        ).fetchall()

    return jsonify({
        "success": True,
        "calls": [dict(row) for row in rows]
    })


@app.get("/api/admin/call-history/<call_id>/events")
@require_admin
def admin_call_events(call_id):
    with db() as con:
        call = con.execute(
            "SELECT id FROM ga_calls WHERE id = ?",
            (call_id,)
        ).fetchone()

        if not call:
            return jsonify({"error": "Call not found"}), 404

        rows = con.execute(
            """SELECT * FROM ga_call_events
            WHERE call_id = ? ORDER BY id ASC""",
            (call_id,)
        ).fetchall()

    return jsonify({
        "success": True,
        "events": [dict(row) for row in rows]
    })


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000))
    )
