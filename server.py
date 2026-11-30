
import os
import sqlite3
import logging
from functools import wraps
from datetime import timedelta

from flask import Flask, request, jsonify, session
from flask_cors import CORS
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests


# ==========================================
# APP CONFIGURATION
# ==========================================

app = Flask(__name__)

app.secret_key = os.environ.get("FLASK_SECRET_KEY", "")

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

PUBLIC_ORIGIN = "https://glow-astro.onrender.com"
ADMIN_ORIGIN = "https://glowastroadmin.onrender.com"

ALLOWED_ORIGINS = [
    PUBLIC_ORIGIN,
    ADMIN_ORIGIN
]

DB_PATH = os.environ.get("DB_PATH", "glowastro.db")

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE="None",
    PERMANENT_SESSION_LIFETIME=timedelta(days=1)
)

CORS(
    app,
    origins=ALLOWED_ORIGINS,
    supports_credentials=True,
    allow_headers=["Content-Type"],
    methods=["GET", "POST", "DELETE", "OPTIONS"]
)

logging.basicConfig(level=logging.INFO)


# ==========================================
# DATABASE
# ==========================================

def get_db():

    db = sqlite3.connect(DB_PATH, timeout=20)

    db.row_factory = sqlite3.Row

    return db


def init_db():

    folder = os.path.dirname(DB_PATH)

    if folder:
        os.makedirs(folder, exist_ok=True)

    with get_db() as db:

        db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                email TEXT PRIMARY KEY,
                name TEXT,
                birth_date TEXT DEFAULT '',
                birth_time TEXT DEFAULT '',
                birth_place TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL,
                sender TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        db.commit()


init_db()


# ==========================================
# HELPER FUNCTIONS
# ==========================================

def json_error(message, status=400):

    return jsonify({
        "success": False,
        "error": message
    }), status


def valid_origin():

    origin = request.headers.get("Origin")

    return origin in ALLOWED_ORIGINS


def require_user(function):

    @wraps(function)
    def wrapper(*args, **kwargs):

        if session.get("role") != "user" or not session.get("email"):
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


def require_valid_origin(function):

    @wraps(function)
    def wrapper(*args, **kwargs):

        if not valid_origin():
            return json_error("Invalid website origin.", 403)

        return function(*args, **kwargs)

    return wrapper


# ==========================================
# HEALTH CHECK
# ==========================================

@app.get("/api/health")
def health():

    return jsonify({
        "success": True,
        "message": "Glow Astro backend is running."
    })


# ==========================================
# GOOGLE LOGIN
# ==========================================

@app.post("/api/google-login")
@require_valid_origin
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

                ON CONFLICT(email)
                DO UPDATE SET name = excluded.name

            """, (email, name))

            db.commit()

        session.clear()

        session.permanent = True

        session["email"] = email

        session["name"] = name

        session["role"] = "user"

        response = jsonify({
            "success": True,
            "name": name,
            "email": email
        })

        response.headers["Cache-Control"] = "no-store"

        return response

    except Exception:

        app.logger.exception("Google login verification failed")

        return json_error("Google login verification failed.", 401)


# ==========================================
# GET USER PROFILE
# ==========================================

@app.get("/api/profile")
@require_user
def get_profile():

    email = session["email"]

    with get_db() as db:

        user = db.execute("""
            SELECT *
            FROM users
            WHERE email = ?
        """, (email,)).fetchone()

    if not user:
        return json_error("User not found.", 404)

    return jsonify({
        "success": True,
        "name": user["name"],
        "email": user["email"],
        "birthDate": user["birth_date"],
        "birthTime": user["birth_time"],
        "birthPlace": user["birth_place"]
    })


# ==========================================
# SAVE USER PROFILE
# ==========================================

@app.post("/api/profile")
@require_valid_origin
@require_user
def save_profile():

    data = request.get_json(silent=True) or {}

    birth_date = str(data.get("birthDate", "")).strip()

    birth_time = str(data.get("birthTime", "")).strip()

    birth_place = str(data.get("birthPlace", "")).strip()

    if not birth_date or not birth_time or not birth_place:
        return json_error("Please complete all birth details.")

    if len(birth_place) > 150:
        return json_error("Birth place is too long.")

    email = session["email"]

    with get_db() as db:

        db.execute("""
            UPDATE users

            SET
                birth_date = ?,
                birth_time = ?,
                birth_place = ?

            WHERE email = ?

        """, (
            birth_date,
            birth_time,
            birth_place,
            email
        ))

        db.commit()

    return jsonify({
        "success": True,
        "message": "Birth details saved successfully."
    })


# ==========================================
# USER: GET MESSAGES
# ==========================================

@app.get("/api/messages")
@require_user
def get_user_messages():

    email = session["email"]

    with get_db() as db:

        messages = db.execute("""
            SELECT id, sender, message, created_at
            FROM messages
            WHERE email = ?
            ORDER BY id ASC
        """, (email,)).fetchall()

    return jsonify({
        "success": True,
        "messages": [dict(row) for row in messages]
    })


# ==========================================
# USER: SEND MESSAGE
# ==========================================

@app.post("/api/messages")
@require_valid_origin
@require_user
def send_user_message():

    data = request.get_json(silent=True) or {}

    message = str(data.get("message", "")).strip()

    if not message:
        return json_error("Message cannot be empty.")

    if len(message) > 2000:
        return json_error("Message is too long.")

    email = session["email"]

    with get_db() as db:

        db.execute("""
            INSERT INTO messages (email, sender, message)
            VALUES (?, 'user', ?)
        """, (email, message))

        db.commit()

    return jsonify({
        "success": True,
        "message": "Message sent."
    })


# ==========================================
# ADMIN LOGIN
# ==========================================

@app.post("/api/admin-login")
@require_valid_origin
def admin_login():

    if not ADMIN_PASSWORD:
        return json_error("Admin password is not configured.", 500)

    data = request.get_json(silent=True) or {}

    password = str(data.get("password", ""))

    if password != ADMIN_PASSWORD:
        return json_error("Incorrect admin password.", 401)

    session.clear()

    session.permanent = True

    session["role"] = "admin"

    return jsonify({
        "success": True,
        "message": "Admin login successful."
    })


# ==========================================
# ADMIN: GET ALL MESSAGES
# ==========================================

@app.get("/api/admin/messages")
@require_admin
def admin_get_messages():

    with get_db() as db:

        messages = db.execute("""
            SELECT
                messages.id,
                messages.email,
                users.name,
                messages.sender,
                messages.message,
                messages.created_at

            FROM messages

            LEFT JOIN users
            ON messages.email = users.email

            ORDER BY messages.id DESC
        """).fetchall()

    return jsonify({
        "success": True,
        "messages": [dict(row) for row in messages]
    })


# ==========================================
# ADMIN: REPLY TO USER
# ==========================================

@app.post("/api/admin/messages")
@require_valid_origin
@require_admin
def admin_send_message():

    data = request.get_json(silent=True) or {}

    email = str(data.get("email", "")).lower().strip()

    message = str(data.get("message", "")).strip()

    if not email or not message:
        return json_error("Email and message are required.")

    if len(message) > 2000:
        return json_error("Message is too long.")

    with get_db() as db:

        user = db.execute("""
            SELECT email FROM users WHERE email = ?
        """, (email,)).fetchone()

        if not user:
            return json_error("User not found.", 404)

        db.execute("""
            INSERT INTO messages (email, sender, message)
            VALUES (?, 'admin', ?)
        """, (email, message))

        db.commit()

    return jsonify({
        "success": True,
        "message": "Reply sent successfully."
    })


# ==========================================
# ADMIN: DELETE MESSAGE
# ==========================================

@app.delete("/api/admin/messages/<int:message_id>")
@require_valid_origin
@require_admin
def delete_message(message_id):

    with get_db() as db:

        db.execute("""
            DELETE FROM messages WHERE id = ?
        """, (message_id,))

        db.commit()

    return jsonify({
        "success": True,
        "message": "Message deleted."
    })


# ==========================================
# DELETE USER ACCOUNT
# ==========================================

@app.delete("/api/account")
@require_valid_origin
@require_user
def delete_account():

    email = session["email"]

    with get_db() as db:

        db.execute("""
            DELETE FROM messages WHERE email = ?
        """, (email,))

        db.execute("""
            DELETE FROM users WHERE email = ?
        """, (email,))

        db.commit()

    session.clear()

    return jsonify({
        "success": True,
        "message": "Account deleted."
    })


# ==========================================
# LOGOUT
# ==========================================

@app.post("/api/logout")
@require_valid_origin
def logout():

    session.clear()

    return jsonify({
        "success": True,
        "message": "Logged out successfully."
    })


# ==========================================
# ERROR HANDLERS
# ==========================================

@app.errorhandler(404)
def not_found(error):

    return json_error("API endpoint not found.", 404)


@app.errorhandler(500)
def server_error(error):

    app.logger.exception("Internal server error")

    return json_error("Internal server error.", 500)


# ==========================================
# RUN SERVER
# ==========================================

if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000))
    )
