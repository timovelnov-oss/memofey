"""Админка: юзеры, роли, баны, токены, статистика, рассылка, аудит."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from core import auth, config, registry, store
from .schemas import BanIn, BroadcastIn, RoleIn, TokensIn

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/stats")
async def stats(user: dict = Depends(auth.require_admin)) -> dict:
    return {"stats": await store.global_stats(),
            "providers": {k: v.available for k, v in registry.PROVIDERS.items()},
            "beta": config.BETA_MODE}


@router.get("/users")
async def users(query: str = "", limit: int = Query(50, ge=1, le=200),
                offset: int = Query(0, ge=0),
                user: dict = Depends(auth.require_admin)) -> dict:
    rows = await store.list_users(limit, offset, query)
    out = []
    for row in rows:
        item = auth.public_user(row)
        item["limits"] = await store.limit_state(int(row["id"]))
        out.append(item)
    return {"users": out, "limit": limit, "offset": offset}


@router.get("/users/{user_id}")
async def user_detail(user_id: int, user: dict = Depends(auth.require_admin)) -> dict:
    row = await store.get_user(user_id)
    if not row:
        raise HTTPException(404, "Пользователь не найден")
    return {
        "user": auth.public_user(row),
        "limits": await store.limit_state(user_id),
        "usage": await store.usage_history(user_id, 14),
        "chats": await store.list_chats(user_id),
        "devices": await store.list_devices(user_id),
        "files": await store.files_usage(user_id),
    }


@router.post("/users/{user_id}/role")
async def set_role(user_id: int, payload: RoleIn,
                   actor: dict = Depends(auth.require_superadmin)) -> dict:
    try:
        await store.set_role(user_id, payload.role, int(actor["id"]))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"user": auth.public_user(await store.get_user(user_id) or {})}


@router.post("/users/{user_id}/ban")
async def ban(user_id: int, payload: BanIn,
              actor: dict = Depends(auth.require_admin)) -> dict:
    target = await store.get_user(user_id)
    if not target:
        raise HTTPException(404, "Пользователь не найден")
    if target.get("role") == "superadmin":
        raise HTTPException(403, "Нельзя банить супер-админа")
    if target.get("role") == "admin" and actor.get("role") != "superadmin":
        raise HTTPException(403, "Банить админа может только супер-админ")
    await store.set_ban(user_id, payload.banned, payload.reason, int(actor["id"]))
    return {"user": auth.public_user(await store.get_user(user_id) or {})}


@router.post("/users/{user_id}/tokens")
async def give_tokens(user_id: int, payload: TokensIn,
                      actor: dict = Depends(auth.require_superadmin)) -> dict:
    target = await store.get_user(user_id)
    if not target:
        raise HTTPException(404, "Пользователь не найден")
    if abs(payload.amount) > 50_000_000:
        raise HTTPException(400, "Слишком большое число")
    total = await store.add_bonus_tokens(user_id, payload.amount, int(actor["id"]),
                                         payload.note)
    return {"bonus_tokens": total, "limits": await store.limit_state(user_id)}


@router.get("/audit")
async def audit(user: dict = Depends(auth.require_admin)) -> dict:
    return {"entries": await store.audit_log(200)}


@router.post("/broadcast")
async def broadcast(payload: BroadcastIn,
                    actor: dict = Depends(auth.require_superadmin)) -> dict:
    from bot_runner import broadcast_message
    result = await broadcast_message(payload.text)
    await store.audit(int(actor["id"]), "broadcast", None,
                      {"sent": result.get("sent"), "failed": result.get("failed")})
    return result