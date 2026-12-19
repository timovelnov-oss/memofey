"""Файлы: загрузка, список, скачивание, удаление, рабочая папка агента."""
from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response

from core import auth, config, images, store, workspace

router = APIRouter(prefix="/api/files", tags=["files"])


def _thumb(data: bytes, side: int = 512) -> Optional[str]:
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img)
            img.load()
            if img.mode != "RGB":
                img = img.convert("RGB")
            img.thumbnail((side, side))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=78, optimize=True)
            return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001
        return None


def _upload_limit(settings: dict) -> int:
    """Лимит одного файла: пользовательский, но не выше серверного потолка."""
    ceiling = int(config.MAX_UPLOAD_BYTES_MAX)
    try:
        mb = int(settings.get("max_upload_mb") or 0)
    except (TypeError, ValueError):
        mb = 0
    if mb <= 0:
        return min(int(config.MAX_UPLOAD_BYTES), ceiling)
    return max(1 * 1024 * 1024, min(mb * 1024 * 1024, ceiling))


def _disposition(name: str) -> str:
    """Имя файла в заголовке: кириллица не влезает в latin-1, шлём RFC 5987."""
    ascii_name = name.encode("ascii", "ignore").decode("ascii") or "file"
    quoted = quote(name, safe="")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quoted}"


@router.get("")
async def list_files(chat_id: Optional[str] = None,
                     user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    settings = await store.get_settings(uid)
    files = await store.list_files(uid, chat_id)
    count, size = await store.files_usage(uid)
    quota = workspace.quota_bytes(uid, settings.get("agent_workspace_quota_mb"))
    return {"files": files, "count": count, "bytes": size,
            "quota_bytes": quota,
            "workspace_bytes": workspace.dir_size(uid)}


@router.post("/upload")
async def upload(file: UploadFile = File(...),
                 chat_id: Optional[str] = Query(default=None),
                 user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    settings = await store.get_settings(uid)
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "Пустой файл")
    upload_limit = _upload_limit(settings)
    if len(raw) > upload_limit:
        raise HTTPException(413, f"Файл больше {upload_limit // 1024 // 1024} МБ")
    quota = workspace.quota_bytes(uid, settings.get("agent_workspace_quota_mb"))
    if workspace.dir_size(uid) + len(raw) > quota:
        raise HTTPException(413, "Закончилось место в хранилище")

    name = workspace.sanitize(file.filename or "file.bin", "file.bin")

    # Тип от клиента часто врёт: Android шлёт HEIC как
    # application/octet-stream, а галерея — JPEG с именем .heic.
    # Смотрим сигнатуру байтов: иначе картинка считается обычным файлом,
    # миниатюры нет и модель её не видит.
    declared = (file.content_type or "").strip().lower()
    sniffed = images.sniff_mime(raw)
    mime = sniffed or (declared if declared and declared != "application/octet-stream"
                       else workspace.guess_mime(name))

    # HEIC/HEIF провайдеры моделей не принимают: сразу сохраняем JPEG,
    # чтобы и миниатюра, и просмотр в чате, и отправка модели работали.
    if images.needs_convert(name, mime):
        converted = images.to_jpeg(raw)
        if converted:
            raw = converted
            mime = "image/jpeg"
            name = f"{Path(name).stem or 'photo'}.jpg"

    # Не затираем одноимённый файл молча: добавляем «(2)», «(3)» и т.д.
    name = workspace.unique_name(uid, "uploads", name)
    rel = f"uploads/{name}"
    try:
        saved = workspace.write_file(uid, rel, raw,
                                     quota_mb=settings.get("agent_workspace_quota_mb"))
    except workspace.WorkspaceError as exc:
        raise HTTPException(400, str(exc)) from exc

    row = await store.add_file(uid, name, saved["path"], len(raw), mime, chat_id)
    row["thumb"] = _thumb(raw) if mime.startswith("image/") else None
    row["is_text"] = workspace.is_text_ext(name)
    row["is_document"] = workspace.is_document(name)
    return {"file": row}


# --- Рабочая папка агента ---------------------------------------------------
# ВАЖНО: эти маршруты объявлены раньше /{file_id}/..., иначе FastAPI принимает
# «workspace» за идентификатор файла и отвечает «Файл не найден».

@router.get("/workspace/tree")
async def tree(path: str = "", user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    settings = await store.get_settings(uid)
    try:
        items = workspace.list_tree(uid, path)
    except workspace.WorkspaceError as exc:
        raise HTTPException(400, str(exc)) from exc
    quota = workspace.quota_bytes(uid, settings.get("agent_workspace_quota_mb"))
    return {"path": path, "items": items,
            "used": workspace.dir_size(uid),
            "quota": quota}


@router.get("/workspace/download")
async def workspace_download(path: str, user: dict = Depends(auth.current_user)) -> Response:
    uid = int(user["id"])
    try:
        data, name, mime = workspace.export_to(uid, path)
    except workspace.WorkspaceError as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(content=data, media_type=mime, headers={
        "Content-Disposition": _disposition(name),
    })


@router.delete("/workspace")
async def workspace_delete(path: str, user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    if not (await store.get_settings(uid)).get("agent_allow_delete", True):
        raise HTTPException(403, "Удаление отключено в настройках")
    try:
        return workspace.delete(uid, path)
    except workspace.WorkspaceError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/workspace/zip")
async def workspace_zip(payload: dict, user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    paths = payload.get("paths") or []
    name = str(payload.get("name") or "archive.zip")
    try:
        return workspace.zip_files(uid, [str(p) for p in paths], name)
    except workspace.WorkspaceError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/{file_id}/download")
async def download(file_id: str, user: dict = Depends(auth.current_user)) -> Response:
    uid = int(user["id"])
    row = await store.get_file(file_id, uid)
    if not row:
        raise HTTPException(404, "Файл не найден")
    try:
        data, name, mime = workspace.export_to(uid, row["path"])
    except workspace.WorkspaceError as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(content=data, media_type=mime, headers={
        "Content-Disposition": _disposition(name),
        "Content-Length": str(len(data)),
    })


@router.get("/{file_id}/raw")
async def raw(file_id: str, user: dict = Depends(auth.current_user)) -> Response:
    uid = int(user["id"])
    row = await store.get_file(file_id, uid)
    if not row:
        raise HTTPException(404, "Файл не найден")
    try:
        data, name, mime = workspace.export_to(uid, row["path"])
    except workspace.WorkspaceError as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(content=data, media_type=mime)


@router.delete("/{file_id}")
async def delete(file_id: str, user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    row = await store.delete_file(fid=file_id, tg_id=uid)
    if not row:
        raise HTTPException(404, "Файл не найден")
    try:
        workspace.delete(uid, row["path"])
    except workspace.WorkspaceError:
        pass
    return {"ok": True}