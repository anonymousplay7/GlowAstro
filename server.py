
import os
import sqlite3
import logging
from functools import wraps
from datetime import timedelta

from flask import Flask, request, jsonify
from flask_cors import CORS

from google.oauth2 import id_token
from google.auth.transport import requests as google_requests

from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired


# ==========================================
# CONFIGURATION
# ==========================================

app = Flask(__name__)

logging.basicConfig(level=logging.INFO)

SECRET_KEY = os.environ.get("FLASK_SECRET_KEY", "")
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

if not SECRET_KEY:
    raise RuntimeError("FLASK_SECRET_KEY environment variable is required.")

if not GOOGLE_CLIENT_ID:
    app.logger.warning("GOOGLE_CLIENT_ID is not configured.")

PUBLIC_ORIGIN = "https://glow-astro.onrender.com"
ADMIN_ORIGIN = "https://glowastroadmin.onrender.com"

ALLOWED_ORIGINS = [
    PUBLIC_ORIGIN,
    ADMIN_ORIGIN
]

DB_PATH = os.environ.get("DB_PATH", "glowastro.db")

TOKEN_MAX_AGE = 86400

serializer = URLSafeTimedSerializer(
    SECRET_KEY,
    salt="glow-astro-auth-v1"
)

CORS(
    app,
    origins=ALLOWED_ORIGINS,
    supports_credentials=False,
    allow_headers=["Content-Type", "Authorization"],
    methods=["GET", "POST", "DELETE", "OPTIONS"]
)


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
                token_version INTEGER NOT NULL DEFAULT 0,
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

        # Upgrade an older database if necessary.
        columns = {
            row["name"]
            for row in db.execute("PRAGMA table_info(users)").fetchall()
        }

        if "token_version" not in columns:
            db.execute("""
                ALTER TABLE users
                ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0
            """)

        db.commit()


init_db()


# ==========================================
# RESPONSE HELPERS
# ==========================================

def json_error(message, status=400):

    return jsonify({
        "success": False,
        "error": message
    }), status


def valid_origin():

    origin = request.headers.get("Origin")

    return origin in ALLOWED_ORIGINS


def require_valid_origin(function):

    @wraps(function)
    def wrapper(*args, **kwargs):

        if not valid_origin():
            return json_error("Invalid website origin.", 403)

        return function(*args, **kwargs)

    return wrapper


# ==========================================
# TOKEN MANAGEMENT
# ==========================================

def create_token(email, role, version=0):

    return serializer.dumps({
        "email": email,
        "role": role,
        "version": version
    })


def get_token_data():

    authorization = request.headers.get("Authorization", "")

    if not authorization.startswith("Bearer "):
        return None

    token = authorization[7:].strip()

    if not token:
        return None

    try:

        data = serializer.loads(
            token,
            max_age=TOKEN_MAX_AGE
        )

        return data

    except SignatureExpired:

        return None

    except BadSignature:

        return None

    except Exception:

        app.logger.exception("Token verification error")

        return None


def require_user(function):

    @wraps(function)
    def wrapper(*args, **kwargs):

        data = get_token_data()

        if not data or data.get("role") != "user":
            return json_error("Please sign in again.", 401)

        email = data.get("email", "")

        if not email:
            return json_error("Invalid login token.", 401)

        with get_db() as db:

            user = db.execute("""
                SELECT email, token_version
                FROM users
                WHERE email = ?
            """, (email,)).fetchone()

        if not user:
            return json_error("User not found. Please sign in again.", 401)

        if data.get("version") != user["token_version"]:
            return json_error("Your login has expired. Please sign in again.", 401)

        request.auth_email = email

        return function(*args, **kwargs)

    return wrapper


def require_admin(function):

    @wraps(function)
    def wrapper(*args, **kwargs):

        data = get_token_data()

        if not data or data.get("role") != "admin":
            return json_error("Admin login required.", 401)

        request.auth_email = data.get("email", "admin")

        return function(*args, **kwargs)

    return wrapper


# ==========================================
# HOMEPAGE AND HEALTH CHECK
# ==========================================

@app.get("/")
def home():

    return jsonify({
        "success": True,
        "message": "Welcome to Glow Astro Backend."
    })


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

            user = db.execute("""
                SELECT token_version
                FROM users
                WHERE email = ?
            """, (email,)).fetchone()

            db.commit()

        token = create_token(
            email,
            "user",
            user["token_version"]
        )

        return jsonify({
            "success": True,
            "name": name,
            "email": email,
            "token": token
        })

    except Exception:

        app.logger.exception("Google login verification failed")

        return json_error("Google login verification failed.", 401)


# ==========================================
# USER PROFILE
# ==========================================

@app.get("/api/profile")
@require_user
def get_profile():

    email = request.auth_email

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

    email = request.auth_email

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
            email
        ))

        db.commit()

    return jsonify({
        "success": True,
        "message": "Birth details saved successfully."
    })


# ==========================================
# USER MESSAGES
# ==========================================

@app.get("/api/messages")
@require_user
def get_user_messages():

    email = request.auth_email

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

    email = request.auth_email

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

    token = create_token(
        "admin",
        "admin"
    )

    return jsonify({
        "success": True,
        "message": "Admin login successful.",
        "token": token
    })


# ==========================================
# ADMIN: VIEW ALL MESSAGES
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
            SELECT email
            FROM users
            WHERE email = ?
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
            DELETE FROM messages
            WHERE id = ?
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

    email = request.auth_email

    with get_db() as db:

        db.execute("""
            DELETE FROM messages
            WHERE email = ?
        """, (email,))

        db.execute("""
            DELETE FROM users
            WHERE email = ?
        """, (email,))

        db.commit()

    return jsonify({
        "success": True,
        "message": "Account deleted successfully."
    })


# ==========================================
# LOGOUT
# ==========================================

@app.post("/api/logout")
@require_valid_origin
def logout():

    # Tokens are held by the frontend.
    # The frontend must discard its token on logout.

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
# START SERVER
# ==========================================

if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000))
    )
