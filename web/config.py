"""Configuration for Time To Ready.

All tunable behaviour is environment-driven so the same code runs in local
Windows development and in production behind TLS without edits.
"""
from __future__ import annotations

import os
import secrets
import warnings
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _bool(key: str, default: bool = False) -> bool:
    raw = os.environ.get(key)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(key: str, default: int) -> int:
    try:
        return int(os.environ.get(key, "").strip())
    except (TypeError, ValueError):
        return default


def _float(key: str, default: float) -> float:
    try:
        return float(os.environ.get(key, "").strip())
    except (TypeError, ValueError):
        return default


def _csv(key: str, default: str = "") -> list[str]:
    raw = os.environ.get(key) or default
    return [part.strip() for part in raw.split(",") if part.strip()]


def _str(key: str, default: str = "") -> str:
    raw = os.environ.get(key)
    return default if raw is None or raw.strip() == "" else raw.strip()


class Config:
    # ---- Core ------------------------------------------------------------
    ENV = _str("FLASK_ENV", "development")
    IS_PRODUCTION = ENV.lower() in {"production", "prod"}

    SECRET_KEY = _str("SECRET_KEY")
    if not SECRET_KEY:
        if IS_PRODUCTION:
            raise RuntimeError(
                "SECRET_KEY must be set in production. Generate one with:\n"
                '  python -c "import secrets; print(secrets.token_urlsafe(64))"'
            )
        # Ephemeral key: every restart invalidates old sessions. That is
        # consistent with this app's "never silently resume a session" rule.
        SECRET_KEY = secrets.token_urlsafe(64)
        warnings.warn(
            "SECRET_KEY not set — generated an ephemeral development key. "
            "Sessions will not survive a server restart.",
            stacklevel=2,
        )

    PUBLIC_ORIGINS = _csv("PUBLIC_ORIGINS")

    # ---- Database --------------------------------------------------------
    _instance = BASE_DIR / "instance"
    _instance.mkdir(exist_ok=True)
    SQLALCHEMY_DATABASE_URI = _str("DATABASE_URL") or f"sqlite:///{_instance / 'timetoready.db'}"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    # ---- Cookies / session ----------------------------------------------
    SESSION_COOKIE_NAME = "ttr_session"
    SESSION_COOKIE_HTTPONLY = True          # JS can never read the auth cookie
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", IS_PRODUCTION)
    # Non-persistent cookie: dies when the browser closes. Combined with the
    # one-shot page token this guarantees no automatic re-login.
    SESSION_PERMANENT = False
    REMEMBER_COOKIE_DURATION = 0            # Flask-Login "remember me" disabled
    FORCE_HTTPS = _bool("FORCE_HTTPS", False)

    # ---- Re-auth / privacy behaviour ------------------------------------
    STRICT_REAUTH_ON_REFRESH = _bool("STRICT_REAUTH_ON_REFRESH", True)
    REFRESH_GRACE_SECONDS = _float("REFRESH_GRACE_SECONDS", 1.0)
    WIPE_ON_LOGOUT = _bool("WIPE_ON_LOGOUT", True)

    # ---- Uploads ---------------------------------------------------------
    UPLOAD_FOLDER = BASE_DIR / "uploads"
    MAX_IMAGE_MB = _int("MAX_IMAGE_MB", 8)
    MAX_CONTENT_LENGTH = MAX_IMAGE_MB * 1024 * 1024
    MAX_IMAGE_DIMENSION = _int("MAX_IMAGE_DIMENSION", 2560)
    # Verified by decoding the bytes with Pillow, not by trusting the header.
    ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "GIF", "WEBP"}
    ALLOWED_IMAGE_MIMES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
    MAX_MESSAGE_LENGTH = 4000

    # ---- Rate limiting ---------------------------------------------------
    LOGIN_RATELIMIT = _str("LOGIN_RATELIMIT", "10 per 5 minutes")
    RATELIMIT_STORAGE_URI = _str("RATELIMIT_STORAGE_URI", "memory://")

    # ---- The two permitted accounts --------------------------------------
    USER1_USERNAME = _str("USER1_USERNAME", "aarav")
    USER1_PASSWORD = _str("USER1_PASSWORD")
    USER1_DISPLAY_NAME = _str("USER1_DISPLAY_NAME", "Aarav")
    USER2_USERNAME = _str("USER2_USERNAME", "meera")
    USER2_PASSWORD = _str("USER2_PASSWORD")
    USER2_DISPLAY_NAME = _str("USER2_DISPLAY_NAME", "Meera")

    # ---- WebRTC ----------------------------------------------------------
    STUN_URLS = _csv("STUN_URLS", "stun:stun.l.google.com:19302,stun:stun1.l.google.com:19302")
    TURN_URLS = _csv("TURN_URLS")
    TURN_USERNAME = _str("TURN_USERNAME")
    TURN_CREDENTIAL = _str("TURN_CREDENTIAL")

    # ---- Login notification ---------------------------------------------
    NOTIFICATION_PROVIDER = _str("NOTIFICATION_PROVIDER").lower()
    NOTIFICATION_PHONE = _str("NOTIFICATION_PHONE")
    NOTIFICATION_TEXT = "Someone logged in."      # exact payload, nothing else
    TWILIO_ACCOUNT_SID = _str("TWILIO_ACCOUNT_SID")
    TWILIO_AUTH_TOKEN = _str("TWILIO_AUTH_TOKEN")
    TWILIO_FROM_NUMBER = _str("TWILIO_FROM_NUMBER")
    TWILIO_CHANNEL = _str("TWILIO_CHANNEL", "sms").lower()

    @classmethod
    def socketio_cors(cls):
        """Socket.IO origin allow-list. Never '*' in production."""
        if cls.PUBLIC_ORIGINS:
            return cls.PUBLIC_ORIGINS
        if cls.IS_PRODUCTION:
            return []          # same-origin only
        return "*"             # convenience for LAN testing in development
