"""Shared Flask extension singletons.

Kept in their own module so `models.py`, `routes.py` and `realtime.py` can all
import them without creating a circular dependency on the app factory.
"""
from __future__ import annotations

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager
from flask_socketio import SocketIO
from flask_sqlalchemy import SQLAlchemy
from flask_wtf import CSRFProtect

db = SQLAlchemy()
login_manager = LoginManager()
csrf = CSRFProtect()
limiter = Limiter(key_func=get_remote_address)

# gevent is the only async mode that completes a real WebSocket upgrade on this
# stack (verified on Python 3.14.7). Do not change to "threading" — the upgrade
# fails with HTTP 400 and Socket.IO silently falls back to long-polling.
socketio = SocketIO(async_mode="gevent")

login_manager.login_view = "auth.login"
login_manager.session_protection = "strong"
