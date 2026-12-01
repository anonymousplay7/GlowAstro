
import os
from functools import wraps

from flask import Flask, jsonify, request
from flask_cors import CORS

import call_records

app = Flask(__name__)

CORS(app, origins=[
    "https://glow-astro.onrender.com",
    "https://glowastroadmin.onrender.com"
])

ADMIN_API_KEY = os.environ.get("ADMIN_API_KEY")


def require_admin(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        if not ADMIN_API_KEY:
            return jsonify({
                "error": "Admin API key is not configured"
            }), 503

        supplied_key = request.headers.get(
            "X-Admin-Key", ""
        )

        if supplied_key != ADMIN_API_KEY:
            return jsonify({
                "error": "Unauthorized"
            }), 401

        return function(*args, **kwargs)

    return wrapper


@app.get("/api/health")
def health():
    return jsonify({
        "status": "online",
        "project": "Glow Astro",
        "service": "Backend"
    })


@app.get("/api/admin/call-history")
@require_admin
def call_history():
    try:
        records = call_records.get_call_history()

        return jsonify({
            "success": True,
            "calls": records
        })

    except Exception:
        app.logger.exception("Could not load call history")
        return jsonify({
            "success": False,
            "error": "Could not load call history"
        }), 500


@app.get("/api/admin/call-history/<call_id>/events")
@require_admin
def call_events(call_id):
    try:
        events = call_records.get_call_events(call_id)

        return jsonify({
            "success": True,
            "events": events
        })

    except Exception:
        app.logger.exception("Could not load call events")
        return jsonify({
            "success": False,
            "error": "Could not load call events"
        }), 500


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000))
    )
