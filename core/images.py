"""Приведение картинок к формату, который понимают провайдеры моделей.

Провайдеры (OpenAI-совместимые API Groq, Apilsin, Octav) принимают
изображение только в JPEG, PNG, WebP или GIF. HEIC с iPhone и HEIF
в этот список не входят: если отправить их как есть, провайдер отвечает
ошибкой формата, и пользователь видит «модель не ответила» без причины.

Поэтому HEIC/HEIF и прочие редкие форматы перекодируются в JPEG здесь,
на сервере. Пользователь ничего не конвертирует: он прикрепляет файл
из галереи, и модель его видит.

Pillow не умеет HEIC сам — формат разбирает pillow-heif. Он уже стоит
в зависимостях (его использует бот), подключаем лениво.
"""
from __future__ import annotations

import io
from pathlib import Path
from typing import Optional

# Что провайдеры принимают без перекодирования.
NATIVE_MIMES = {
    "image/jpeg", "image/jpg", "image/png", "image/webp", "image/gif",
}

# Редкие форматы, которые точно надо приводить к JPEG.
CONVERT_EXTS = {".heic", ".heif", ".tif", ".tiff", ".bmp", ".avif"}

# Ограничение стороны: больше модели всё равно не нужно, а весит много.
MAX_SIDE = 2048
QUALITY = 88

_heif_ready = False


def _register_heif() -> None:
    """Подключает декодер HEIC/HEIF. Без пакета HEIC просто не откроется."""
    global _heif_ready
    if _heif_ready:
        return
    _heif_ready = True
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except Exception:  # noqa: BLE001 — без HEIC остальные форматы работают
        pass


def sniff_mime(data: bytes) -> Optional[str]:
    """Формат картинки по сигнатуре байтов.

    Android и браузеры шлют HEIC как `application/octet-stream`, и по типу
    от клиента картинку не узнать. Сигнатура не врёт: без неё сервер считал
    HEIC обычным файлом, не делал миниатюру и не конвертировал для модели.
    """
    if not data:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"\x89PNG":
        return "image/png"
    if data[:4] in (b"GIF8",):
        return "image/gif"
    if data[:2] == b"BM":
        return "image/bmp"
    if len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if len(data) > 12 and data[4:8] == b"ftyp":
        brand = data[8:12].decode("ascii", "ignore").lower()
        if brand in {"heic", "heix", "hevc", "heim", "heis",
                     "hevm", "hevs", "mif1", "msf1"}:
            return "image/heic"
        if brand in {"avif", "avis"}:
            return "image/avif"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "image/tiff"
    return None


def needs_convert(name: str, mime: str) -> bool:
    """Нужно ли перекодировать файл в JPEG."""
    if Path(name or "").suffix.lower() in CONVERT_EXTS:
        return True
    low = (mime or "").lower()
    return bool(low.startswith("image/")) and low not in NATIVE_MIMES


def to_jpeg(data: bytes) -> Optional[bytes]:
    """Перекодирует изображение в JPEG. None — если не получилось."""
    _register_heif()
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return None

    try:
        with Image.open(io.BytesIO(data)) as img:
            # Снимок с телефона часто «боком»: поворот лежит в EXIF.
            # Применяем его до сохранения, иначе модель увидит фото
            # повёрнутым на 90 градусов.
            img = ImageOps.exif_transpose(img)

            if img.mode in ("RGBA", "LA", "P"):
                # Прозрачность в JPEG не хранится: без подложки такие
                # участки станут чёрными. Кладём на белый фон.
                rgba = img.convert("RGBA")
                background = Image.new("RGB", rgba.size, (255, 255, 255))
                background.paste(rgba, mask=rgba.split()[-1])
                img = background
            elif img.mode != "RGB":
                img = img.convert("RGB")

            if max(img.size) > MAX_SIDE:
                img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)

            out = io.BytesIO()
            img.save(out, format="JPEG", quality=QUALITY, optimize=True)
            return out.getvalue()
    except Exception:  # noqa: BLE001 — битый файл не должен ронять запрос
        return None


def prepare(name: str, data: bytes, mime: str) -> tuple[bytes, str, str]:
    """Готовит картинку к отправке провайдеру.

    Возвращает (байты, mime, имя). Если формат уже поддерживается —
    отдаёт исходное. Если конвертация не удалась, тоже отдаёт исходное:
    лучше попробовать отправить, чем молча выбросить вложение.
    """
    if not needs_convert(name, mime):
        return data, mime, name

    converted = to_jpeg(data)
    if not converted:
        return data, mime, name

    stem = Path(name or "photo").stem or "photo"
    return converted, "image/jpeg", f"{stem}.jpg"