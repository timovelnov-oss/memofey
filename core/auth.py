"""Авторизация: JWT для устройства, привязка через код из бота."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Optional

from fastapi import Depends, Header, HTTPException, Request, status

from . import config, store


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _secret() -> bytes:
    seed = config.JWT_SECRET or f"{config.BOT_TOKEN}:{config.SUPER_ADMIN_ID}"
    return hashlib.sha256(seed.encode("utf-8")).digest()


def issue_token(user_id: int, device_id: str) -> str:
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = _b64(json.dumps({
        "sub": str(user_id),
        "dev": device_id,
        "iat": int(time.time()),
        "exp": int(time.time() + config.JWT_TTL_DAYS * 86400),
    }).encode())
    signing = f"{header}.{payload}".encode()
    sig = _b64(hmac.new(_secret(), signing, hashlib.sha256).digest())
    return f"{header}.{payload}.{sig}"


def decode_token(token: str) -> Optional[dict]:
    try:
        header, payload, sig = token.split(".")
    except ValueError:
        return None
    signing = f"{header}.{payload}".encode()
    expected = _b64(hmac.new(_secret(), signing, hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        data = json.loads(_unb64(payload))
    except (ValueError, TypeError):
        return None
    if int(data.get("exp") or 0) < int(time.time()):
        return None
    return data


def _bearer(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


async def current_user(authorization: Optional[str] = Header(None)) -> dict:
    token = _bearer(authorization)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Нужна авторизация")
    data = decode_token(token)
    if not data:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Сессия истекла")
    device = await store.get_device(str(data.get("dev") or ""))
    if not device:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Устройство отключено")
    user = await store.get_user(int(data["sub"]))
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Пользователь не найден")
    if user.get("banned"):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            f"Доступ заблокирован: {user.get('ban_reason') or 'без причины'}")
    await store.touch_device(device["id"])
    user["device_id"] = device["id"]
    return user


async def require_admin(user: dict = Depends(current_user)) -> dict:
    if user.get("role") not in ("admin", "superadmin"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Только для админов")
    return user


async def require_superadmin(user: dict = Depends(current_user)) -> dict:
    if user.get("role") != "superadmin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Только для суперадмина")
    return user


def public_user(user: dict) -> dict:
    return {
        "id": int(user["id"]),
        "username": user.get("username"),
        "first_name": user.get("first_name"),
        "role": user.get("role") or "user",
        "banned": bool(user.get("banned")),
        "ban_reason": user.get("ban_reason"),
        "bonus_tokens": int(user.get("bonus_tokens") or 0),
        "age_confirmed": bool(user.get("age_confirmed")),
        "created_at": store.iso(float(user["created_at"])) if user.get("created_at") else None,
    }