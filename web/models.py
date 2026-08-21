"""Database models for Time To Ready.

Datetime policy: every timestamp is stored as a NAIVE datetime in UTC and
serialised with a trailing "Z". SQLite cannot round-trip tz-aware values, so
normalising at the boundary avoids a class of off-by-timezone bugs.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from extensions import db


def utcnow() -> datetime:
    """Current UTC time as a naive datetime."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(dt: datetime | None) -> str | None:
    """Serialise a naive-UTC datetime for the browser."""
    if dt is None:
        return None
    return dt.replace(microsecond=0).isoformat() + "Z"


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


class User(db.Model, UserMixin):
    """One of exactly two permitted accounts. Created only by seeding."""

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    display_name = db.Column(db.String(64), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    avatar_seed = db.Column(db.String(32), nullable=False, default="rose")

    # Presence
    is_online = db.Column(db.Boolean, nullable=False, default=False)
    last_seen = db.Column(db.DateTime, nullable=False, default=utcnow)

    # Per-user appearance + notification settings
    wallpaper = db.Column(db.String(32), nullable=False, default="romantic-dark")
    text_color = db.Column(db.String(16), nullable=False, default="pink")
    notifications_enabled = db.Column(db.Boolean, nullable=False, default=True)
    muted = db.Column(db.Boolean, nullable=False, default=False)
    show_online_status = db.Column(db.Boolean, nullable=False, default=True)

    # ---- password handling (never store or log plaintext) ----------------
    def set_password(self, raw: str) -> None:
        # scrypt is Werkzeug's default and is memory-hard.
        self.password_hash = generate_password_hash(raw)

    def check_password(self, raw: str) -> bool:
        if not raw or not self.password_hash:
            return False
        return check_password_hash(self.password_hash, raw)

    # ---- serialisation ---------------------------------------------------
    def public_dict(self, *, viewer_is_self: bool = False) -> dict:
        """Fields safe to send to the browser. Never includes the hash."""
        visible = self.show_online_status or viewer_is_self
        return {
            "id": self.id,
            "username": self.username,
            "display_name": self.display_name,
            "avatar_seed": self.avatar_seed,
            "online": bool(self.is_online) if visible else False,
            "last_seen": iso(self.last_seen) if visible else None,
            "status_hidden": not visible,
        }

    def settings_dict(self) -> dict:
        return {
            "wallpaper": self.wallpaper,
            "text_color": self.text_color,
            "notifications_enabled": bool(self.notifications_enabled),
            "muted": bool(self.muted),
            "show_online_status": bool(self.show_online_status),
        }

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return f"<User {self.username}>"


class LoginSession(db.Model):
    """Server-side session record backing the strict re-auth rule.

    The browser only ever holds an opaque `session_token` in a non-persistent,
    HttpOnly cookie. `page_view_count` is what makes a refresh force re-login:
    the first GET /chat consumes the page token, and any later render of the
    chat page revokes the session instead of serving it.
    """

    __tablename__ = "login_sessions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    session_token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    # Authorises Socket.IO connections; reusable so network blips can reconnect.
    socket_token = db.Column(db.String(64), unique=True, nullable=False, index=True)

    page_view_count = db.Column(db.Integer, nullable=False, default=0)
    first_view_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    last_active = db.Column(db.DateTime, nullable=False, default=utcnow)
    revoked = db.Column(db.Boolean, nullable=False, default=False)
    revoked_reason = db.Column(db.String(32), nullable=True)

    user = db.relationship("User", backref=db.backref("sessions", lazy="dynamic"))

    @classmethod
    def issue(cls, user_id: int) -> "LoginSession":
        return cls(
            user_id=user_id,
            session_token=new_token(32),
            socket_token=new_token(32),
        )

    def revoke(self, reason: str = "logout") -> None:
        self.revoked = True
        self.revoked_reason = reason

    def within_grace(self, seconds: float) -> bool:
        """True if the first view happened so recently that a second request is
        almost certainly a duplicate/prefetch rather than a human refresh."""
        if self.first_view_at is None or seconds <= 0:
            return False
        return utcnow() - self.first_view_at <= timedelta(seconds=seconds)


class Message(db.Model):
    __tablename__ = "messages"

    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    kind = db.Column(db.String(8), nullable=False, default="text")   # text | image
    body = db.Column(db.Text, nullable=True)

    # Populated for kind == "image"
    media_path = db.Column(db.String(255), nullable=True)
    media_mime = db.Column(db.String(64), nullable=True)
    media_bytes = db.Column(db.Integer, nullable=True)
    media_w = db.Column(db.Integer, nullable=True)
    media_h = db.Column(db.Integer, nullable=True)

    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    delivered_at = db.Column(db.DateTime, nullable=True)
    seen_at = db.Column(db.DateTime, nullable=True)

    reaction = db.Column(db.String(16), nullable=True)
    reaction_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    is_deleted = db.Column(db.Boolean, nullable=False, default=False)

    sender = db.relationship("User", foreign_keys=[sender_id])

    @property
    def status(self) -> str:
        if self.seen_at:
            return "seen"
        if self.delivered_at:
            return "delivered"
        return "sent"

    def to_dict(self, *, client_id: str | None = None) -> dict:
        """Canonical wire format. The frontend depends on these exact keys."""
        return {
            "id": self.id,
            "sender_id": self.sender_id,
            "kind": self.kind,
            "body": None if self.is_deleted else self.body,
            "media_url": (
                None if (self.is_deleted or not self.media_path)
                else f"/media/{self.media_path}"
            ),
            "media_w": self.media_w,
            "media_h": self.media_h,
            "created_at": iso(self.created_at),
            "status": self.status,
            "reaction": self.reaction,
            "reaction_by_id": self.reaction_by_id,
            "is_deleted": bool(self.is_deleted),
            "client_id": client_id,
        }
