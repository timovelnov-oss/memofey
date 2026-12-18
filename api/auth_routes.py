"""Авторизация: код в боте → токен устройства."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from core import auth, config, store
from .schemas import AuthClaimIn, AuthStartIn

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/start")
async def start_auth(payload: AuthStartIn) -> dict:
    """Приложение просит код — показываем его и ждём подтверждения в боте."""
    code = await store.create_login_code(None)
    username = config.BOT_USERNAME or "memofey_bot"
    return {
        "code": code,
        "expires_in": 1800,
        "bot_username": username,
        "deep_link": f"https://t.me/{username}?start=login_{code}",
        "instruction": f"Открой бота @{username} и отправь /login {code}",
    }


@router.post("/claim")
async def claim(payload: AuthClaimIn) -> dict:
    """Проверяет, подтвердил ли юзер вход в боте, и выдаёт токен."""
    result = await store.redeem_login_code(payload.code, payload.device_name)
    if not result:
        raise HTTPException(400, "Код не подтверждён или истёк")
    user = result["user"]
    token = auth.issue_token(int(user["id"]), result["device_id"])
    await store.audit(int(user["id"]), "login", int(user["id"]),
                      {"device": payload.device_name})
    return {
        "token": token,
        "user": auth.public_user(user),
        "limits": await store.limit_state(int(user["id"])),
        "settings": await store.get_settings(int(user["id"])),
    }


@router.get("/me")
async def me(user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    return {
        "user": auth.public_user(user),
        "limits": await store.limit_state(uid),
        "settings": await store.get_settings(uid),
        "devices": await store.list_devices(uid),
        "beta": config.BETA_MODE,
        "app_version": config.APK_VERSION,
        "bot_username": config.BOT_USERNAME,
    }


@router.post("/consent")
async def consent(payload: dict, user: dict = Depends(auth.current_user)) -> dict:
    """Подтверждение возраста и политики при первом входе."""
    if payload.get("age_confirmed") is not True:
        raise HTTPException(400, "Нужно подтвердить возраст")
    if payload.get("policy_accepted") is not True:
        raise HTTPException(400, "Нужно принять политику конфиденциальности")
    updated = await store.confirm_consent(int(user["id"]))
    await store.audit(int(user["id"]), "consent", int(user["id"]),
                      {"version": payload.get("version") or 1})
    return {"user": auth.public_user(updated)}


@router.post("/logout")
async def logout(device_id: Optional[str] = None,
                 user: dict = Depends(auth.current_user)) -> dict:
    target = device_id or user.get("device_id")
    if target:
        await store.revoke_device(int(user["id"]), str(target))
    return {"ok": True}