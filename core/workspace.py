"""Рабочая папка агента: безопасные пути, квоты, zip, переименование, вставка файлов."""
from __future__ import annotations

import io
import mimetypes
import os
import shutil
import zipfile
from pathlib import Path
from typing import Optional

from . import config

SAFE_CHARS = set("абвгдеёжзийклмнопрстуфхцчшщъыьэюяabcdefghijklmnopqrstuvwxyz"
                 "0123456789 ._-()[]")
EXECUTABLE_EXT = {".exe", ".bat", ".cmd", ".ps1", ".sh", ".msi", ".dll", ".scr"}
MAX_TEXT_READ = 200_000


class WorkspaceError(Exception):
    pass


def user_dir(user_id: int) -> Path:
    d = config.WORKSPACE_DIR / str(user_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def sanitize(name: str, default: str = "file.txt") -> str:
    raw = (name or "").strip().replace("\\", "/")
    raw = raw.split("/")[-1]
    cleaned = "".join(ch for ch in raw if ch.lower() in SAFE_CHARS)
    cleaned = cleaned.strip(" .")
    if not cleaned:
        cleaned = default
    if len(cleaned) > 120:
        stem, ext = os.path.splitext(cleaned)
        cleaned = stem[:110] + ext[:9]
    return cleaned


def safe_path(user_id: int, rel: str) -> Path:
    """Путь внутри рабочей папки юзера. Защита от ../ и абсолютных путей."""
    base = user_dir(user_id).resolve()
    raw = (rel or "").replace("\\", "/").lstrip("/")
    if raw.startswith("..") or ":" in raw.split("/")[0]:
        raise WorkspaceError("Недопустимый путь.")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise WorkspaceError("Недопустимый путь.")
    target = (base / Path(*parts) if parts else base).resolve()
    if base != target and base not in target.parents:
        raise WorkspaceError("Недопустимый путь.")
    return target


def quota_bytes(user_id: int, quota_mb: Optional[int] = None) -> int:
    """Квота рабочей папки: настройка пользователя в пределах серверного потолка."""
    base = int(config.WORKSPACE_QUOTA_BYTES)
    ceiling = max(base, int(getattr(config, "WORKSPACE_QUOTA_MAX_BYTES", base) or base))
    if quota_mb is None:
        return base
    try:
        want = int(quota_mb) * 1024 * 1024
    except (TypeError, ValueError):
        return base
    if want <= 0:
        return base
    return max(1 * 1024 * 1024, min(want, ceiling))


def dir_size(user_id: int) -> int:
    total = 0
    for p in user_dir(user_id).rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                continue
    return total


def stats(user_id: int) -> tuple[int, int]:
    """Сколько файлов в рабочей папке и сколько они занимают."""
    count = 0
    total = 0
    for p in user_dir(user_id).rglob("*"):
        if not p.is_file():
            continue
        try:
            total += p.stat().st_size
        except OSError:
            continue
        count += 1
    return count, total


def list_tree(user_id: int, rel: str = "") -> list[dict]:
    base = safe_path(user_id, rel)
    root = user_dir(user_id).resolve()
    if not base.exists():
        return []
    out: list[dict] = []
    if base.is_file():
        stat = base.stat()
        return [{"name": base.name, "path": str(base.relative_to(root)).replace("\\", "/"),
                 "dir": False, "size": stat.st_size}]
    for p in sorted(base.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
        try:
            stat = p.stat()
        except OSError:
            continue
        out.append({
            "name": p.name,
            "path": str(p.relative_to(root)).replace("\\", "/"),
            "dir": p.is_dir(),
            "size": 0 if p.is_dir() else stat.st_size,
            "mtime": int(stat.st_mtime),
        })
    return out


def write_file(user_id: int, rel: str, data: bytes, overwrite: bool = True,
               quota_mb: Optional[int] = None, allow_any_ext: bool = False) -> dict:
    target = safe_path(user_id, rel)
    if not allow_any_ext and target.suffix.lower() in EXECUTABLE_EXT:
        raise WorkspaceError("Исполняемые файлы запрещены.")
    limit = quota_bytes(user_id, quota_mb)
    used = dir_size(user_id)
    if used + len(data) > limit:
        raise WorkspaceError(
            f"Кончилось место: {used // 1024 // 1024} МБ из "
            f"{limit // 1024 // 1024} МБ.")
    if target.exists() and not overwrite:
        raise WorkspaceError(f"Файл уже существует: {rel}")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    return {"name": target.name,
            "path": str(target.relative_to(user_dir(user_id).resolve())).replace("\\", "/"),
            "size": len(data),
            "mime": mimetypes.guess_type(target.name)[0] or "application/octet-stream"}


def write_text(user_id: int, rel: str, text: str, quota_mb: Optional[int] = None,
               allow_any_ext: bool = False) -> dict:
    return write_file(user_id, rel, text.encode("utf-8"), quota_mb=quota_mb,
                      allow_any_ext=allow_any_ext)


def read_bytes(user_id: int, rel: str) -> bytes:
    target = safe_path(user_id, rel)
    if not target.exists() or not target.is_file():
        raise WorkspaceError(f"Файл не найден: {rel}")
    if target.stat().st_size > config.MAX_UPLOAD_BYTES:
        raise WorkspaceError("Файл слишком большой для чтения.")
    return target.read_bytes()


def read_text(user_id: int, rel: str) -> str:
    data = read_bytes(user_id, rel)
    # pdf/docx/xlsx/pptx — это контейнеры: декодировать их бессмысленно,
    # достаём из них плоский текст, иначе модель получает мусор.
    try:
        from . import extract as doc_extract
        if doc_extract.can_extract(rel):
            text = doc_extract.extract(rel, data)
            if text:
                # Документ на 300 страниц иначе улетал бы целиком: раньше
                # обрезка стояла только для обычных текстовых файлов, и
                # большой docx/pptx переполнял контекст модели.
                return _clip(text)
    except Exception:  # noqa: BLE001
        pass
    for enc in ("utf-8", "utf-8-sig", "cp1251", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise WorkspaceError("Не удалось декодировать текст.")
    return _clip(text)


def _clip(text: str) -> str:
    """Обрезает текст до лимита чтения, чтобы не переполнять контекст."""
    if len(text) > MAX_TEXT_READ:
        return text[:MAX_TEXT_READ] + "\n[... обрезано по лимиту ...]"
    return text


def is_document(name: str) -> bool:
    try:
        from . import extract as doc_extract
        return doc_extract.can_extract(name)
    except Exception:  # noqa: BLE001
        return False


def rename(user_id: int, rel: str, new_name: str) -> dict:
    src = safe_path(user_id, rel)
    if not src.exists():
        raise WorkspaceError(f"Нет файла: {rel}")
    name = sanitize(new_name, src.name)
    dst = src.with_name(name)
    if dst.exists() and dst != src:
        raise WorkspaceError(f"Уже есть файл с именем {name}")
    os.replace(src, dst)
    return {"old": rel, "new": str(dst.relative_to(user_dir(user_id).resolve())).replace("\\", "/")}


def delete(user_id: int, rel: str) -> dict:
    target = safe_path(user_id, rel)
    if not target.exists():
        raise WorkspaceError(f"Нет файла: {rel}")
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return {"deleted": rel}


def make_dir(user_id: int, rel: str) -> dict:
    target = safe_path(user_id, rel)
    target.mkdir(parents=True, exist_ok=True)
    return {"dir": rel}


def zip_files(user_id: int, paths: list[str], zip_name: str = "archive.zip",
              quota_mb: Optional[int] = None, allow_any_ext: bool = False) -> dict:
    name = sanitize(zip_name, "archive.zip")
    if not name.lower().endswith(".zip"):
        name += ".zip"
    buf = io.BytesIO()
    base = user_dir(user_id)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in paths or ["."]:
            target = safe_path(user_id, rel)
            if not target.exists():
                continue
            if target.is_file():
                zf.write(target, target.relative_to(base).as_posix())
            else:
                for p in target.rglob("*"):
                    if p.is_file():
                        zf.write(p, p.relative_to(base).as_posix())
    return write_file(user_id, name, buf.getvalue(), quota_mb=quota_mb,
                      allow_any_ext=allow_any_ext)


def unzip(user_id: int, rel: str, dest: str = "") -> dict:
    data = read_bytes(user_id, rel)
    target_dir = safe_path(user_id, dest)
    target_dir.mkdir(parents=True, exist_ok=True)
    extracted = 0
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            member = info.filename.replace("\\", "/")
            if member.startswith("/") or ".." in member.split("/"):
                continue
            out = safe_path(user_id, f"{dest}/{member}" if dest else member)
            out.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)
            extracted += 1
    return {"extracted": extracted, "into": dest or "."}


def move(user_id: int, rel: str, dest_rel: str) -> dict:
    src = safe_path(user_id, rel)
    dst = safe_path(user_id, dest_rel)
    if not src.exists():
        raise WorkspaceError(f"Нет файла: {rel}")
    if dst.is_dir():
        dst = dst / src.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.replace(src, dst)
    return {"from": rel,
            "to": str(dst.relative_to(user_dir(user_id).resolve())).replace("\\", "/")}


def guess_mime(name: str) -> str:
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def unique_name(user_id: int, folder: str, name: str) -> str:
    """Свободное имя в папке: «отчёт.pdf» → «отчёт (2).pdf».

    Раньше повторная загрузка файла с тем же именем молча затирала старый,
    а в базе оставалось две записи на один путь — вторая ссылка ломалась.
    """
    base_dir = safe_path(user_id, folder)
    stem, ext = os.path.splitext(name)
    candidate = name
    index = 2
    while (base_dir / candidate).exists():
        candidate = f"{stem} ({index}){ext}"
        index += 1
        if index > 500:
            break
    return candidate


def is_text_ext(name: str) -> bool:
    ext = Path(name).suffix.lower()
    return ext in {
        ".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".html", ".htm",
        ".css", ".yml", ".yaml", ".xml", ".csv", ".ini", ".cfg", ".toml", ".sql",
        ".sh", ".ps1", ".c", ".h", ".cpp", ".hpp", ".cs", ".java", ".kt", ".go",
        ".rs", ".php", ".rb", ".swift", ".lua", ".env", ".srt", ".vtt", ".log",
    }


def export_to(user_id: int, rel: str) -> tuple[bytes, str, str]:
    """Данные, имя и mime для скачивания/отправки в Telegram."""
    target = safe_path(user_id, rel)
    if not target.exists() or not target.is_file():
        raise WorkspaceError(f"Нет файла: {rel}")
    stat = target.stat()
    if stat.st_size > config.MAX_UPLOAD_BYTES * 2:
        raise WorkspaceError("Файл слишком большой.")
    return target.read_bytes(), target.name, guess_mime(target.name)