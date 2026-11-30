
import os
import sqlite3
from datetime import datetime, timezone

from flask import Flask, request, jsonify
from flask_cors import CORS
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests

app = Flask(__name__)

SECRET_KEY = os.environ.get("FLASK_SECRET_KEY", "")
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
DB_PATH = os.environ.get("DB_PATH", "glowastro.db")

if not SECRET_KEY or not ADMIN_PASSWORD or not GOOGLE_CLIENT_ID:
    raise RuntimeError("Set FLASK_SECRET_KEY, ADMIN_PASSWORD and GOOGLE_CLIENT_ID.")

PUBLIC_ORIGIN = "https://glow-astro.onrender.com"
ADMIN_ORIGIN = "https://glowastroadmin.onrender.com"

CORS(
    app,
    origins=[PUBLIC_ORIGIN, ADMIN_ORIGIN],
    allow_headers=["Content-Type", "Authorization"],
    methods=["GET", "POST", "DELETE", "OPTIONS"]
)

serializer = URLSafeTimedSerializer(SECRET_KEY, salt="glow-astro-v2")
TOKEN_AGE = 86400


def now():
    return datetime.now(timezone.utc).isoformat()


def db():
    folder = os.path.dirname(DB_PATH)
    if folder and folder != ":memory:":
        os.makedirs(folder, exist_ok=True)

    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    con = db()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT UNIQUE NOT NULL,
        name TEXT DEFAULT '',
        token_version INTEGER DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        person_name TEXT NOT NULL,
        birth_date TEXT DEFAULT '',
        birth_time TEXT DEFAULT '',
        country TEXT DEFAULT '',
        state TEXT DEFAULT '',
        city TEXT DEFAULT '',
        birth_place TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        FOREIGN KEY(user_id) REFERENCES users(id)
    );

    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        profile_id INTEGER,
        sender TEXT NOT NULL,
        message TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY(user_id) REFERENCES users(id),
        FOREIGN KEY(profile_id) REFERENCES profiles(id)
    );
    """)
    con.commit()
    con.close()


init_db()


def make_token(user_id, email, role, version):
    return serializer.dumps({
        "user_id": user_id,
        "email": email,
        "role": role,
        "version": version
    })


def token_data():
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None

    try:
        return serializer.loads(
            header[7:],
            max_age=TOKEN_AGE
        )
    except (BadSignature, SignatureExpired):
        return None


def current_user():
    data = token_data()
    if not data or data.get("role") != "user":
        return None

    con = db()
    user = con.execute(
        "SELECT * FROM users WHERE id=?",
        (data.get("user_id"),)
    ).fetchone()
    con.close()

    if not user or user["token_version"] != data.get("version"):
        return None

    return user


def admin_ok():
    data = token_data()
    return bool(data and data.get("role") == "admin")


def login_required(fn):
    from functools import wraps

    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = current_user()
        if not user:
            return jsonify(success=False, error="Please sign in again."), 401
        return fn(user, *args, **kwargs)
    return wrapper


def admin_required(fn):
    from functools import wraps

    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not admin_ok():
            return jsonify(success=False, error="Admin login required."), 401
        return fn(*args, **kwargs)
    return wrapper


def profile_dict(row):
    return {
        "id": row["id"],
        "personName": row["person_name"],
        "birthDate": row["birth_date"],
        "birthTime": row["birth_time"],
        "country": row["country"],
        "state": row["state"],
        "city": row["city"],
        "birthPlace": row["birth_place"],
        "createdAt": row["created_at"]
    }


def message_dict(row):
    return {
        "id": row["id"],
        "userId": row["user_id"],
        "profileId": row["profile_id"],
        "sender": row["sender"],
        "message": row["message"],
        "created_at": row["created_at"]
    }


@app.get("/")
def home():
    return jsonify(success=True, name="Glow Astro Backend")


@app.get("/api/health")
def health():
    return jsonify(success=True, status="online")


@app.post("/api/google-login")
def google_login():
    body = request.get_json(silent=True) or {}
    credential = body.get("credential")

    if not credential:
        return jsonify(success=False, error="Google credential missing."), 400

    try:
        info = id_token.verify_oauth2_token(
            credential,
            google_requests.Request(),
            GOOGLE_CLIENT_ID
        )
    except Exception:
        return jsonify(success=False, error="Google sign-in failed."), 401

    email = info.get("email", "").lower()
    name = info.get("name", "")

    if not email or not info.get("email_verified"):
        return jsonify(success=False, error="Verified Google account required."), 401

    con = db()
    con.execute(
        """INSERT INTO users(email, name)
           VALUES(?, ?)
           ON CONFLICT(email) DO UPDATE SET name=excluded.name""",
        (email, name)
    )
    user = con.execute(
        "SELECT * FROM users WHERE email=?",
        (email,)
    ).fetchone()
    con.commit()

    token = make_token(
        user["id"], email, "user", user["token_version"]
    )
    con.close()

    return jsonify(
        success=True,
        name=name,
        email=email,
        token=token
    )


@app.get("/api/profiles")
@login_required
def get_profiles(user):
    con = db()
    rows = con.execute(
        "SELECT * FROM profiles WHERE user_id=? ORDER BY id DESC",
        (user["id"],)
    ).fetchall()
    con.close()

    return jsonify(
        success=True,
        profiles=[profile_dict(row) for row in rows]
    )


@app.post("/api/profiles")
@login_required
def add_profile(user):
    body = request.get_json(silent=True) or {}

    person_name = str(body.get("personName", "")).strip()
    if not person_name:
        return jsonify(success=False, error="Enter the person's name."), 400

    fields = [
        person_name,
        str(body.get("birthDate", ""))[:30],
        str(body.get("birthTime", ""))[:30],
        str(body.get("country", ""))[:100],
        str(body.get("state", ""))[:100],
        str(body.get("city", ""))[:100],
        str(body.get("birthPlace", ""))[:200]
    ]

    con = db()
    cur = con.execute(
        """INSERT INTO profiles
        (user_id, person_name, birth_date, birth_time,
         country, state, city, birth_place, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (user["id"], *fields, now())
    )
    row = con.execute(
        "SELECT * FROM profiles WHERE id=?",
        (cur.lastrowid,)
    ).fetchone()
    con.commit()
    con.close()

    return jsonify(success=True, profile=profile_dict(row))


@app.delete("/api/profiles/<int:profile_id>")
@login_required
def delete_profile(user, profile_id):
    con = db()
    profile = con.execute(
        "SELECT id FROM profiles WHERE id=? AND user_id=?",
        (profile_id, user["id"])
    ).fetchone()

    if not profile:
        con.close()
        return jsonify(success=False, error="Profile not found."), 404

    con.execute(
        "DELETE FROM messages WHERE profile_id=? AND user_id=?",
        (profile_id, user["id"])
    )
    con.execute(
        "DELETE FROM profiles WHERE id=? AND user_id=?",
        (profile_id, user["id"])
    )
    con.commit()
    con.close()

    return jsonify(success=True)


@app.get("/api/messages/<int:profile_id>")
@login_required
def get_profile_messages(user, profile_id):
    con = db()
    profile = con.execute(
        "SELECT id FROM profiles WHERE id=? AND user_id=?",
        (profile_id, user["id"])
    ).fetchone()

    if not profile:
        con.close()
        return jsonify(success=False, error="Profile not found."), 404

    rows = con.execute(
        """SELECT * FROM messages
           WHERE user_id=? AND profile_id=?
           ORDER BY id ASC""",
        (user["id"], profile_id)
    ).fetchall()
    con.close()

    return jsonify(
        success=True,
        messages=[message_dict(row) for row in rows]
    )


@app.post("/api/messages/<int:profile_id>")
@login_required
def send_profile_message(user, profile_id):
    body = request.get_json(silent=True) or {}
    message = str(body.get("message", "")).strip()

    if not message or len(message) > 5000:
        return jsonify(success=False, error="Enter a message (max 5000 characters)."), 400

    con = db()
    profile = con.execute(
        "SELECT id FROM profiles WHERE id=? AND user_id=?",
        (profile_id, user["id"])
    ).fetchone()

    if not profile:
        con.close()
        return jsonify(success=False, error="Profile not found."), 404

    cur = con.execute(
        """INSERT INTO messages
           (user_id, profile_id, sender, message, created_at)
           VALUES (?, ?, 'user', ?, ?)""",
        (user["id"], profile_id, message, now())
    )
    row = con.execute(
        "SELECT * FROM messages WHERE id=?",
        (cur.lastrowid,)
    ).fetchone()
    con.commit()
    con.close()

    return jsonify(success=True, message=message_dict(row))


@app.post("/api/support")
@login_required
def send_support(user):
    body = request.get_json(silent=True) or {}
    message = str(body.get("message", "")).strip()

    if not message or len(message) > 5000:
        return jsonify(success=False, error="Enter a message (max 5000 characters)."), 400

    con = db()
    cur = con.execute(
        """INSERT INTO messages
           (user_id, profile_id, sender, message, created_at)
           VALUES (?, NULL, 'user', ?, ?)""",
        (user["id"], message, now())
    )
    row = con.execute(
        "SELECT * FROM messages WHERE id=?",
        (cur.lastrowid,)
    ).fetchone()
    con.commit()
    con.close()

    return jsonify(success=True, message=message_dict(row))


@app.get("/api/support")
@login_required
def get_support(user):
    con = db()
    rows = con.execute(
        """SELECT * FROM messages
           WHERE user_id=? AND profile_id IS NULL
           ORDER BY id ASC""",
        (user["id"],)
    ).fetchall()
    con.close()

    return jsonify(success=True, messages=[message_dict(r) for r in rows])


@app.post("/api/admin-login")
def admin_login():
    body = request.get_json(silent=True) or {}
    password = str(body.get("password", ""))

    if password != ADMIN_PASSWORD:
        return jsonify(success=False, error="Incorrect admin password."), 401

    token = serializer.dumps({
        "role": "admin",
        "email": "admin",
        "version": 0
    })
    return jsonify(success=True, token=token)


@app.get("/api/admin/conversations")
@admin_required
def admin_conversations():
    con = db()
    users = con.execute(
        "SELECT id, email, name FROM users ORDER BY id DESC"
    ).fetchall()

    result = []
    for user in users:
        profiles = con.execute(
            "SELECT * FROM profiles WHERE user_id=? ORDER BY id DESC",
            (user["id"],)
        ).fetchall()

        for profile in profiles:
            last = con.execute(
                """SELECT * FROM messages
                   WHERE user_id=? AND profile_id=?
                   ORDER BY id DESC LIMIT 1""",
                (user["id"], profile["id"])
            ).fetchone()

            result.append({
                "userId": user["id"],
                "email": user["email"],
                "accountName": user["name"],
                "profile": profile_dict(profile),
                "lastMessage": message_dict(last) if last else None
            })

        support_last = con.execute(
            """SELECT * FROM messages
               WHERE user_id=? AND profile_id IS NULL
               ORDER BY id DESC LIMIT 1""",
            (user["id"],)
        ).fetchone()

        if support_last:
            result.append({
                "userId": user["id"],
                "email": user["email"],
                "accountName": user["name"],
                "profile": None,
                "lastMessage": message_dict(support_last)
            })

    con.close()
    return jsonify(success=True, conversations=result)


@app.get("/api/admin/messages/<int:user_id>/<profile_key>")
@admin_required
def admin_get_messages(user_id, profile_key):
    profile_id = None if profile_key == "support" else int(profile_key)

    con = db()
    rows = con.execute(
        """SELECT * FROM messages
           WHERE user_id=? AND profile_id IS ?
           ORDER BY id ASC""",
        (user_id, profile_id)
    ).fetchall()
    con.close()

    return jsonify(success=True, messages=[message_dict(r) for r in rows])


@app.post("/api/admin/messages/<int:user_id>/<profile_key>")
@admin_required
def admin_reply(user_id, profile_key):
    profile_id = None if profile_key == "support" else int(profile_key)
    body = request.get_json(silent=True) or {}
    message = str(body.get("message", "")).strip()

    if not message or len(message) > 5000:
        return jsonify(success=False, error="Enter a message (max 5000 characters)."), 400

    con = db()
    user = con.execute(
        "SELECT id FROM users WHERE id=?",
        (user_id,)
    ).fetchone()

    if not user:
        con.close()
        return jsonify(success=False, error="User not found."), 404

    if profile_id is not None:
        profile = con.execute(
            "SELECT id FROM profiles WHERE id=? AND user_id=?",
            (profile_id, user_id)
        ).fetchone()
        if not profile:
            con.close()
            return jsonify(success=False, error="Profile not found."), 404

    cur = con.execute(
        """INSERT INTO messages
           (user_id, profile_id, sender, message, created_at)
           VALUES (?, ?, 'admin', ?, ?)""",
        (user_id, profile_id, message, now())
    )
    row = con.execute(
        "SELECT * FROM messages WHERE id=?",
        (cur.lastrowid,)
    ).fetchone()
    con.commit()
    con.close()

    return jsonify(success=True, message=message_dict(row))


@app.delete("/api/admin/messages/<int:message_id>")
@admin_required
def admin_delete_message(message_id):
    con = db()
    cur = con.execute(
        "DELETE FROM messages WHERE id=?",
        (message_id,)
    )
    con.commit()
    con.close()

    if cur.rowcount == 0:
        return jsonify(success=False, error="Message not found."), 404
    return jsonify(success=True)


@app.post("/api/logout")
@login_required
def logout(user):
    con = db()
    con.execute(
        "UPDATE users SET token_version=token_version+1 WHERE id=?",
        (user["id"],)
    )
    con.commit()
    con.close()
    return jsonify(success=True)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
