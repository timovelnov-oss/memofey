"""Чаты и сообщения: список, создание, история, стрим ответа."""
from __future__ import annotations

import asyncio
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from core import agent, auth, config, images, registry, store, workspace
from .schemas import ChatCreateIn, ChatPatchIn, SendIn

router = APIRouter(prefix="/api/chats", tags=["chats"])


def _attachment_text(path: str, name: str, data: bytes) -> Optional[str]:
    """Текст вложения: документы извлекаем, обычный текст читаем как есть.

    Раньше pdf/docx/xlsx/pptx просто декодировались как latin-1 и модель
    получала мусор. Теперь сначала пробуем нормальное извлечение.
    """
    try:
        from core import extract as doc_extract
        if doc_extract.can_extract(name) or doc_extract.can_extract(path):
            text = doc_extract.extract(name or path, data)
            if text:
                return text[:24_000]
    except Exception:  # noqa: BLE001
        pass
    if workspace.is_text_ext(name) and len(data) < 100_000:
        return data.decode("utf-8", "replace")[:24_000]
    return None


@router.get("")
async def list_chats(user: dict = Depends(auth.current_user)) -> dict:
    return {"chats": await store.list_chats(int(user["id"]))}


@router.post("")
async def create_chat(payload: ChatCreateIn | None = None,
                      user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    title = (payload.title if payload else None) or "Новый чат"
    chat = await store.create_chat(uid, title, "app")
    await store.audit(uid, "chat_create", uid, {"chat": chat["id"]})
    return {"chat": chat}


@router.get("/{chat_id}")
async def get_chat(chat_id: str, user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    chat = await store.get_chat(chat_id)
    if not chat or int(chat["user_id"]) != uid:
        raise HTTPException(404, "Чат не найден")
    msgs = await store.list_messages(chat_id)
    files = await store.list_files(uid, chat_id)
    return {"chat": chat, "messages": msgs, "files": files}


@router.patch("/{chat_id}")
async def patch_chat(chat_id: str, payload: ChatPatchIn,
                     user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    chat = await store.get_chat(chat_id)
    if not chat or int(chat["user_id"]) != uid:
        raise HTTPException(404, "Чат не найден")
    if payload.title is not None:
        await store.rename_chat(chat_id, uid, payload.title)
    if payload.pinned is not None:
        await store.set_pinned(chat_id, uid, payload.pinned)
    return {"chat": await store.get_chat(chat_id)}


@router.delete("/{chat_id}")
async def delete_chat(chat_id: str, user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    chat = await store.get_chat(chat_id)
    if not chat or int(chat["user_id"]) != uid:
        raise HTTPException(404, "Чат не найден")
    await store.delete_chat(chat_id, uid)
    return {"ok": True}


@router.delete("/{chat_id}/messages/{message_id}")
async def delete_from(chat_id: str, message_id: str,
                      user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    chat = await store.get_chat(chat_id)
    if not chat or int(chat["user_id"]) != uid:
        raise HTTPException(404, "Чат не найден")
    removed = await store.delete_messages_from(chat_id, message_id)
    return {"removed": removed}


@router.post("/{chat_id}/send")
async def send(chat_id: str, payload: SendIn,
               user: dict = Depends(auth.current_user)) -> StreamingResponse:
    uid = int(user["id"])
    chat = await store.get_chat(chat_id)
    if not chat or int(chat["user_id"]) != uid:
        raise HTTPException(404, "Чат не найден")

    settings = await store.get_settings(uid)
    if payload.model:
        model = registry.get_model(payload.model)
        if model.key not in registry.MODELS:
            raise HTTPException(400, "Неизвестная модель")
        # Выбор модели из запроса запоминаем: следующий запрос без model
        # должен идти туда же.
        await store.update_settings(uid, {"model": model.key})
        settings = await store.get_settings(uid)

    # Перегенерация: тот же вопрос, но без нового сообщения пользователя.
    # Иначе в переписке появлялся бы дубль вопроса при каждом нажатии.
    if payload.regenerate:
        await store.drop_last_answer(chat_id)
        last = await store.last_user_message(chat_id)
        if last is None:
            raise HTTPException(400, "Нечего перегенерировать")
        if not payload.text.strip():
            payload.text = str(last.get("content") or "")

    # Текст, который написал пользователь — до подмешивания содержимого
    # файлов. Именно он идёт в заголовок чата и в переписку: иначе вопрос
    # в чате заменялся бы 24 000 символов из PDF.
    display_text = (payload.text or "").strip()

    attachments: list[dict] = []
    for fid in payload.file_ids:
        row = await store.get_file(fid, uid)
        if not row:
            continue
        if (row.get("mime") or "").startswith("image/"):
            try:
                import base64
                data = workspace.read_bytes(uid, row["path"])
                # HEIC с iPhone провайдеры не принимают: приводим к JPEG
                # здесь, чтобы пользователю не пришлось конвертировать самому.
                data, mime, name = images.prepare(
                    row["name"], data, row.get("mime") or "")
                attachments.append({"name": name, "path": row["path"],
                                    "mime": mime,
                                    "image_b64": base64.b64encode(data).decode("ascii")})
                continue
            except workspace.WorkspaceError:
                pass
        item = {"name": row["name"], "path": row["path"], "mime": row["mime"]}
        try:
            text = _attachment_text(row["path"], row["name"],
                                    workspace.read_bytes(uid, row["path"]))
            if text:
                item["text"] = text
        except workspace.WorkspaceError:
            pass
        attachments.append(item)
    for rel in payload.attachment_paths:
        try:
            data = workspace.read_bytes(uid, rel)
        except workspace.WorkspaceError:
            continue
        name = rel.rsplit("/", 1)[-1]
        item = {"name": name, "path": rel, "mime": workspace.guess_mime(rel)}
        text = _attachment_text(rel, name, data)
        if text:
            item["text"] = text
        attachments.append(item)

    if attachments:
        parts = []
        for item in attachments:
            if item.get("text"):
                parts.append(f"[ФАЙЛ {item['name']}]\n{item['text']}\n[КОНЕЦ ФАЙЛА {item['name']}]")
        if parts and payload.text:
            payload.text = payload.text + "\n\n" + "\n\n".join(parts)
        elif parts:
            payload.text = "\n\n".join(parts)
        else:
            # Файлы есть, но текста в них нет — прямо говорим модели, что это.
            names = ", ".join(a.get("name") or a.get("path") or "файл"
                              for a in attachments)
            note = f"[Приложены файлы без извлекаемого текста: {names}]"
            payload.text = (payload.text + "\n\n" + note) if payload.text else note

    if not payload.text.strip() and not attachments:
        raise HTTPException(400, "Пустое сообщение")

    if chat["title"] in ("Новый чат", "") or int(chat.get("msg_count") or 0) == 0:
        title = await agent.suggest_title(uid, display_text or "Файлы")
        if title and title != chat["title"]:
            await store.rename_chat(chat_id, uid, title)

    final_text = (payload.text or "").strip() or "Посмотри приложенные файлы"

    async def event_stream():
        yield _sse({"type": "start", "chat_id": chat_id})
        try:
            async for event in agent.stream_answer(uid, chat_id, final_text,
                                                   attachments, source="app",
                                                   display_text=display_text or None,
                                                   save_user=not payload.regenerate):
                yield _sse(event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            yield _sse({"type": "error", "message": f"Сбой: {str(exc)[:200]}"})
        yield _sse({"type": "end"})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"},
    )


def _sse(data: dict) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"