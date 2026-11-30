
import os
import sqlite3
import secrets
import hmac
from datetime import datetime, timezone
from functools import wraps

from flask import Flask, request, jsonify, session
from flask_cors import CORS
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests


app = Flask(__name__)

# Required environment settings
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "")

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

PUBLIC_ORIGIN = "https://glow-astro.onrender.com"
ADMIN_ORIGIN = "https://glowastroadmin.onrender.com"

ALLOWED_ORIGINS = [PUBLIC_ORIGIN, ADMIN_ORIGIN]

# Cross-origin session cookies
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE="None",
    PERMANENT_SESSION_LIFETIME=86400
)

CORS(
    app,
    origins=ALLOWED_ORIGINS,
    supports_credentials=True,
    allow_headers=["Content-Type"],
    methods=["GET", "POST", "DELETE", "OPTIONS"]
)

DB_PATH = os.environ.get("DB_PATH", "glowastro.db")


def get_db():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def init_db():
    with get_db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                email TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                birth_date TEXT DEFAULT '',
                birth_time TEXT DEFAULT '',
                birth_place TEXT DEFAULT ''
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL,
                sender TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)


init_db()


def json_error(message, status=400):
    return jsonify({"success": False, "error": message}), status


def require_user(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        if not session.get("email") or session.get("role") != "user":
            return json_error("Please sign in again.", 401)
        return function(*args, **kwargs)
    return wrapper


def require_admin(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        if session.get("role") != "admin":
            return json_error("Admin login required.", 401)
        return function(*args, **kwargs)
    return wrapper


def valid_origin():
    origin = request.headers.get("Origin")
    return origin in ALLOWED_ORIGINS


@app.before_request
def protect_changes():
    if request.method in ("POST", "DELETE"):
        if not valid_origin():
            return json_error("Request origin not allowed.", 403)


@app.get("/api/health")
def health():
    return jsonify({
        "success": True,
        "message": "Glow Astro backend is running."
    })


@app.post("/api/google-login")
def google_login():
    if not GOOGLE_CLIENT_ID:
        return json_error("Google login is not configured.", 500)

    data = request.get_json(silent=True) or {}
    credential = data.get("credential")

    if not credential:
        return json_error("Google credential is missing.")

    try:
        info = id_token.verify_oauth2_token(
            credential,
            google_requests.Request(),
            GOOGLE_CLIENT_ID
        )

        email = info.get("email", "").lower().strip()
        name = info.get("name", "").strip()
        verified = info.get("email_verified", False)

        if not email or not verified:
            return json_error("Google email could not be verified.", 401)

        with get_db() as db:
            db.execute("""
                INSERT INTO users (email, name)
                VALUES (?, ?)
                ON CONFLICT(email) DO UPDATE SET name = excluded.name
            """, (email, name))

        session.clear()
        session.permanent = True
        session["email"] = email
        session["name"] = name
        session["role"] = "user"

        return jsonify({
            "success": True,
            "name": name,
            "email": email
        })

    except Exception:
        return json_error("Google login verification failed.", 401)


@app.get("/api/profile")
@require_user
def get_profile():
    email = session["email"]

    with get_db() as db:
        user = db.execute(
            "SELECT * FROM users WHERE email = ?",
            (email,)
        ).fetchone()

    if not user:
        return json_error("Profile not found.", 404)

    return jsonify({
        "success": True,
        "name": user["name"],
        "email": user["email"],
        "birthDate": user["birth_date"],
        "birthTime": user["birth_time"],
        "birthPlace": user["birth_place"]
    })


@app.post("/api/profile")
@require_user
def save_profile():
    data = request.get_json(silent=True) or {}

    birth_date = str(data.get("birthDate", "")).strip()
    birth_time = str(data.get("birthTime", "")).strip()
    birth_place = str(data.get("birthPlace", "")).strip()

    if len(birth_date) > 20 or len(birth_time) > 20:
        return json_error("Invalid birth details.")

    if len(birth_place) > 150:
        return json_error("Birth place is too long.")

    with get_db() as db:
        db.execute("""
            UPDATE users
            SET birth_date = ?,
                birth_time = ?,
                birth_place = ?
            WHERE email = ?
        """, (
            birth_date,
            birth_time,
            birth_place,
            session["email"]
        ))

    return jsonify({"success": True, "message": "Profile saved."})


@app.get("/api/messages")
@require_user
def get_messages():
    with get_db() as db:
        rows = db.execute("""
            SELECT id, sender, message, created_at
            FROM messages
            WHERE email = ?
            ORDER BY id ASC
        """, (session["email"],)).fetchall()

    return jsonify({
        "success": True,
        "messages": [dict(row) for row in rows]
    })


@app.post("/api/messages")
@require_user
def send_message():
    data = request.get_json(silent=True) or {}
    message = str(data.get("message", "")).strip()

    if not message:
        return json_error("Message cannot be empty.")

    if len(message) > 2000:
        return json_error("Message is too long.")

    created_at = datetime.now(timezone.utc).isoformat()

    with get_db() as db:
        db.execute("""
            INSERT INTO messages (email, sender, message, created_at)
            VALUES (?, 'user', ?, ?)
        """, (session["email"], message, created_at))

    return jsonify({"success": True})


@app.post("/api/admin-login")
def admin_login():
    if not ADMIN_PASSWORD:
        return json_error("Admin password is not configured.", 500)

    data = request.get_json(silent=True) or {}
    password = str(data.get("password", ""))

    if not hmac.compare_digest(password, ADMIN_PASSWORD):
        return json_error("Incorrect admin password.", 401)

    session.clear()
    session.permanent = True
    session["role"] = "admin"

    return jsonify({"success": True})


@app.get("/api/admin/messages")
@require_admin
def admin_get_messages():
    with get_db() as db:
        rows = db.execute("""
            SELECT id, email, sender, message, created_at
            FROM messages
            ORDER BY id DESC
        """).fetchall()

    return jsonify({
        "success": True,
        "messages": [dict(row) for row in rows]
    })


@app.post("/api/admin/messages")
@require_admin
def admin_send_message():
    data = request.get_json(silent=True) or {}

    email = str(data.get("email", "")).lower().strip()
    message = str(data.get("message", "")).strip()

    if not email or not message:
        return json_error("Email and message are required.")

    if len(message) > 2000:
        return json_error("Message is too long.")

    created_at = datetime.now(timezone.utc).isoformat()

    with get_db() as db:
        user = db.execute(
            "SELECT email FROM users WHERE email = ?",
            (email,)
        ).fetchone()

        if not user:
            return json_error("User not found.", 404)

        db.execute("""
            INSERT INTO messages (email, sender, message, created_at)
            VALUES (?, 'Glow Astro', ?, ?)
        """, (email, message, created_at))

    return jsonify({"success": True})


@app.delete("/api/account")
@require_user
def delete_account():
    email = session["email"]

    with get_db() as db:
        db.execute("DELETE FROM messages WHERE email = ?", (email,))
        db.execute("DELETE FROM users WHERE email = ?", (email,))

    session.clear()

    return jsonify({"success": True, "message": "Account data deleted."})


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify({"success": True})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
