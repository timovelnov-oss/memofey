"""API Нейрофея."""
from __future__ import annotations

from . import admin, auth_routes, chats, core_routes, files  # noqa: F401

__all__ = ["admin", "auth_routes", "chats", "core_routes", "files"]