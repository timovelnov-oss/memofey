"""Техподдержка: пользователь пишет админу, админ отвечает в приложении.

Переписка хранится в общей базе, поэтому видна и в боте, и в админке.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from core import auth, store

router = APIRouter(prefix="/api/support", tags=["support"])

WELCOME = (
    "Здравствуйте! Это техподдержка Нейрофея.\n"
    "Опишите проблему: что делали, что ожидали и что получилось. "
    "Если ошибка в чате — приложите модель и время ответа."
)


@router.get("")
async def my_thread(user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    messages = await store.support_thread(uid)
    if not messages:
        messages = [{
            "id": "welcome",
            "user_id": uid,
            "from_admin": True,
            "text": WELCOME,
            "created_at": store.iso(store.now()),
        }]
    unread = await store.support_unread(uid)
    return {"messages": messages, "unread": unread["for_user"]}


@router.post("")
async def write_to_support(payload: dict,
                           user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    text = str(payload.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Пустое сообщение")
    if len(text) > 4000:
        raise HTTPException(400, "Слишком длинное сообщение (максимум 4000)")
    row = await store.add_support_message(uid, text, from_admin=False)
    await store.audit(uid, "support_message", uid, {"len": len(text)})

    # Дублируем в Telegram владельцу, чтобы вопрос не потерялся в админке.
    try:
        await _notify_owner(user, text)
    except Exception:  # noqa: BLE001 — поддержка не должна падать из-за бота
        pass
    return {"message": row}


@router.post("/read")
async def mark_read(user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    count = await store.mark_support_read(uid, as_admin=False)
    return {"ok": True, "marked": count}


async def _notify_owner(user: dict, text: str) -> None:
    """Пинг владельцу в Telegram: новое обращение в поддержку."""
    from core import config

    if not config.SUPER_ADMIN_ID:
        return
    from bot_runner import notify_owner

    who = user.get("first_name") or (
        f"@{user['username']}" if user.get("username") else f"ID {user['id']}")
    await notify_owner(
        f"💬 Поддержка · {who} ({user['id']})\n\n{text[:3500]}"
    )