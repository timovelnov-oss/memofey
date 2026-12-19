"""Админка: юзеры, роли, баны, токены, статистика, рассылка, аудит."""
from __future__ import annotations

import asyncio
import csv
import io
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from core import auth, config, llm, prices, registry, store
from .schemas import (BalanceIn, BanIn, BroadcastIn, MultiplierIn, RoleIn,
                      TokensIn)

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/stats")
async def stats(user: dict = Depends(auth.require_admin)) -> dict:
    return {"stats": await store.global_stats(),
            "providers": {k: v.available for k, v in registry.PROVIDERS.items()},
            "beta": config.BETA_MODE}


@router.get("/usage")
async def usage(days: int = Query(7, ge=0, le=3650),
                user: dict = Depends(auth.require_admin)) -> dict:
    """Расход по пользователям, моделям и провайдерам за период."""
    data = await store.admin_usage(days)
    data["prices"] = prices.price_table()
    data["provider_balances"] = await store.all_provider_balances()
    data["provider_status"] = {
        key: {
            "label": prov.label,
            "available": prov.available,
            "env": prov.env_name,
            "auto_balance": key in ("apilsin", "octav"),
        }
        for key, prov in registry.PROVIDERS.items()
    }
    # Сводка по провайдерам: у Octav считают токены, у Apilsin — рубли.
    by_provider = {row["provider"]: row for row in data.get("providers", [])}
    data["highlights"] = {
        "octav_tokens": int((by_provider.get("octav") or {}).get("tokens_in", 0)
                            + (by_provider.get("octav") or {}).get("tokens_out", 0)),
        "octav_requests": int((by_provider.get("octav") or {}).get("requests", 0)),
        "apilsin_rub": float((by_provider.get("apilsin") or {}).get("cost_rub", 0) or 0),
        "apilsin_tokens": int((by_provider.get("apilsin") or {}).get("tokens_in", 0)
                              + (by_provider.get("apilsin") or {}).get("tokens_out", 0)),
        "groq_tokens": int((by_provider.get("groq") or {}).get("tokens_in", 0)
                           + (by_provider.get("groq") or {}).get("tokens_out", 0)),
    }
    data["events"] = await store.admin_usage_events(days, 200)
    data["support_unread"] = await _support_unread_total()
    data["multipliers"] = _multipliers_view()
    return data


def _multipliers_view() -> list[dict]:
    """Модели с текущим множителем — для правки из админки."""
    return [{
        "key": m.key,
        "label": m.label,
        "provider": m.provider,
        "provider_label": registry.PROVIDERS[m.provider].label,
        "multiplier": round(float(m.multiplier), 1),
        "free": m.free,
    } for m in registry.MODELS.values()]


@router.get("/balances")
async def balances(user: dict = Depends(auth.require_superadmin)) -> dict:
    """Остаток на счетах провайдеров: рубли у Apilsin, токены у Octav.

    Запрашивается отдельным блоком, чтобы медленный ответ провайдера
    не задерживал всю статистику.
    """
    apilsin, octav = await asyncio.gather(
        llm.provider_balance("apilsin"),
        llm.provider_balance("octav"),
        return_exceptions=True,
    )
    out = {}
    units = {"apilsin": "rub", "octav": "tokens"}
    for key, res in (("apilsin", apilsin), ("octav", octav)):
        if isinstance(res, Exception):
            out[key] = {"ok": False, "error": str(res)[:160],
                        "unit": units[key]}
        else:
            res.pop("raw", None)  # сырой ответ наружу не нужен
            res.setdefault("unit", units[key])
            out[key] = res
    return {"balances": out,
            "manual": await store.all_provider_balances()}


@router.post("/multipliers")
async def set_multiplier(payload: MultiplierIn,
                         actor: dict = Depends(auth.require_superadmin)) -> dict:
    """Множитель модели с шагом 0,1. Влияет на расход дневного лимита."""
    model = registry.MODELS.get(payload.model_key)
    if not model:
        raise HTTPException(404, "Модель не найдена")
    if model.free:
        raise HTTPException(
            400, "Бесплатная модель не тратит лимит — множитель не нужен")
    if not (registry.MULTIPLIER_MIN <= payload.multiplier <= registry.MULTIPLIER_MAX):
        raise HTTPException(
            400, f"Множитель должен быть от {registry.MULTIPLIER_MIN:g} "
                 f"до {registry.MULTIPLIER_MAX:g}")

    updated = registry.set_multiplier(payload.model_key, payload.multiplier)
    row = await store.set_model_multiplier(
        payload.model_key, updated.multiplier, int(actor["id"]))
    return {"model_key": row["model_key"], "multiplier": row["multiplier"],
            "multipliers": _multipliers_view()}


async def _support_unread_total() -> int:
    rows = await store.support_threads()
    return sum(int(r.get("unread") or 0) for r in rows)


@router.get("/events")
async def events(days: int = Query(7, ge=0, le=3650),
                 limit: int = Query(200, ge=1, le=2000),
                 user_id: Optional[int] = None,
                 actor: dict = Depends(auth.require_admin)) -> dict:
    """Подробный журнал: кто, когда, какая модель, сколько токенов и рублей."""
    return {"events": await store.admin_usage_events(days, limit, user_id)}


@router.get("/support")
async def support_list(query: str = "", actor: dict = Depends(auth.require_admin)) -> dict:
    threads = await store.support_threads(query)
    return {"threads": threads,
            "unread": sum(int(t.get("unread") or 0) for t in threads)}


@router.get("/support/{user_id}")
async def support_thread(user_id: int,
                         actor: dict = Depends(auth.require_admin)) -> dict:
    row = await store.get_user(user_id)
    if not row:
        raise HTTPException(404, "Пользователь не найден")
    return {"user": auth.public_user(row),
            "messages": await _thread_and_mark(user_id)}


async def _thread_and_mark(user_id: int) -> list[dict]:
    """Открытие переписки админом = сообщения пользователя прочитаны."""
    await store.mark_support_read(user_id, as_admin=True)
    return await store.support_thread(user_id)


@router.post("/support/{user_id}")
async def support_reply(user_id: int, payload: dict,
                        actor: dict = Depends(auth.require_admin)) -> dict:
    text = str(payload.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Пустой ответ")
    row = await store.get_user(user_id)
    if not row:
        raise HTTPException(404, "Пользователь не найден")
    msg = await store.add_support_message(user_id, text, from_admin=True)
    await store.mark_support_read(user_id, as_admin=True)
    await store.audit(int(actor["id"]), "support_reply", user_id, {"len": len(text)})
    return {"message": msg}


@router.post("/usage/balance")
async def set_balance(payload: BalanceIn,
                      actor: dict = Depends(auth.require_admin)) -> dict:
    if payload.provider not in registry.PROVIDERS:
        raise HTTPException(400, "Неизвестный провайдер")
    if payload.amount < -1_000_000 or payload.amount > 1_000_000_000:
        raise HTTPException(400, "Недопустимая сумма")
    row = await store.set_provider_balance(payload.provider, payload.amount,
                                           payload.note, int(actor["id"]))
    return {"balance": row}


@router.get("/usage.csv")
async def usage_csv(days: int = Query(7, ge=0, le=3650),
                    user: dict = Depends(auth.require_admin)) -> Response:
    """Выгрузка «пользователь × модель» для таблиц."""
    data = await store.admin_usage(days)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\n")
    writer.writerow(["user_id", "username", "first_name", "role", "model",
                     "tokens_in", "tokens_out", "requests", "cost_rub"])
    for row in data["users"]:
        for model_key, stat in row["models"].items():
            writer.writerow([
                row["user_id"], row["username"] or "", row["first_name"] or "",
                row["role"], model_key, stat["tokens_in"], stat["tokens_out"],
                stat["requests"], f"{stat['cost_rub']:.4f}".replace(".", ","),
            ])
    body = "\ufeff" + buf.getvalue()  # BOM: Excel корректно читает кириллицу
    stamp = data.get("since") or "all"
    return Response(
        content=body.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="neurofey-usage-{stamp}.csv"'},
    )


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