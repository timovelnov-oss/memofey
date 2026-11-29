#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Memofey v9.4: мемы + Нейрофей на кнопке. ОДНА модель Qwen 27B (Groq), стриминг UTF-8.
Сгенерированные картинки НЕ сохраняются на диск вообще — только в оперативной памяти.
На диск (в шаблоны) файл попадает ТОЛЬКО после кнопки «Добавить в шаблоны».
Картинки: API с ключом -> при сбое бесплатный режим без токена. ПК или Render+UptimeRobot.
"""
from __future__ import annotations

import asyncio
import base64
import gc
import json
import logging
import os
import random
import re
import shutil
import sys
import threading
import time
import uuid
from collections import OrderedDict
from functools import lru_cache
from io import BytesIO
from urllib.parse import quote

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps
from telegram import (
    BotCommand, InlineKeyboardButton, InlineKeyboardMarkup,
    InputMediaPhoto, ReplyKeyboardMarkup, Update,
)
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler,
    ContextTypes, MessageHandler, filters,
)

logging.disable(logging.CRITICAL)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ТОКЕНЫ БЕРУТСЯ ТОЛЬКО ИЗ RENDER (Environment Variables)
MEMO_TOKEN = os.getenv("BOT_TOKEN", "").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
# Возвращен твой ID по умолчанию, чтобы админка работала без настройки в Render
ADMIN_ID = int(os.getenv("ADMIN_ID", "5877375975") or "5877375975")

DATA_DIR = os.getenv("MEMOFEY_DIR", BASE_DIR).strip() or BASE_DIR
USER_TEMPLATES_DIR = os.path.join(DATA_DIR, "user_templates")
PREVIEW_DIR = os.path.join(USER_TEMPLATES_DIR, ".previews")
PHRASES_FILE = os.path.join(DATA_DIR, "custom_phrases.json")
USERS_FILE = os.path.join(DATA_DIR, "users.json")
AI_MEMORY_FILE = os.path.join(DATA_DIR, "ai_memory.json")

GROQ_API_URL = os.getenv("GROQ_API_URL", "https://api.groq.com/openai/v1/chat/completions")
QWEN_MODEL = os.getenv("QWEN_MODEL", "qwen/qwen3.8-27b").strip()
# Увеличили лимит токенов, чтобы влезали таблицы и длинные ответы
NEURO_MAX_TOKENS = int(os.getenv("NEURO_MAX_TOKENS", "4096"))
NEURO_TEMPERATURE = float(os.getenv("NEURO_TEMPERATURE", "0.4"))
NEURO_INPUT_LIMIT = 4000
MAX_HISTORY_MESSAGES = 24
MAX_HISTORY_CHATS = 500

# Ускорения:
AI_CONCURRENCY = int(os.getenv("AI_CONCURRENCY", "4"))
STREAM_EDIT_INTERVAL = float(os.getenv("STREAM_EDIT_INTERVAL", "0.9"))

GEN_RAM_TTL = float(os.getenv("GEN_RAM_TTL", "3600"))
GEN_RAM_CAP = int(os.getenv("GEN_RAM_CAP", "100"))
CONNECT_TIMEOUT = 15
READ_TIMEOUT = int(os.getenv("AI_REQUEST_TIMEOUT", "120"))
AI_MAX_TOKENS = int(os.getenv("AI_MAX_TOKENS", "400"))

POLLINATIONS_IMAGE_URL = os.getenv("POLLINATIONS_IMAGE_URL", "https://image.pollinations.ai/prompt/").rstrip("/") + "/"
POLLINATIONS_API_KEY = os.getenv("POLLINATIONS_API_KEY", "").strip()
GEN_WIDTH = int(os.getenv("GEN_WIDTH", "1280"))
GEN_HEIGHT = int(os.getenv("GEN_HEIGHT", "720"))
GEN_READ_TIMEOUT = int(os.getenv("GEN_READ_TIMEOUT", "180"))
GEN_MIN_INTERVAL = float(os.getenv("GEN_MIN_INTERVAL", "46"))
GEN_MIN_INTERVAL_AUTH = float(os.getenv("GEN_MIN_INTERVAL_AUTH", "6"))
GEN_MODELS = [m.strip() for m in os.getenv("GEN_MODELS", "flux,turbo").split(",") if m.strip()]
GEN_PROMPT_MAX_LEN = 600

JPEG_QUALITY = 88
PREVIEW_QUALITY = 72
PREVIEW_SIZE = 512
MAX_MEME_SIZE = 1600
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
BROADCAST_CONCURRENCY = 8
BROADCAST_CHUNK_SIZE = 30
BROADCAST_MAX_LEN = 3500
PAGE_SIZE = 10
AI_MEMORIES_CAP = 500
TOKEN_PATTERN = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,64}$")
RESAMPLE = getattr(getattr(Image, "Resampling", Image), "LANCZOS", 1)
HTTP_HEADERS = {"User-Agent": "MemofeyBot/9.4"}
SESSION = requests.Session()
SESSION.headers.update(HTTP_HEADERS)
AI_SEM = asyncio.Semaphore(AI_CONCURRENCY)
GEN_SEM = asyncio.Semaphore(1)

# Буферы для умной загрузки (собираем все фото за 1.5 сек)
UPLOAD_BUFFERS: dict[int, list] = {}
UPLOAD_TIMERS: dict[int, asyncio.Task] = {}


def _retry_after_seconds(resp, default: float) -> float:
    try:
        return min(120.0, max(1.0, float(resp.headers.get("Retry-After", ""))))
    except (TypeError, ValueError):
        pass
    try:
        m = re.search(r"[Rr]etry after (\d+)", resp.text or "")
        if m:
            return min(120.0, max(1.0, float(m.group(1))))
    except Exception:
        pass
    return default


def _groq_vision_request(system_prompt: str, user_prompt: str, image_base64: str, temperature: float = 0.7) -> dict:
    if not GROQ_API_KEY:
        return {"content": "", "error": "Не задан GROQ_API_KEY."}
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json", **HTTP_HEADERS}
    payload = {
        "model": QWEN_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": [
                {"type": "text", "text": user_prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"}},
            ]},
        ],
        "temperature": temperature,
        "max_completion_tokens": AI_MAX_TOKENS,
        "reasoning_effort": "none",
        "reasoning_format": "hidden",
        "stream": False,
    }
    last_error = "Неизвестная ошибка Groq."
    for attempt in range(3):
        try:
            resp = SESSION.post(GROQ_API_URL, headers=headers, json=payload, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
        except requests.exceptions.RequestException as exc:
            last_error = f"Сеть: {str(exc)[:150]}"
            if attempt < 2:
                time.sleep(2.0)
                continue
            return {"content": "", "error": last_error}
        if resp.status_code == 200:
            try:
                data = resp.json()
                content = (data["choices"][0]["message"].get("content") or "").strip()
                if content:
                    return {"content": content, "error": None}
                last_error = "Groq вернул пустой ответ."
            except (KeyError, IndexError, ValueError, TypeError):
                last_error = "Groq вернул некорректный ответ."
            if attempt < 2:
                time.sleep(1.5)
                continue
            return {"content": "", "error": last_error}
        try:
            err = resp.json().get("error", {})
            msg = err.get("message") if isinstance(err, dict) else str(err)
        except ValueError:
            msg = resp.text[:150]
        last_error = f"HTTP {resp.status_code}: {str(msg)[:180]}"
        if resp.status_code == 429:
            if attempt < 2:
                time.sleep(_retry_after_seconds(resp, 3 + attempt * 3))
                continue
        elif resp.status_code in (401, 403):
            return {"content": "", "error": last_error + " — проверь ключ GROQ_API_KEY (доступ отклонён)."}
        elif resp.status_code == 400:
            low = str(msg).lower()
            if attempt == 0 and ("reasoning" in low or "max_completion_tokens" in low or "unsupported" in low or "unknown" in low):
                payload.pop("reasoning_effort", None)
                payload.pop("reasoning_format", None)
                payload["max_tokens"] = payload.pop("max_completion_tokens", AI_MAX_TOKENS)
                continue
            return {"content": "", "error": last_error}
        elif resp.status_code >= 500:
            if attempt < 2:
                time.sleep(2.0 + attempt * 2)
                continue
        return {"content": "", "error": last_error}
    return {"content": "", "error": last_error}


async def groq_vision_chat(system_prompt: str, user_prompt: str, image_base64: str, temperature: float) -> dict:
    async with AI_SEM:
        return await asyncio.to_thread(_groq_vision_request, system_prompt, user_prompt, image_base64, temperature)


_GEN_LOCK = threading.Lock()
_GEN_LAST_TS = 0.0


def _gen_sleep(min_interval: float) -> None:
    global _GEN_LAST_TS
    wait = min_interval - (time.monotonic() - _GEN_LAST_TS)
    if wait > 0:
        time.sleep(wait)
    _GEN_LAST_TS = time.monotonic()


def _pollinations_once(prompt: str, use_key: bool, model: str | None) -> dict:
    seed = random.randint(1, 2_000_000_000)
    params = (
        f"?width={GEN_WIDTH}&height={GEN_HEIGHT}&seed={seed}"
        f"&nologo=true&private=true&safe=false&enhance=true"
    )
    if model:
        params += f"&model={quote(model, safe='')}"
    url = POLLINATIONS_IMAGE_URL + quote(prompt, safe="") + params
    headers = dict(HTTP_HEADERS)
    authed = use_key and bool(POLLINATIONS_API_KEY)
    if authed:
        headers["Authorization"] = f"Bearer {POLLINATIONS_API_KEY}"
    interval = GEN_MIN_INTERVAL_AUTH if authed else GEN_MIN_INTERVAL
    last_error = "Неизвестная ошибка Pollinations."
    for attempt in range(3):
        _gen_sleep(interval)
        try:
            resp = SESSION.get(url, headers=headers, timeout=(CONNECT_TIMEOUT, GEN_READ_TIMEOUT))
        except requests.exceptions.RequestException as exc:
            last_error = f"Сеть: {str(exc)[:150]}"
            if attempt < 2:
                continue
            return {"data": None, "error": last_error}
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if resp.status_code == 200 and ctype.startswith("image") and resp.content:
            return {"data": resp.content, "error": None}
        if resp.status_code in (400, 422):
            return {"data": None, "error": "Запрос отклонён фильтром сервиса."}
        if resp.status_code in (401, 403):
            return {"data": None, "error": f"Ключ отклонён (HTTP {resp.status_code})."}
        if resp.status_code in (402, 429, 503):
            delay = _retry_after_seconds(resp, 12 + attempt * 8)
            last_error = f"Лимит запросов (HTTP {resp.status_code})."
            if attempt < 2:
                time.sleep(min(delay, 60))
                continue
            return {"data": None, "error": last_error}
        try:
            err = resp.json().get("error", {})
            msg = err.get("message") if isinstance(err, dict) else str(err)
        except ValueError:
            msg = resp.text[:150]
        last_error = f"HTTP {resp.status_code}: {str(msg)[:180]}"
        if resp.status_code >= 500 and attempt < 2:
            time.sleep(3)
            continue
        return {"data": None, "error": last_error}
    return {"data": None, "error": last_error}


def _pollinations_image_request(prompt: str) -> dict:
    prompt = " ".join((prompt or "").split())[:GEN_PROMPT_MAX_LEN]
    if not prompt:
        return {"data": None, "error": "Пустое описание."}
    with _GEN_LOCK:
        errors: list[str] = []
        if POLLINATIONS_API_KEY:
            for model in (GEN_MODELS or [None]):
                res = _pollinations_once(prompt, True, model)
                if res.get("data"):
                    return {"data": res["data"], "error": None}
                errors.append(f"API/{model or 'default'}: {res.get('error')}")
                if "фильтром" in str(res.get("error")):
                    return {"data": None, "error": "Запрос отклонён фильтром сервиса. Измени описание."}
        for model in ([None] + list(GEN_MODELS)):
            res = _pollinations_once(prompt, False, model)
            if res.get("data"):
                return {"data": res["data"], "error": None}
            errors.append(f"free/{model or 'default'}: {res.get('error')}")
            if "фильтром" in str(res.get("error")):
                break
        tail = " / ".join(errors[-2:]) or "Сервис недоступен."
        return {"data": None, "error": tail + " Попробуй ещё раз через минуту."}


async def pollinations_generate(prompt: str) -> dict:
    async with GEN_SEM:
        return await asyncio.to_thread(_pollinations_image_request, prompt)


IO_LOCK = threading.RLock()
PHRASE_LOCK = threading.RLock()
USER_LOCK = threading.RLock()
TEMPLATE_LOCK = threading.RLock()


def load_json(path: str, default):
    with IO_LOCK:
        if not os.path.exists(path):
            return default
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, type(default)) else default
        except Exception:
            return default


def save_json(path: str, data) -> bool:
    with IO_LOCK:
        tmp = f"{path}.{os.getpid()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            for attempt in range(3):
                try:
                    os.replace(tmp, path)
                    return True
                except OSError:
                    if attempt < 2:
                        time.sleep(0.5)
                    else:
                        shutil.move(tmp, path)
                        return True
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            return False
    return False


_AI_MEMORY_CACHE: dict = {"ts": 0.0, "data": None}
_AI_MEMORY_TTL = 3.0
_AI_MEMORY_CACHE_LOCK = threading.RLock()


def load_ai_memory():
    now = time.monotonic()
    with _AI_MEMORY_CACHE_LOCK:
        if _AI_MEMORY_CACHE["data"] is not None and now - _AI_MEMORY_CACHE["ts"] < _AI_MEMORY_TTL:
            return _AI_MEMORY_CACHE["data"]
    data = load_json(AI_MEMORY_FILE, {"likes": [], "dislikes": []})
    with _AI_MEMORY_CACHE_LOCK:
        _AI_MEMORY_CACHE["data"] = data
        _AI_MEMORY_CACHE["ts"] = now
    return data


def save_ai_memory(memory):
    memory["likes"] = memory.get("likes", [])[-50:]
    memory["dislikes"] = memory.get("dislikes", [])[-50:]
    save_json(AI_MEMORY_FILE, memory)
    with _AI_MEMORY_CACHE_LOCK:
        _AI_MEMORY_CACHE["data"] = memory
        _AI_MEMORY_CACHE["ts"] = time.monotonic()


BASE_TOP = [
    "Я: КОД РАБОТАЕТ", "ТЫ ПОСЛЕ ДЕБАГА", "СЕНЬОР СМОТРИТ ТВОЙ КОД",
    "Я: БЫСТРО ПОФИКШУ", "ДЕДЛАЙН ЧЕРЕЗ ЧАС", "ЗАКАЗЧИК МЕНЯЕТ ТЗ",
    "КОГДА НЕТ ИНТЕРНЕТА", "AI ЗАМЕНИТ НАС", "ЗАРПЛАТА ПРИШЛА",
    "КОГДА ВСПОМНИЛ ПРО СТАНДАП", "ДЖУН СПРАШИВАЕТ ПОЧЕМУ РАБОТАЕТ",
    "Я НА КОД-РЕВЬЮ", "КОГДА НАШЁЛ ЧУЖОЙ КОММЕНТ", "ПЯТНИЦА, ДЕПЛОЙ В 17:59",
    "КОГДА СЕРВЕР ЛЁГ", "Я: ВСЕГО ОДИН МАЛЕНЬКИЙ КОММИТ",
    "КОГДА ЗАБЫЛ ТОЧКУ С ЗАПЯТОЙ", "ТЕСТИРОВЩИК ОТКРЫВАЕТ ЗАДАЧУ",
    "КОГДА БАЗА ДАННЫХ ВЫРОСЛА", "Я: ПЕРЕПИШУ ЗА ВЫХОДНЫЕ",
]
BASE_BOTTOM = [
    "А ОНО НЕ РАБОТАЕТ", "НА МОЁМ КОМПЕ РАБОТАЛО", "ЗАВТРА ПОЧИНИМ",
    "ВСЁ С НУЛЯ", "ГДЕ ДЕНЬГИ ЛЕБОВСКИ", "РАБОТАЕМ ОФЛАЙН",
    "ПИВА НЕ КУПИЛ", "И ТУТ НАЛОГИ", "И ЭТО ФИЧА, А НЕ БАГ",
    "НО НИКТО НЕ ЗАМЕТИЛ", "А ЛОГИ ПУСТЫЕ", "НО ДЕДЛАЙН ПЕРЕНЕСЛИ",
    "И STACK OVERFLOW УПАЛ", "НО GIT ГОВОРИТ КОНФЛИКТ", "А ТЕСТЫ КРАСНЫЕ",
    "НО ДОКУ НИКТО НЕ ЧИТАЕТ", "И ПРОД ЛЁГ", "НО КЛИЕНТ ХОЧЕТ ВЧЕРА",
    "А КОФЕМАШИНА СЛОМАЛАСЬ", "НО ВСТРЕЧА МОГЛА БЫТЬ ПИСЬМОМ",
]
_PHRASE_KEYS = ("top", "bottom", "top_removed", "bottom_removed")
_CUSTOM = load_json(PHRASES_FILE, {k: [] for k in _PHRASE_KEYS})
if not isinstance(_CUSTOM, dict):
    _CUSTOM = {}
for _key in _PHRASE_KEYS:
    _value = _CUSTOM.get(_key, [])
    _CUSTOM[_key] = [p for p in _value if isinstance(p, str)] if isinstance(_value, list) else []

_PHRASE_CACHE: dict[str, list[str]] = {}
_PHRASE_CACHE_LOCK = threading.RLock()


def _invalidate_phrase_cache() -> None:
    with _PHRASE_CACHE_LOCK:
        _PHRASE_CACHE.clear()


def normalize_phrase(text: str) -> str:
    return " ".join(text.upper().split())


def _active_phrases(kind: str) -> list[str]:
    with _PHRASE_CACHE_LOCK:
        cached = _PHRASE_CACHE.get(kind)
        if cached is not None:
            return cached
    base = BASE_TOP if kind == "top" else BASE_BOTTOM
    removed = set(_CUSTOM.get(f"{kind}_removed", []))
    result = [p for p in base if p not in removed] + list(_CUSTOM.get(kind, []))
    with _PHRASE_CACHE_LOCK:
        _PHRASE_CACHE[kind] = result
    return result


def get_phrases(kind: str) -> list[str]:
    with PHRASE_LOCK:
        return list(_active_phrases(kind))


def add_phrase_sync(kind: str, raw: str) -> tuple[bool, str]:
    phrase = normalize_phrase(raw)[:200]
    if not phrase:
        return False, ""
    with PHRASE_LOCK:
        if phrase in _active_phrases(kind):
            return False, phrase
        base = BASE_TOP if kind == "top" else BASE_BOTTOM
        if phrase in base:
            removed = _CUSTOM.setdefault(f"{kind}_removed", [])
            if phrase in removed:
                removed.remove(phrase)
        else:
            _CUSTOM.setdefault(kind, []).append(phrase)
        save_json(PHRASES_FILE, _CUSTOM)
        _invalidate_phrase_cache()
    return True, phrase


def delete_phrase_sync(kind: str, phrase: str) -> bool:
    with PHRASE_LOCK:
        if phrase not in _active_phrases(kind):
            return False
        custom = _CUSTOM.setdefault(kind, [])
        if phrase in custom:
            custom.remove(phrase)
        else:
            removed = _CUSTOM.setdefault(f"{kind}_removed", [])
            if phrase not in removed:
                removed.append(phrase)
        save_json(PHRASES_FILE, _CUSTOM)
        _invalidate_phrase_cache()
    return True


_loaded_users = load_json(USERS_FILE, [])
USERS: set[int] = (
    {int(x) for x in _loaded_users if isinstance(x, (int, str)) and str(x).lstrip("-").isdigit()}
    if isinstance(_loaded_users, list) else set()
)


def users_snapshot() -> list[int]:
    with USER_LOCK:
        return sorted(USERS)


def add_user_sync(chat_id: int) -> bool:
    with USER_LOCK:
        if chat_id in USERS:
            return False
        USERS.add(chat_id)
        save_json(USERS_FILE, sorted(USERS))
    return True


def remove_users_sync(ids: set[int]) -> None:
    if not ids:
        return
    with USER_LOCK:
        USERS.difference_update(ids)
        save_json(USERS_FILE, sorted(USERS))


async def track_user(user_id: int) -> None:
    with USER_LOCK:
        exists = user_id in USERS
    if not exists:
        await asyncio.to_thread(add_user_sync, user_id)


EXIT_BUTTONS = {"◀️ Назад", "◀️ Выйти из поддержки", "◀️ Выйти из админки", "◀️ Выйти из Нейрофея"}
GROUP_ALLOWED_TEXTS = {
    "🎭 Шаблоны", "🖼 Выбрать шаблон", "📸 Загрузить", "✍️ Добавить фразу",
    "🆘 Техподдержка", "🎲 Случайная надпись", "✍️ Своя надпись", "🧠 Нейросеть",
    "🎨 Сгенерировать картинку", "🤖 Нейрофей",
    "⬆️ Добавить верхнюю", "⬇️ Добавить нижнюю",
    "🛠 Админка", "🗑 Удалить шаблон", "🗑 Очистить всё", "🗑 Удалить фразу",
    "📊 Статистика", "📢 Рассылка",
} | EXIT_BUTTONS

CAPTION_HELP = (
    "✍️ Своя надпись — пришли текст.\n"
    "Формат: ВЕРХ | НИЗ\n"
    "Без «|» — текст будет снизу.\n"
    "🎲 Случайная надпись — возьму из банка фраз.\n"
    "🧠 Нейросеть — ИИ посмотрит картинку и придумает сам."
)


def main_kb(user_id: int) -> ReplyKeyboardMarkup:
    rows = [
        ["🎭 Шаблоны", "🖼 Выбрать шаблон"],
        ["📸 Загрузить", "🎨 Сгенерировать картинку"],
        ["✍️ Добавить фразу", "🤖 Нейрофей"],
        ["🆘 Техподдержка"],
    ]
    if user_id == ADMIN_ID:
        rows.append(["🛠 Админка"])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


CAPTION_KB = ReplyKeyboardMarkup(
    [["🎲 Случайная надпись", "✍️ Своя надпись"], ["🧠 Нейросеть"], ["◀️ Назад"]],
    resize_keyboard=True,
)
PHRASE_KB = ReplyKeyboardMarkup(
    [["⬆️ Добавить верхнюю", "⬇️ Добавить нижнюю"], ["◀️ Назад"]], resize_keyboard=True
)
ADMIN_KB = ReplyKeyboardMarkup(
    [
        ["🗑 Удалить шаблон", "🗑 Очистить всё"],
        ["🗑 Удалить фразу"],
        ["📊 Статистика", "📢 Рассылка"],
        ["◀️ Выйти из админки"],
    ],
    resize_keyboard=True,
)
SUPPORT_KB = ReplyKeyboardMarkup([["◀️ Выйти из поддержки"]], resize_keyboard=True)
UPLOAD_KB = ReplyKeyboardMarkup([["◀️ Назад"]], resize_keyboard=True)
GEN_KB = ReplyKeyboardMarkup([["◀️ Назад"]], resize_keyboard=True)
NEURO_KB = ReplyKeyboardMarkup([["🧹 Очистить контекст"], ["◀️ Выйти из Нейрофея"]], resize_keyboard=True)
CONFIRM_KB = InlineKeyboardMarkup(
    [[
        InlineKeyboardButton("✅ Подтвердить", callback_data="confirm"),
        InlineKeyboardButton("❌ Отмена", callback_data="cancelconfirm"),
    ]]
)


def setup_dirs() -> None:
    os.makedirs(USER_TEMPLATES_DIR, exist_ok=True)
    os.makedirs(PREVIEW_DIR, exist_ok=True)


_TEMPLATE_CACHE: dict = {"ts": 0.0, "files": []}
_TEMPLATE_CACHE_TTL = 1.5
_TEMPLATE_CACHE_LOCK = threading.RLock()


def invalidate_template_cache() -> None:
    with _TEMPLATE_CACHE_LOCK:
        _TEMPLATE_CACHE["ts"] = 0.0


def list_templates() -> list[str]:
    now = time.monotonic()
    with _TEMPLATE_CACHE_LOCK:
        if _TEMPLATE_CACHE["files"] and now - _TEMPLATE_CACHE["ts"] < _TEMPLATE_CACHE_TTL:
            return _TEMPLATE_CACHE["files"]
    with TEMPLATE_LOCK:
        try:
            with os.scandir(USER_TEMPLATES_DIR) as entries:
                files = sorted(
                    e.path for e in entries
                    if e.is_file() and e.name.lower().endswith((".jpg", ".jpeg", ".png"))
                )
        except OSError:
            files = []
    with _TEMPLATE_CACHE_LOCK:
        _TEMPLATE_CACHE["files"] = files
        _TEMPLATE_CACHE["ts"] = now
    return files


def preview_path(path: str) -> str:
    name = os.path.basename(path)
    return os.path.join(PREVIEW_DIR, f"{name}.preview.jpg")


def normalize_image_mode(img: Image.Image) -> Image.Image:
    if img.mode == "RGBA":
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[3])
        return bg
    return img.convert("RGB") if img.mode != "RGB" else img


def ensure_preview(path: str) -> str:
    preview = preview_path(path)
    try:
        if os.path.exists(preview) and os.path.getmtime(preview) >= os.path.getmtime(path):
            return preview
        with Image.open(path) as src:
            img = ImageOps.exif_transpose(src)
            img.load()
            img = normalize_image_mode(img)
            img.thumbnail((PREVIEW_SIZE, PREVIEW_SIZE), RESAMPLE)
            img.save(preview, "JPEG", quality=PREVIEW_QUALITY, optimize=True, progressive=True)
        return preview
    except Exception:
        return path


def read_bytes(path: str) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def delete_template_file(path: str) -> None:
    for target in (path, preview_path(path)):
        try:
            os.remove(target)
        except OSError:
            pass
    invalidate_template_cache()


def clear_all_templates() -> int:
    files = list_templates()
    for path in files:
        delete_template_file(path)
    try:
        with os.scandir(PREVIEW_DIR) as entries:
            for entry in entries:
                if entry.is_file():
                    try:
                        os.remove(entry.path)
                    except OSError:
                        pass
    except OSError:
        pass
    invalidate_template_cache()
    return len(files)


GEN_RAM: OrderedDict[str, dict] = OrderedDict()
GEN_RAM_LOCK = threading.RLock()


def gen_ram_store(data: bytes, prompt: str) -> str:
    gen_id = uuid.uuid4().hex[:16]
    with GEN_RAM_LOCK:
        GEN_RAM[gen_id] = {"data": data, "prompt": prompt, "ts": time.time()}
        GEN_RAM.move_to_end(gen_id)
        _gen_ram_purge_locked()
    return gen_id


def _gen_ram_purge_locked() -> None:
    cutoff = time.time() - GEN_RAM_TTL
    for key in list(GEN_RAM.keys()):
        item = GEN_RAM.get(key)
        if not item or item.get("ts", 0) < cutoff:
            GEN_RAM.pop(key, None)
    while len(GEN_RAM) > GEN_RAM_CAP:
        GEN_RAM.popitem(last=False)


def gen_ram_get(gen_id: str) -> dict | None:
    with GEN_RAM_LOCK:
        _gen_ram_purge_locked()
        return GEN_RAM.get(gen_id)


def gen_ram_pop(gen_id: str) -> dict | None:
    with GEN_RAM_LOCK:
        return GEN_RAM.pop(gen_id, None)


def save_bytes_to_templates(payload: bytes) -> str:
    name = f"user_gen_{uuid.uuid4().hex[:10]}.jpg"
    final = os.path.join(USER_TEMPLATES_DIR, name)
    tmp = final + ".tmp"
    with Image.open(BytesIO(payload)) as src_img:
        img = ImageOps.exif_transpose(src_img)
        img.load()
        img = normalize_image_mode(img)
        img.thumbnail((MAX_MEME_SIZE, MAX_MEME_SIZE), RESAMPLE)
        img.save(tmp, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
    os.replace(tmp, final)
    try:
        ensure_preview(final)
    except Exception:
        pass
    invalidate_template_cache()
    return final


def save_upload_sync(payload: bytes, owner_id: int) -> str:
    name = f"user_{owner_id}_{uuid.uuid4().hex[:10]}.jpg"
    final = os.path.join(USER_TEMPLATES_DIR, name)
    tmp = final + ".tmp"
    with Image.open(BytesIO(payload)) as src:
        img = ImageOps.exif_transpose(src)
        img.load()
        img = normalize_image_mode(img)
        img.thumbnail((MAX_MEME_SIZE, MAX_MEME_SIZE), RESAMPLE)
        img.save(tmp, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
    os.replace(tmp, final)
    invalidate_template_cache()
    return final


_FONT_CANDIDATES = [
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/impact.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]


def _find_font() -> str | None:
    for path in _FONT_CANDIDATES:
        try:
            ImageFont.truetype(path, 12)
            return path
        except Exception:
            continue
    return None


_FONT_PATH = _find_font()


@lru_cache(maxsize=64)
def get_font(size: int):
    if _FONT_PATH:
        try:
            return ImageFont.truetype(_FONT_PATH, size)
        except Exception:
            pass
    try:
        return ImageFont.truetype("DejaVuSans-Bold.ttf", size)
    except Exception:
        return ImageFont.load_default()


def text_width(draw, text: str, font) -> float:
    try:
        return float(draw.textlength(text, font=font))
    except Exception:
        box = draw.textbbox((0, 0), text, font=font)
        return float(box[2] - box[0])


def _split_long_word(draw, word: str, font, max_width: float) -> list[str]:
    parts, current = [], ""
    for char in word:
        if current and text_width(draw, current + char, font) > max_width:
            parts.append(current)
            current = char
        else:
            current += char
    if current:
        parts.append(current)
    return parts


def wrap_text(draw, text: str, font, max_width: float) -> list[str]:
    lines, current = [], ""
    for word in text.split():
        if text_width(draw, word, font) > max_width:
            if current:
                lines.append(current)
                current = ""
            parts = _split_long_word(draw, word, font, max_width)
            lines.extend(parts[:-1])
            current = parts[-1] if parts else ""
            continue
        candidate = f"{current} {word}".strip()
        if text_width(draw, candidate, font) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def draw_text_safe(draw, xy, text, font, stroke_width: int) -> None:
    try:
        draw.text(xy, text, font=font, fill="white", stroke_width=stroke_width, stroke_fill="black")
    except (TypeError, AttributeError):
        draw.text(xy, text, font=font, fill="white")


def create_meme_image(path: str, top: str, bottom: str) -> BytesIO | None:
    try:
        with Image.open(path) as src:
            img = ImageOps.exif_transpose(src)
            img.load()
            img = normalize_image_mode(img)
            img = img.copy()
        if max(img.size) > MAX_MEME_SIZE:
            img.thumbnail((MAX_MEME_SIZE, MAX_MEME_SIZE), RESAMPLE)
        width, height = img.size
        draw = ImageDraw.Draw(img)
        margin = max(16, width // 20)
        max_text_width = max(32, width - 2 * margin)
        pad = max(10, height // 40)
        font_size = max(18, min(88, width // 16))
        top_lines: list[str] = []
        bottom_lines: list[str] = []
        while font_size >= 12:
            font = get_font(font_size)
            line_h = int(font_size * 1.22)
            top_lines = wrap_text(draw, top, font, max_text_width) if top else []
            bottom_lines = wrap_text(draw, bottom, font, max_text_width) if bottom else []
            used = (len(top_lines) + len(bottom_lines)) * line_h + 2 * pad
            if used <= height * 0.70 or font_size == 12:
                break
            font_size -= 2
        font = get_font(font_size)
        line_h = int(font_size * 1.22)
        stroke = max(2, font_size // 12)

        def paint(lines: list[str], start_y: int) -> None:
            y = start_y
            for line in lines:
                w = text_width(draw, line, font)
                x = max(0, int((width - w) // 2))
                draw_text_safe(draw, (x, y), line, font, stroke)
                y += line_h

        if top_lines:
            paint(top_lines, pad)
        if bottom_lines:
            paint(bottom_lines, max(pad, height - pad - len(bottom_lines) * line_h))
        buf = BytesIO()
        img.save(buf, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
        buf.seek(0)
        buf.name = "meme.jpg"
        return buf
    except Exception:
        return None


def parse_caption(text: str) -> tuple[str, str]:
    if "|" in text:
        first, second = text.split("|", 1)
        return normalize_phrase(first)[:200], normalize_phrase(second)[:200]
    return "", normalize_phrase(text)[:400]


async def send_meme(context, chat_id: int, top: str, bottom: str, forced_path: str | None = None,
                    reply_to: int | None = None, ai_generated: bool = False, meme_id: str | None = None) -> None:
    path = forced_path if forced_path and os.path.exists(forced_path) else None
    if not path:
        files = await asyncio.to_thread(list_templates)
        if not files:
            await context.bot.send_message(
                chat_id, "❌ Нет шаблонов. Нажми «📸 Загрузить» или «🎨 Сгенерировать картинку».",
                reply_markup=CAPTION_KB,
            )
            return
        path = random.choice(files)
    buf = await asyncio.to_thread(create_meme_image, path, top, bottom)
    if buf is None:
        await context.bot.send_message(chat_id, "❌ Не удалось создать мем.")
        return
    caption = "\n".join(p for p in (top, bottom) if p)[:1024] or None
    kb = CAPTION_KB
    if ai_generated and meme_id:
        mem = context.bot_data.setdefault("ai_memories", {})
        mem[meme_id] = {"top": top, "bottom": bottom, "image_path": path}
        while len(mem) > AI_MEMORIES_CAP:
            mem.pop(next(iter(mem)))
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("👍 Нормально", callback_data=f"ai_rate:like:{meme_id}"),
            InlineKeyboardButton("👎 Дизлайк", callback_data=f"ai_rate:dislike:{meme_id}"),
        ]])
    try:
        await context.bot.send_photo(chat_id, photo=buf, caption=caption, reply_markup=kb, reply_to_message_id=reply_to)
    except RetryAfter as exc:
        await asyncio.sleep(exc.retry_after + 0.5)
        buf.seek(0)
        try:
            await context.bot.send_photo(chat_id, photo=buf, caption=caption, reply_markup=kb, reply_to_message_id=reply_to)
        except TelegramError:
            pass
    except BadRequest:
        await context.bot.send_message(chat_id, "❌ Telegram отклонил изображение.")
    except TelegramError:
        pass
    finally:
        buf.close()


async def random_meme(context, chat_id: int, forced_path: str | None) -> None:
    top = random.choice(get_phrases("top") or ["МЕМОФЕЙ"])
    bottom = random.choice(get_phrases("bottom") or ["А НА МОЁМ РАБОТАЛО"])
    await send_meme(context, chat_id, top, bottom, forced_path)


ADMIN_REPLY_MAP: OrderedDict[int, int] = OrderedDict()


def map_reply(message_id: int, chat_id: int) -> None:
    ADMIN_REPLY_MAP[message_id] = chat_id
    while len(ADMIN_REPLY_MAP) > 5000:
        ADMIN_REPLY_MAP.popitem(last=False)


async def forward_to_admin(context, message, user) -> None:
    try:
        sent = await message.copy(chat_id=ADMIN_ID)
        map_reply(sent.message_id, message.chat.id)
        note = await context.bot.send_message(
            ADMIN_ID,
            f"⬆️ От: {user.full_name} (id: {user.id})\n💬 Ответь РЕПЛАЕМ на пересланное сообщение.",
        )
        map_reply(note.message_id, message.chat.id)
        await message.reply_text("✅ Отправлено. Жди ответ здесь.", reply_markup=SUPPORT_KB)
    except Exception:
        await message.reply_text("❌ Не удалось связаться с админом.", reply_markup=SUPPORT_KB)


async def answer_support(context, message, chat_id: int) -> bool:
    try:
        await context.bot.send_message(chat_id, "🛠 Ответ техподдержки:")
        await message.copy(chat_id=chat_id)
        return True
    except Exception:
        return False


async def show_template_page(context, chat_id: int, mode: str, page: int, old_message_id: int | None = None) -> None:
    files = await asyncio.to_thread(list_templates)
    if not files:
        await context.bot.send_message(
            chat_id, "❌ Шаблонов нет. Загрузи картинку через «📸 Загрузить».",
            reply_markup=main_kb(chat_id),
        )
        return
    pages = max(1, (len(files) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * PAGE_SIZE
    batch = files[start:start + PAGE_SIZE]
    if old_message_id:
        try:
            await context.bot.delete_message(chat_id, old_message_id)
        except TelegramError:
            pass
    media, buffers = [], []
    for offset, path in enumerate(batch):
        preview = await asyncio.to_thread(ensure_preview, path)
        data = await asyncio.to_thread(read_bytes, preview)
        if not data:
            continue
        bio = BytesIO(data)
        bio.name = f"template_{start + offset + 1}.jpg"
        buffers.append(bio)
        media.append(InputMediaPhoto(media=bio, caption=f"№{start + offset + 1}"))
    if media:
        try:
            await context.bot.send_media_group(chat_id, media)
        except TelegramError:
            pass
        finally:
            for bio in buffers:
                try:
                    bio.close()
                except Exception:
                    pass
    prefix = "pick" if mode == "pick" else "del"
    rows, row = [], []
    for offset in range(len(batch)):
        row.append(InlineKeyboardButton(f"№{start + offset + 1}", callback_data=f"{prefix}:{page}:{offset}"))
        if len(row) == 5:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️", callback_data=f"{prefix}nav:{page - 1}"))
    nav.append(InlineKeyboardButton(f"{page + 1}/{pages}", callback_data="noop"))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton("➡️", callback_data=f"{prefix}nav:{page + 1}"))
    rows.append(nav)
    rows.append([InlineKeyboardButton("❌ Отмена", callback_data=f"{prefix}cancel")])
    text = (
        f"🖼 Шаблоны {start + 1}–{start + len(batch)} из {len(files)}."
        + ("\nНажми номер, чтобы выбрать." if mode == "pick" else "\nНажми номер, чтобы удалить.")
    )
    await context.bot.send_message(chat_id, text, reply_markup=InlineKeyboardMarkup(rows))


def phrase_page_view(kind: str, page: int) -> tuple[str, InlineKeyboardMarkup]:
    phrases = get_phrases(kind)
    pages = max(1, (len(phrases) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * PAGE_SIZE
    batch = phrases[start:start + PAGE_SIZE]
    title = "⬆️ Верхние фразы" if kind == "top" else "⬇️ Нижние фразы"
    lines = [f"{title} — всего {len(phrases)}", f"Страница {page + 1}/{pages}", ""]
    for offset, phrase in enumerate(batch):
        lines.append(f"№{start + offset + 1}. {phrase}")
    if not batch:
        lines.append("Список пуст.")
    rows = []
    for offset, phrase in enumerate(batch):
        label = f"🗑 №{start + offset + 1} · {phrase[:28]}"
        rows.append([InlineKeyboardButton(label, callback_data=f"phdel:{kind}:{start + offset}")])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️", callback_data=f"phnav:{kind}:{page - 1}"))
    nav.append(InlineKeyboardButton("📋 Список фраз", callback_data="phmenu"))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton("➡️", callback_data=f"phnav:{kind}:{page + 1}"))
    rows.append(nav)
    rows.append([InlineKeyboardButton("🏠 Главное меню", callback_data="home")])
    return "\n".join(lines)[:3800], InlineKeyboardMarkup(rows)


async def send_phrase_menu(context, chat_id: int) -> None:
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⬆️ Верхние", callback_data="ph:top:0"),
            InlineKeyboardButton("⬇️ Нижние", callback_data="ph:bottom:0"),
        ],
        [InlineKeyboardButton("🏠 Главное меню", callback_data="home")],
    ])
    await context.bot.send_message(
        chat_id, "🗑 Удаление фраз.\nВыбери список. Удаление — с подтверждением.", reply_markup=kb,
    )


async def broadcast_worker(context, admin_chat: int, text: str) -> None:
    users = await asyncio.to_thread(users_snapshot)
    status = await context.bot.send_message(admin_chat, f"📢 Рассылка запущена. Получателей: {len(users)}")
    if not users:
        await status.edit_text("📢 Получателей нет.")
        return
    sem = asyncio.Semaphore(BROADCAST_CONCURRENCY)
    blocked: set[int] = set()
    sent = failed = 0
    payload = f"📢 Рассылка от админа:\n{text}"

    async def send_one(uid: int) -> str:
        async with sem:
            for attempt in range(3):
                try:
                    await context.bot.send_message(uid, payload)
                    return "ok"
                except RetryAfter as exc:
                    await asyncio.sleep(exc.retry_after + 0.5)
                except Forbidden:
                    return "blocked"
                except TelegramError:
                    if attempt == 2:
                        return "fail"
                    await asyncio.sleep(1 + attempt)
            return "fail"

    for pos in range(0, len(users), BROADCAST_CHUNK_SIZE):
        chunk = users[pos:pos + BROADCAST_CHUNK_SIZE]
        results = await asyncio.gather(*(send_one(uid) for uid in chunk), return_exceptions=True)
        for uid, result in zip(chunk, results):
            if result == "ok":
                sent += 1
            else:
                failed += 1
                if result == "blocked":
                    blocked.add(uid)
        try:
            await status.edit_text(
                f"📢 Рассылка: {min(pos + BROADCAST_CHUNK_SIZE, len(users))}/{len(users)}\n✅ {sent} · ❌ {failed}"
            )
        except TelegramError:
            pass
        await asyncio.sleep(0.5)
    if blocked:
        await asyncio.to_thread(remove_users_sync, blocked)
    try:
        await status.edit_text(
            f"✅ Рассылка завершена.\nДоставлено: {sent}\nНе доставлено: {failed}\nЗаблокировали бота: {len(blocked)}"
        )
    except TelegramError:
        pass


def spawn_background(context, coro) -> None:
    tasks = context.bot_data.setdefault("bg_tasks", set())
    task = asyncio.create_task(coro)
    tasks.add(task)
    task.add_done_callback(tasks.discard)


class LRUDict(OrderedDict):
    def __init__(self, maxsize=10000):
        super().__init__()
        self.maxsize = maxsize

    def __getitem__(self, key):
        value = super().__getitem__(key)
        self.move_to_end(key)
        return value

    def __setitem__(self, key, value):
        if key in self:
            self.move_to_end(key)
        super().__setitem__(key, value)
        if len(self) > self.maxsize:
            self.popitem(last=False)


def chat_lock(context, chat_id: int) -> asyncio.Lock:
    locks = context.bot_data.setdefault("chat_locks", LRUDict())
    if chat_id not in locks:
        locks[chat_id] = asyncio.Lock()
    return locks[chat_id]


def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


async def safe_delete(context, chat_id: int, message_id: int | None) -> None:
    if not message_id:
        return
    try:
        await context.bot.delete_message(chat_id, message_id)
    except TelegramError:
        pass


async def finish_callback(q, context, text: str, kb=None) -> None:
    try:
        await q.edit_message_text(text, reply_markup=kb)
    except BadRequest as exc:
        if "not modified" in str(exc).lower():
            return
        if q.message:
            try:
                await q.message.reply_text(text, reply_markup=kb)
            except TelegramError:
                pass
    except TelegramError:
        if q.message:
            try:
                await q.message.reply_text(text, reply_markup=kb)
            except TelegramError:
                pass


async def go_home(context, chat_id: int, user_id: int) -> None:
    await context.bot.send_message(chat_id, "🏠 Главное меню:", reply_markup=main_kb(user_id))


def _clean_ai_content(text: str) -> str:
    if not text:
        return ""
    text = re.sub(r"(?is)<think>.*?</think>", "", text)
    text = re.sub(r"(?is)<think>.*", "", text)
    text = text.replace("```", " ")
    return text.strip()


def _strip_meme_label(line: str) -> str:
    line = line.strip().strip('"«»“”').strip()
    line = re.sub(r"(?i)^(верх|низ|top|bottom)\s*[:：]\s*", "", line)
    return line.strip().strip('"«»“”').strip()


def _extract_meme_lines(content: str) -> tuple[str, str]:
    content = _clean_ai_content(content)
    if not content:
        return "", ""
    top = ""
    bottom = ""
    m_top = re.search(r"(?i)(?:верх|top)\s*[:：]\s*(.+?)(?=\s*[/|;]?\s*(?:низ|bottom)\s*[:：]|$)", content, re.DOTALL)
    m_bot = re.search(r"(?i)(?:низ|bottom)\s*[:：]\s*(.+)$", content, re.DOTALL)
    if m_top:
        top = m_top.group(1)
    if m_bot:
        bottom = m_bot.group(1)
    if top and bottom:
        return _strip_meme_label(top.splitlines()[0])[:200], _strip_meme_label(bottom.splitlines()[0])[:200]
    lines = []
    for raw_line in content.splitlines():
        line = _strip_meme_label(raw_line)
        if line:
            lines.append(line)
    if not lines:
        return "", ""
    if len(lines) == 1 and " / " in lines[0]:
        parts = lines[0].split(" / ", 1)
        return parts[0].strip()[:200], parts[1].strip()[:200]
    if len(lines) >= 2:
        return lines[0][:200], lines[1][:200]
    return "", lines[0][:200]


_PREVIEW_B64_CACHE: "OrderedDict[str, tuple[float, str]]" = OrderedDict()
_PREVIEW_B64_LOCK = threading.RLock()
_PREVIEW_B64_CAP = 256


def _image_base64(path: str) -> str | None:
    try:
        preview = path if os.path.dirname(path) == PREVIEW_DIR else ensure_preview(path)
    except Exception:
        preview = path
    try:
        mtime = os.path.getmtime(preview)
    except OSError:
        return None
    with _PREVIEW_B64_LOCK:
        cached = _PREVIEW_B64_CACHE.get(preview)
        if cached and cached[0] == mtime:
            _PREVIEW_B64_CACHE.move_to_end(preview)
            return cached[1]
    data = read_bytes(preview)
    if not data:
        return None
    b64 = base64.b64encode(data).decode("utf-8")
    with _PREVIEW_B64_LOCK:
        _PREVIEW_B64_CACHE[preview] = (mtime, b64)
        _PREVIEW_B64_CACHE.move_to_end(preview)
        while len(_PREVIEW_B64_CACHE) > _PREVIEW_B64_CAP:
            _PREVIEW_B64_CACHE.popitem(last=False)
    return b64


async def generate_ai_caption(image_path: str) -> dict | None:
    try:
        image_path = await asyncio.to_thread(ensure_preview, image_path)
    except Exception:
        pass
    memory = await asyncio.to_thread(load_ai_memory)
    likes = [x for x in memory.get("likes", []) if isinstance(x, dict)][-3:]
    dislikes = [x for x in memory.get("dislikes", []) if isinstance(x, dict)][-3:]
    system_prompt = (
        "Ты — автор коротких подписей для мемов. "
        "Отвечай только на русском языке. "
        "Нужно ровно две короткие строки без пояснений, без кавычек, без списков и без английского. "
        "Формат ответа строго: ДВЕ ОТДЕЛЬНЫЕ строки, каждая с новой строки.\n"
        "Первая строка начинается с ВЕРХ:, вторая строка начинается с НИЗ:.\n"
        "Не пиши обе части в одной строке. Не используй символ /.\n"
        "ВЕРХ: короткая ситуация\n"
        "НИЗ: короткий панчлайн, ОТЛИЧНЫЙ от верхней строки"
    )
    user_prompt = (
        "Придумай надпись для мема по этой картинке. "
        "Верни только две строки в формате ВЕРХ и НИЗ."
    )
    if likes:
        user_prompt += "\nХорошие примеры:\n" + "\n".join(
            f"ВЕРХ: {x.get('top', '')} / НИЗ: {x.get('bottom', '')}"
            for x in likes if x.get("top") or x.get("bottom")
        )
    if dislikes:
        user_prompt += "\nТак делать не надо:\n" + "\n".join(
            f"ВЕРХ: {x.get('top', '')} / НИЗ: {x.get('bottom', '')}"
            for x in dislikes if x.get("top") or x.get("bottom")
        )
    img_base64 = await asyncio.to_thread(_image_base64, image_path)
    if not img_base64:
        return None
    bad_markers = (
        "ТЕКСТ В КАРТИНКЕ", "ПО ЭТОЙ КАРТИНКЕ", "ПРИДУМАЙ", "ОТВЕТЬ",
        "ВЕРХ: ...", "НИЗ: ...", "ПРИМЕРЫ", "ТАК ДЕЛАТЬ",
    )

    def has_cyrillic(s: str) -> bool:
        return any("\u0400" <= ch <= "\u04FF" for ch in s)

    last_error = ""
    for attempt in range(2):
        temperature = 0.7 if attempt == 0 else 0.25
        final_user_prompt = user_prompt
        if attempt == 1:
            final_user_prompt += (
                "\nНапоминание: нужен только русский язык. "
                "Ответ строго из двух строк: ВЕРХ и НИЗ. Без пояснений."
            )
        result = await groq_vision_chat(system_prompt, final_user_prompt, img_base64, temperature)
        content = result.get("content") or ""
        if not content:
            last_error = result.get("error") or "пустой ответ"
            continue
        top, bottom = _extract_meme_lines(content)
        top = normalize_phrase(top)[:200]
        bottom = normalize_phrase(bottom)[:200]
        if any(marker in f"{top} {bottom}" for marker in bad_markers):
            continue
        if not has_cyrillic(top + bottom):
            continue
        if not top or not bottom:
            continue
        if top == bottom:
            continue
        return {"top": top, "bottom": bottom}
    if last_error:
        return {"error": last_error}
    return None


NEURO_SYSTEM_PROMPT = (
    "Ты — Нейрофей, дружелюбный ассистент внутри бота мемофея. "
    "Отвечай на русском языке, по сути. "
    "Без вступлений и пересказа вопроса. Без markdown (**, *, #, `, $) и LaTeX. "
    "Не выдумывай факты и числа: если данных не хватает, коротко скажи, каких именно. "
    "Лучше сказать «не знаю», чем придумать. "
    "Показывай только готовый ответ, без служебных строк и рассуждений. "
    "Если тебя просят построить таблицу, используй только текстовый формат (разделяй пробелами или табами)."
)
NEURO_HISTORIES: OrderedDict[int, list] = OrderedDict()
_NEURO_LOCK = threading.RLock()


def neuro_history_snapshot(chat_id: int) -> list:
    with _NEURO_LOCK:
        hist = NEURO_HISTORIES.get(chat_id, [])
        if chat_id in NEURO_HISTORIES:
            NEURO_HISTORIES.move_to_end(chat_id)
        return [dict(m) for m in hist]


def neuro_append(chat_id: int, role: str, content: str) -> None:
    with _NEURO_LOCK:
        hist = NEURO_HISTORIES.setdefault(chat_id, [])
        hist.append({"role": role, "content": content})
        if len(hist) > MAX_HISTORY_MESSAGES:
            hist[:] = hist[-MAX_HISTORY_MESSAGES:]
        NEURO_HISTORIES.move_to_end(chat_id)
        while len(NEURO_HISTORIES) > MAX_HISTORY_CHATS:
            NEURO_HISTORIES.popitem(last=False)


def neuro_reset_history(chat_id: int) -> None:
    with _NEURO_LOCK:
        NEURO_HISTORIES.pop(chat_id, None)


def clean_response(text: str) -> str:
    if not text:
        return ""
    text = re.sub(r"(?is)<think>.*?</think>", "", text)
    text = re.sub(r"(?is)<think>.*$", "", text)
    text = re.sub(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"(\1)/(\2)", text)
    text = re.sub(r"\\sqrt\s*\{([^{}]*)\}", r"sqrt(\1)", text)
    text = re.sub(r"\\text\s*\{([^{}]*)\}", r"\1", text)
    text = re.sub(r"\\[a-zA-Z]+", " ", text)
    text = re.sub(r"\\\(|\\\)|\\\[|\\\]", " ", text)
    text = text.replace("$$", " ").replace("$", " ")
    text = text.replace("```", " ").replace("`", "")
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text, flags=re.DOTALL)
    text = text.replace("**", "")
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", text)
    # Убрал удаление горизонтальных линий, чтобы не ломать таблицы (|---|---|)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


_META_RE = re.compile(
    r"(?i)(в правилах|мои правила|согласно правилам|системн\w*\s+промпт|промпт|"
    r"инструкци\w*\s+(мне|систем)|tool_call)"
)


def filter_meta(text: str) -> str:
    kept = []
    for line in text.splitlines():
        parts = re.split(r"(?<=[.!?])\s+", line)
        good = [p for p in parts if p.strip() and not _META_RE.search(p)]
        if good:
            kept.append(" ".join(good))
    return "\n".join(kept).strip()


def _groq_stream_worker(payload: dict, queue: asyncio.Queue, loop, stop: threading.Event) -> None:
    def put(item) -> None:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, item)
        except RuntimeError:
            pass

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        **HTTP_HEADERS,
    }
    parts: list[str] = []
    try:
        with SESSION.post(
            GROQ_API_URL, headers=headers, json=payload, stream=True,
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
        ) as resp:
            if resp.status_code != 200:
                try:
                    err = resp.json().get("error", {})
                    msg = err.get("message") if isinstance(err, dict) else str(err)
                except ValueError:
                    msg = resp.text[:200]
                retryable = resp.status_code == 429 or resp.status_code >= 500
                put({"type": "error", "message": f"HTTP {resp.status_code}: {str(msg)[:180]}",
                     "status": resp.status_code, "retryable": retryable})
                return
            for raw_bytes in resp.iter_lines():
                if stop.is_set():
                    break
                if not raw_bytes:
                    continue
                line = raw_bytes.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                if chunk.get("error"):
                    err = chunk["error"]
                    msg = err.get("message") if isinstance(err, dict) else str(err)
                    put({"type": "error", "message": str(msg)[:180], "status": 400, "retryable": False})
                    return
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                piece = delta.get("content") or ""
                if piece:
                    parts.append(piece)
                    put({"type": "delta", "text": piece})
        put({"type": "done", "text": "".join(parts)})
    except requests.exceptions.RequestException as exc:
        put({"type": "error", "message": f"Сеть: {str(exc)[:150]}", "status": 0, "retryable": True})
    except Exception as exc:
        put({"type": "error", "message": str(exc)[:150], "status": 0, "retryable": False})


async def groq_stream_chat(messages: list, temperature: float, max_tokens: int, on_delta=None) -> dict:
    if not GROQ_API_KEY:
        return {"content": "", "error": "Не задан GROQ_API_KEY."}
    payload = {
        "model": QWEN_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_completion_tokens": max_tokens,
        "reasoning_effort": "none",
        "reasoning_format": "hidden",
        "stream": True,
    }
    loop = asyncio.get_running_loop()
    last_error = "Неизвестная ошибка Groq."
    for attempt in range(3):
        queue: asyncio.Queue = asyncio.Queue()
        stop = threading.Event()
        worker = asyncio.create_task(asyncio.to_thread(_groq_stream_worker, dict(payload), queue, loop, stop))
        acc: list[str] = []
        error_item = None
        finished = False
        while True:
            item = await queue.get()
            kind = item.get("type")
            if kind == "delta":
                acc.append(item["text"])
                if on_delta:
                    try:
                        await on_delta("".join(acc))
                    except Exception:
                        pass
            elif kind == "error":
                error_item = item
                break
            elif kind == "done":
                finished = True
                break
        stop.set()
        try:
            await asyncio.wait_for(asyncio.shield(worker), timeout=5)
        except Exception:
            pass
        if finished:
            text = "".join(acc).strip()
            if text:
                return {"content": text, "error": None}
            last_error = "Groq вернул пустой ответ."
            if attempt < 2:
                await asyncio.sleep(1.5)
                continue
            return {"content": "", "error": last_error}
        status = int((error_item or {}).get("status") or 0)
        last_error = str((error_item or {}).get("message") or "сбой стрима")
        low = last_error.lower()
        if status in (401, 403):
            return {"content": "", "error": last_error + " — проверь GROQ_API_KEY."}
        if status == 400:
            if attempt == 0 and any(k in low for k in ("reasoning", "max_completion_tokens", "unsupported", "unknown")):
                payload.pop("reasoning_effort", None)
                payload.pop("reasoning_format", None)
                payload["max_tokens"] = payload.pop("max_completion_tokens", max_tokens)
                continue
            return {"content": "", "error": last_error}
        if (error_item or {}).get("retryable") and attempt < 2:
            await asyncio.sleep(2.0 + attempt * 2)
            continue
        return {"content": "", "error": last_error}
    return {"content": "", "error": last_error}


async def neuro_image_base64(context, message) -> str | None:
    file_id = None
    if message.photo:
        file_id = message.photo[-1].file_id
    elif message.document and (message.document.mime_type or "").startswith("image/"):
        file_id = message.document.file_id
    if not file_id:
        return None
    try:
        file = await context.bot.get_file(file_id)
        raw = bytes(await file.download_as_bytearray())
        if len(raw) > MAX_UPLOAD_BYTES:
            return None

        def shrink() -> str:
            with Image.open(BytesIO(raw)) as src_img:
                img = ImageOps.exif_transpose(src_img)
                img.load()
                img = normalize_image_mode(img)
                img.thumbnail((1024, 1024), RESAMPLE)
                buf = BytesIO()
                img.save(buf, "JPEG", quality=85, optimize=True)
            return base64.b64encode(buf.getvalue()).decode("utf-8")

        return await asyncio.to_thread(shrink)
    except Exception:
        return None


async def neuro_answer(context, chat_id: int, ud: dict, message) -> None:
    if ud.get("neuro_busy"):
        await message.reply_text("⏳ Предыдущий вопрос ещё обрабатывается, подожди.")
        return
    ud["neuro_busy"] = True
    try:
        user_text = (message.text or message.caption or "").strip()[:NEURO_INPUT_LIMIT]
        image_b64 = await neuro_image_base64(context, message)
        if not user_text and not image_b64:
            await message.reply_text("✍️ Пришли текст или фото с вопросом.", reply_markup=NEURO_KB)
            return
        display_text = user_text or "Опиши, что на изображении, и помоги по нему."
        snapshot = neuro_history_snapshot(chat_id)
        if image_b64:
            user_content = [
                {"type": "text", "text": display_text},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
            ]
        else:
            user_content = display_text
        messages = [{"role": "system", "content": NEURO_SYSTEM_PROMPT}] + snapshot + [
            {"role": "user", "content": user_content}
        ]
        status = await message.reply_text("🤖 Нейрофей думает…")
        state = {"last_edit": 0.0, "last_len": 0}

        async def on_delta(text: str) -> None:
            now = time.monotonic()
            shown = clean_response(text)
            if not shown or len(shown) < 40:
                return
            if now - state["last_edit"] < STREAM_EDIT_INTERVAL:
                return
            if len(shown) - state["last_len"] < 20:
                return
            state["last_edit"] = now
            state["last_len"] = len(shown)
            try:
                await status.edit_text(shown[:3900] + " ▌")
            except RetryAfter as exc:
                state["last_edit"] = now + min(float(exc.retry_after), 10.0)
            except TelegramError:
                pass

        async with AI_SEM:
            result = await groq_stream_chat(messages, NEURO_TEMPERATURE, NEURO_MAX_TOKENS, on_delta=on_delta)
        reply = filter_meta(clean_response(result.get("content") or ""))
        
        # ЗАЩИТА ОТ ПЕТЛИ: Если ответ реально пустой — выдаем ошибку.
        # (Убрали проверку len < 50, теперь короткие ответы "Да" или "4" проходят нормально)
        if not reply:
            reason = result.get("error") or "модель не вернула ответ"
            try:
                await status.edit_text(f"❌ Нейрофей не ответил.\nПричина: {reason}\nПопробуй очистить контекст (🧹).")
            except TelegramError:
                pass
            return
            
        neuro_append(chat_id, "user", display_text)
        neuro_append(chat_id, "assistant", reply)
        chunks = [reply[i:i + 3900] for i in range(0, len(reply), 3900)]
        delivered = False
        try:
            await status.edit_text(chunks[0])
            delivered = True
        except BadRequest as exc:
            if "not modified" in str(exc).lower():
                delivered = True
        except TelegramError:
            pass
        if not delivered:
            try:
                await message.reply_text(chunks[0], reply_markup=NEURO_KB)
            except TelegramError:
                pass
        for extra in chunks[1:]:
            try:
                await context.bot.send_message(chat_id, extra)
            except TelegramError:
                pass
    finally:
        ud.pop("neuro_busy", None)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_message or not update.effective_chat:
        return
    chat = update.effective_chat
    is_private = chat.type == "private"
    async with chat_lock(context, chat.id):
        context.user_data.clear()
        await track_user(update.effective_user.id)
        await update.effective_message.reply_text(
            "👋 Привет! Я Memofey v9.4\n"
            "🎭 Шаблоны — случайная картинка из твоей коллекции\n"
            "🖼 Выбрать шаблон — выбор вручную\n"
            "📸 Загрузить — сделать из фото шаблон\n"
            "🎨 Сгенерировать картинку — нарисую по описанию (сохранится только по кнопке)\n"
            "✍️ Добавить фразу — пополнить банк надписей\n"
            "🧠 Нейросеть — ИИ посмотрит картинку и придумает надпись\n"
            "🤖 Нейрофей — умный чат: текст и фото, отвечает потоком\n"
            "🆘 Техподдержка — связь с админом\n"
            "Своя надпись: ВЕРХ | НИЗ. Без «|» текст пойдёт вниз.\n"
            "В группах работают команды /meme, /ai и /ask.",
            reply_markup=main_kb(update.effective_user.id) if is_private else None,
        )


async def cmd_meme(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not message or not chat or not user:
        return
    await track_user(user.id)
    text = " ".join(context.args or []).strip()
    if text:
        top, bottom = parse_caption(text)
    else:
        top = random.choice(get_phrases("top") or ["МЕМОФЕЙ"])
        bottom = random.choice(get_phrases("bottom") or ["А НА МОЁМ РАБОТАЛО"])
    await send_meme(context, chat.id, top, bottom, reply_to=message.message_id)


async def cmd_ai(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not message or not chat or not user:
        return
    await track_user(user.id)
    ud = context.user_data if chat.type == "private" else {}
    await ai_generate(context, chat.id, ud, message)


async def cmd_ask(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not message or not chat or not user:
        return
    await track_user(user.id)
    question = " ".join(context.args or []).strip()
    if not question and not message.photo:
        await message.reply_text("Использование: /ask твой вопрос")
        return
    ud = context.user_data if chat.type == "private" else {}
    if question:
        class _Q:
            pass
        proxy = _Q()
        proxy.text = question
        proxy.caption = None
        proxy.photo = None
        proxy.document = None
        proxy.message_id = message.message_id
        proxy.reply_text = message.reply_text
        await neuro_answer(context, chat.id, ud, proxy)
    else:
        await neuro_answer(context, chat.id, ud, message)


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat:
        return
    neuro_reset_history(chat.id)
    await message.reply_text("🧹 Контекст Нейрофея очищен.")


async def _process_upload_batch(context, chat_id: int, user_id: int, messages: list) -> None:
    """Фоновая обработка пачки фото (от 1 до 20)."""
    try:
        status = await context.bot.send_message(chat_id, f"⏳ Обрабатываю {len(messages)} фото…")
    except Exception as e:
        print("Status error:", e)
        status = None

    saved = 0
    for msg in messages:
        try:
            file_id = msg.photo[-1].file_id if msg.photo else msg.document.file_id
            file = await context.bot.get_file(file_id)
            raw = bytes(await file.download_as_bytearray())
            if len(raw) > MAX_UPLOAD_BYTES:
                continue
            path = await asyncio.to_thread(save_upload_sync, raw, user_id)
            await asyncio.to_thread(ensure_preview, path)
            saved += 1
        except Exception as e:
            print("Upload item error:", e)
            continue

    # Принудительно сбрасываем ожидание загрузки только когда всё закончили
    context.user_data["flow"] = None

    if status:
        try:
            if saved > 0:
                await status.edit_text(
                    f"✅ Сохранено шаблонов: {saved}.\nДоступны в «🎭 Шаблоны» и «🖼 Выбрать шаблон».",
                    reply_markup=main_kb(user_id)
                )
            else:
                await status.edit_text("❌ Не удалось сохранить ни одного фото.", reply_markup=main_kb(user_id))
        except Exception as e:
            print("Edit status error:", e)
            try:
                await context.bot.send_message(chat_id, f"✅ Сохранено шаблонов: {saved}.", reply_markup=main_kb(user_id))
            except:
                pass


async def ai_generate(context, chat_id: int, ud, message) -> None:
    path = ud.get("chosen_template")
    if not path or not os.path.exists(path):
        files = await asyncio.to_thread(list_templates)
        if not files:
            await message.reply_text("❌ Нет шаблонов. Нажми «📸 Загрузить».", reply_markup=CAPTION_KB)
            return
        path = random.choice(files)
    status = await message.reply_text("🤖 Нейросеть смотрит на картинку и придумывает надпись…")
    result = await generate_ai_caption(path)
    if not result or result.get("error"):
        reason = (result or {}).get("error") or "модель не вернула подходящий ответ"
        try:
            await status.edit_text(
                "❌ Нейросеть не смогла придумать надпись.\n"
                f"Причина: {reason}\n"
                f"Модель: {QWEN_MODEL}"
            )
        except TelegramError:
            pass
        return
    try:
        await status.delete()
    except TelegramError:
        pass
    meme_id = uuid.uuid4().hex
    await send_meme(
        context, chat_id, result["top"], result["bottom"], path,
        message.message_id, ai_generated=True, meme_id=meme_id,
    )


async def generate_picture(context, chat_id: int, ud, message, prompt: str, _busy_held: bool = False) -> None:
    if not _busy_held:
        if ud.get("gen_busy"):
            await message.reply_text("⏳ Предыдущая картинка ещё рисуется, подожди.")
            return
        ud["gen_busy"] = True
    try:
        status = await message.reply_text(
            "🎨 Рисую картинку…\n"
            "Сначала пробую быстрый API, при сбое — бесплатный режим (медленнее, до пары минут)."
        )
        result = await pollinations_generate(prompt)
        if not result.get("data"):
            try:
                await status.edit_text(
                    f"❌ Не удалось сгенерировать картинку.\nПричина: {result.get('error')}",
                    reply_markup=main_kb(message.from_user.id if getattr(message, "from_user", None) else chat_id),
                )
            except TelegramError:
                pass
            return
        gen_id = await asyncio.to_thread(gen_ram_store, result["data"], prompt)
        try:
            await status.delete()
        except TelegramError:
            pass
        buf = BytesIO(result["data"])
        buf.name = "generated.jpg"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("➕ Добавить в шаблоны", callback_data=f"genadd:{gen_id}")],
            [
                InlineKeyboardButton("🔁 Ещё вариант", callback_data=f"genagain:{gen_id}"),
                InlineKeyboardButton("❌ Удалить", callback_data=f"gendel:{gen_id}"),
            ],
        ])
        try:
            await context.bot.send_photo(
                chat_id, photo=buf,
                caption=f"🎨 {prompt[:900]}\nКартинка НЕ сохранена. Добавить в шаблоны?",
                reply_markup=kb, reply_to_message_id=getattr(message, "message_id", None),
            )
        except TelegramError:
            await message.reply_text("❌ Telegram отклонил изображение.")
        finally:
            buf.close()
    finally:
        ud.pop("gen_busy", None)


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not message or not user or not chat:
        return
    if chat.type not in ("private", "group", "supergroup"):
        return
    is_private = chat.type == "private"
    async with chat_lock(context, chat.id):
        ud = context.user_data
        flow = ud.get("flow")

        # Ответы админа в поддержку
        if is_admin(user.id) and message.reply_to_message:
            target = ADMIN_REPLY_MAP.get(message.reply_to_message.message_id)
            if target:
                await answer_support(context, message, target)
                return

        # Обработка фото
        if message.photo or (message.document and (message.document.mime_type or "").startswith("image/")):
            if flow == "wait_upload":
                await track_user(user.id)
                user_id = user.id
                
                if user_id not in UPLOAD_BUFFERS:
                    UPLOAD_BUFFERS[user_id] = []
                UPLOAD_BUFFERS[user_id].append(message)
                
                if user_id in UPLOAD_TIMERS:
                    UPLOAD_TIMERS[user_id].cancel()
                    
                async def process_later():
                    await asyncio.sleep(1.5)
                    msgs = UPLOAD_BUFFERS.pop(user_id, [])
                    UPLOAD_TIMERS.pop(user_id, None)
                    if msgs:
                        await _process_upload_batch(context, chat.id, user_id, msgs)
                        
                UPLOAD_TIMERS[user_id] = asyncio.create_task(process_later())
                return
            elif flow == "neuro":
                await track_user(user.id)
                await neuro_answer(context, chat.id, ud, message)
            return

        text = (message.text or "").strip()
        if not text:
            if flow == "wait_upload":
                await message.reply_text("📸 Пришли именно фото.", reply_markup=UPLOAD_KB)
            return

        if not is_private and flow is None and text not in GROUP_ALLOWED_TEXTS:
            return
        
        await track_user(user.id)

        # Кнопки, которые всегда имеют приоритет над любым flow
        if text in EXIT_BUTTONS:
            ud.clear()
            await message.reply_text("🏠 Главное меню:", reply_markup=main_kb(user.id))
            return
            
        if text == "🛠 Админка" and is_admin(user.id):
            ud["flow"] = "admin"
            await message.reply_text("🛠 Админ-панель:", reply_markup=ADMIN_KB)
            return
            
        if text == "📸 Загрузить":
            ud["flow"] = "wait_upload"
            await message.reply_text(
                "📸 Пришли фото (можно сразу альбом до 20 штук) — они станут шаблонами.\n"
                "Отмена: «◀️ Назад».", reply_markup=UPLOAD_KB,
            )
            return

        # Обработка состояний (flow)
        if flow == "wait_upload":
            await message.reply_text("📸 Пришли именно фото.", reply_markup=UPLOAD_KB)
            return
        if flow == "support":
            await forward_to_admin(context, message, user)
            return
        if flow == "neuro":
            if text == "🧹 Очистить контекст":
                neuro_reset_history(chat.id)
                await message.reply_text("🧹 Контекст очищен. Задавай новый вопрос.", reply_markup=NEURO_KB)
                return
            await neuro_answer(context, chat.id, ud, message)
            return
        if flow == "wait_gen_prompt":
            if len(text) > GEN_PROMPT_MAX_LEN:
                await message.reply_text(
                    f"⚠️ Слишком длинное описание. Максимум {GEN_PROMPT_MAX_LEN} символов.",
                    reply_markup=GEN_KB,
                )
                return
            if ud.get("gen_busy"):
                await message.reply_text("⏳ Подожди, предыдущая картинка ещё рисуется.", reply_markup=GEN_KB)
                return
            ud["gen_busy"] = True
            ud["last_gen_prompt"] = text
            ud["flow"] = None
            spawn_background(
                context,
                generate_picture(context, chat.id, ud, message, text, _busy_held=True),
            )
            return
        if flow in {"wait_top", "wait_bottom"}:
            if text in {"⬆️ Добавить верхнюю", "⬇️ Добавить нижнюю"}:
                await message.reply_text("Пришли текст фразы.", reply_markup=PHRASE_KB)
                return
            kind = "top" if flow == "wait_top" else "bottom"
            ok, phrase = await asyncio.to_thread(add_phrase_sync, kind, text)
            await message.reply_text(
                f"✅ Добавлено: «{phrase}»" if ok else "⚠️ Такая фраза уже есть или пуста.",
                reply_markup=PHRASE_KB,
            )
            ud["flow"] = "phrase_menu"
            return
        if flow == "wait_broadcast":
            if not is_admin(user.id):
                ud.clear()
                return
            if len(text) > BROADCAST_MAX_LEN:
                await message.reply_text(f"⚠️ Слишком длинный текст. Максимум {BROADCAST_MAX_LEN} символов.")
                return
            ud["pending"] = {"type": "broadcast", "text": text}
            ud["flow"] = "admin"
            await message.reply_text("📢 Подтверди рассылку:\n" + text[:1500], reply_markup=CONFIRM_KB)
            return
        if flow == "wait_text":
            top, bottom = parse_caption(text)
            await send_meme(context, chat.id, top, bottom, ud.get("chosen_template"), message.message_id)
            ud["flow"] = "caption"
            return

        # Обычные кнопки меню
        if text == "🎲 Случайная надпись":
            await random_meme(context, chat.id, ud.get("chosen_template"))
            return
        if text == "✍️ Своя надпись":
            ud["flow"] = "wait_text"
            await message.reply_text(
                "✍️ Пришли надпись.\nФормат: ВЕРХ | НИЗ\nБез «|» — текст будет снизу.\nОтмена: «◀️ Назад».",
                reply_markup=CAPTION_KB,
            )
            return
        if text == "🧠 Нейросеть":
            await ai_generate(context, chat.id, ud, message)
            return
        if text == "🎭 Шаблоны":
            ud["flow"] = "caption"
            ud.pop("chosen_template", None)
            await message.reply_text("🎲 Какую надпись поставить?\n" + CAPTION_HELP, reply_markup=CAPTION_KB)
            return
        if text == "🖼 Выбрать шаблон":
            ud["flow"] = "pick"
            await show_template_page(context, chat.id, "pick", 0)
            return
        if text == "🎨 Сгенерировать картинку":
            ud["flow"] = "wait_gen_prompt"
            await message.reply_text(
                "🎨 Опиши, что нарисовать.\n"
                "Например: «рыжий кот за офисным столом с ноутбуком, смешное фото».\n"
                "Можно писать по-русски или по-английски.\n"
                "Картинка НЕ сохранится, пока не нажмёшь «Добавить в шаблоны».\n"
                "Отмена: «◀️ Назад».",
                reply_markup=GEN_KB,
            )
            return
        if text == "🤖 Нейрофей":
            ud["flow"] = "neuro"
            await message.reply_text(
                f"🤖 Нейрофей на связи ({QWEN_MODEL}).\n"
                "Пиши вопрос или пришли фото — отвечаю потоком, по мере генерации.\n"
                "🧹 Очистить контекст — начать разговор заново.\n"
                "Выход: «◀️ Выйти из Нейрофея».",
                reply_markup=NEURO_KB,
            )
            return
        if text == "🆘 Техподдержка":
            ud["flow"] = "support"
            try:
                await context.bot.send_message(ADMIN_ID, f"🆘 {user.full_name} (id: {user.id}) открыл обращение.")
            except TelegramError:
                pass
            await message.reply_text("🛠 Режим поддержки. Пиши вопрос — он уйдёт админу.", reply_markup=SUPPORT_KB)
            return
        if text == "✍️ Добавить фразу":
            ud["flow"] = "phrase_menu"
            await message.reply_text("✍️ Что добавляем?", reply_markup=PHRASE_KB)
            return
        if text == "⬆️ Добавить верхнюю":
            ud["flow"] = "wait_top"
            await message.reply_text("⬆️ Пришли ВЕРХНЮЮ фразу:", reply_markup=PHRASE_KB)
            return
        if text == "⬇️ Добавить нижнюю":
            ud["flow"] = "wait_bottom"
            await message.reply_text("⬇️ Пришли НИЖНЮЮ фразу:", reply_markup=PHRASE_KB)
            return

        # Проверка на админа перед админскими кнопками
        if not is_admin(user.id):
            if is_private:
                await message.reply_text("ℹ️ Используй кнопки меню или /start.", reply_markup=main_kb(user.id))
            return
            
        if text == "🗑 Удалить шаблон":
            ud["flow"] = "admin_delete"
            await show_template_page(context, chat.id, "del", 0)
            return
        if text == "🗑 Очистить всё":
            ud["pending"] = {"type": "clear"}
            await message.reply_text("⚠️ Удалить ВСЕ шаблоны и превью? Это необратимо.", reply_markup=CONFIRM_KB)
            return
        if text == "🗑 Удалить фразу":
            ud["flow"] = "phrase_admin"
            await send_phrase_menu(context, chat.id)
            return
        if text == "📊 Статистика":
            await message.reply_text(
                "📊 Статистика\n"
                f"🖼 Шаблонов: {len(await asyncio.to_thread(list_templates))}\n"
                f"⬆️ Верхних фраз: {len(get_phrases('top'))}\n"
                f"⬇️ Нижних фраз: {len(get_phrases('bottom'))}\n"
                f"👥 Пользователей: {len(await asyncio.to_thread(users_snapshot))}",
                reply_markup=ADMIN_KB,
            )
            return
        if text == "📢 Рассылка":
            ud["flow"] = "wait_broadcast"
            await message.reply_text(
                f"📢 Пришли текст рассылки (до {BROADCAST_MAX_LEN} символов).", reply_markup=ADMIN_KB
            )
            return
        if is_private:
            await message.reply_text("ℹ️ Используй кнопки меню или /start.", reply_markup=main_kb(user.id))


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data or not q.message:
        return
    chat_id = q.message.chat.id
    user_id = q.from_user.id if q.from_user else 0
    if q.message.chat.type not in ("private", "group", "supergroup"):
        await q.answer()
        return
    data = q.data
    parts = data.split(":")
    cmd = parts[0]
    ud = context.user_data

    if cmd == "ai_rate" and len(parts) == 3:
        rating, meme_id = parts[1], parts[2]
        ai_data = context.bot_data.get("ai_memories", {}).pop(meme_id, None)
        if not ai_data:
            await q.answer("Этот мем уже оценён.")
            return
        memory = await asyncio.to_thread(load_ai_memory)
        key = "likes" if rating == "like" else "dislikes"
        memory.setdefault(key, []).append({"top": ai_data["top"], "bottom": ai_data["bottom"]})
        await asyncio.to_thread(save_ai_memory, memory)
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except TelegramError:
            pass
        await q.answer("🧠 Нейросеть запомнила твою оценку!")
        return

    if cmd in {"genadd", "gendel", "genagain"} and len(parts) == 2:
        gen_id = parts[1]
        item = await asyncio.to_thread(gen_ram_get, gen_id)
        if not item:
            await q.answer("Картинка устарела (живёт только в памяти), сгенерируй заново.", show_alert=True)
            return
        if cmd == "genadd":
            item = await asyncio.to_thread(gen_ram_pop, gen_id)
            if not item:
                await q.answer("Картинка уже обработана.", show_alert=True)
                return
            try:
                await asyncio.to_thread(save_bytes_to_templates, item["data"])
            except Exception:
                await q.answer("Не удалось сохранить файл. Попробуй ещё раз.", show_alert=True)
                return
            try:
                await q.edit_message_reply_markup(reply_markup=None)
            except TelegramError:
                pass
            await q.answer("✅ Добавлено в шаблоны!")
            await context.bot.send_message(
                chat_id,
                "✅ Картинка сохранена в шаблоны. Доступна в «🎭 Шаблоны» и «🖼 Выбрать шаблон».",
                reply_markup=main_kb(user_id),
            )
            return
        if cmd == "gendel":
            await asyncio.to_thread(gen_ram_pop, gen_id)
            try:
                await q.edit_message_reply_markup(reply_markup=None)
            except TelegramError:
                pass
            await q.answer("🗑 Картинка удалена из памяти, ничего не сохранено.")
            return
        if cmd == "genagain":
            prompt = item.get("prompt") or ud.get("last_gen_prompt") or ""
            if not prompt:
                await q.answer("Описание не найдено, отправь его заново.", show_alert=True)
                return
            if ud.get("gen_busy"):
                await q.answer("⏳ Уже рисую, подожди.", show_alert=True)
                return
            ud["last_gen_prompt"] = prompt
            ud["gen_busy"] = True
            await q.answer("🔁 Рисую новый вариант…")
            spawn_background(
                context,
                generate_picture(context, chat_id, ud, q.message, prompt, _busy_held=True),
            )
            return

    if cmd == "noop":
        await q.answer()
        return

    admin_cmds = {"del", "delnav", "delcancel", "ph", "phnav", "phdel", "phmenu", "clearall"}
    if cmd in admin_cmds and not is_admin(user_id):
        await q.answer("Нет доступа.", show_alert=True)
        return
    await q.answer()

    async with chat_lock(context, chat_id):
        try:
            if cmd in {"pick", "del"} and len(parts) == 3:
                mode = "pick" if cmd == "pick" else "del"
                page, offset = int(parts[1]), int(parts[2])
                files = await asyncio.to_thread(list_templates)
                index = page * PAGE_SIZE + offset
                if index >= len(files) or not os.path.exists(files[index]):
                    await finish_callback(q, context, "⚠️ Шаблон уже удалён. Открой список заново.")
                    return
                path = files[index]
                if mode == "pick":
                    ud["chosen_template"] = path
                    ud["flow"] = "caption"
                    await safe_delete(context, chat_id, q.message.message_id)
                    await context.bot.send_message(
                        chat_id,
                        f"✅ Выбран шаблон №{index + 1}. Какую надпись поставить?\n" + CAPTION_HELP,
                        reply_markup=CAPTION_KB,
                    )
                else:
                    ud["pending"] = {"type": "template", "path": path, "number": index + 1}
                    await finish_callback(q, context, f"🗑 Удалить шаблон №{index + 1}?", CONFIRM_KB)
                return
            if cmd in {"picknav", "delnav"} and len(parts) == 2:
                mode = "pick" if cmd == "picknav" else "del"
                await show_template_page(context, chat_id, mode, int(parts[1]), q.message.message_id)
                return
            if cmd in {"pickcancel", "delcancel"}:
                ud.pop("chosen_template", None)
                ud["flow"] = None
                await safe_delete(context, chat_id, q.message.message_id)
                await go_home(context, chat_id, user_id)
                return
            if cmd == "phmenu":
                await safe_delete(context, chat_id, q.message.message_id)
                await send_phrase_menu(context, chat_id)
                return
            if cmd == "ph" and len(parts) == 3:
                kind = parts[1] if parts[1] in {"top", "bottom"} else "top"
                text, kb = phrase_page_view(kind, int(parts[2]))
                await finish_callback(q, context, text, kb)
                return
            if cmd == "phnav" and len(parts) == 3:
                text, kb = phrase_page_view(parts[1], int(parts[2]))
                await finish_callback(q, context, text, kb)
                return
            if cmd == "phdel" and len(parts) == 3:
                kind = parts[1]
                index = int(parts[2])
                phrases = get_phrases(kind)
                if index < 0 or index >= len(phrases):
                    await finish_callback(q, context, "⚠️ Фраза уже изменена.")
                    return
                phrase = phrases[index]
                ud["pending"] = {"type": "phrase", "kind": kind, "phrase": phrase}
                await finish_callback(q, context, f"🗑 Удалить фразу?\n«{phrase}»", CONFIRM_KB)
                return
            if cmd == "clearall":
                ud["pending"] = {"type": "clear"}
                await finish_callback(q, context, "⚠️ Удалить все шаблоны?", CONFIRM_KB)
                return
            if cmd == "cancelconfirm":
                ud.pop("pending", None)
                await finish_callback(q, context, "❌ Отменено.")
                return
            if cmd == "confirm":
                pending = ud.pop("pending", None)
                if not pending:
                    await finish_callback(q, context, "⚠️ Нет действия для подтверждения.")
                    return
                kind_action = pending.get("type")
                if kind_action == "phrase":
                    ok = await asyncio.to_thread(delete_phrase_sync, pending["kind"], pending["phrase"])
                    text, kb = phrase_page_view(pending["kind"], 0)
                    await finish_callback(
                        q, context,
                        ("✅ Удалено.\n" if ok else "⚠️ Фраза уже удалена.\n") + text, kb,
                    )
                elif kind_action == "template":
                    await asyncio.to_thread(delete_template_file, pending["path"])
                    await finish_callback(
                        q, context,
                        f"🗑 Шаблон №{pending['number']} удалён.\n"
                        f"Осталось: {len(await asyncio.to_thread(list_templates))}",
                    )
                elif kind_action == "clear":
                    count = await asyncio.to_thread(clear_all_templates)
                    await finish_callback(q, context, f"🗑 Удалено шаблонов: {count}.")
                elif kind_action == "broadcast":
                    spawn_background(context, broadcast_worker(context, chat_id, pending["text"]))
                    await finish_callback(q, context, "📢 Рассылка запущена в фоне.")
                else:
                    await finish_callback(q, context, "⚠️ Неизвестное действие.")
                return
            if cmd == "home":
                ud.clear()
                await safe_delete(context, chat_id, q.message.message_id)
                await go_home(context, chat_id, user_id)
                return
        except (ValueError, IndexError, KeyError):
            await finish_callback(q, context, "⚠️ Некорректная кнопка. Открой меню заново.")
        except Exception:
            await finish_callback(q, context, "❌ Внутренняя ошибка. Попробуй /start.")


async def memo_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text("❌ Произошла внутренняя ошибка. Попробуй /start.")
        except TelegramError:
            pass


def remove_old_logs() -> None:
    for name in ("bot.log", "bot.log.1", "bot.log.2", "bot.log.3", "bot.log.4", "bot.log.5"):
        try:
            path = os.path.join(DATA_DIR, name)
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


def prepare_environment() -> None:
    setup_dirs()
    remove_old_logs()


async def warmup_caches() -> None:
    try:
        files = await asyncio.to_thread(list_templates)
    except Exception:
        return
    for kind in ("top", "bottom"):
        try:
            await asyncio.to_thread(get_phrases, kind)
        except Exception:
            pass
    for path in files[:24]:
        try:
            await asyncio.to_thread(_image_base64, path)
        except Exception:
            continue


async def health_handler(request):
    from aiohttp import web
    return web.Response(
        text="OK", content_type="text/plain",
        headers={"Cache-Control": "no-store", "Connection": "keep-alive"},
    )


async def start_health_server() -> None:
    port_env = os.getenv("PORT", "10000").strip()
    try:
        port = int(port_env)
    except ValueError:
        return
    from aiohttp import web
    app = web.Application()
    
    app.router.add_get("/", health_handler)
    app.router.add_get("/health", health_handler)
    app.router.add_get("/ping", health_handler)
    app.router.add_route("*", "/{tail:.*}", health_handler)
    
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=1.0)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=port, reuse_address=True)
    await site.start()
    print(f"✅ Health на :{port} (/health, /ping) — для UptimeRobot", flush=True)


def build_memo_app() -> Application:
    app = (
        Application.builder()
        .token(MEMO_TOKEN)
        .concurrent_updates(32)
        .read_timeout(20)
        .write_timeout(20)
        .connect_timeout(10)
        .pool_timeout(10)
        .build()
    )
    app.add_handler(CommandHandler(["start", "help"], start))
    app.add_handler(CommandHandler("meme", cmd_meme))
    app.add_handler(CommandHandler("ai", cmd_ai))
    app.add_handler(CommandHandler("ask", cmd_ask))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(~filters.COMMAND, on_message))
    app.add_error_handler(memo_error_handler)
    return app


async def run_all() -> None:
    await asyncio.to_thread(prepare_environment)
    
    print("⏳ Открываю порт для Render...", flush=True)
    await start_health_server()
    print("✅ Порт открыт! (Render больше не будет ругаться)", flush=True)
    
    await warmup_caches()
    
    global MEMO_TOKEN
    if not MEMO_TOKEN or len(MEMO_TOKEN) < 20:
        print("❌ КРИТИЧЕСКАЯ ОШИБКА: токен не задан или слишком короткий!", flush=True)
        print("👉 Проверь переменную BOT_TOKEN в Render (Settings -> Environment Variables).", flush=True)
        print("⚠️ Сервер работает, но бот не отвечает. Исправь токен и сделай редеплой.", flush=True)
        await asyncio.Event().wait()
        return
        
    apps = [build_memo_app()]
    initialized: list[Application] = []
    try:
        for app in apps:
            await app.initialize()
            initialized.append(app)
        await apps[0].bot.set_my_commands([
            BotCommand("start", "Запустить бота"),
            BotCommand("help", "Справка по боту"),
            BotCommand("meme", "Мем: /meme или /meme ВЕРХ | НИЗ"),
            BotCommand("ai", "Нейро-мем по случайному шаблону"),
            BotCommand("ask", "Нейрофей: /ask твой вопрос"),
            BotCommand("reset", "Очистить контекст Нейрофея"),
        ])
        for app in apps:
            await app.start()
            await app.updater.start_polling(
                drop_pending_updates=True,
                allowed_updates=Update.ALL_TYPES,
            )
        print(
            f"✅ Мемофей v9.4 запущен. Модель: {QWEN_MODEL}. "
            f"AI_CONCURRENCY={AI_CONCURRENCY}. Остановка — Ctrl+C.",
            flush=True
        )
        await asyncio.Event().wait()
    finally:
        for app in reversed(initialized):
            try:
                if app.updater and app.updater.running:
                    await app.updater.stop()
            except Exception:
                pass
            try:
                if app.running:
                    await app.stop()
            except Exception:
                pass
            try:
                await app.shutdown()
            except Exception:
                pass
        SESSION.close()


def main() -> None:
    global MEMO_TOKEN

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)

    raw_bot = os.getenv("BOT_TOKEN")
    raw_memo = os.getenv("MEMO_TOKEN")
    
    token = ""
    src = "default-in-code"

    if raw_bot is not None:
        token = raw_bot.strip().strip('"\'')
        src = "env BOT_TOKEN"
    elif raw_memo is not None:
        token = raw_memo.strip().strip('"\'')
        src = "env MEMO_TOKEN"
    elif MEMO_TOKEN:
        token = MEMO_TOKEN.strip().strip('"\'')
        src = "default-in-code"

    print("=" * 60, flush=True)
    print(f"🔑 Источник токена: {src}", flush=True)
    print(f"🔑 Длина токена: {len(token)}", flush=True)
    if token:
        print(f"🔑 Превью токена: {token[:6]}…{token[-4:]}", flush=True)
    print("=" * 60, flush=True)

    MEMO_TOKEN = token

    while True:
        try:
            asyncio.run(run_all())
            return
        except (KeyboardInterrupt, SystemExit):
            return
        except Exception as exc:
            print(f"⚠️ Сбой процесса: {str(exc)[:200]}. Перезапуск через 10 секунд…", flush=True)
            try:
                time.sleep(10)
            except KeyboardInterrupt:
                return


if __name__ == "__main__":
    main()
