#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Memofey v10.12: text-only presentations and documents without images."""
from __future__ import annotations
import asyncio
import base64
import csv as csv_mod
import io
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
import zipfile
from collections import OrderedDict
from functools import lru_cache
from io import BytesIO
from urllib.parse import quote
import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps
try:
    import pillow_heif
    pillow_heif.register_heif_opener()
    HEIC_SUPPORTED = True
except Exception:
    HEIC_SUPPORTED = False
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
DATA_DIR = os.getenv("MEMOFEY_DIR", BASE_DIR).strip() or BASE_DIR
CONTEXT_DIR = os.path.join(DATA_DIR, "neuro_context")
USER_TEMPLATES_DIR = os.path.join(DATA_DIR, "user_templates")
PREVIEW_DIR = os.path.join(USER_TEMPLATES_DIR, ".previews")
PHRASES_FILE = os.path.join(DATA_DIR, "custom_phrases.json")
USERS_FILE = os.path.join(DATA_DIR, "users.json")
ADMINS_FILE = os.path.join(DATA_DIR, "admins.json")
USAGE_FILE = os.path.join(DATA_DIR, "usage_stats.json")
USER_USAGE_FILE = os.path.join(DATA_DIR, "usage_by_user.json")
USER_SETTINGS_FILE = os.path.join(DATA_DIR, "user_settings.json")
MEMO_TOKEN = os.getenv("BOT_TOKEN", "").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
APILSIN_API_KEY = os.getenv("APILSIN_API_KEY", "").strip()
SUPER_ADMIN_ID = 5877375975
def _parse_super_admin() -> int:
    raw = os.getenv("SUPER_ADMIN_ID") or os.getenv("ADMIN_ID") or str(SUPER_ADMIN_ID)
    try:
        return int(str(raw).strip())
    except ValueError:
        return SUPER_ADMIN_ID
SUPER_ADMIN = _parse_super_admin()
GROQ_API_URL = os.getenv("GROQ_API_URL", "https://api.groq.com/openai/v1/chat/completions")
APILSIN_API_URL = os.getenv("APILSIN_API_URL", "https://apils.in/v1/chat/completions")
QWEN_MODEL = os.getenv("QWEN_MODEL", "qwen/qwen3.8-27b").strip()
MODEL_REGISTRY: "OrderedDict[str, dict]" = OrderedDict([
    ("groq", {"label": "Groq · Qwen 3.8 27B", "provider": "groq", "model": QWEN_MODEL}),
    ("qmax", {"label": "Apilsin · Qwen 3.8 Max", "provider": "apilsin", "model": "qwen3.8-max"}),
    ("dsf", {"label": "Apilsin · DeepSeek 4.1 Flash", "provider": "apilsin", "model": "deepseek-v4.1-flash-1017"}),
])
DEFAULT_PRICES_RUB = {
    "qwen3.8-max": (3.73, 4.98),
    "deepseek-v4.1-flash-1017": (1.49, 5.80),
    f"groq:{QWEN_MODEL}": (0.0, 0.0),
}
try:
    _price_override = json.loads(os.getenv("NEURO_PRICES_JSON", "") or "{}")
    if isinstance(_price_override, dict):
        for _k, _v in _price_override.items():
            if isinstance(_v, (list, tuple)) and len(_v) == 2:
                DEFAULT_PRICES_RUB[str(_k)] = (float(_v[0]), float(_v[1]))
except Exception:
    pass
NEURO_MAX_TOKENS = int(os.getenv("NEURO_MAX_TOKENS", "4096"))
AGENT_MAX_TOKENS = int(os.getenv("AGENT_MAX_TOKENS", "16384"))
NEURO_INPUT_LIMIT = 4000
MAX_HISTORY_MESSAGES = int(os.getenv("MAX_HISTORY_MESSAGES", "40"))
AI_CONCURRENCY = int(os.getenv("AI_CONCURRENCY", "4"))
STREAM_EDIT_INTERVAL = float(os.getenv("STREAM_EDIT_INTERVAL", "0.9"))
CONNECT_TIMEOUT = 15
READ_TIMEOUT = int(os.getenv("AI_REQUEST_TIMEOUT", "180"))
AI_MAX_TOKENS = int(os.getenv("AI_MAX_TOKENS", "400"))
CODE_FILE_EXTS = {
    ".py", ".pyw", ".html", ".htm", ".css", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".json", ".txt", ".md", ".xml", ".yml", ".yaml", ".csv", ".ini", ".cfg", ".conf", ".toml",
    ".sql", ".sh", ".bat", ".cmd", ".ps1", ".c", ".h", ".cpp", ".hpp", ".cs", ".java", ".kt",
    ".go", ".rs", ".php", ".rb", ".swift", ".lua", ".pl", ".r", ".env", ".log", ".srt", ".vtt",
}
CODE_FILE_MAX_BYTES = int(os.getenv("CODE_FILE_MAX_BYTES", str(512 * 1024)))
CODE_TEXT_LIMIT = int(os.getenv("CODE_TEXT_LIMIT", "24000"))
IMAGE_DOC_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".heic", ".heif"}
NEURO_IMAGE_MAX = int(os.getenv("NEURO_IMAGE_MAX", "8"))
NEURO_VISION_SIDE = int(os.getenv("NEURO_VISION_SIDE", "1280"))
CTX_STORE_SIDE = int(os.getenv("CTX_STORE_SIDE", "2560"))
DOC_IMAGE_SIDE = int(os.getenv("DOC_IMAGE_SIDE", "2200"))
PPTX_IMAGE_SIDE = int(os.getenv("PPTX_IMAGE_SIDE", "0"))
IMG_ALBUM_DELAY = float(os.getenv("IMG_ALBUM_DELAY", "1.6"))
DOC_MAX_PAGES = int(os.getenv("DOC_MAX_PAGES", "80"))
PDF_DPI = float(os.getenv("PDF_DPI", "150"))
PDF_JPEG_QUALITY = int(os.getenv("PDF_JPEG_QUALITY", "88"))
STORE_JPEG_QUALITY = int(os.getenv("STORE_JPEG_QUALITY", "90"))
PPTX_JPEG_QUALITY = int(os.getenv("PPTX_JPEG_QUALITY", "95"))
DOC_TEXT_FONT_SIZE = int(os.getenv("DOC_TEXT_FONT_SIZE", "30"))
TELEGRAM_FILE_LIMIT = 49 * 1024 * 1024
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
LAST_DOC_KEEP_BYTES = int(os.getenv("LAST_DOC_KEEP_BYTES", str(12 * 1024 * 1024)))
SLIDE_ACCENT = os.getenv("SLIDE_ACCENT", "1F4E79").strip() or "1F4E79"
SLIDE_BG = os.getenv("SLIDE_BG", "FFFFFF").strip() or "FFFFFF"
SLIDE_TEXT = os.getenv("SLIDE_TEXT", "222222").strip() or "222222"
SLIDE_MAX_BULLETS = int(os.getenv("SLIDE_MAX_BULLETS", "9"))
SLIDE_DEFAULT_COUNT = int(os.getenv("SLIDE_DEFAULT_COUNT", "8"))
POLLINATIONS_IMAGE_URL = os.getenv("POLLINATIONS_IMAGE_URL", "https://image.pollinations.ai/prompt/").rstrip("/") + "/"
POLLINATIONS_API_KEY = os.getenv("POLLINATIONS_API_KEY", "").strip()
GEN_WIDTH = int(os.getenv("GEN_WIDTH", "1280"))
GEN_HEIGHT = int(os.getenv("GEN_HEIGHT", "720"))
GEN_READ_TIMEOUT = int(os.getenv("GEN_READ_TIMEOUT", "180"))
GEN_MIN_INTERVAL = float(os.getenv("GEN_MIN_INTERVAL", "46"))
GEN_MIN_INTERVAL_AUTH = float(os.getenv("GEN_MIN_INTERVAL_AUTH", "6"))
GEN_MODELS = [m.strip() for m in os.getenv("GEN_MODELS", "flux,turbo").split(",") if m.strip()]
GEN_PROMPT_MAX_LEN = 600
GEN_RAM_TTL = float(os.getenv("GEN_RAM_TTL", "3600"))
GEN_RAM_CAP = int(os.getenv("GEN_RAM_CAP", "100"))
JPEG_QUALITY = 88
PREVIEW_QUALITY = 72
PREVIEW_SIZE = 512
MAX_MEME_SIZE = 1600
BROADCAST_CONCURRENCY = 8
BROADCAST_CHUNK_SIZE = 30
BROADCAST_MAX_LEN = 3500
PAGE_SIZE = 10
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_API_KEY = os.getenv("SUPABASE_API_KEY", "").strip()
SUPABASE_BUCKET = os.getenv("SUPABASE_BUCKET", "memofey").strip() or "memofey"
SUPABASE_ENABLED = bool(SUPABASE_URL and SUPABASE_API_KEY)
SUPABASE_AUTO_UPLOAD = os.getenv("SUPABASE_AUTO_UPLOAD", "1").strip() not in ("0", "false", "no")
SUPABASE_RESTORE = os.getenv("SUPABASE_RESTORE", "1").strip() not in ("0", "false", "no")
SUPABASE_PUBLIC = os.getenv("SUPABASE_PUBLIC", "1").strip() not in ("0", "false", "no")
SUPABASE_MAX_BYTES = int(os.getenv("SUPABASE_MAX_BYTES", str(45 * 1024 * 1024)))
STATE_SYNC = os.getenv("STATE_SYNC", "1").strip() not in ("0", "false", "no")
CONTEXT_SYNC = os.getenv("CONTEXT_SYNC", "1").strip() not in ("0", "false", "no")
STATE_PREFIX = "state"
CONTEXT_PREFIX = "contexts"
SB_SEM = asyncio.Semaphore(3)
PHRASES_SYNC = os.getenv("PHRASES_SYNC", "1").strip() not in ("0", "false", "no")
PHRASES_OBJECT = "phrases/custom_phrases.json"
ADMINS_OBJECT = "config/admins.json"
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "").strip()
TAVILY_URL = "https://api.tavily.com/search"
SEARCH_MAX_RESULTS = int(os.getenv("SEARCH_MAX_RESULTS", "5"))
SEARCH_DEPTH = os.getenv("SEARCH_DEPTH", "basic").strip() or "basic"
SEARCH_TIMEOUT = int(os.getenv("SEARCH_TIMEOUT", "30"))
SEARCH_MAX_ROUNDS = int(os.getenv("SEARCH_MAX_ROUNDS", "3"))
SEARCH_SNIPPET_LEN = 700
SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": "Поиск актуальной информации в интернете.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Поисковый запрос"}},
            "required": ["query"],
        },
    },
}
RENAME_TOOL = {
    "type": "function",
    "function": {
        "name": "rename_last_document",
        "description": "Переименовать последний созданный документ или презентацию пользователя.",
        "parameters": {
            "type": "object",
            "properties": {
                "new_name": {
                    "type": "string",
                    "description": "Новое имя файла. Можно указать расширение.",
                }
            },
            "required": ["new_name"],
        },
    },
}
SEARCH_SYSTEM_SUFFIX = (
    "\nУ тебя есть инструмент web_search для поиска в интернете. "
    "Используй его для свежих новостей, событий, цен, версий и фактов, в которых не уверен. "
    "Отвечай на основе найденного и в конце укажи 1-3 источника (название и URL)."
)
AGENT_TOOLS_SUFFIX = (
    "\nУ тебя есть инструмент rename_last_document. "
    "Используй его только если пользователь явно просит переименовать, назвать, сохранить как "
    "или изменить имя последнего файла, документа или презентации. "
    "Не используй его для других задач и не упоминай его в ответе."
)
RESAMPLE = getattr(getattr(Image, "Resampling", Image), "LANCZOS", 1)
HTTP_HEADERS = {"User-Agent": "MemofeyBot/10.12"}
SESSION = requests.Session()
SESSION.headers.update(HTTP_HEADERS)
AI_SEM = asyncio.Semaphore(AI_CONCURRENCY)
GEN_SEM = asyncio.Semaphore(1)
UPLOAD_BUFFERS: dict[int, list] = {}
UPLOAD_TIMERS: dict[int, asyncio.Task] = {}
IO_LOCK = threading.RLock()
PHRASE_LOCK = threading.RLock()
USER_LOCK = threading.RLock()
ADMIN_LOCK = threading.RLock()
TEMPLATE_LOCK = threading.RLock()
USAGE_LOCK = threading.RLock()
SETTINGS_LOCK = threading.RLock()
CONTEXT_LOCK = threading.RLock()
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
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            for attempt in range(3):
                try:
                    os.replace(tmp, path)
                    return True
                except OSError:
                    if attempt < 2:
                        time.sleep(0.4)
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
def remove_file(path: str) -> None:
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass
_DEFAULT_USER_SETTINGS = {
    "model": "groq",
    "temperature": 0.4,
    "thinking": False,
    "agent": True,
    "search": os.getenv("SEARCH_ENABLED", "0").strip() in ("1", "true", "yes"),
}
_USER_SETTINGS = load_json(USER_SETTINGS_FILE, {})
def get_user_settings(user_id: int) -> dict:
    with SETTINGS_LOCK:
        uid = str(user_id)
        if uid not in _USER_SETTINGS:
            _USER_SETTINGS[uid] = dict(_DEFAULT_USER_SETTINGS)
        s = _USER_SETTINGS[uid]
        changed = False
        for k, v in _DEFAULT_USER_SETTINGS.items():
            if k not in s:
                s[k] = v
                changed = True
        if s.get("model") not in MODEL_REGISTRY:
            s["model"] = "groq"
            changed = True
        if changed:
            save_json(USER_SETTINGS_FILE, _USER_SETTINGS)
        return dict(s)
def update_user_settings(user_id: int, **kw) -> dict:
    with SETTINGS_LOCK:
        uid = str(user_id)
        if uid not in _USER_SETTINGS:
            _USER_SETTINGS[uid] = dict(_DEFAULT_USER_SETTINGS)
        _USER_SETTINGS[uid].update(kw)
        save_json(USER_SETTINGS_FILE, _USER_SETTINGS)
        result = dict(_USER_SETTINGS[uid])
        sb_state_upload("user_settings.json", _USER_SETTINGS)
        return result
_ADMINS_LIST = load_json(ADMINS_FILE, [])
ADMIN_IDS: set[int] = {SUPER_ADMIN}
for x in _ADMINS_LIST:
    if str(x).lstrip("-").isdigit():
        ADMIN_IDS.add(int(x))
def is_super_admin(user_id: int) -> bool:
    return user_id == SUPER_ADMIN
def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS
def admins_snapshot() -> list[int]:
    with ADMIN_LOCK:
        return sorted(a for a in ADMIN_IDS if a != SUPER_ADMIN)
def add_admin_sync(user_id: int) -> bool:
    if user_id == SUPER_ADMIN:
        return False
    with ADMIN_LOCK:
        if user_id in ADMIN_IDS:
            return False
        ADMIN_IDS.add(user_id)
        save_json(ADMINS_FILE, admins_snapshot())
        sb_upload_admins_sync()
        return True
def remove_admin_sync(user_id: int) -> bool:
    if user_id == SUPER_ADMIN:
        return False
    with ADMIN_LOCK:
        if user_id not in ADMIN_IDS:
            return False
        ADMIN_IDS.discard(user_id)
        save_json(ADMINS_FILE, admins_snapshot())
        sb_upload_admins_sync()
        return True
def sb_upload_admins_sync() -> None:
    if not SUPABASE_ENABLED:
        return
    with ADMIN_LOCK:
        data = json.dumps(admins_snapshot(), ensure_ascii=False).encode("utf-8")
        sb_upload_sync(ADMINS_OBJECT, data, "application/json")
def restore_admins_from_supabase() -> bool:
    if not SUPABASE_ENABLED:
        return False
    raw = sb_download_sync(ADMINS_OBJECT)
    if not raw:
        return False
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return False
    if not isinstance(data, list):
        return False
    restored = {int(x) for x in data if str(x).lstrip("-").isdigit()}
    with ADMIN_LOCK:
        ADMIN_IDS.clear()
        ADMIN_IDS.add(SUPER_ADMIN)
        ADMIN_IDS.update(restored)
        save_json(ADMINS_FILE, admins_snapshot())
        return True
def provider_config(settings: dict) -> dict:
    cfg = MODEL_REGISTRY.get(settings.get("model", "groq")) or MODEL_REGISTRY["groq"]
    if cfg["provider"] == "apilsin":
        return {"url": APILSIN_API_URL, "key": APILSIN_API_KEY, "model": cfg["model"],
                "provider": "apilsin", "label": cfg["label"]}
    return {"url": GROQ_API_URL, "key": GROQ_API_KEY, "model": cfg["model"],
            "provider": "groq", "label": cfg["label"]}
def price_key(provider: str, model: str) -> str:
    if model in DEFAULT_PRICES_RUB:
        return model
    return f"{provider}:{model}"
def calc_cost_rub(provider: str, model: str, tin: int, tout: int) -> float | None:
    prices = DEFAULT_PRICES_RUB.get(price_key(provider, model))
    if not prices:
        return None
    return tin / 1_000_000 * prices[0] + tout / 1_000_000 * prices[1]
_USAGE = load_json(USAGE_FILE, {})
_USER_USAGE = load_json(USER_USAGE_FILE, {})
def record_usage(provider: str, model: str, tin: int, tout: int, treas: int,
                 estimated: bool, user_id: int | None = None) -> None:
    key = f"{provider}:{model}"
    with USAGE_LOCK:
        row = _USAGE.setdefault(key, {"in": 0, "out": 0, "reason": 0, "req": 0, "est": 0})
        row["in"] += int(tin)
        row["out"] += int(tout)
        row["reason"] += int(treas)
        row["req"] += 1
        if estimated:
            row["est"] += 1
        save_json(USAGE_FILE, _USAGE)
        if user_id:
            urow = _USER_USAGE.setdefault(str(user_id), {})
            u = urow.setdefault(key, {"in": 0, "out": 0, "reason": 0, "req": 0, "est": 0})
            u["in"] += int(tin)
            u["out"] += int(tout)
            u["reason"] += int(treas)
            u["req"] += 1
            if estimated:
                u["est"] += 1
            save_json(USER_USAGE_FILE, _USER_USAGE)
        sb_state_upload("usage_stats.json", _USAGE)
        if user_id:
            sb_state_upload("usage_by_user.json", _USER_USAGE)
def usage_snapshot() -> dict:
    with USAGE_LOCK:
        return {k: dict(v) for k, v in _USAGE.items()}
def user_usage_snapshot(user_id: int) -> dict:
    with USAGE_LOCK:
        return {k: dict(v) for k, v in (_USER_USAGE.get(str(user_id)) or {}).items()}
def all_user_usage_snapshot() -> dict:
    with USAGE_LOCK:
        return {uid: {k: dict(v) for k, v in models.items()} for uid, models in _USER_USAGE.items()}
def usage_reset() -> None:
    with USAGE_LOCK:
        _USAGE.clear()
        _USER_USAGE.clear()
        save_json(USAGE_FILE, _USAGE)
        save_json(USER_USAGE_FILE, _USER_USAGE)
        sb_state_upload("usage_stats.json", _USAGE)
        sb_state_upload("usage_by_user.json", _USER_USAGE)
def estimate_tokens(text: str) -> int:
    return max(1, len(text or "") // 3)
def messages_token_estimate(messages: list) -> int:
    total = 0
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            total += estimate_tokens(c)
        elif isinstance(c, list):
            for part in c:
                if part.get("type") == "text":
                    total += estimate_tokens(part.get("text", ""))
                elif part.get("type") == "image_url":
                    total += 900
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") or {}
            total += estimate_tokens(str(fn.get("arguments") or "")) + 10
    return total
def _extract_usage(usage: dict) -> tuple[int, int, int]:
    tin = int(usage.get("prompt_tokens") or 0)
    tout = int(usage.get("completion_tokens") or 0)
    det = usage.get("completion_tokens_details") or {}
    return tin, tout, int(det.get("reasoning_tokens") or 0)
def _build_payload(cfg: dict, messages: list, temperature: float, max_tokens: int,
                   thinking: bool, stream: bool) -> dict:
    payload = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": temperature,
        "max_completion_tokens": max_tokens,
        "stream": stream,
    }
    if cfg["provider"] == "groq":
        payload["reasoning_effort"] = "low" if thinking else "none"
        payload["reasoning_format"] = "hidden"
    else:
        payload["reasoning_effort"] = "medium" if thinking else "none"
    if stream:
        payload["stream_options"] = {"include_usage": True}
    return payload
def _degrade_payload(payload: dict, err_low: str) -> bool:
    changed = False
    if any(k in err_low for k in ("reasoning", "effort")):
        if payload.pop("reasoning_effort", None) is not None:
            changed = True
        if payload.pop("reasoning_format", None) is not None:
            changed = True
    if "max_completion_tokens" in err_low and "max_completion_tokens" in payload:
        payload["max_tokens"] = payload.pop("max_completion_tokens")
        changed = True
    if "stream_options" in err_low or "include_usage" in err_low:
        if payload.pop("stream_options", None) is not None:
            changed = True
    if "temperature" in err_low and "unsupported" in err_low:
        if payload.pop("temperature", None) is not None:
            changed = True
    if not changed and any(k in err_low for k in ("unsupported", "unknown", "unrecognized")):
        for k in ("reasoning_effort", "reasoning_format", "stream_options"):
            if payload.pop(k, None) is not None:
                changed = True
        if "max_completion_tokens" in payload:
            payload["max_tokens"] = payload.pop("max_completion_tokens")
            changed = True
    return changed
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
def _groq_vision_request(system_prompt: str, user_prompt: str, image_base64: str,
                         temperature: float = 0.7, user_id: int | None = None) -> dict:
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
                    usage = data.get("usage") or {}
                    tin, tout, treas = _extract_usage(usage)
                    est = not usage
                    if est:
                        tin = messages_token_estimate(payload["messages"])
                        tout = estimate_tokens(content)
                    record_usage("groq", QWEN_MODEL, tin, tout, treas, est, user_id)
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
        if resp.status_code == 429 and attempt < 2:
            time.sleep(_retry_after_seconds(resp, 3 + attempt * 3))
            continue
        if resp.status_code == 400:
            if attempt == 0 and _degrade_payload(payload, str(msg).lower()):
                continue
            return {"content": "", "error": last_error}
        if resp.status_code >= 500 and attempt < 2:
            time.sleep(2.0 + attempt * 2)
            continue
        return {"content": "", "error": last_error}
    return {"content": "", "error": last_error}
async def groq_vision_chat(system_prompt: str, user_prompt: str, image_base64: str,
                           temperature: float, user_id: int | None = None) -> dict:
    async with AI_SEM:
        return await asyncio.to_thread(_groq_vision_request, system_prompt, user_prompt,
                                       image_base64, temperature, user_id)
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
    params = (f"?width={GEN_WIDTH}&height={GEN_HEIGHT}&seed={seed}"
              f"&nologo=true&private=true&safe=false&enhance=true")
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
            last_error = f"Лимит запросов (HTTP {resp.status_code})."
            if attempt < 2:
                time.sleep(min(_retry_after_seconds(resp, 12 + attempt * 8), 60))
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
                    return {"data": None, "error": "Запрос отклонён фильтром сервиса."}
        for model in ([None] + list(GEN_MODELS)):
            res = _pollinations_once(prompt, False, model)
            if res.get("data"):
                return {"data": res["data"], "error": None}
            errors.append(f"free/{model or 'default'}: {res.get('error')}")
            if "фильтром" in str(res.get("error")):
                break
        return {"data": None, "error": (" / ".join(errors[-2:]) or "Сервис недоступен.") + " Попробуй через минуту."}
async def pollinations_generate(prompt: str) -> dict:
    async with GEN_SEM:
        return await asyncio.to_thread(_pollinations_image_request, prompt)
def _sb_headers(extra: dict | None = None) -> dict:
    h = {"apikey": SUPABASE_API_KEY, "Authorization": f"Bearer {SUPABASE_API_KEY}", **HTTP_HEADERS}
    if extra:
        h.update(extra)
    return h
def sb_ensure_bucket() -> bool:
    if not SUPABASE_ENABLED:
        return False
    try:
        r = SESSION.get(f"{SUPABASE_URL}/storage/v1/bucket/{SUPABASE_BUCKET}",
                        headers=_sb_headers(), timeout=(10, 30))
        if r.status_code == 200:
            return True
        r = SESSION.post(f"{SUPABASE_URL}/storage/v1/bucket",
                         headers=_sb_headers({"Content-Type": "application/json"}),
                         json={"id": SUPABASE_BUCKET, "name": SUPABASE_BUCKET, "public": SUPABASE_PUBLIC},
                         timeout=(10, 30))
        return r.status_code in (200, 201) or "exist" in (r.text or "").lower()
    except requests.exceptions.RequestException:
        return False
def sb_upload_sync(object_path: str, data: bytes, content_type: str) -> str | None:
    if not SUPABASE_ENABLED or not data or len(data) > SUPABASE_MAX_BYTES:
        return None
    object_path = object_path.strip("/")
    url = f"{SUPABASE_URL}/storage/v1/object/{SUPABASE_BUCKET}/{quote(object_path, safe='/')}"
    headers = _sb_headers({"Content-Type": content_type, "x-upsert": "true"})
    for attempt in range(2):
        try:
            r = SESSION.post(url, headers=headers, data=data, timeout=(10, 180))
        except requests.exceptions.RequestException:
            if attempt == 0:
                time.sleep(2)
                continue
            return None
        if r.status_code in (200, 201):
            if SUPABASE_PUBLIC:
                return f"{SUPABASE_URL}/storage/v1/object/public/{SUPABASE_BUCKET}/{quote(object_path, safe='/')}"
            return None
        if r.status_code == 404 and attempt == 0:
            sb_ensure_bucket()
            continue
        return None
    return None
async def sb_upload(object_path: str, data: bytes, content_type: str) -> str | None:
    if not SUPABASE_ENABLED:
        return None
    async with SB_SEM:
        return await asyncio.to_thread(sb_upload_sync, object_path, data, content_type)
def sb_list_sync(prefix: str) -> list[str]:
    if not SUPABASE_ENABLED:
        return []
    out: list[str] = []
    offset = 0
    while True:
        try:
            r = SESSION.post(
                f"{SUPABASE_URL}/storage/v1/object/list/{SUPABASE_BUCKET}",
                headers=_sb_headers({"Content-Type": "application/json"}),
                json={"prefix": prefix, "limit": 1000, "offset": offset,
                      "sortBy": {"column": "name", "order": "asc"}},
                timeout=(10, 30),
            )
        except requests.exceptions.RequestException:
            break
        if r.status_code != 200:
            break
        try:
            rows = r.json()
        except ValueError:
            break
        if not isinstance(rows, list) or not rows:
            break
        for row in rows:
            name = row.get("name")
            if name and row.get("id"):
                out.append(f"{prefix}/{name}" if prefix else name)
        if len(rows) < 1000:
            break
        offset += 1000
    return out
def sb_download_sync(object_path: str) -> bytes | None:
    if not SUPABASE_ENABLED:
        return None
    try:
        r = SESSION.get(
            f"{SUPABASE_URL}/storage/v1/object/{SUPABASE_BUCKET}/{quote(object_path, safe='/')}",
            headers=_sb_headers(), timeout=(10, 180),
        )
        if r.status_code == 200:
            return r.content
    except requests.exceptions.RequestException:
        pass
    return None
def sb_delete_sync(object_path: str) -> None:
    if not SUPABASE_ENABLED:
        return
    try:
        SESSION.delete(
            f"{SUPABASE_URL}/storage/v1/object/{SUPABASE_BUCKET}/{quote(object_path, safe='/')}",
            headers=_sb_headers(), timeout=(10, 30),
        )
    except requests.exceptions.RequestException:
        pass
_STATE_DIRTY: dict[str, float] = {}
_STATE_LAST: dict[str, float] = {}
_STATE_LOCK = threading.RLock()
_STATE_MIN_INTERVAL = float(os.getenv("STATE_SYNC_INTERVAL", "20"))
def sb_state_upload(name: str, data) -> None:
    if not (SUPABASE_ENABLED and STATE_SYNC):
        return
    now = time.monotonic()
    with _STATE_LOCK:
        _STATE_DIRTY[name] = now
        if now - _STATE_LAST.get(name, 0) < _STATE_MIN_INTERVAL:
            return
        _STATE_LAST[name] = now
        _STATE_DIRTY.pop(name, None)
    try:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
    except Exception:
        return
    sb_upload_sync(f"{STATE_PREFIX}/{name}", payload, "application/json")
def sb_state_flush() -> None:
    if not (SUPABASE_ENABLED and STATE_SYNC):
        return
    with _STATE_LOCK:
        pending = list(_STATE_DIRTY.keys())
        _STATE_DIRTY.clear()
    for name in pending:
        _STATE_LAST[name] = time.monotonic()
    snapshots = {
        "usage_stats.json": usage_snapshot(),
        "usage_by_user.json": all_user_usage_snapshot(),
        "users.json": users_snapshot(),
        "user_settings.json": dict(_USER_SETTINGS),
    }
    for name in pending:
        data = snapshots.get(name)
        if data is None:
            continue
        try:
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        except Exception:
            continue
        sb_upload_sync(f"{STATE_PREFIX}/{name}", payload, "application/json")
def restore_state_from_supabase() -> list[str]:
    if not (SUPABASE_ENABLED and STATE_SYNC):
        return []
    restored: list[str] = []
    mapping = [
        ("usage_stats.json", USAGE_FILE, "usage"),
        ("usage_by_user.json", USER_USAGE_FILE, "user_usage"),
        ("users.json", USERS_FILE, "users"),
        ("user_settings.json", USER_SETTINGS_FILE, "settings"),
    ]
    for name, path, kind in mapping:
        if os.path.exists(path):
            continue
        raw = sb_download_sync(f"{STATE_PREFIX}/{name}")
        if not raw:
            continue
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            continue
        if kind == "usage" and isinstance(data, dict):
            with USAGE_LOCK:
                _USAGE.clear()
                _USAGE.update(data)
                save_json(USAGE_FILE, _USAGE)
                restored.append(name)
        elif kind == "user_usage" and isinstance(data, dict):
            with USAGE_LOCK:
                _USER_USAGE.clear()
                _USER_USAGE.update(data)
                save_json(USER_USAGE_FILE, _USER_USAGE)
                restored.append(name)
        elif kind == "users" and isinstance(data, list):
            ids = {int(x) for x in data if str(x).lstrip("-").isdigit()}
            with USER_LOCK:
                USERS.update(ids)
                save_json(USERS_FILE, sorted(USERS))
                restored.append(name)
        elif kind == "settings" and isinstance(data, dict):
            with SETTINGS_LOCK:
                _USER_SETTINGS.update(data)
                save_json(USER_SETTINGS_FILE, _USER_SETTINGS)
                restored.append(name)
    return restored
_PHRASE_KEYS = ("top", "bottom", "top_removed", "bottom_removed")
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
_CUSTOM = load_json(PHRASES_FILE, {k: [] for k in _PHRASE_KEYS})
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
def sb_upload_phrases_sync() -> None:
    if not (SUPABASE_ENABLED and PHRASES_SYNC):
        return
    with PHRASE_LOCK:
        data = json.dumps(_CUSTOM, ensure_ascii=False).encode("utf-8")
        sb_upload_sync(PHRASES_OBJECT, data, "application/json")
def restore_phrases_from_supabase() -> bool:
    if not (SUPABASE_ENABLED and PHRASES_SYNC):
        return False
    if any(_CUSTOM.get(k) for k in _PHRASE_KEYS):
        return False
    raw = sb_download_sync(PHRASES_OBJECT)
    if not raw:
        return False
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return False
    if not isinstance(data, dict):
        return False
    with PHRASE_LOCK:
        for key in _PHRASE_KEYS:
            value = data.get(key, [])
            _CUSTOM[key] = [p for p in value if isinstance(p, str)] if isinstance(value, list) else []
        save_json(PHRASES_FILE, _CUSTOM)
        _invalidate_phrase_cache()
        return True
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
        sb_upload_phrases_sync()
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
        sb_upload_phrases_sync()
        _invalidate_phrase_cache()
        return True
USERS: set[int] = {int(x) for x in load_json(USERS_FILE, [])
                   if isinstance(x, (int, str)) and str(x).lstrip("-").isdigit()}
def users_snapshot() -> list[int]:
    with USER_LOCK:
        return sorted(USERS)
def add_user_sync(chat_id: int) -> bool:
    with USER_LOCK:
        if chat_id in USERS:
            return False
        USERS.add(chat_id)
        save_json(USERS_FILE, sorted(USERS))
        sb_state_upload("users.json", users_snapshot())
        return True
def remove_users_sync(ids: set[int]) -> None:
    if not ids:
        return
    with USER_LOCK:
        USERS.difference_update(ids)
        save_json(USERS_FILE, sorted(USERS))
        sb_state_upload("users.json", users_snapshot())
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
    "📊 Статистика", "📢 Рассылка", "⚙️ Настройки", "👥 Статистика по юзерам",
    "➕ Назначить админа", "➖ Снять админа",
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
    if is_admin(user_id):
        rows.append(["🛠 Админка"])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)
CAPTION_KB = ReplyKeyboardMarkup(
    [["🎲 Случайная надпись", "✍️ Своя надпись"], ["🧠 Нейросеть"], ["◀️ Назад"]],
    resize_keyboard=True,
)
PHRASE_KB = ReplyKeyboardMarkup(
    [["⬆️ Добавить верхнюю", "⬇️ Добавить нижнюю"], ["◀️ Назад"]], resize_keyboard=True
)
ADMIN_SUPER_KB = ReplyKeyboardMarkup(
    [
        ["🗑 Удалить шаблон", "🗑 Очистить всё"],
        ["🗑 Удалить фразу"],
        ["➕ Назначить админа", "➖ Снять админа"],
        ["📊 Статистика", "👥 Статистика по юзерам"],
        ["📢 Рассылка"],
        ["◀️ Выйти из админки"],
    ],
    resize_keyboard=True,
)
ADMIN_LITE_KB = ReplyKeyboardMarkup(
    [["📊 Статистика", "📢 Рассылка"], ["◀️ Выйти из админки"]],
    resize_keyboard=True,
)
SUPPORT_KB = ReplyKeyboardMarkup([["◀️ Выйти из поддержки"]], resize_keyboard=True)
UPLOAD_KB = ReplyKeyboardMarkup([["◀️ Назад"]], resize_keyboard=True)
GEN_KB = ReplyKeyboardMarkup([["◀️ Назад"]], resize_keyboard=True)
NEURO_KB = ReplyKeyboardMarkup(
    [["⚙️ Настройки", "🧹 Очистить контекст"], ["◀️ Выйти из Нейрофея"]],
    resize_keyboard=True,
)
CONFIRM_KB = InlineKeyboardMarkup(
    [[InlineKeyboardButton("✅ Подтвердить", callback_data="confirm"),
      InlineKeyboardButton("❌ Отмена", callback_data="cancelconfirm")]]
)
def setup_dirs() -> None:
    for path in (DATA_DIR, CONTEXT_DIR, USER_TEMPLATES_DIR, PREVIEW_DIR):
        os.makedirs(path, exist_ok=True)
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
                files = sorted(e.path for e in entries
                               if e.is_file() and e.name.lower().endswith((".jpg", ".jpeg", ".png")))
        except OSError:
            files = []
        with _TEMPLATE_CACHE_LOCK:
            _TEMPLATE_CACHE["files"] = files
            _TEMPLATE_CACHE["ts"] = now
    return files
def preview_path(path: str) -> str:
    return os.path.join(PREVIEW_DIR, f"{os.path.basename(path)}.preview.jpg")
def normalize_image_mode(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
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
        remove_file(target)
    invalidate_template_cache()
    if SUPABASE_ENABLED:
        sb_delete_sync(f"templates/{os.path.basename(path)}")
def clear_all_templates() -> int:
    files = list_templates()
    for path in files:
        delete_template_file(path)
    try:
        with os.scandir(PREVIEW_DIR) as entries:
            for entry in entries:
                if entry.is_file():
                    remove_file(entry.path)
    except OSError:
        pass
    invalidate_template_cache()
    return len(files)
GEN_RAM: OrderedDict[str, dict] = OrderedDict()
GEN_RAM_LOCK = threading.RLock()
def _gen_ram_purge_locked() -> None:
    cutoff = time.time() - GEN_RAM_TTL
    for key in list(GEN_RAM.keys()):
        item = GEN_RAM.get(key)
        if not item or item.get("ts", 0) < cutoff:
            GEN_RAM.pop(key, None)
    while len(GEN_RAM) > GEN_RAM_CAP:
        GEN_RAM.popitem(last=False)
def gen_ram_store(data: bytes, prompt: str) -> str:
    gen_id = uuid.uuid4().hex[:16]
    with GEN_RAM_LOCK:
        GEN_RAM[gen_id] = {"data": data, "prompt": prompt, "ts": time.time()}
        GEN_RAM.move_to_end(gen_id)
        _gen_ram_purge_locked()
    return gen_id
def gen_ram_get(gen_id: str) -> dict | None:
    with GEN_RAM_LOCK:
        _gen_ram_purge_locked()
        return GEN_RAM.get(gen_id)
def gen_ram_pop(gen_id: str) -> dict | None:
    with GEN_RAM_LOCK:
        return GEN_RAM.pop(gen_id, None)
def _save_jpeg_to_templates(payload: bytes, name: str) -> str:
    final = os.path.join(USER_TEMPLATES_DIR, name)
    tmp = final + ".tmp"
    with Image.open(BytesIO(payload)) as src_img:
        img = ImageOps.exif_transpose(src_img)
        img.load()
        img = normalize_image_mode(img)
        img.thumbnail((MAX_MEME_SIZE, MAX_MEME_SIZE), RESAMPLE)
        img.save(tmp, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
    os.replace(tmp, final)
    invalidate_template_cache()
    return final
def save_bytes_to_templates(payload: bytes) -> str:
    final = _save_jpeg_to_templates(payload, f"user_gen_{uuid.uuid4().hex[:10]}.jpg")
    try:
        ensure_preview(final)
    except Exception:
        pass
    return final
def save_upload_sync(payload: bytes, owner_id: int) -> str:
    return _save_jpeg_to_templates(payload, f"user_{owner_id}_{uuid.uuid4().hex[:10]}.jpg")
_FONT_CANDIDATES = [
    "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/impact.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]
_TEXT_FONT_CANDIDATES = [
    "C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/calibri.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
] + _FONT_CANDIDATES
def _find_font(candidates: list[str]) -> str | None:
    for path in candidates:
        try:
            ImageFont.truetype(path, 12)
            return path
        except Exception:
            continue
    return None
_FONT_PATH = _find_font(_FONT_CANDIDATES)
_TEXT_FONT_PATH = _find_font(_TEXT_FONT_CANDIDATES) or _FONT_PATH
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
@lru_cache(maxsize=32)
def get_text_font(size: int):
    if _TEXT_FONT_PATH:
        try:
            return ImageFont.truetype(_TEXT_FONT_PATH, size)
        except Exception:
            pass
    try:
        return ImageFont.truetype("DejaVuSans.ttf", size)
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
            img = normalize_image_mode(img).copy()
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
                draw_text_safe(draw, (max(0, int((width - w) // 2)), y), line, font, stroke)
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
                    reply_to: int | None = None) -> None:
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
    try:
        await context.bot.send_photo(chat_id, photo=buf, caption=caption, reply_markup=CAPTION_KB,
                                     reply_to_message_id=reply_to)
    except RetryAfter as exc:
        await asyncio.sleep(exc.retry_after + 0.5)
        buf.seek(0)
        try:
            await context.bot.send_photo(chat_id, photo=buf, caption=caption, reply_markup=CAPTION_KB,
                                         reply_to_message_id=reply_to)
        except TelegramError:
            pass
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
    delivered = False
    for admin_id in sorted(ADMIN_IDS):
        try:
            sent = await message.copy(chat_id=admin_id)
            map_reply(sent.message_id, message.chat.id)
            note = await context.bot.send_message(
                admin_id,
                f"⬆️ От: {user.full_name} (id: {user.id})\n💬 Ответь РЕПЛАЕМ на пересланное сообщение.",
            )
            map_reply(note.message_id, message.chat.id)
            delivered = True
        except TelegramError:
            continue
    if delivered:
        await message.reply_text("✅ Отправлено. Жди ответ здесь.", reply_markup=SUPPORT_KB)
    else:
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
        await context.bot.send_message(chat_id, "❌ Шаблонов нет. Загрузи картинку через «📸 Загрузить».",
                                       reply_markup=main_kb(chat_id))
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
    text = (f"🖼 Шаблоны {start + 1}–{start + len(batch)} из {len(files)}."
            + ("\nНажми номер, чтобы выбрать." if mode == "pick" else "\nНажми номер, чтобы удалить."))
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
        rows.append([InlineKeyboardButton(f"🗑 №{start + offset + 1} · {phrase[:28]}",
                                          callback_data=f"phdel:{kind}:{start + offset}")])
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
        [InlineKeyboardButton("⬆️ Верхние", callback_data="ph:top:0"),
         InlineKeyboardButton("⬇️ Нижние", callback_data="ph:bottom:0")],
        [InlineKeyboardButton("🏠 Главное меню", callback_data="home")],
    ])
    await context.bot.send_message(chat_id, "🗑 Удаление фраз.\nВыбери список.", reply_markup=kb)
def neuro_settings_view(user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    s = get_user_settings(user_id)
    cfg = provider_config(s)
    admin = is_admin(user_id)
    lines = [
        "⚙️ Настройки Нейрофея",
        "",
        f"Модель: {cfg['label']}" + ("" if cfg["key"] else " ⚠️ ключ не задан"),
        f"Температура: {float(s['temperature']):.2f}",
        f"Мышление: {'включено 🧠' if s['thinking'] else 'выключено'}",
        f"Режим агента (документы и файлы): {'включён 📦' if s['agent'] else 'выключен'}",
        "",
        "Документы собираются автоматически по тексту запроса:",
        "pdf, docx, xlsx, pptx, html, txt, md, csv, json, zip.",
        "Презентации и документы можно делать чисто текстовыми, без картинок.",
        f"Библиотеки: docx {'✓' if has_docx() else '✗'} · xlsx {'✓' if has_xlsx() else '✗'} · "
        f"pptx {'✓' if has_pptx() else '✗'} · HEIC {'✓' if HEIC_SUPPORTED else '✗'}",
        "",
        "Полное разрешение фото — только в презентациях (pptx).",
        f"Остальные форматы: до {DOC_IMAGE_SIDE} px.",
        "Контекст хранится на сервере и переживает перезапуск.",
        "🧹 Очистить контекст — стирает историю и картинки только у тебя.",
    ]
    if admin:
        lines.append(f"Поиск Tavily: {'включён 🌐' if s['search'] else 'выключен'}"
                     + ("" if TAVILY_API_KEY else " ⚠️ ключ не задан"))
    rows = []
    if admin:
        for key, cfg_m in MODEL_REGISTRY.items():
            mark = "✅ " if key == s["model"] else ""
            rows.append([InlineKeyboardButton(mark + cfg_m["label"], callback_data=f"nsmodel:{key}")])
    rows.append([
        InlineKeyboardButton("−0.1", callback_data="nstemp:down"),
        InlineKeyboardButton(f"🌡 {float(s['temperature']):.2f}", callback_data="noop"),
        InlineKeyboardButton("+0.1", callback_data="nstemp:up"),
    ])
    rows.append([InlineKeyboardButton("✍️ Задать температуру числом", callback_data="nstempask")])
    rows.append([InlineKeyboardButton(
        "🧠 Мышление: выкл → вкл" if not s["thinking"] else "🧠 Мышление: вкл → выкл",
        callback_data="nsthink")])
    rows.append([InlineKeyboardButton(
        "📦 Агент: выкл → вкл" if not s["agent"] else "📦 Агент: вкл → выкл",
        callback_data="nsagent")])
    if admin:
        rows.append([InlineKeyboardButton(
            "🌐 Поиск: выкл → вкл" if not s["search"] else "🌐 Поиск: вкл → выкл",
            callback_data="nssearch")])
    rows.append([InlineKeyboardButton("🔙 Назад в Нейрофей", callback_data="nsback")])
    return "\n".join(lines), InlineKeyboardMarkup(rows)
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
                f"📢 Рассылка: {min(pos + BROADCAST_CHUNK_SIZE, len(users))}/{len(users)}\n✅ {sent} · ❌ {failed}")
        except TelegramError:
            pass
        await asyncio.sleep(0.5)
    if blocked:
        await asyncio.to_thread(remove_users_sync, blocked)
    try:
        await status.edit_text(f"✅ Рассылка завершена.\nДоставлено: {sent}\nНе доставлено: {failed}\n"
                               f"Заблокировали бота: {len(blocked)}")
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
    return text.replace("```", " ").strip()
def _strip_meme_label(line: str) -> str:
    line = line.strip().strip('"«»“”').strip()
    line = re.sub(r"(?i)^(верх|низ|top|bottom)\s*[:：]\s*", "", line)
    return line.strip().strip('"«»“”').strip()
def _extract_meme_lines(content: str) -> tuple[str, str]:
    content = _clean_ai_content(content)
    if not content:
        return "", ""
    m_top = re.search(r"(?i)(?:верх|top)\s*[:：]\s*(.+?)(?=\s*[/|;]?\s*(?:низ|bottom)\s*[:：]|$)", content, re.DOTALL)
    m_bot = re.search(r"(?i)(?:низ|bottom)\s*[:：]\s*(.+)$", content, re.DOTALL)
    if m_top and m_bot:
        return (_strip_meme_label(m_top.group(1).splitlines()[0])[:200],
                _strip_meme_label(m_bot.group(1).splitlines()[0])[:200])
    lines = [_strip_meme_label(x) for x in content.splitlines() if _strip_meme_label(x)]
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
        _PREVIEW_B64_CACHE[preview] = (mtime, b64)
        _PREVIEW_B64_CACHE.move_to_end(preview)
        while len(_PREVIEW_B64_CACHE) > 256:
            _PREVIEW_B64_CACHE.popitem(last=False)
        return b64
async def generate_ai_caption(image_path: str, user_id: int | None = None) -> dict | None:
    try:
        image_path = await asyncio.to_thread(ensure_preview, image_path)
    except Exception:
        pass
    system_prompt = (
        "Ты — автор коротких подписей для мемов. Отвечай только на русском языке. "
        "Нужно ровно две короткие строки без пояснений и кавычек.\n"
        "Первая строка начинается с ВЕРХ:, вторая с НИЗ:.\n"
        "ВЕРХ: короткая ситуация\nНИЗ: короткий панчлайн, отличный от верхней строки"
    )
    user_prompt = "Придумай надпись для мема по этой картинке. Верни только две строки: ВЕРХ и НИЗ."
    img_base64 = await asyncio.to_thread(_image_base64, image_path)
    if not img_base64:
        return None
    bad_markers = ("ТЕКСТ В КАРТИНКЕ", "ПО ЭТОЙ КАРТИНКЕ", "ПРИДУМАЙ", "ОТВЕТЬ", "ВЕРХ: ...", "НИЗ: ...")
    def has_cyrillic(s: str) -> bool:
        return any("\u0400" <= ch <= "\u04FF" for ch in s)
    last_error = ""
    for attempt in range(2):
        result = await groq_vision_chat(system_prompt, user_prompt, img_base64,
                                        0.7 if attempt == 0 else 0.25, user_id)
        content = result.get("content") or ""
        if not content:
            last_error = result.get("error") or "пустой ответ"
            continue
        top, bottom = _extract_meme_lines(content)
        top, bottom = normalize_phrase(top)[:200], normalize_phrase(bottom)[:200]
        if any(marker in f"{top} {bottom}" for marker in bad_markers):
            continue
        if not has_cyrillic(top + bottom) or not top or not bottom or top == bottom:
            continue
        return {"top": top, "bottom": bottom}
    return {"error": last_error} if last_error else None
NEURO_SYSTEM_PROMPT = (
    "Ты — Нейрофей, ассистент внутри бота мемофея. Отвечай на русском языке, по сути. "
    "Без вступлений и пересказа вопроса. Без markdown (**, *, #, `, $) и LaTeX. "
    "Не выдумывай факты: если данных не хватает, скажи, каких именно. "
    "Показывай только готовый ответ, без служебных строк и рассуждений. "
    "Таблицы делай текстом через пробелы или табы. "
    "Файл пользователя дан блоком [ФАЙЛ имя] ... [КОНЕЦ ФАЙЛА имя]. "
    "Изображения приложены к сообщению, их список дан строкой [ИЗОБРАЖЕНИЯ В КОНТЕКСТЕ: ...]."
)
AGENT_SYSTEM_PROMPT = (
    "Ты — Нейрофей в режиме агента. Отвечай на русском языке.\n"
    "Если нужен файл с кодом, страницей или скриптом — верни его строго так:\n"
    "===FILE: имя_файла.расширение===\nполное содержимое\n===END===\n"
    "Содержимое полное и рабочее, без заглушек. Вне блоков — 1-3 предложения пояснения без markdown.\n"
    "Присланный файл дан блоком [ФАЙЛ имя] ... [КОНЕЦ ФАЙЛА имя]. Если просят исправить — верни ПОЛНЫЙ файл.\n"
    "\n"
    "ДОКУМЕНТЫ И ПРЕЗЕНТАЦИИ:\n"
    "Ты умеешь собирать документы двух видов: из изображений пользователя и чисто текстовые.\n"
    "Изображения контекста, если они есть, перечислены строкой [ИЗОБРАЖЕНИЯ В КОНТЕКСТЕ: 1) имя, ...].\n"
    "Форматы: .pdf, .docx, .xlsx, .pptx, .html, .txt, .md, .csv, .zip.\n"
    "\n"
    "ВАРИАНТ 1 — документ из картинок пользователя. Верни блок:\n"
    "\n===DOC: имя_файла.pdf | all===\n===END===\n"
    "Вместо all можно номера и диапазоны (1,3,2 или 1-4).\n"
    "\n"
    "ВАРИАНТ 2 — ТЕКСТОВАЯ презентация или документ, картинок нет вообще. "
    "Так делай, когда просят презентацию, доклад, реферат, отчёт, лекцию на какую-то тему. "
    "Верни блок DOC и внутри него секции TEXTPAGE — каждая секция это отдельный слайд или страница:\n"
    "\n===DOC: имя_файла.pptx===\n"
    "\n===TEXTPAGE: Заголовок первого слайда===\n"
    "- первый пункт\n"
    "- второй пункт\n"
    "- третий пункт\n"
    "===END===\n"
    "\n===TEXTPAGE: Заголовок второго слайда===\n"
    "- пункт\n"
    "- пункт\n"
    "===END===\n"
    "\n===END===\n"
    "Правила текстовой презентации: первый слайд титульный (тема и подзаголовок), "
    "далее содержательные слайды, последний — выводы. "
    "На слайде 3-6 коротких пунктов, каждый до 90 символов, начинай пункты с дефиса. "
    "Подпункты начинай с двух пробелов и дефиса. Не пиши на слайде длинные абзацы. "
    "Количество слайдов бери из запроса пользователя, по умолчанию 8. "
    "Никаких ссылок на картинки и никаких плейсхолдеров вроде [изображение].\n"
    "Если просят просто рассказать текстом в чате — отвечай обычным текстом без блоков."
)
_CONTEXT_CACHE: "OrderedDict[int, dict]" = OrderedDict()
_CONTEXT_CACHE_CAP = int(os.getenv("CONTEXT_CACHE_CAP", "30"))
def _ctx_path(user_id: int) -> str:
    return os.path.join(CONTEXT_DIR, f"{user_id}.json")
def _ctx_object(user_id: int) -> str:
    return f"{CONTEXT_PREFIX}/{user_id}.json"
def _serialize_context(ctx: dict) -> dict:
    out = {"history": [], "last_document": ctx.get("last_document")}
    for entry in ctx.get("history", []):
        e = {"role": entry.get("role"), "content": entry.get("content", "")}
        imgs = entry.get("images")
        if imgs:
            serialized = []
            for im in imgs:
                sim = {"name": im.get("name"), "size": im.get("size"), "b64": im.get("b64")}
                store = im.get("store")
                if isinstance(store, Image.Image):
                    buf = BytesIO()
                    normalize_image_mode(store).save(buf, "JPEG", quality=STORE_JPEG_QUALITY, optimize=True)
                    sim["store_b64"] = base64.b64encode(buf.getvalue()).decode("ascii")
                serialized.append(sim)
            e["images"] = serialized
        out["history"].append(e)
    return out
def _deserialize_context(data: dict) -> dict:
    ctx = {"history": [], "last_document": data.get("last_document")}
    for entry in data.get("history", []):
        e = {"role": entry.get("role"), "content": entry.get("content", "")}
        imgs = entry.get("images")
        if imgs:
            restored = []
            for im in imgs:
                sim = {"name": im.get("name"), "size": im.get("size"), "b64": im.get("b64")}
                raw = im.get("store_b64")
                if raw:
                    try:
                        img = Image.open(BytesIO(base64.b64decode(raw)))
                        img.load()
                        sim["store"] = img
                    except Exception:
                        continue
                restored.append(sim)
            e["images"] = restored
        ctx["history"].append(e)
    return ctx
def _ctx_save_disk(user_id: int, ctx: dict) -> None:
    try:
        save_json(_ctx_path(user_id), _serialize_context(ctx))
    except Exception:
        pass
def _ctx_upload_remote(user_id: int, ctx: dict) -> None:
    if not (SUPABASE_ENABLED and CONTEXT_SYNC):
        return
    try:
        payload = json.dumps(_serialize_context(ctx), ensure_ascii=False).encode("utf-8")
    except Exception:
        return
    sb_upload_sync(_ctx_object(user_id), payload, "application/json")
def load_context(user_id: int) -> dict:
    with CONTEXT_LOCK:
        cached = _CONTEXT_CACHE.get(user_id)
        if cached is not None:
            _CONTEXT_CACHE.move_to_end(user_id)
            return cached
    raw = load_json(_ctx_path(user_id), {})
    if not raw and SUPABASE_ENABLED and CONTEXT_SYNC:
        remote = sb_download_sync(_ctx_object(user_id))
        if remote:
            try:
                raw = json.loads(remote.decode("utf-8"))
                if isinstance(raw, dict):
                    save_json(_ctx_path(user_id), raw)
            except Exception:
                raw = {}
    ctx = _deserialize_context(raw) if isinstance(raw, dict) and raw else {"history": [], "last_document": None}
    with CONTEXT_LOCK:
        _CONTEXT_CACHE[user_id] = ctx
        _CONTEXT_CACHE.move_to_end(user_id)
        while len(_CONTEXT_CACHE) > _CONTEXT_CACHE_CAP:
            old_id, old_ctx = _CONTEXT_CACHE.popitem(last=False)
            _ctx_save_disk(old_id, old_ctx)
    return ctx
def ctx_history(user_id: int) -> list:
    ctx = load_context(user_id)
    with CONTEXT_LOCK:
        return [{"role": e.get("role"), "content": e.get("content", "")} for e in ctx["history"]]
def ctx_append(user_id: int, role: str, content: str, images: list[dict] | None = None) -> None:
    ctx = load_context(user_id)
    with CONTEXT_LOCK:
        entry = {"role": role, "content": content}
        if images:
            entry["images"] = [dict(im) for im in images]
        ctx["history"].append(entry)
        if len(ctx["history"]) > MAX_HISTORY_MESSAGES:
            ctx["history"][:] = ctx["history"][-MAX_HISTORY_MESSAGES:]
        _ctx_save_disk(user_id, ctx)
        _ctx_upload_remote(user_id, ctx)
def ctx_images(user_id: int) -> list[dict]:
    ctx = load_context(user_id)
    with CONTEXT_LOCK:
        out = []
        for entry in ctx["history"]:
            for im in entry.get("images") or []:
                out.append(dict(im))
        return out
def ctx_clear(user_id: int) -> None:
    with CONTEXT_LOCK:
        _CONTEXT_CACHE[user_id] = {"history": [], "last_document": None}
    remove_file(_ctx_path(user_id))
    if SUPABASE_ENABLED and CONTEXT_SYNC:
        sb_delete_sync(_ctx_object(user_id))
def ctx_set_last_document(user_id: int, name: str, data: bytes, pages: int) -> None:
    ctx = load_context(user_id)
    with CONTEXT_LOCK:
        ctx["last_document"] = {
            "name": name,
            "pages": pages,
            "data_b64": base64.b64encode(data).decode("ascii") if len(data) <= LAST_DOC_KEEP_BYTES else None,
        }
        _ctx_save_disk(user_id, ctx)
        _ctx_upload_remote(user_id, ctx)
def ctx_last_document(user_id: int) -> dict | None:
    ctx = load_context(user_id)
    with CONTEXT_LOCK:
        doc = ctx.get("last_document")
        return dict(doc) if doc else None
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
    text = text.replace("$$", " ").replace("$", " ").replace("```", " ").replace("`", "")
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text, flags=re.DOTALL).replace("**", "")
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", text)
    text = re.sub(r"\n{3,}", "\n", text)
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
_FILE_BLOCK_RE = re.compile(r"===FILE:\s*(.+?)\s*===\n(.*?)\n?===END===", re.DOTALL)
_DOC_BLOCK_RE = re.compile(r"===(?:DOC|PDF|PPTX):\s*(.+?)\s*===\n?(.*?)\n?===END===", re.DOTALL)
_TEXTPAGE_RE = re.compile(r"===TEXTPAGE:\s*(.*?)\s*===\n?(.*?)\n?===END===", re.DOTALL)
_UNSAFE_NAME_RE = re.compile(r"[^0-9A-Za-zА-Яа-яЁё ._()\-]+")
def sanitize_filename(name: str, default_ext: str = ".txt") -> str:
    name = os.path.basename((name or "").strip().replace("\\", "/"))
    name = _UNSAFE_NAME_RE.sub("_", name)
    name = re.sub(r"\s{2,}", " ", name).strip(" ._")
    if not name:
        name = "file" + default_ext
    return name[:100]
def extract_agent_files(text: str) -> tuple[str, list[tuple[str, str]]]:
    files: list[tuple[str, str]] = []
    def repl(m):
        fname = sanitize_filename(m.group(1))
        body = m.group(2)
        fence = re.match(r"\s*```[a-zA-Z0-9]*\n(.*?)\n?```\s*$", body, re.DOTALL)
        if fence:
            body = fence.group(1)
        files.append((fname, body))
        return ""
    plain = _FILE_BLOCK_RE.sub(repl, text or "")
    return re.sub(r"\n{3,}", "\n", plain).strip(), files
def parse_page_spec(spec: str, total: int) -> list[int]:
    spec = (spec or "").strip().lower()
    if total <= 0:
        return []
    if not spec or spec in ("all", "все", "всё", "*", "все страницы"):
        return list(range(total))
    order: list[int] = []
    for chunk in re.split(r"[,;\s]+", spec):
        if not chunk:
            continue
        m = re.fullmatch(r"(\d+)\s*[-–:]\s*(\d+)", chunk)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            a = max(1, min(a, total))
            b = max(1, min(b, total))
            step = 1 if b >= a else -1
            for n in range(a, b + step, step):
                if n - 1 not in order:
                    order.append(n - 1)
            continue
        if chunk.isdigit():
            n = int(chunk)
            if 1 <= n <= total and n - 1 not in order:
                order.append(n - 1)
    return order or list(range(total))
def _textpage(title: str, body: str) -> dict:
    return {"kind": "text", "title": (title or "").strip()[:160], "text": (body or "").strip()}
def extract_doc_requests(text: str, total_images: int) -> tuple[str, list[dict]]:
    out: list[dict] = []
    source = text or ""
    def repl(m):
        header = (m.group(1) or "").strip()
        body = m.group(2) or ""
        if "|" in header:
            name_part, spec_part = header.split("|", 1)
        else:
            name_part, spec_part = header, "all"
        fname = sanitize_filename(name_part.strip(), ".pdf")
        ext = os.path.splitext(fname)[1].lower()
        if ext not in DOC_FORMATS:
            fname = os.path.splitext(fname)[0] + ".pdf"
        pages: list[dict] = []
        cursor = 0
        for tm in _TEXTPAGE_RE.finditer(body):
            before = body[cursor:tm.start()]
            for idx in parse_page_spec(before, total_images):
                pages.append({"kind": "image", "index": idx})
            pages.append(_textpage(tm.group(1), tm.group(2)))
            cursor = tm.end()
        tail = _TEXTPAGE_RE.sub("", body[cursor:]).strip()
        has_text_pages = any(p["kind"] == "text" for p in pages)
        if tail and not re.fullmatch(r"[\d\s,;\-–:]+|all|все|всё|\*", tail, re.IGNORECASE):
            pages.append(_textpage("", tail))
        elif not has_text_pages:
            for idx in parse_page_spec(tail or spec_part, total_images):
                pages.append({"kind": "image", "index": idx})
        if not pages:
            pages = [{"kind": "image", "index": i} for i in range(total_images)]
        out.append({"name": fname, "pages": pages})
        return ""
    plain = _DOC_BLOCK_RE.sub(repl, source)
    if not out:
        loose = list(_TEXTPAGE_RE.finditer(source))
        if loose:
            pages = [_textpage(tm.group(1), tm.group(2)) for tm in loose]
            head = source[:loose[0].start()].strip()
            title_line = ""
            for line in head.splitlines():
                clean = line.strip()
                if clean and len(clean) <= 120:
                    title_line = clean
                    break
            base = sanitize_filename(title_line or "presentation", ".pptx")
            base = os.path.splitext(base)[0] or "presentation"
            out.append({"name": base + ".pptx", "pages": pages})
            plain = _TEXTPAGE_RE.sub("", source)
    return re.sub(r"\n{3,}", "\n", plain).strip(), out
DOC_FORMATS = {
    ".pdf": "PDF", ".docx": "Word", ".xlsx": "Excel", ".pptx": "PowerPoint",
    ".html": "HTML", ".htm": "HTML", ".txt": "TXT", ".md": "Markdown",
    ".csv": "CSV", ".json": "JSON", ".zip": "ZIP",
}
_DOC_LIB_CACHE: dict[str, bool] = {}
def _lib_available(module: str) -> bool:
    if module in _DOC_LIB_CACHE:
        return _DOC_LIB_CACHE[module]
    try:
        __import__(module)
        ok = True
    except Exception:
        ok = False
    _DOC_LIB_CACHE[module] = ok
    return ok
def has_docx() -> bool:
    return _lib_available("docx")
def has_xlsx() -> bool:
    return _lib_available("openpyxl")
def has_pptx() -> bool:
    return _lib_available("pptx")
def format_supported(ext: str) -> bool:
    if ext == ".docx":
        return has_docx()
    if ext == ".xlsx":
        return has_xlsx()
    if ext == ".pptx":
        return has_pptx()
    return ext in DOC_FORMATS
def format_install_hint(ext: str) -> str:
    return {".docx": "pip install python-docx", ".xlsx": "pip install openpyxl",
            ".pptx": "pip install python-pptx"}.get(ext, "")
_FORMAT_PATTERNS = [
    (".pptx", r"(?i)\b(pptx|ppt|powerpoint|паверпоинт|поверпоинт|презентац\w*|слайд\w*|доклад\w*)\b"),
    (".docx", r"(?i)\b(docx|doc|word|ворд\w*|вордовск\w*|реферат\w*)\b"),
    (".xlsx", r"(?i)\b(xlsx|xls|excel|эксел\w*|ексел\w*)\b"),
    (".pdf", r"(?i)\b(pdf|пдф)\b|пдф"),
    (".html", r"(?i)\b(html|htm|веб-?страниц\w*|лендинг)\b"),
    (".zip", r"(?i)\b(zip|зип|архив\w*)\b"),
    (".csv", r"(?i)\bcsv\b"),
    (".json", r"(?i)\bjson\b"),
    (".md", r"(?i)\b(md|markdown|маркдаун)\b"),
    (".txt", r"(?i)\b(txt|текстов\w+\s+файл\w*|текстов\w+\s+документ\w*)\b"),
]
_DOC_ACTION_RE = re.compile(
    r"(?i)(сделай|сделать|создай|создать|собери|собрать|склей|склеить|объедини|объединить|"
    r"преврати|конвертируй|сохрани|оформи|сверстай|экспорт\w*|нужен|нужна|нужно|хочу|давай|"
    r"заверни|упакуй|подготовь|напиши|составь|в один файл|в документ|в файле|в файл)"
)
_DOC_NOUN_RE = re.compile(
    r"(?i)(документ\w*|файл\w*|презентац\w*|таблиц\w*|отч[её]т\w*|альбом\w*|книг\w*|слайд\w*|доклад\w*|реферат\w*)"
)
def detect_document_format(text: str) -> str | None:
    t = (text or "").strip()
    if not t:
        return None
    action = bool(_DOC_ACTION_RE.search(t)) or bool(_DOC_NOUN_RE.search(t)) or len(t) <= 45
    explicit = re.search(r"(?i)\.(pdf|docx|xlsx|pptx|html|htm|zip|csv|json|md|txt)\b", t)
    if explicit and action:
        ext = "." + explicit.group(1).lower()
        return ".html" if ext == ".htm" else ext
    for ext, pattern in _FORMAT_PATTERNS:
        if re.search(pattern, t) and action:
            return ext
    return None
def wants_images_from_user(text: str) -> bool:
    return bool(re.search(
        r"(?i)(из\s+(этих\s+)?(фото|картин|изображен|фоток)|мои\s+(фото|картинк)|"
        r"приложенн\w+|присланн\w+|эти\s+(фото|картинки|снимки)|скан\w*)",
        text or "",
    ))
_SLIDE_COUNT_RE = re.compile(r"(?i)(\d{1,2})\s*(?:слайд\w*|страниц\w*|штук)")
def requested_slide_count(text: str) -> int:
    m = _SLIDE_COUNT_RE.search(text or "")
    if m:
        return max(3, min(30, int(m.group(1))))
    return SLIDE_DEFAULT_COUNT
_RENAME_RE = re.compile(
    r"(?i)^\s*(переименуй|переименовать|назови|назвать|сохрани\s+как|название|имя\s+файла)\b"
)
_QUOTED_RE = re.compile(r"[\"'«“](.+?)[\"'»”]")
def parse_rename_request(text: str) -> str | None:
    t = (text or "").strip()
    if not _RENAME_RE.search(t):
        return None
    m = _QUOTED_RE.search(t)
    if m:
        return m.group(1).strip()
    cleaned = _RENAME_RE.sub("", t).strip()
    cleaned = re.sub(r"(?i)^(его|её|ее|этот|эту|файл|документ|в|на)\s+", "", cleaned).strip()
    cleaned = re.sub(r"(?i)^(его|её|ее|в|на)\s+", "", cleaned).strip()
    return cleaned or None
def prepare_image_payload(raw: bytes) -> dict | None:
    try:
        with Image.open(BytesIO(raw)) as src:
            img = ImageOps.exif_transpose(src)
            img.load()
            original = normalize_image_mode(img)
        store = original.copy()
        if CTX_STORE_SIDE > 0 and max(store.size) > CTX_STORE_SIDE:
            store.thumbnail((CTX_STORE_SIDE, CTX_STORE_SIDE), RESAMPLE)
        view = store.copy()
        if max(view.size) > NEURO_VISION_SIDE:
            view.thumbnail((NEURO_VISION_SIDE, NEURO_VISION_SIDE), RESAMPLE)
        vbuf = BytesIO()
        view.save(vbuf, "JPEG", quality=85, optimize=True)
        return {
            "store": store,
            "b64": base64.b64encode(vbuf.getvalue()).decode("utf-8"),
            "size": store.size,
        }
    except Exception:
        return None
def load_doc_image(store: Image.Image, limit: int | None = None) -> Image.Image | None:
    try:
        img = store.copy()
        side = DOC_IMAGE_SIDE if limit is None else limit
        if side > 0 and max(img.size) > side:
            img.thumbnail((side, side), RESAMPLE)
        return img
    except Exception:
        return None
def jpeg_stream(img: Image.Image, quality: int = 90) -> BytesIO:
    buf = BytesIO()
    normalize_image_mode(img).save(buf, "JPEG", quality=quality, optimize=True)
    buf.seek(0)
    return buf
def split_bullet_lines(body: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for raw in (body or "").splitlines():
        if not raw.strip():
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        level = 1 if indent >= 2 else 0
        line = raw.strip()
        line = re.sub(r"^[-*•·—–]\s*", "", line)
        line = re.sub(r"^\d+[.)]\s*", "", line)
        if line:
            out.append((level, line[:220]))
    return out
def render_text_page(title: str, body: str) -> Image.Image:
    width, height = 1240, 1754
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    margin = 90
    max_w = width - 2 * margin
    y = margin
    if title:
        tfont = get_font(46)
        for line in wrap_text(draw, title, tfont, max_w)[:4]:
            draw.text((margin, y), line, font=tfont, fill=(20, 20, 20))
            y += 60
        draw.line([(margin, y + 10), (width - margin, y + 10)], fill=(180, 180, 180), width=2)
        y += 44
    font = get_text_font(DOC_TEXT_FONT_SIZE)
    line_h = int(DOC_TEXT_FONT_SIZE * 1.45)
    for level, line in split_bullet_lines(body) or [(0, x) for x in (body or "").splitlines() if x.strip()]:
        prefix = "• " if level == 0 else "   – "
        for wrapped in wrap_text(draw, prefix + line, font, max_w):
            if y + line_h > height - margin:
                return img
            draw.text((margin, y), wrapped, font=font, fill=(25, 25, 25))
            y += line_h
    return img
def collect_pages(pages: list[dict], images: list[dict]) -> tuple[list[dict], int]:
    resolved: list[dict] = []
    skipped = 0
    for page in pages[:DOC_MAX_PAGES]:
        if page.get("kind") == "text":
            resolved.append({"kind": "text", "title": page.get("title", ""), "text": page.get("text", "")})
            continue
        idx = int(page.get("index", -1))
        if 0 <= idx < len(images):
            resolved.append({"kind": "image", "index": idx})
        else:
            skipped += 1
    return resolved, skipped
def build_pdf(pages: list[dict], images: list[dict]) -> bytes:
    prepared: list[Image.Image] = []
    try:
        for page in pages:
            if page["kind"] == "text":
                prepared.append(render_text_page(page.get("title", ""), page.get("text", "")))
            else:
                img = load_doc_image(images[page["index"]]["store"])
                if img is not None:
                    prepared.append(img)
        if not prepared:
            raise ValueError("нет пригодных страниц")
        buf = BytesIO()
        prepared[0].save(buf, "PDF", save_all=True, append_images=prepared[1:],
                         resolution=PDF_DPI, quality=PDF_JPEG_QUALITY,
                         title="Memofey document", producer="Memofey")
        return buf.getvalue()
    finally:
        for im in prepared:
            try:
                im.close()
            except Exception:
                pass
def build_docx(pages: list[dict], images: list[dict]) -> bytes:
    from docx import Document
    from docx.shared import Inches
    document = Document()
    added = 0
    for page in pages:
        if page["kind"] == "text":
            if page.get("title"):
                document.add_heading(page["title"], level=1)
            bullets = split_bullet_lines(page.get("text") or "")
            if bullets:
                for level, line in bullets:
                    style = "List Bullet" if level == 0 else "List Bullet 2"
                    try:
                        document.add_paragraph(line, style=style)
                    except Exception:
                        document.add_paragraph(("• " if level == 0 else "   – ") + line)
            else:
                for paragraph in (page.get("text") or "").split("\n"):
                    if paragraph.strip():
                        document.add_paragraph(paragraph)
            added += 1
            continue
        img = load_doc_image(images[page["index"]]["store"])
        if img is None:
            continue
        stream = jpeg_stream(img, PDF_JPEG_QUALITY)
        try:
            w, h = img.size
            if w >= h:
                document.add_picture(stream, width=Inches(6.3))
            else:
                document.add_picture(stream, height=Inches(8.4))
            added += 1
        finally:
            stream.close()
            img.close()
    if not added:
        raise ValueError("нет пригодных страниц")
    buf = BytesIO()
    document.save(buf)
    return buf.getvalue()
def build_xlsx(pages: list[dict], images: list[dict]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as XLImage
    wb = Workbook()
    ws = wb.active
    ws.title = "Document"
    ws.column_dimensions["A"].width = 40
    ws.column_dimensions["B"].width = 120
    row = 1
    added = 0
    streams: list[BytesIO] = []
    try:
        for page in pages:
            if page["kind"] == "text":
                if page.get("title"):
                    ws.cell(row=row, column=1, value=page["title"])
                    row += 1
                for level, line in split_bullet_lines(page.get("text") or ""):
                    ws.cell(row=row, column=1, value=("    " if level else "") + line[:32000])
                    row += 1
                row += 1
                added += 1
                continue
            img = load_doc_image(images[page["index"]]["store"], 1200)
            if img is None:
                continue
            stream = jpeg_stream(img, 85)
            streams.append(stream)
            xl_img = XLImage(stream)
            xl_img.width, xl_img.height = img.size
            ws.cell(row=row, column=1, value=images[page["index"]]["name"])
            ws.add_image(xl_img, f"B{row}")
            rows_needed = max(6, int(img.size[1] / 19) + 2)
            for r in range(row, row + rows_needed):
                ws.row_dimensions[r].height = 15
            row += rows_needed
            added += 1
            img.close()
        if not added:
            raise ValueError("нет пригодных страниц")
        buf = BytesIO()
        wb.save(buf)
        return buf.getvalue()
    finally:
        for stream in streams:
            try:
                stream.close()
            except Exception:
                pass
def _hex_rgb(value: str, fallback: tuple[int, int, int]):
    from pptx.dml.color import RGBColor
    try:
        clean = value.strip().lstrip("#")
        if len(clean) == 6:
            return RGBColor(int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))
    except Exception:
        pass
    return RGBColor(*fallback)
def _slide_body_size(bullets: list[tuple[int, str]]) -> int:
    count = len(bullets)
    longest = max((len(t) for _, t in bullets), default=0)
    size = 24
    if count > 6:
        size = 20
    if count > 8:
        size = 18
    if longest > 110:
        size = min(size, 19)
    if longest > 160:
        size = min(size, 17)
    return size
def build_pptx(pages: list[dict], images: list[dict]) -> bytes:
    from pptx import Presentation
    from pptx.util import Inches, Pt
    from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
    accent = _hex_rgb(SLIDE_ACCENT, (31, 78, 121))
    bg = _hex_rgb(SLIDE_BG, (255, 255, 255))
    body_color = _hex_rgb(SLIDE_TEXT, (34, 34, 34))
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    sw, sh = prs.slide_width, prs.slide_height
    added = 0
    total = len(pages)
    for index, page in enumerate(pages, start=1):
        slide = prs.slides.add_slide(blank)
        try:
            slide.background.fill.solid()
            slide.background.fill.fore_color.rgb = bg
        except Exception:
            pass
        if page["kind"] == "text":
            title = (page.get("title") or "").strip()
            bullets = split_bullet_lines(page.get("text") or "")
            is_title_slide = index == 1 and len(bullets) <= 3
            bar = slide.shapes.add_textbox(Inches(0.0), Inches(0.0), sw, Inches(1.35))
            try:
                bar.fill.solid()
                bar.fill.fore_color.rgb = accent
                bar.line.fill.background()
            except Exception:
                pass
            tf = bar.text_frame
            tf.word_wrap = True
            tf.margin_left = Inches(0.55)
            tf.margin_right = Inches(0.55)
            tf.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf.text = title or f"Слайд {index}"
            p = tf.paragraphs[0]
            p.alignment = PP_ALIGN.LEFT
            p.font.size = Pt(30 if len(title) < 60 else 24)
            p.font.bold = True
            p.font.color.rgb = _hex_rgb("FFFFFF", (255, 255, 255))
            p.font.name = "Calibri"
            if bullets:
                body = slide.shapes.add_textbox(Inches(0.7), Inches(1.75),
                                                sw - Inches(1.4), sh - Inches(2.5))
                btf = body.text_frame
                btf.word_wrap = True
                btf.clear()
                size = _slide_body_size(bullets)
                for i, (level, line) in enumerate(bullets[:SLIDE_MAX_BULLETS]):
                    para = btf.paragraphs[0] if i == 0 else btf.add_paragraph()
                    para.text = ("• " if level == 0 else "– ") + line
                    para.level = min(level, 4)
                    para.alignment = PP_ALIGN.LEFT
                    para.space_after = Pt(10)
                    para.font.size = Pt(size if level == 0 else size - 2)
                    para.font.color.rgb = body_color
                    para.font.name = "Calibri"
            elif page.get("text"):
                body = slide.shapes.add_textbox(Inches(0.7), Inches(1.75),
                                                sw - Inches(1.4), sh - Inches(2.5))
                btf = body.text_frame
                btf.word_wrap = True
                btf.clear()
                lines = [x.strip() for x in page["text"].splitlines() if x.strip()]
                for i, line in enumerate(lines[:14]):
                    para = btf.paragraphs[0] if i == 0 else btf.add_paragraph()
                    para.text = line
                    para.font.size = Pt(20)
                    para.font.color.rgb = body_color
                    para.font.name = "Calibri"
            if is_title_slide:
                try:
                    body_shape = slide.shapes[-1]
                    body_shape.top = Inches(2.6)
                    for para in body_shape.text_frame.paragraphs:
                        para.font.size = Pt(26)
                except Exception:
                    pass
            num = slide.shapes.add_textbox(sw - Inches(1.5), sh - Inches(0.75), Inches(1.1), Inches(0.45))
            ntf = num.text_frame
            ntf.text = f"{index} / {total}"
            ntf.paragraphs[0].alignment = PP_ALIGN.RIGHT
            ntf.paragraphs[0].font.size = Pt(12)
            ntf.paragraphs[0].font.color.rgb = accent
            if page.get("text"):
                try:
                    slide.notes_slide.notes_text_frame.text = (
                        (title + "\n" if title else "") + page["text"]
                    )
                except Exception:
                    pass
            added += 1
            continue
        img = load_doc_image(images[page["index"]]["store"], PPTX_IMAGE_SIDE)
        if img is None:
            continue
        stream = jpeg_stream(img, PPTX_JPEG_QUALITY)
        try:
            iw, ih = img.size
            scale = min((sw - Inches(0.4)) / iw, (sh - Inches(0.4)) / ih)
            new_w, new_h = int(iw * scale), int(ih * scale)
            slide.shapes.add_picture(stream, int((sw - new_w) / 2), int((sh - new_h) / 2),
                                     width=new_w, height=new_h)
            added += 1
        finally:
            stream.close()
            img.close()
    if not added:
        raise ValueError("нет пригодных слайдов")
    buf = BytesIO()
    prs.save(buf)
    return buf.getvalue()
def html_escape(text: str) -> str:
    return ((text or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))
def build_html(pages: list[dict], images: list[dict], title: str) -> bytes:
    parts = [
        '<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>{html_escape(title)}</title><style>",
        "body{margin:0;background:#111;color:#eee;font-family:Segoe UI,Arial,sans-serif}",
        "main{max-width:1100px;margin:0 auto;padding:24px}",
        "section{background:#1b1b1b;border-radius:14px;padding:18px;margin:0 0 22px}",
        "img{max-width:100%;height:auto;display:block;margin:0 auto;border-radius:10px}",
        "h1{font-size:28px}h2{font-size:22px;margin:0 0 12px}",
        "ul{margin:0;padding-left:22px;line-height:1.6}li{margin:4px 0}",
        "p{line-height:1.55;white-space:pre-wrap}small{color:#999;display:block;margin-top:10px}",
        "</style></head><body><main>", f"<h1>{html_escape(title)}</h1>",
    ]
    added = 0
    for page in pages:
        if page["kind"] == "text":
            parts.append("<section>")
            if page.get("title"):
                parts.append(f"<h2>{html_escape(page['title'])}</h2>")
            bullets = split_bullet_lines(page.get("text") or "")
            if bullets:
                parts.append("<ul>")
                for level, line in bullets:
                    style = ' style="margin-left:18px"' if level else ""
                    parts.append(f"<li{style}>{html_escape(line)}</li>")
                parts.append("</ul>")
            else:
                parts.append(f"<p>{html_escape(page.get('text') or '')}</p>")
            parts.append("</section>")
            added += 1
            continue
        img = load_doc_image(images[page["index"]]["store"])
        if img is None:
            continue
        stream = jpeg_stream(img, 86)
        try:
            b64 = base64.b64encode(stream.getvalue()).decode("ascii")
            name = html_escape(images[page["index"]]["name"])
            parts.append(f'<section><img src="data:image/jpeg;base64,{b64}" alt="{name}">'
                         f"<small>{name}</small></section>")
            added += 1
        finally:
            stream.close()
            img.close()
    if not added:
        raise ValueError("нет содержимого")
    parts.append("</main></body></html>")
    return "".join(parts).encode("utf-8")
def build_plain(pages: list[dict], images: list[dict], ext: str) -> bytes:
    chunks: list[str] = []
    counter = 0
    for page in pages:
        if page["kind"] == "text":
            if page.get("title"):
                chunks.append(("## " if ext == ".md" else "") + page["title"])
            bullets = split_bullet_lines(page.get("text") or "")
            if bullets:
                chunks.append("\n".join(("  - " if lvl else "- ") + line for lvl, line in bullets))
            else:
                chunks.append(page.get("text") or "")
            continue
        counter += 1
        name = images[page["index"]]["name"]
        chunks.append(f"![{name}]({name})" if ext == ".md" else f"[Изображение {counter}: {name}]")
    if not chunks:
        raise ValueError("нет содержимого")
    return "\n".join(chunks).encode("utf-8")
def build_csv(pages: list[dict], images: list[dict]) -> bytes:
    rows: list[list[str]] = [["type", "title_or_name", "content"]]
    for page in pages:
        if page["kind"] == "text":
            rows.append(["text", page.get("title", ""), (page.get("text") or "").replace("\n", " ")])
        else:
            rows.append(["image", images[page["index"]]["name"], ""])
    if len(rows) <= 1:
        raise ValueError("нет содержимого")
    sio = io.StringIO(newline="")
    csv_mod.writer(sio, delimiter=";").writerows(rows)
    return sio.getvalue().encode("utf-8-sig")
def build_json_doc(pages: list[dict], images: list[dict]) -> bytes:
    items = []
    for page in pages:
        if page["kind"] == "text":
            items.append({"type": "text", "title": page.get("title", ""), "text": page.get("text", "")})
        else:
            items.append({"type": "image", "name": images[page["index"]]["name"]})
    if not items:
        raise ValueError("нет содержимого")
    return json.dumps({"pages": items}, ensure_ascii=False, indent=2).encode("utf-8")
def build_zip(pages: list[dict], images: list[dict]) -> bytes:
    buf = BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        used: set[str] = set()
        text_parts: list[str] = []
        for page in pages:
            if page["kind"] == "text":
                if page.get("title"):
                    text_parts.append(page["title"])
                text_parts.append(page.get("text") or "")
                continue
            item = images[page["index"]]
            name = sanitize_filename(item["name"], ".jpg")
            base, ext = os.path.splitext(name)
            candidate, n = name, 1
            while candidate in used:
                n += 1
                candidate = f"{base}_{n}{ext or '.jpg'}"
            used.add(candidate)
            img = load_doc_image(item["store"]) or item["store"]
            stream = jpeg_stream(img, PDF_JPEG_QUALITY)
            try:
                zf.writestr(candidate, stream.getvalue())
            finally:
                stream.close()
            count += 1
        if text_parts:
            zf.writestr("notes.txt", "\n".join(text_parts).encode("utf-8"))
            count += 1
    if not count:
        raise ValueError("нет содержимого")
    return buf.getvalue()
def build_document(ext: str, pages: list[dict], images: list[dict], title: str) -> bytes:
    if ext == ".pdf":
        return build_pdf(pages, images)
    if ext == ".docx":
        return build_docx(pages, images)
    if ext == ".xlsx":
        return build_xlsx(pages, images)
    if ext == ".pptx":
        return build_pptx(pages, images)
    if ext in (".html", ".htm"):
        return build_html(pages, images, title)
    if ext in (".txt", ".md"):
        return build_plain(pages, images, ext)
    if ext == ".csv":
        return build_csv(pages, images)
    if ext == ".json":
        return build_json_doc(pages, images)
    if ext == ".zip":
        return build_zip(pages, images)
    raise ValueError(f"формат {ext} не поддерживается")
def document_mime(ext: str) -> str:
    return {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".html": "text/html", ".htm": "text/html", ".txt": "text/plain", ".md": "text/markdown",
        ".csv": "text/csv", ".json": "application/json", ".zip": "application/zip",
    }.get(ext, "application/octet-stream")
def fallback_text_pages(reply: str, user_text: str, count: int) -> list[dict]:
    text = clean_response(reply or "")
    if not text:
        return []
    topic = re.sub(r"(?i)^(сделай|создай|собери|подготовь|напиши|составь)\s+", "", (user_text or "").strip())
    topic = re.sub(r"(?i)\b(презентац\w*|доклад\w*|слайд\w*|pptx|pdf|docx)\b", "", topic).strip(" ,.-")
    title = (topic or "Презентация")[:90].capitalize()
    blocks: list[tuple[str, list[str]]] = []
    current_title = ""
    current_lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        heading = re.match(r"^(?:\d+[.)]\s+)?([A-ZА-ЯЁ][^.!?]{2,70}):$", line)
        if heading:
            if current_title or current_lines:
                blocks.append((current_title, current_lines))
            current_title = heading.group(1).strip()
            current_lines = []
            continue
        current_lines.append(line)
    if current_title or current_lines:
        blocks.append((current_title, current_lines))
    pages: list[dict] = [{"kind": "text", "title": title, "text": "- " + (topic or "Обзор темы")}]
    if len(blocks) >= 2:
        for head, lines in blocks[:count]:
            body = "\n".join("- " + re.sub(r"^[-*•]\s*", "", x) for x in lines[:SLIDE_MAX_BULLETS])
            pages.append({"kind": "text", "title": head or f"Раздел {len(pages)}", "text": body})
    else:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
        per = max(2, min(5, len(sentences) // max(1, count - 1) or 3))
        for i in range(0, len(sentences), per):
            chunk = sentences[i:i + per]
            if not chunk:
                continue
            head = chunk[0][:70]
            body = "\n".join("- " + s[:200] for s in chunk)
            pages.append({"kind": "text", "title": head, "text": body})
            if len(pages) >= count + 1:
                break
    return pages[:count + 2]
async def deliver_document(context, chat_id: int, name: str, data: bytes, pages: int, note: str = "") -> bool:
    if len(data) > TELEGRAM_FILE_LIMIT:
        try:
            await context.bot.send_message(chat_id, "❌ Файл больше 49 МБ. Уменьши число страниц или смени формат.")
        except TelegramError:
            pass
        return False
    ext = os.path.splitext(name)[1].lower()
    link = await sb_upload(f"agent/{chat_id}/{uuid.uuid4().hex[:8]}_{name}", data, document_mime(ext))
    caption = f"📄 {name} · {DOC_FORMATS.get(ext, 'Файл')} · страниц: {pages} · {len(data) // 1024} КБ"
    if note:
        caption += f"\n{note}"
    if link:
        caption += f"\n☁️ {link}"
    bio = BytesIO(data)
    bio.name = name
    try:
        await context.bot.send_document(chat_id, document=bio, caption=caption[:1024])
        return True
    except RetryAfter as exc:
        await asyncio.sleep(exc.retry_after + 0.5)
        bio.seek(0)
        try:
            await context.bot.send_document(chat_id, document=bio, caption=caption[:1024])
            return True
        except TelegramError:
            return False
    except TelegramError:
        try:
            await context.bot.send_message(chat_id, f"❌ Не удалось отправить файл {name}.")
        except TelegramError:
            pass
        return False
    finally:
        bio.close()
async def execute_rename_tool(context, chat_id: int, user_id: int, args: dict) -> dict:
    new_name = str(args.get("new_name") or "").strip()
    if not new_name:
        return {"ok": False, "error": "Не указано новое имя."}
    doc = await asyncio.to_thread(ctx_last_document, user_id)
    if not doc or not doc.get("data_b64"):
        return {"ok": False, "error": "Нет последнего сохранённого документа для переименования."}
    old_ext = os.path.splitext(doc.get("name") or "")[1].lower()
    new_ext = os.path.splitext(new_name)[1].lower()
    if new_ext not in DOC_FORMATS:
        new_name = new_name + old_ext
    new_name = sanitize_filename(new_name, old_ext or ".pdf")
    try:
        data = base64.b64decode(doc["data_b64"])
    except Exception:
        return {"ok": False, "error": "Не удалось прочитать сохранённый документ."}
    ok = await deliver_document(context, chat_id, new_name, data, int(doc.get("pages") or 0))
    if not ok:
        return {"ok": False, "error": "Не удалось отправить переименованный документ."}
    await asyncio.to_thread(ctx_set_last_document, user_id, new_name, data, int(doc.get("pages") or 0))
    return {"ok": True, "name": new_name, "pages": int(doc.get("pages") or 0)}
async def assemble_document(context, chat_id: int, user_id: int, name: str,
                            pages: list[dict], images: list[dict], status=None) -> tuple[bool, str]:
    ext = os.path.splitext(name)[1].lower()
    if ext not in DOC_FORMATS:
        ext = ".pdf"
        name = os.path.splitext(name)[0] + ext
    if not format_supported(ext):
        fallback = ".html" if ext == ".pptx" else ".pdf"
        try:
            if status is not None:
                await status.edit_text(
                    f"⚠️ Для {ext} нужна библиотека ({format_install_hint(ext)}). Собираю {fallback.upper()}.")
        except TelegramError:
            pass
        ext = fallback
        name = os.path.splitext(name)[0] + ext
    resolved, skipped = collect_pages(pages, images)
    if not resolved and images:
        resolved = [{"kind": "image", "index": i} for i in range(len(images))]
    if not resolved:
        message = "❌ Нет содержимого для документа."
        try:
            if status is not None:
                await status.edit_text(message)
            else:
                await context.bot.send_message(chat_id, message)
        except TelegramError:
            pass
        return False, message
    note = f"Пропущено страниц: {skipped}. " if skipped else ""
    if len(pages) > DOC_MAX_PAGES:
        note += f"Обрезано до {DOC_MAX_PAGES} страниц."
    title = os.path.splitext(name)[0].replace("_", " ")
    try:
        data = await asyncio.to_thread(build_document, ext, resolved, images, title)
    except Exception as exc:
        message = f"❌ Не удалось собрать {name}: {str(exc)[:180]}"
        try:
            if status is not None:
                await status.edit_text(message)
            else:
                await context.bot.send_message(chat_id, message)
        except TelegramError:
            pass
        return False, message
    ok = await deliver_document(context, chat_id, name, data, len(resolved), note.strip())
    if ok:
        await asyncio.to_thread(ctx_set_last_document, user_id, name, data, len(resolved))
        return ok, f"{name} ({len(resolved)} стр.)"
    return False, f"{name} (ошибка отправки)"
async def auto_build_document(context, chat_id: int, user_id: int, ext: str,
                              user_text: str, status=None) -> tuple[bool, str]:
    images = await asyncio.to_thread(ctx_images, user_id)
    if not images:
        text = "📄 Сначала пришли картинки, затем повтори запрос."
        try:
            if status is not None:
                await status.edit_text(text)
            else:
                await context.bot.send_message(chat_id, text, reply_markup=NEURO_KB)
        except TelegramError:
            pass
        return False, text
    label = DOC_FORMATS.get(ext, ext)
    try:
        if status is None:
            status = await context.bot.send_message(chat_id, f"📄 Собираю {label} из {len(images)} изображений…")
        else:
            await status.edit_text(f"📄 Собираю {label} из {len(images)} изображений…")
    except TelegramError:
        pass
    name_match = re.search(r"([0-9A-Za-zА-Яа-яЁё _\-]{2,60})" + re.escape(ext), user_text or "", re.IGNORECASE)
    base = name_match.group(1).strip() if name_match else "document"
    name = sanitize_filename(base + ext, ext)
    pages = [{"kind": "image", "index": i} for i in range(len(images))]
    return await assemble_document(context, chat_id, user_id, name, pages, images, status)
def _stream_worker(cfg: dict, payload: dict, queue: asyncio.Queue, loop, stop: threading.Event) -> None:
    def put(item) -> None:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, item)
        except RuntimeError:
            pass
    headers = {"Authorization": f"Bearer {cfg['key']}", "Content-Type": "application/json",
               "Accept": "text/event-stream", **HTTP_HEADERS}
    parts: list[str] = []
    reasoning_chars = 0
    usage: dict | None = None
    try:
        with SESSION.post(cfg["url"], headers=headers, json=payload, stream=True,
                          timeout=(CONNECT_TIMEOUT, READ_TIMEOUT)) as resp:
            if resp.status_code != 200:
                try:
                    err = resp.json().get("error", {})
                    msg = err.get("message") if isinstance(err, dict) else str(err)
                except ValueError:
                    msg = resp.text[:200]
                put({"type": "error", "message": f"HTTP {resp.status_code}: {str(msg)[:180]}",
                     "status": resp.status_code, "retryable": resp.status_code == 429 or resp.status_code >= 500})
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
                if chunk.get("usage"):
                    usage = chunk["usage"]
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                rp = delta.get("reasoning_content") or delta.get("reasoning") or ""
                if rp:
                    reasoning_chars += len(rp)
                piece = delta.get("content") or ""
                if piece:
                    parts.append(piece)
                    put({"type": "delta", "text": piece})
            put({"type": "done", "text": "".join(parts), "usage": usage, "reasoning_chars": reasoning_chars})
    except requests.exceptions.RequestException as exc:
        put({"type": "error", "message": f"Сеть: {str(exc)[:150]}", "status": 0, "retryable": True})
    except Exception as exc:
        put({"type": "error", "message": str(exc)[:150], "status": 0, "retryable": False})
async def llm_stream_chat(cfg: dict, messages: list, temperature: float, max_tokens: int,
                          thinking: bool, on_delta=None, user_id: int | None = None) -> dict:
    if not cfg["key"]:
        env = "APILSIN_API_KEY" if cfg["provider"] == "apilsin" else "GROQ_API_KEY"
        return {"content": "", "error": f"Не задан {env}."}
    payload = _build_payload(cfg, messages, temperature, max_tokens, thinking, stream=True)
    loop = asyncio.get_running_loop()
    last_error = "Неизвестная ошибка провайдера."
    for attempt in range(3):
        started = time.monotonic()
        queue: asyncio.Queue = asyncio.Queue()
        stop = threading.Event()
        worker = asyncio.create_task(asyncio.to_thread(_stream_worker, cfg, dict(payload), queue, loop, stop))
        acc: list[str] = []
        error_item = done_item = None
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
                done_item = item
                break
        stop.set()
        try:
            await asyncio.wait_for(asyncio.shield(worker), timeout=5)
        except Exception:
            pass
        elapsed = max(0.001, time.monotonic() - started)
        if done_item is not None:
            text = (done_item.get("text") or "".join(acc)).strip()
            if text:
                usage = done_item.get("usage") or {}
                tin, tout, treas = _extract_usage(usage)
                estimated = not usage
                if estimated:
                    tin = messages_token_estimate(messages)
                    tout = estimate_tokens(text) + (done_item.get("reasoning_chars", 0) // 3)
                if treas and tout < treas:
                    tout = treas
                record_usage(cfg["provider"], cfg["model"], tin, tout, treas, estimated, user_id)
                return {"content": text, "error": None, "tokens_in": tin, "tokens_out": tout,
                        "tokens_reason": treas, "estimated": estimated, "elapsed": elapsed}
            last_error = "Модель вернула пустой ответ."
            if attempt < 2:
                await asyncio.sleep(1.5)
                continue
            return {"content": "", "error": last_error}
        status = int((error_item or {}).get("status") or 0)
        last_error = str((error_item or {}).get("message") or "сбой стрима")
        low = last_error.lower()
        if status in (401, 403):
            env = "APILSIN_API_KEY" if cfg["provider"] == "apilsin" else "GROQ_API_KEY"
            return {"content": "", "error": last_error + f" — проверь {env}."}
        if status == 402:
            return {"content": "", "error": last_error + " — недостаточно средств на балансе Apilsin."}
        if status == 400:
            if attempt < 2 and _degrade_payload(payload, low):
                continue
            return {"content": "", "error": last_error}
        if (error_item or {}).get("retryable") and attempt < 2:
            await asyncio.sleep(2.0 + attempt * 2)
            continue
        return {"content": "", "error": last_error}
    return {"content": "", "error": last_error}
def _tavily_search_sync(query: str) -> dict:
    if not TAVILY_API_KEY:
        return {"error": "Не задан TAVILY_API_KEY."}
    payload = {"query": query[:400], "max_results": SEARCH_MAX_RESULTS,
               "search_depth": SEARCH_DEPTH, "include_answer": False}
    headers = {"Authorization": f"Bearer {TAVILY_API_KEY}", "Content-Type": "application/json", **HTTP_HEADERS}
    last_error = "Tavily недоступен."
    for attempt in range(2):
        try:
            resp = SESSION.post(TAVILY_URL, headers=headers, json=payload,
                                timeout=(CONNECT_TIMEOUT, SEARCH_TIMEOUT))
        except requests.exceptions.RequestException as exc:
            last_error = f"Сеть: {str(exc)[:120]}"
            if attempt == 0:
                time.sleep(2)
                continue
            return {"error": last_error}
        if resp.status_code == 200:
            try:
                data = resp.json()
            except ValueError:
                return {"error": "Tavily вернул некорректный ответ."}
            results = [{"title": str(r.get("title") or "")[:200], "url": str(r.get("url") or "")[:300],
                        "content": str(r.get("content") or "")[:SEARCH_SNIPPET_LEN]}
                       for r in (data.get("results") or [])[:SEARCH_MAX_RESULTS]]
            return {"results": results, "answer": str(data.get("answer") or "")[:500]}
        if resp.status_code in (401, 403):
            return {"error": f"Ключ Tavily отклонён (HTTP {resp.status_code})."}
        if resp.status_code in (429, 432, 433):
            return {"error": "Лимит запросов Tavily исчерпан."}
        last_error = f"HTTP {resp.status_code}: {resp.text[:120]}"
        if resp.status_code >= 500 and attempt == 0:
            time.sleep(2)
            continue
        return {"error": last_error}
    return {"error": last_error}
async def tavily_search(query: str) -> dict:
    return await asyncio.to_thread(_tavily_search_sync, query)
def _tool_worker(cfg: dict, payload: dict, queue: asyncio.Queue, loop, stop: threading.Event) -> None:
    def put(item) -> None:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, item)
        except RuntimeError:
            pass
    headers = {"Authorization": f"Bearer {cfg['key']}", "Content-Type": "application/json", **HTTP_HEADERS}
    try:
        with SESSION.post(cfg["url"], headers=headers, json=payload,
                          timeout=(CONNECT_TIMEOUT, READ_TIMEOUT)) as resp:
            if resp.status_code != 200:
                try:
                    err = resp.json().get("error", {})
                    msg = err.get("message") if isinstance(err, dict) else str(err)
                except ValueError:
                    msg = resp.text[:200]
                put({"type": "error", "message": f"HTTP {resp.status_code}: {str(msg)[:180]}",
                     "status": resp.status_code})
                return
            data = resp.json()
            choice = (data.get("choices") or [{}])[0]
            message = choice.get("message") or {}
            calls = []
            for i, tc in enumerate(message.get("tool_calls") or []):
                fn = tc.get("function") or {}
                if fn.get("name"):
                    calls.append({"id": tc.get("id") or f"call_{i}", "type": "function",
                                  "function": {"name": fn["name"], "arguments": fn.get("arguments") or "{}"}})
            put({"type": "done", "text": message.get("content") or "", "usage": data.get("usage") or {},
                 "reasoning_chars": len(message.get("reasoning_content") or message.get("reasoning") or ""),
                 "tool_calls": calls})
    except requests.exceptions.RequestException as exc:
        put({"type": "error", "message": f"Сеть: {str(exc)[:150]}", "status": 0})
    except Exception as exc:
        put({"type": "error", "message": str(exc)[:150], "status": 0})
async def llm_chat_tools(cfg: dict, messages: list, temperature: float, max_tokens: int,
                         thinking: bool, user_id: int | None = None,
                         tools: list | None = None) -> dict:
    payload = _build_payload(cfg, messages, temperature, max_tokens, thinking, stream=False)
    tool_list = [t for t in (tools or [SEARCH_TOOL]) if isinstance(t, dict)]
    if not tool_list:
        return {"content": "", "tool_calls": [], "error": "Нет доступных инструментов.", "no_tools": True}
    payload["tools"] = tool_list
    payload["tool_choice"] = "auto"
    loop = asyncio.get_running_loop()
    started = time.monotonic()
    last_error = "Неизвестная ошибка провайдера."
    for attempt in range(3):
        queue: asyncio.Queue = asyncio.Queue()
        stop = threading.Event()
        worker = asyncio.create_task(asyncio.to_thread(_tool_worker, cfg, dict(payload), queue, loop, stop))
        item = await queue.get()
        stop.set()
        try:
            await asyncio.wait_for(asyncio.shield(worker), timeout=5)
        except Exception:
            pass
        if item.get("type") == "done":
            usage = item.get("usage") or {}
            tin, tout, treas = _extract_usage(usage)
            estimated = not usage
            text = (item.get("text") or "").strip()
            if estimated:
                tin = messages_token_estimate(messages)
                tout = estimate_tokens(text) + (item.get("reasoning_chars", 0) // 3)
            record_usage(cfg["provider"], cfg["model"], tin, tout, treas, estimated, user_id)
            return {"content": text, "tool_calls": item.get("tool_calls") or [], "tokens_in": tin,
                    "tokens_out": tout, "tokens_reason": treas, "estimated": estimated,
                    "elapsed": time.monotonic() - started, "error": None}
        status = int(item.get("status") or 0)
        last_error = str(item.get("message") or "сбой запроса")
        low = last_error.lower()
        if status == 400:
            if "tool" in low:
                return {"error": "Модель не поддерживает инструменты.", "no_tools": True}
            if attempt < 2 and _degrade_payload(payload, low):
                continue
            return {"error": last_error}
        if status in (401, 403, 402):
            return {"error": last_error}
        if attempt < 2:
            await asyncio.sleep(2.0 + attempt * 2)
            continue
        return {"error": last_error}
    return {"error": last_error}
async def neuro_run(cfg: dict, settings: dict, messages: list, max_tokens: int,
                    agent_mode: bool, status, user_id: int, context=None, chat_id: int | None = None) -> dict:
    search_on = bool(settings.get("search")) and bool(TAVILY_API_KEY) and is_admin(user_id)
    rename_tool_on = bool(agent_mode) and context is not None and chat_id is not None
    totals = {"tokens_in": 0, "tokens_out": 0, "tokens_reason": 0, "elapsed": 0.0, "estimated": False}
    sources: list[str] = []
    tool_docs: list[str] = []
    tools_unavailable = False
    state = {"last_edit": 0.0, "last_len": 0}
    async def on_delta(text: str) -> None:
        now = time.monotonic()
        shown = clean_response(text)
        if agent_mode:
            shown = re.split(r"===(?:FILE|DOC|PDF|PPTX|TEXTPAGE):", shown)[0].strip() or "📦 Готовлю документ…"
        if not shown or len(shown) < 40:
            return
        if now - state["last_edit"] < STREAM_EDIT_INTERVAL or len(shown) - state["last_len"] < 20:
            return
        state["last_edit"] = now
        state["last_len"] = len(shown)
        try:
            await status.edit_text(shown[:3900] + " ▌")
        except RetryAfter as exc:
            state["last_edit"] = now + min(float(exc.retry_after), 10.0)
        except TelegramError:
            pass
    def accumulate(res: dict) -> None:
        totals["tokens_in"] += int(res.get("tokens_in") or 0)
        totals["tokens_out"] += int(res.get("tokens_out") or 0)
        totals["tokens_reason"] += int(res.get("tokens_reason") or 0)
        totals["elapsed"] += float(res.get("elapsed") or 0)
        totals["estimated"] = totals["estimated"] or bool(res.get("estimated"))
    work = list(messages)
    base_system = work[0].get("content", "") if work else ""
    suffix = ""
    if search_on:
        suffix += SEARCH_SYSTEM_SUFFIX
    if rename_tool_on:
        suffix += AGENT_TOOLS_SUFFIX
    if suffix:
        work[0] = {"role": "system", "content": base_system + suffix}
    max_rounds = SEARCH_MAX_ROUNDS if search_on else 1
    for round_no in range(max_rounds + 1):
        use_tools = (search_on or rename_tool_on) and round_no < max_rounds
        if use_tools:
            tools = []
            if search_on:
                tools.append(SEARCH_TOOL)
            if rename_tool_on:
                tools.append(RENAME_TOOL)
            res = await llm_chat_tools(cfg, work, float(settings["temperature"]), max_tokens,
                                       bool(settings["thinking"]), user_id, tools)
            if res.get("no_tools"):
                search_on = rename_tool_on = use_tools = False
                tools_unavailable = True
                work[0] = {"role": "system", "content": base_system}
            elif res.get("error"):
                return {"content": "", "error": res["error"], "sources": sources, "tool_docs": tool_docs,
                        "tools_unavailable": tools_unavailable, **totals}
        if not use_tools:
            res = await llm_stream_chat(cfg, work, float(settings["temperature"]), max_tokens,
                                        bool(settings["thinking"]), on_delta, user_id)
            if res.get("error") and not res.get("content"):
                return {"content": "", "error": res["error"], "sources": sources, "tool_docs": tool_docs,
                        "tools_unavailable": tools_unavailable, **totals}
            accumulate(res)
            return {"content": res.get("content") or "", "sources": sources, "tool_docs": tool_docs,
                    "tools_unavailable": tools_unavailable, **totals}
        accumulate(res)
        tool_calls = res.get("tool_calls") or []
        if not tool_calls:
            return {"content": res.get("content") or "", "sources": sources, "tool_docs": tool_docs,
                    "tools_unavailable": tools_unavailable, **totals}
        work.append({"role": "assistant", "content": res.get("content") or "", "tool_calls": tool_calls})
        if search_on:
            try:
                await status.edit_text("🌐 Ищу в интернете…")
            except TelegramError:
                pass
        elif rename_tool_on:
            try:
                await status.edit_text("📄 Обрабатываю инструмент…")
            except TelegramError:
                pass
        for tc in tool_calls:
            fn = tc.get("function") or {}
            name = fn.get("name")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            if name == "web_search" and search_on:
                query = str(args.get("query") or "").strip()
                if query:
                    search_res = await tavily_search(query)
                    if search_res.get("results"):
                        for row in search_res["results"]:
                            if row["url"] and row["url"] not in sources:
                                sources.append(row["url"])
                        tool_content = json.dumps(search_res, ensure_ascii=False)
                    else:
                        tool_content = json.dumps({"error": search_res.get("error") or "Ничего не найдено."},
                                                  ensure_ascii=False)
                else:
                    tool_content = json.dumps({"error": "Пустой поисковый запрос."}, ensure_ascii=False)
            elif name == "rename_last_document" and rename_tool_on:
                tool_res = await execute_rename_tool(context, chat_id, user_id, args)
                if tool_res.get("ok") and tool_res.get("name"):
                    tool_docs.append(tool_res["name"])
                tool_content = json.dumps(tool_res, ensure_ascii=False)
            else:
                tool_content = json.dumps({"error": "Неизвестный инструмент."}, ensure_ascii=False)
            work.append({"role": "tool", "tool_call_id": tc.get("id"), "content": tool_content})
    return {"content": "", "error": "Превышен лимит шагов поиска.", "sources": sources,
            "tool_docs": tool_docs, "tools_unavailable": tools_unavailable, **totals}
def message_image_refs(message) -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = []
    photos = getattr(message, "photo", None)
    if photos:
        refs.append((photos[-1].file_id, "photo"))
    doc = getattr(message, "document", None)
    if doc:
        mime = (getattr(doc, "mime_type", "") or "").lower()
        name = (getattr(doc, "file_name", "") or "").lower()
        if mime.startswith("image/") or os.path.splitext(name)[1] in IMAGE_DOC_EXTS:
            refs.append((doc.file_id, getattr(doc, "file_name", "") or "image.jpg"))
    return refs
async def collect_message_images(context, messages: list) -> list[dict]:
    out: list[dict] = []
    for msg in messages:
        for file_id, raw_name in message_image_refs(msg):
            if len(out) >= DOC_MAX_PAGES:
                return out
            try:
                file = await context.bot.get_file(file_id)
                raw = bytes(await file.download_as_bytearray())
            except Exception:
                continue
            if not raw or len(raw) > MAX_UPLOAD_BYTES:
                continue
            prepared = await asyncio.to_thread(prepare_image_payload, raw)
            if not prepared:
                continue
            base = sanitize_filename(raw_name if raw_name != "photo" else f"photo_{uuid.uuid4().hex[:6]}.jpg", ".jpg")
            if base.lower().endswith((".heic", ".heif")):
                base = os.path.splitext(base)[0] + ".jpg"
            if not os.path.splitext(base)[1]:
                base += ".jpg"
            out.append({"name": base, "b64": prepared["b64"], "store": prepared["store"], "size": prepared["size"]})
    return out
def is_code_document(doc) -> bool:
    if not doc:
        return False
    name = (getattr(doc, "file_name", "") or "").lower()
    ext = os.path.splitext(name)[1]
    mime = (getattr(doc, "mime_type", "") or "").lower()
    if mime.startswith("image/") or ext in IMAGE_DOC_EXTS:
        return False
    if ext in CODE_FILE_EXTS:
        return True
    return mime.startswith("text/") or mime in (
        "application/json", "application/javascript", "application/x-javascript",
        "application/xml", "application/x-python", "application/x-python-code",
        "application/x-sh", "application/sql",
    )
def decode_code_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1251", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")
async def neuro_code_file(context, message) -> dict | None:
    doc = getattr(message, "document", None)
    if not is_code_document(doc):
        return None
    fname = sanitize_filename(getattr(doc, "file_name", "") or "code.txt")
    size = int(getattr(doc, "file_size", 0) or 0)
    if size and size > CODE_FILE_MAX_BYTES:
        return {"error": f"Файл слишком большой ({size // 1024} КБ). Максимум {CODE_FILE_MAX_BYTES // 1024} КБ."}
    try:
        file = await context.bot.get_file(doc.file_id)
        raw = bytes(await file.download_as_bytearray())
    except Exception:
        return {"error": "Не удалось скачать файл из Telegram. Пришли его ещё раз."}
    if len(raw) > CODE_FILE_MAX_BYTES:
        return {"error": f"Файл слишком большой. Максимум {CODE_FILE_MAX_BYTES // 1024} КБ."}
    if b"\x00" in raw[:4096]:
        return {"error": "Файл бинарный. Пришли код текстовым файлом (.py, .html, .js, .txt)."}
    text = decode_code_bytes(raw).replace("\r\n", "\n").replace("\r", "\n")
    truncated = len(text) > CODE_TEXT_LIMIT
    if truncated:
        text = text[:CODE_TEXT_LIMIT]
    if not text.strip():
        return {"error": "Файл пустой."}
    return {"name": fname, "text": text, "truncated": truncated}
def usage_footer(result: dict, cfg: dict) -> str:
    tin = int(result.get("tokens_in") or 0)
    tout = int(result.get("tokens_out") or 0)
    treas = int(result.get("tokens_reason") or 0)
    elapsed = float(result.get("elapsed") or 0)
    tps = tout / elapsed if elapsed > 0 else 0.0
    mark = "~" if result.get("estimated") else ""
    reason_part = f", мышл. {treas}" if treas else ""
    cost = calc_cost_rub(cfg["provider"], cfg["model"], tin, tout)
    cost_part = f" · {cost:.4f} ₽" if cost is not None else ""
    return f"{mark}📊 {tin + tout} ток. (вход {tin}{reason_part}, выход {tout}) · {tps:.1f} ток/с{cost_part}"
async def deliver_agent_files(context, chat_id: int, files: list[tuple[str, str]]) -> None:
    for fname, body in files[:8]:
        data = body.encode("utf-8")[:SUPABASE_MAX_BYTES]
        link = await sb_upload(f"agent/{chat_id}/{uuid.uuid4().hex[:8]}_{fname}", data, "application/octet-stream")
        caption = f"📦 {fname}" + (f"\n☁️ {link}" if link else "")
        bio = BytesIO(data)
        bio.name = fname
        try:
            await context.bot.send_document(chat_id, document=bio, caption=caption[:1024])
        except TelegramError:
            try:
                await context.bot.send_message(chat_id, f"❌ Не удалось отправить файл {fname}.")
            except TelegramError:
                pass
        finally:
            bio.close()
def _fmt_models_block(models: dict) -> tuple[list[str], float, int]:
    lines: list[str] = []
    total_cost = 0.0
    total_tokens = 0
    for key, row in sorted(models.items(), key=lambda kv: -(kv[1]["in"] + kv[1]["out"])):
        provider, _, model = key.partition(":")
        tin, tout, treas = row["in"], row["out"], row["reason"]
        total_tokens += tin + tout
        cost = calc_cost_rub(provider, model, tin, tout)
        if cost is None:
            cost_str = "цена не задана"
        else:
            total_cost += cost
            cost_str = f"{cost:.4f} ₽"
        reason_part = f", мышл. {treas}" if treas else ""
        est_part = f" (оценок: {row['est']})" if row.get("est") else ""
        lines.append(f"• {model} [{provider}]\n"
                     f"  запросов {row['req']}{est_part} · вход {tin}{reason_part} · выход {tout}\n"
                     f"  всего {tin + tout} ток. · {cost_str}")
    return lines, total_cost, total_tokens
def build_stats_text(templates_count: int, users_count: int) -> str:
    lines = [
        "📊 Статистика",
        f"🖼 Шаблонов: {templates_count}",
        f"⬆️ Верхних фраз: {len(get_phrases('top'))}",
        f"⬇️ Нижних фраз: {len(get_phrases('bottom'))}",
        f"👥 Пользователей: {users_count}",
        f"👮 Админов: {len(ADMIN_IDS)}",
        f"💾 Локальный каталог: {DATA_DIR}",
        f"☁️ Supabase: {'подключён (' + SUPABASE_BUCKET + ')' if SUPABASE_ENABLED else 'не настроен'}",
        f"🔄 Бэкап состояния: {'вкл' if SUPABASE_ENABLED and STATE_SYNC else 'выкл'} · "
        f"контекстов: {'вкл' if SUPABASE_ENABLED and CONTEXT_SYNC else 'выкл'}",
        f"🌐 Tavily: {'ключ задан' if TAVILY_API_KEY else 'ключ не задан'}",
        f"📄 PDF ✓ · docx {'✓' if has_docx() else '✗'} · xlsx {'✓' if has_xlsx() else '✗'} · "
        f"pptx {'✓' if has_pptx() else '✗'} · HEIC {'✓' if HEIC_SUPPORTED else '✗'}",
        "",
        "🧠 Расход токенов по моделям (все пользователи):",
    ]
    usage = usage_snapshot()
    if not usage:
        lines.append("Пока нет запросов к моделям.")
        return "\n".join(lines)
    block, total_cost, total_tokens = _fmt_models_block(usage)
    lines.extend(block)
    lines.append("")
    lines.append(f"Σ Токенов: {total_tokens} · Стоимость: {total_cost:.4f} ₽")
    return "\n".join(lines)[:3900]
def user_stats_view(target_id: int) -> tuple[str, InlineKeyboardMarkup]:
    models = user_usage_snapshot(target_id)
    s = get_user_settings(target_id)
    ctx = load_context(target_id)
    images = sum(len(e.get("images") or []) for e in ctx.get("history", []))
    lines = [
        f"👤 Пользователь {target_id}",
        f"Модель сейчас: {provider_config(s)['label']}",
        f"Сообщений в контексте: {len(ctx.get('history', []))} · картинок: {images}",
        "",
    ]
    if not models:
        lines.append("Запросов к моделям не было.")
    else:
        block, total_cost, total_tokens = _fmt_models_block(models)
        lines.append("🧠 По моделям:")
        lines.extend(block)
        lines.append("")
        lines.append(f"Σ Токенов: {total_tokens} · Стоимость: {total_cost:.4f} ₽")
    rows = [[InlineKeyboardButton("⬅️ К списку", callback_data="ustat:0")]]
    return "\n".join(lines)[:3800], InlineKeyboardMarkup(rows)
def user_stats_list(page: int) -> tuple[str, InlineKeyboardMarkup]:
    data = all_user_usage_snapshot()
    known = users_snapshot()
    ids = sorted(set(known) | {int(k) for k in data.keys() if k.lstrip("-").isdigit()})
    def total(uid: int) -> int:
        models = data.get(str(uid)) or {}
        return sum(r["in"] + r["out"] for r in models.values())
    ids.sort(key=lambda uid: -total(uid))
    pages = max(1, (len(ids) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * PAGE_SIZE
    batch = ids[start:start + PAGE_SIZE]
    lines = [f"👥 Статистика по пользователям · страница {page + 1}/{pages}", ""]
    rows = []
    for uid in batch:
        models = data.get(str(uid)) or {}
        tokens = total(uid)
        cost = 0.0
        for key, row in models.items():
            provider, _, model = key.partition(":")
            c = calc_cost_rub(provider, model, row["in"], row["out"])
            if c:
                cost += c
        lines.append(f"{uid} · {tokens} ток. · {cost:.4f} ₽ · моделей: {len(models)}")
        rows.append([InlineKeyboardButton(f"👤 {uid} · {tokens} ток.", callback_data=f"ustatu:{uid}")])
    if not batch:
        lines.append("Пользователей пока нет.")
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️", callback_data=f"ustat:{page - 1}"))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton("➡️", callback_data=f"ustat:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton("🏠 Главное меню", callback_data="home")])
    return "\n".join(lines)[:3800], InlineKeyboardMarkup(rows)
async def neuro_answer(context, chat_id: int, ud: dict, message, extra_messages: list | None = None) -> None:
    if ud.get("neuro_busy"):
        await message.reply_text("⏳ Предыдущий запрос ещё обрабатывается, подожди.")
        return
    ud["neuro_busy"] = True
    try:
        user_id = message.from_user.id if getattr(message, "from_user", None) else chat_id
        settings = get_user_settings(user_id)
        cfg = provider_config(settings)
        agent_mode = bool(settings.get("agent"))
        batch = [message] + list(extra_messages or [])
        texts = [(getattr(m, "text", None) or getattr(m, "caption", None) or "").strip() for m in batch]
        user_text = "\n".join(t for t in texts if t)[:NEURO_INPUT_LIMIT]
        rename_fallback = parse_rename_request(user_text)
        if rename_fallback and not agent_mode:
            res = await execute_rename_tool(context, chat_id, user_id, {"new_name": rename_fallback})
            if res.get("ok"):
                await asyncio.to_thread(ctx_append, user_id, "assistant",
                                        f"[Документ переименован: {res.get('name')}]")
            else:
                await message.reply_text(f"📄 {res.get('error') or 'Не удалось переименовать документ.'}",
                                         reply_markup=NEURO_KB)
            return
        code_file = await neuro_code_file(context, message)
        if code_file and code_file.get("error"):
            await message.reply_text(f"❌ {code_file['error']}", reply_markup=NEURO_KB)
            return
        images = [] if code_file else await collect_message_images(context, batch)
        if not user_text and not images and not code_file:
            if getattr(message, "document", None):
                await message.reply_text("📄 Этот формат я не читаю. Пришли код текстовым файлом, "
                                         "картинку (фото, jpg, png, webp, heic) или текст.", reply_markup=NEURO_KB)
            else:
                await message.reply_text("✍️ Пришли текст, фото или файл с кодом.", reply_markup=NEURO_KB)
            return
        requested_ext = detect_document_format(user_text) if agent_mode else None
        if rename_fallback and agent_mode:
            requested_ext = None
        if images:
            names = ", ".join(f"{i + 1}) {im['name']}" for i, im in enumerate(images))
            await asyncio.to_thread(ctx_append, user_id, "user",
                                    f"[Прислано изображений: {len(images)} — {names}]", images)
        ctx_imgs = await asyncio.to_thread(ctx_images, user_id)
        image_based = bool(ctx_imgs) and (wants_images_from_user(user_text) or not user_text)
        if requested_ext and image_based:
            status = await message.reply_text(f"📄 Собираю {DOC_FORMATS.get(requested_ext, requested_ext)}…")
            ok, info = await auto_build_document(context, chat_id, user_id, requested_ext, user_text, status)
            await asyncio.to_thread(ctx_append, user_id, "user", user_text or "[запрос документа]")
            await asyncio.to_thread(ctx_append, user_id, "assistant",
                                    f"[Документ: {info}]" if ok else "[Сборка не удалась]")
            if ok:
                try:
                    await status.edit_text(f"✅ Готово: {info}.\nКартинок в контексте: {len(ctx_imgs)}.")
                except TelegramError:
                    pass
            return
        if images and not user_text:
            await message.reply_text(
                f"🖼 Принято изображений: {len(images)}. Всего в контексте: {len(ctx_imgs)}.\n"
                "Напиши, что сделать: «сделай pdf», «собери word», «сделай excel», «презентацию pptx», "
                "«html страницу», «архив zip».", reply_markup=NEURO_KB)
            return
        if not user_text:
            user_text = "Опиши, что на изображениях, и помоги по ним."
        if code_file:
            trunc_note = "\n[ВНИМАНИЕ: файл обрезан по лимиту символов]" if code_file.get("truncated") else ""
            display_text = (f"{user_text}\n[ФАЙЛ {code_file['name']}]\n{code_file['text']}\n"
                            f"[КОНЕЦ ФАЙЛА {code_file['name']}]{trunc_note}")
            history_text = f"{user_text}\n[Прислан файл: {code_file['name']}]"
        else:
            display_text = history_text = user_text
        vision_images = ctx_imgs[-NEURO_IMAGE_MAX:] if image_based else []
        if vision_images:
            names = ", ".join(f"{i + 1}) {im['name']} ({im['size'][0]}x{im['size'][1]})"
                              for i, im in enumerate(vision_images))
            display_text += f"\n[ИЗОБРАЖЕНИЯ В КОНТЕКСТЕ: {names}]"
        if requested_ext:
            display_text += f"\n[ЗАПРОШЕННЫЙ ФОРМАТ: {requested_ext}]"
            if requested_ext == ".pptx" and not image_based:
                display_text += f"\n[НУЖНА ТЕКСТОВАЯ ПРЕЗЕНТАЦИЯ, слайдов: {requested_slide_count(user_text)}]"
        snapshot = await asyncio.to_thread(ctx_history, user_id)
        if vision_images:
            user_content = [{"type": "text", "text": display_text}]
            for im in vision_images:
                user_content.append({"type": "image_url",
                                     "image_url": {"url": f"data:image/jpeg;base64,{im['b64']}"}})
        else:
            user_content = display_text
        system_prompt = AGENT_SYSTEM_PROMPT if agent_mode else NEURO_SYSTEM_PROMPT
        messages = [{"role": "system", "content": system_prompt}] + snapshot + [
            {"role": "user", "content": user_content}
        ]
        max_tokens = AGENT_MAX_TOKENS if agent_mode else NEURO_MAX_TOKENS
        status = await message.reply_text(
            "🤖 Нейрофей думает…" + (" 📦" if agent_mode else "")
            + (f" 📄 {code_file['name']}" if code_file else "")
            + (f" 🖼 {len(vision_images)}" if vision_images else "")
            + (" 🌐" if settings.get("search") and TAVILY_API_KEY and is_admin(user_id) else "")
        )
        async with AI_SEM:
            result = await neuro_run(cfg, settings, messages, max_tokens, agent_mode, status, user_id,
                                     context=context, chat_id=chat_id)
        raw_reply = result.get("content") or ""
        agent_files: list[tuple[str, str]] = []
        doc_reqs: list[dict] = []
        if agent_mode and raw_reply:
            raw_reply, doc_reqs = extract_doc_requests(raw_reply, len(ctx_imgs) if image_based else 0)
            raw_reply, agent_files = extract_agent_files(raw_reply)
        reply = filter_meta(clean_response(raw_reply))
        tool_docs = result.get("tool_docs") or []
        doc_done: list[str] = []
        if tool_docs:
            doc_done.extend(tool_docs)
        if tool_docs and not doc_reqs:
            requested_ext = None
        if rename_fallback and agent_mode and result.get("tools_unavailable") and not doc_done and not agent_files:
            res = await execute_rename_tool(context, chat_id, user_id, {"new_name": rename_fallback})
            if res.get("ok"):
                await asyncio.to_thread(ctx_append, user_id, "user", user_text)
                await asyncio.to_thread(ctx_append, user_id, "assistant",
                                        f"[Документ переименован: {res.get('name')}]")
                try:
                    await status.edit_text(f"📄 Готово: {res.get('name')}")
                except TelegramError:
                    pass
                return
        if doc_reqs:
            for req in doc_reqs[:4]:
                try:
                    await status.edit_text(f"📄 Собираю {req['name']}…")
                except TelegramError:
                    pass
                ok, info = await assemble_document(context, chat_id, user_id, req["name"],
                                                   req.get("pages") or [], ctx_imgs, status)
                if ok:
                    doc_done.append(info)
        elif requested_ext and not result.get("error"):
            if image_based and ctx_imgs:
                ok, info = await auto_build_document(context, chat_id, user_id, requested_ext, user_text, status)
                if ok:
                    doc_done.append(info)
            else:
                pages = fallback_text_pages(raw_reply or reply, user_text, requested_slide_count(user_text))
                if pages:
                    topic = re.sub(r"(?i)^(сделай|создай|собери|подготовь|напиши|составь)\s+", "", user_text)
                    topic = re.sub(r"(?i)\b(презентац\w*|доклад\w*|слайд\w*|pptx|pdf|docx|html)\b", "", topic)
                    base = sanitize_filename(topic.strip(" ,.-") or "presentation", requested_ext)
                    base = os.path.splitext(base)[0] or "presentation"
                    try:
                        await status.edit_text(f"📄 Собираю {base}{requested_ext}…")
                    except TelegramError:
                        pass
                    ok, info = await assemble_document(context, chat_id, user_id, base + requested_ext,
                                                       pages, [], status)
                    if ok:
                        doc_done.append(info)
        if not reply and not agent_files and not doc_done:
            reason = result.get("error") or "модель не вернула ответ"
            try:
                await status.edit_text(f"❌ Нейрофей не ответил.\nПричина: {reason}\nПопробуй 🧹 Очистить контекст.")
            except TelegramError:
                pass
            return
        footer = usage_footer(result, cfg)
        if result.get("sources"):
            footer += "\n🌐 Источники:\n" + "\n".join(result["sources"][:3])
        await asyncio.to_thread(ctx_append, user_id, "user", history_text)
        hist_reply = reply or ""
        if agent_files:
            hist_reply += "\n[Файлы: " + ", ".join(f[0] for f in agent_files) + "]"
        if doc_done:
            hist_reply += "\n[Документы: " + ", ".join(doc_done) + "]"
        await asyncio.to_thread(ctx_append, user_id, "assistant", hist_reply.strip())
        body = reply
        if doc_done and len(hist_reply) > 1500:
            body = "📄 Готово: " + ", ".join(doc_done)
        elif not body and doc_done:
            body = "📄 Готово: " + ", ".join(doc_done)
        elif not body and agent_files:
            body = "📦 Файлы готовы:"
        full = (body + "\n" + footer).strip()
        chunks = [full[i:i + 3900] for i in range(0, len(full), 3900)]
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
        if agent_files:
            await deliver_agent_files(context, chat_id, agent_files)
    finally:
        ud.pop("neuro_busy", None)
async def flush_neuro_album(context, chat_id: int, ud: dict, key: str) -> None:
    albums = context.bot_data.setdefault("neuro_albums", {})
    await asyncio.sleep(IMG_ALBUM_DELAY)
    entry = albums.pop(key, None)
    if not entry:
        return
    msgs = entry.get("messages") or []
    if msgs:
        async with chat_lock(context, chat_id):
            await neuro_answer(context, chat_id, ud, msgs[0], extra_messages=msgs[1:])
def queue_neuro_album(context, chat_id: int, ud: dict, message) -> None:
    albums = context.bot_data.setdefault("neuro_albums", {})
    key = f"{chat_id}:{message.media_group_id}"
    entry = albums.setdefault(key, {"messages": [], "task": None})
    entry["messages"].append(message)
    task = entry.get("task")
    if task and not task.done():
        task.cancel()
    entry["task"] = asyncio.create_task(flush_neuro_album(context, chat_id, ud, key))
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_message or not update.effective_chat:
        return
    chat = update.effective_chat
    async with chat_lock(context, chat.id):
        context.user_data.clear()
        await track_user(update.effective_user.id)
        await update.effective_message.reply_text(
            "👋 Привет! Я Memofey v10.12\n"
            "🎭 Шаблоны · 🖼 Выбрать шаблон · 📸 Загрузить\n"
            "🎨 Сгенерировать картинку · ✍️ Добавить фразу · 🧠 Нейросеть\n"
            "🤖 Нейрофей — чат с ИИ: текст, фото (вкл. HEIC), файлы с кодом\n"
            "📊 Презентации по тексту: «сделай презентацию про вулканы на 8 слайдов» — без картинок\n"
            "📄 Документы из твоих фото: pdf, word, excel, pptx, html, txt, md, csv, zip\n"
            "💾 Контекст хранится на сервере и переживает деплой\n"
            "🆘 Техподдержка — связь с админом\n"
            "Своя надпись: ВЕРХ | НИЗ. В группах: /meme, /ai, /ask.",
            reply_markup=main_kb(update.effective_user.id) if chat.type == "private" else None,
        )
async def cmd_meme(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, chat, user = update.effective_message, update.effective_chat, update.effective_user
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
    message, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if not message or not chat or not user:
        return
    await track_user(user.id)
    await ai_generate(context, chat.id, context.user_data if chat.type == "private" else {}, message)
async def cmd_ask(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if not message or not chat or not user:
        return
    await track_user(user.id)
    question = " ".join(context.args or []).strip()
    if not question and not message.photo and not getattr(message, "document", None):
        await message.reply_text("Использование: /ask вопрос (можно приложить файл или картинки)")
        return
    ud = context.user_data if chat.type == "private" else {}
    if question:
        class _Q:
            pass
        proxy = _Q()
        proxy.text = question
        proxy.caption = None
        proxy.photo = None
        proxy.document = getattr(message, "document", None)
        proxy.media_group_id = None
        proxy.message_id = message.message_id
        proxy.reply_text = message.reply_text
        proxy.from_user = user
        await neuro_answer(context, chat.id, ud, proxy)
    else:
        await neuro_answer(context, chat.id, ud, message)
async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if not message or not chat or not user:
        return
    await asyncio.to_thread(ctx_clear, user.id)
    await message.reply_text("🧹 Контекст и картинки очищены (только у тебя).")
async def cmd_addadmin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user = update.effective_message, update.effective_user
    if not message or not user:
        return
    if not is_super_admin(user.id):
        await message.reply_text("❌ Доступ запрещён.")
        return
    args = context.args or []
    if not args:
        await message.reply_text("Использование: /addadmin <user_id>")
        return
    try:
        uid = int(args[0])
    except ValueError:
        await message.reply_text("❌ Некорректный ID.")
        return
    if uid == SUPER_ADMIN:
        await message.reply_text("⚠️ Это супер-админ.")
        return
    await message.reply_text(f"✅ Пользователь {uid} назначен админом." if add_admin_sync(uid)
                             else f"⚠️ Пользователь {uid} уже админ.")
async def cmd_rmadmin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user = update.effective_message, update.effective_user
    if not message or not user:
        return
    if not is_super_admin(user.id):
        await message.reply_text("❌ Доступ запрещён.")
        return
    args = context.args or []
    if not args:
        await message.reply_text("Использование: /rmadmin <user_id>")
        return
    try:
        uid = int(args[0])
    except ValueError:
        await message.reply_text("❌ Некорректный ID.")
        return
    if uid == SUPER_ADMIN:
        await message.reply_text("⚠️ Нельзя снять права супер-админа.")
        return
    await message.reply_text(f"✅ Права админа сняты с {uid}." if remove_admin_sync(uid)
                             else f"⚠️ Пользователь {uid} не был админом.")
async def _process_upload_batch(context, chat_id: int, user_id: int, messages: list) -> None:
    try:
        status = await context.bot.send_message(chat_id, f"⏳ Обрабатываю {len(messages)} фото…")
    except TelegramError:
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
            if SUPABASE_ENABLED and SUPABASE_AUTO_UPLOAD:
                data = await asyncio.to_thread(read_bytes, path)
                if data:
                    spawn_background(context, sb_upload(f"templates/{os.path.basename(path)}", data, "image/jpeg"))
        except Exception:
            continue
    context.user_data["flow"] = None
    if status:
        try:
            if saved:
                await status.edit_text(f"✅ Сохранено шаблонов: {saved}.", reply_markup=main_kb(user_id))
            else:
                await status.edit_text("❌ Не удалось сохранить ни одного фото.", reply_markup=main_kb(user_id))
        except TelegramError:
            pass
async def ai_generate(context, chat_id: int, ud, message) -> None:
    path = ud.get("chosen_template")
    if not path or not os.path.exists(path):
        files = await asyncio.to_thread(list_templates)
        if not files:
            await message.reply_text("❌ Нет шаблонов. Нажми «📸 Загрузить».", reply_markup=CAPTION_KB)
            return
        path = random.choice(files)
    status = await message.reply_text("🤖 Нейросеть придумывает надпись…")
    uid = message.from_user.id if getattr(message, "from_user", None) else chat_id
    result = await generate_ai_caption(path, uid)
    if not result or result.get("error"):
        reason = (result or {}).get("error") or "модель не вернула подходящий ответ"
        try:
            await status.edit_text(f"❌ Не удалось придумать надпись.\nПричина: {reason}")
        except TelegramError:
            pass
        return
    try:
        await status.delete()
    except TelegramError:
        pass
    await send_meme(context, chat_id, result["top"], result["bottom"], path, message.message_id)
async def generate_picture(context, chat_id: int, ud, message, prompt: str, _busy_held: bool = False) -> None:
    if not _busy_held:
        if ud.get("gen_busy"):
            await message.reply_text("⏳ Предыдущая картинка ещё рисуется, подожди.")
            return
        ud["gen_busy"] = True
    try:
        status = await message.reply_text("🎨 Рисую картинку…")
        result = await pollinations_generate(prompt)
        if not result.get("data"):
            try:
                await status.edit_text(f"❌ Не удалось сгенерировать.\nПричина: {result.get('error')}")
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
            [InlineKeyboardButton("🔁 Ещё вариант", callback_data=f"genagain:{gen_id}"),
             InlineKeyboardButton("❌ Удалить", callback_data=f"gendel:{gen_id}")],
        ])
        try:
            await context.bot.send_photo(chat_id, photo=buf, caption=f"🎨 {prompt[:900]}\nКартинка НЕ сохранена.",
                                         reply_markup=kb, reply_to_message_id=getattr(message, "message_id", None))
        except TelegramError:
            await message.reply_text("❌ Telegram отклонил изображение.")
        finally:
            buf.close()
    finally:
        ud.pop("gen_busy", None)
async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user, chat = update.effective_message, update.effective_user, update.effective_chat
    if not message or not user or not chat:
        return
    if chat.type not in ("private", "group", "supergroup"):
        return
    is_private = chat.type == "private"
    async with chat_lock(context, chat.id):
        ud = context.user_data
        flow = ud.get("flow")
        if is_admin(user.id) and message.reply_to_message:
            target = ADMIN_REPLY_MAP.get(message.reply_to_message.message_id)
            if target:
                await answer_support(context, message, target)
                return
        if message_image_refs(message):
            if flow == "wait_upload":
                await track_user(user.id)
                UPLOAD_BUFFERS.setdefault(user.id, []).append(message)
                if user.id in UPLOAD_TIMERS:
                    UPLOAD_TIMERS[user.id].cancel()
                async def process_later():
                    await asyncio.sleep(1.5)
                    msgs = UPLOAD_BUFFERS.pop(user.id, [])
                    UPLOAD_TIMERS.pop(user.id, None)
                    if msgs:
                        await _process_upload_batch(context, chat.id, user.id, msgs)
                UPLOAD_TIMERS[user.id] = asyncio.create_task(process_later())
                return
            if flow == "neuro":
                await track_user(user.id)
                if getattr(message, "media_group_id", None):
                    queue_neuro_album(context, chat.id, ud, message)
                else:
                    await neuro_answer(context, chat.id, ud, message)
                return
            if message.document and flow == "neuro":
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
        if text in EXIT_BUTTONS:
            ud.clear()
            await message.reply_text("🏠 Главное меню:", reply_markup=main_kb(user.id))
            return
        if text == "🛠 Админка" and is_admin(user.id):
            ud["flow"] = "admin"
            await message.reply_text("🛠 Админ-панель:",
                                     reply_markup=ADMIN_SUPER_KB if is_super_admin(user.id) else ADMIN_LITE_KB)
            return
        if text == "📸 Загрузить":
            ud["flow"] = "wait_upload"
            await message.reply_text("📸 Пришли фото (можно альбом) — они станут шаблонами.", reply_markup=UPLOAD_KB)
            return
        if flow == "wait_upload":
            await message.reply_text("📸 Пришли именно фото.", reply_markup=UPLOAD_KB)
            return
        if flow == "support":
            await forward_to_admin(context, message, user)
            return
        if flow == "neuro":
            if text == "🧹 Очистить контекст":
                await asyncio.to_thread(ctx_clear, user.id)
                await message.reply_text("🧹 Контекст и картинки очищены (только у тебя).", reply_markup=NEURO_KB)
                return
            if text == "⚙️ Настройки":
                txt, kb = neuro_settings_view(user.id)
                await message.reply_text(txt, reply_markup=kb)
                return
            await neuro_answer(context, chat.id, ud, message)
            return
        if flow == "wait_temp":
            try:
                value = float(text.replace(",", "."))
            except ValueError:
                await message.reply_text("⚠️ Пришли число от 0 до 2, например 0.7.")
                return
            update_user_settings(user.id, temperature=round(max(0.0, min(2.0, value)), 2))
            ud["flow"] = "neuro" if ud.get("prev_flow") == "neuro" else "admin"
            txt, kb = neuro_settings_view(user.id)
            await message.reply_text(txt, reply_markup=kb)
            return
        if flow == "wait_gen_prompt":
            if len(text) > GEN_PROMPT_MAX_LEN:
                await message.reply_text(f"⚠️ Максимум {GEN_PROMPT_MAX_LEN} символов.", reply_markup=GEN_KB)
                return
            if ud.get("gen_busy"):
                await message.reply_text("⏳ Подожди, предыдущая картинка ещё рисуется.", reply_markup=GEN_KB)
                return
            ud["gen_busy"] = True
            ud["last_gen_prompt"] = text
            ud["flow"] = None
            spawn_background(context, generate_picture(context, chat.id, ud, message, text, _busy_held=True))
            return
        if flow in {"wait_top", "wait_bottom"}:
            if text in {"⬆️ Добавить верхнюю", "⬇️ Добавить нижнюю"}:
                await message.reply_text("Пришли текст фразы.", reply_markup=PHRASE_KB)
                return
            kind = "top" if flow == "wait_top" else "bottom"
            ok, phrase = await asyncio.to_thread(add_phrase_sync, kind, text)
            await message.reply_text(f"✅ Добавлено: «{phrase}»" if ok else "⚠️ Такая фраза уже есть или пуста.",
                                     reply_markup=PHRASE_KB)
            ud["flow"] = "phrase_menu"
            return
        if flow == "wait_broadcast":
            if not is_admin(user.id):
                ud.clear()
                return
            if len(text) > BROADCAST_MAX_LEN:
                await message.reply_text(f"⚠️ Максимум {BROADCAST_MAX_LEN} символов.")
                return
            ud["pending"] = {"type": "broadcast", "text": text}
            ud["flow"] = "admin"
            await message.reply_text("📢 Подтверди рассылку:\n" + text[:1500], reply_markup=CONFIRM_KB)
            return
        if flow in {"wait_add_admin", "wait_rm_admin"}:
            if not is_super_admin(user.id):
                ud.clear()
                return
            try:
                uid = int(text.strip())
            except ValueError:
                await message.reply_text("❌ Пришли числовой ID пользователя.")
                return
            if uid == SUPER_ADMIN:
                await message.reply_text("⚠️ Это супер-админ, его нельзя менять.")
                ud["flow"] = "admin"
                return
            if flow == "wait_add_admin":
                ok = add_admin_sync(uid)
                msg = f"✅ Пользователь {uid} назначен админом." if ok else f"⚠️ {uid} уже админ."
            else:
                ok = remove_admin_sync(uid)
                msg = f"✅ Права сняты с {uid}." if ok else f"⚠️ {uid} не был админом."
            await message.reply_text(msg, reply_markup=ADMIN_SUPER_KB)
            ud["flow"] = "admin"
            return
        if flow == "wait_text":
            top, bottom = parse_caption(text)
            await send_meme(context, chat.id, top, bottom, ud.get("chosen_template"), message.message_id)
            ud["flow"] = "caption"
            return
        if text == "🎲 Случайная надпись":
            await random_meme(context, chat.id, ud.get("chosen_template"))
            return
        if text == "✍️ Своя надпись":
            ud["flow"] = "wait_text"
            await message.reply_text("✍️ Пришли надпись.\nФормат: ВЕРХ | НИЗ", reply_markup=CAPTION_KB)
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
            await message.reply_text("🎨 Опиши, что нарисовать.\nКартинка сохранится только по кнопке.",
                                     reply_markup=GEN_KB)
            return
        if text == "🤖 Нейрофей":
            ud["flow"] = "neuro"
            s = get_user_settings(user.id)
            cfg = provider_config(s)
            extras = []
            if s["thinking"]:
                extras.append("мышление 🧠")
            if s["agent"]:
                extras.append("агент 📦")
            if s["search"] and TAVILY_API_KEY and is_admin(user.id):
                extras.append("поиск 🌐")
            extras_str = (" · " + ", ".join(extras)) if extras else ""
            imgs = await asyncio.to_thread(ctx_images, user.id)
            await message.reply_text(
                f"🤖 Нейрофей на связи ({cfg['label']}{extras_str}).\n"
                f"Картинок в контексте: {len(imgs)}.\n"
                "📊 Презентация по тексту, без картинок: «сделай презентацию про вулканы на 8 слайдов».\n"
                "📄 Документ из твоих фото: пришли снимки и напиши «сделай pdf из этих фото».\n"
                "Также умею word, excel, html, txt, md, csv, zip.\n"
                "Переименование: «переименуй в \"ДЗ Иванов Тимофей\"».\n"
                "🧹 Очистить контекст — стереть историю и картинки только у себя.",
                reply_markup=NEURO_KB,
            )
            return
        if text == "🆘 Техподдержка":
            ud["flow"] = "support"
            for admin_id in sorted(ADMIN_IDS):
                try:
                    await context.bot.send_message(admin_id, f"🆘 {user.full_name} (id: {user.id}) открыл обращение.")
                except TelegramError:
                    continue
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
        if not is_admin(user.id):
            if is_private:
                await message.reply_text("ℹ️ Используй кнопки меню или /start.", reply_markup=main_kb(user.id))
            return
        if text == "🗑 Удалить шаблон" and is_super_admin(user.id):
            ud["flow"] = "admin_delete"
            await show_template_page(context, chat.id, "del", 0)
            return
        if text == "🗑 Очистить всё" and is_super_admin(user.id):
            ud["pending"] = {"type": "clear"}
            await message.reply_text("⚠️ Удалить ВСЕ шаблоны и превью?", reply_markup=CONFIRM_KB)
            return
        if text == "🗑 Удалить фразу" and is_super_admin(user.id):
            ud["flow"] = "phrase_admin"
            await send_phrase_menu(context, chat.id)
            return
        if text == "📊 Статистика":
            stats = build_stats_text(len(await asyncio.to_thread(list_templates)),
                                     len(await asyncio.to_thread(users_snapshot)))
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("♻️ Сбросить счётчики токенов",
                                                             callback_data="usagereset")]])
            await message.reply_text(stats, reply_markup=kb)
            return
        if text == "👥 Статистика по юзерам" and is_super_admin(user.id):
            txt, kb = await asyncio.to_thread(user_stats_list, 0)
            await message.reply_text(txt, reply_markup=kb)
            return
        if text == "📢 Рассылка":
            ud["flow"] = "wait_broadcast"
            await message.reply_text(f"📢 Пришли текст рассылки (до {BROADCAST_MAX_LEN} символов).",
                                     reply_markup=ADMIN_SUPER_KB if is_super_admin(user.id) else ADMIN_LITE_KB)
            return
        if text == "➕ Назначить админа" and is_super_admin(user.id):
            ud["flow"] = "wait_add_admin"
            await message.reply_text("➕ Пришли ID пользователя:", reply_markup=ADMIN_SUPER_KB)
            return
        if text == "➖ Снять админа" and is_super_admin(user.id):
            ud["flow"] = "wait_rm_admin"
            await message.reply_text("➖ Пришли ID пользователя:", reply_markup=ADMIN_SUPER_KB)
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
    parts = q.data.split(":")
    cmd = parts[0]
    ud = context.user_data
    if cmd in {"genadd", "gendel", "genagain"} and len(parts) == 2:
        gen_id = parts[1]
        item = await asyncio.to_thread(gen_ram_get, gen_id)
        if not item:
            await q.answer("Картинка устарела, сгенерируй заново.", show_alert=True)
            return
        if cmd == "genadd":
            item = await asyncio.to_thread(gen_ram_pop, gen_id)
            if not item:
                await q.answer("Картинка уже обработана.", show_alert=True)
                return
            try:
                path = await asyncio.to_thread(save_bytes_to_templates, item["data"])
            except Exception:
                await q.answer("Не удалось сохранить файл.", show_alert=True)
                return
            if SUPABASE_ENABLED and SUPABASE_AUTO_UPLOAD:
                data = await asyncio.to_thread(read_bytes, path)
                if data:
                    spawn_background(context, sb_upload(f"templates/{os.path.basename(path)}", data, "image/jpeg"))
            try:
                await q.edit_message_reply_markup(reply_markup=None)
            except TelegramError:
                pass
            await q.answer("✅ Добавлено в шаблоны!")
            return
        if cmd == "gendel":
            await asyncio.to_thread(gen_ram_pop, gen_id)
            try:
                await q.edit_message_reply_markup(reply_markup=None)
            except TelegramError:
                pass
            await q.answer("🗑 Удалено.")
            return
        prompt = item.get("prompt") or ud.get("last_gen_prompt") or ""
        if not prompt:
            await q.answer("Описание не найдено.", show_alert=True)
            return
        if ud.get("gen_busy"):
            await q.answer("⏳ Уже рисую, подожди.", show_alert=True)
            return
        ud["last_gen_prompt"] = prompt
        ud["gen_busy"] = True
        await q.answer("🔁 Рисую новый вариант…")
        spawn_background(context, generate_picture(context, chat_id, ud, q.message, prompt, _busy_held=True))
        return
    if cmd == "noop":
        await q.answer()
        return
    super_cmds = {"del", "delnav", "delcancel", "ph", "phnav", "phdel", "phmenu", "clearall", "ustat", "ustatu"}
    admin_cmds = super_cmds | {"nsmodel", "nstemp", "nstempask", "nsthink", "nsagent", "nssearch", "usagereset"}
    if cmd in admin_cmds:
        if cmd in super_cmds and not is_super_admin(user_id):
            await q.answer("Нет доступа.", show_alert=True)
            return
        if cmd not in super_cmds and not is_admin(user_id):
            await q.answer("Нет доступа.", show_alert=True)
            return
        await q.answer()
        async with chat_lock(context, chat_id):
            try:
                if cmd == "ustat" and len(parts) == 2:
                    txt, kb = await asyncio.to_thread(user_stats_list, int(parts[1]))
                    await finish_callback(q, context, txt, kb)
                    return
                if cmd == "ustatu" and len(parts) == 2:
                    txt, kb = await asyncio.to_thread(user_stats_view, int(parts[1]))
                    await finish_callback(q, context, txt, kb)
                    return
                if cmd == "nsback":
                    if ud.get("flow") == "neuro":
                        await safe_delete(context, chat_id, q.message.message_id)
                        await context.bot.send_message(chat_id, "🤖 Нейрофей слушает.", reply_markup=NEURO_KB)
                    else:
                        await finish_callback(q, context, "🛠 Админ-панель:",
                                              ADMIN_SUPER_KB if is_super_admin(user_id) else ADMIN_LITE_KB)
                    return
                if cmd in {"nsmodel", "nstemp", "nstempask", "nsthink", "nsagent", "nssearch"}:
                    s = get_user_settings(user_id)
                    if cmd == "nsmodel" and len(parts) == 2 and parts[1] in MODEL_REGISTRY:
                        update_user_settings(user_id, model=parts[1])
                    elif cmd == "nstemp" and len(parts) == 2:
                        delta = 0.1 if parts[1] == "up" else -0.1
                        update_user_settings(user_id, temperature=round(max(0.0, min(2.0, float(s["temperature"]) + delta)), 2))
                    elif cmd == "nstempask":
                        ud["prev_flow"] = ud.get("flow")
                        ud["flow"] = "wait_temp"
                        await finish_callback(q, context, "🌡 Пришли число от 0 до 2 (например 0.7).")
                        return
                    elif cmd == "nsthink":
                        update_user_settings(user_id, thinking=not s["thinking"])
                    elif cmd == "nsagent":
                        update_user_settings(user_id, agent=not s["agent"])
                    elif cmd == "nssearch":
                        update_user_settings(user_id, search=not s["search"])
                    txt, kb = neuro_settings_view(user_id)
                    await finish_callback(q, context, txt, kb)
                    return
                if cmd == "usagereset":
                    ud["pending"] = {"type": "usagereset"}
                    await finish_callback(q, context, "♻️ Обнулить все счётчики токенов (общие и по юзерам)?", CONFIRM_KB)
                    return
                if cmd in {"pick", "del"} and len(parts) == 3:
                    mode = "pick" if cmd == "pick" else "del"
                    page, offset = int(parts[1]), int(parts[2])
                    files = await asyncio.to_thread(list_templates)
                    index = page * PAGE_SIZE + offset
                    if index >= len(files) or not os.path.exists(files[index]):
                        await finish_callback(q, context, "⚠️ Шаблон уже удалён.")
                        return
                    path = files[index]
                    if mode == "pick":
                        ud["chosen_template"] = path
                        ud["flow"] = "caption"
                        await safe_delete(context, chat_id, q.message.message_id)
                        await context.bot.send_message(chat_id, f"✅ Выбран шаблон №{index + 1}.\n" + CAPTION_HELP,
                                                       reply_markup=CAPTION_KB)
                    else:
                        ud["pending"] = {"type": "template", "path": path, "number": index + 1}
                        await finish_callback(q, context, f"🗑 Удалить шаблон №{index + 1}?", CONFIRM_KB)
                    return
                if cmd in {"picknav", "delnav"} and len(parts) == 2:
                    await show_template_page(context, chat_id, "pick" if cmd == "picknav" else "del",
                                             int(parts[1]), q.message.message_id)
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
                    txt, kb = phrase_page_view(parts[1] if parts[1] in {"top", "bottom"} else "top", int(parts[2]))
                    await finish_callback(q, context, txt, kb)
                    return
                if cmd == "phnav" and len(parts) == 3:
                    txt, kb = phrase_page_view(parts[1], int(parts[2]))
                    await finish_callback(q, context, txt, kb)
                    return
                if cmd == "phdel" and len(parts) == 3:
                    kind, index = parts[1], int(parts[2])
                    phrases = get_phrases(kind)
                    if index < 0 or index >= len(phrases):
                        await finish_callback(q, context, "⚠️ Фраза уже изменена.")
                        return
                    ud["pending"] = {"type": "phrase", "kind": kind, "phrase": phrases[index]}
                    await finish_callback(q, context, f"🗑 Удалить фразу?\n«{phrases[index]}»", CONFIRM_KB)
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
                    action = pending.get("type")
                    if action == "phrase":
                        ok = await asyncio.to_thread(delete_phrase_sync, pending["kind"], pending["phrase"])
                        txt, kb = phrase_page_view(pending["kind"], 0)
                        await finish_callback(q, context, ("✅ Удалено.\n" if ok else "⚠️ Уже удалено.\n") + txt, kb)
                    elif action == "template":
                        await asyncio.to_thread(delete_template_file, pending["path"])
                        await finish_callback(q, context, f"🗑 Шаблон №{pending['number']} удалён.")
                    elif action == "clear":
                        count = await asyncio.to_thread(clear_all_templates)
                        await finish_callback(q, context, f"🗑 Удалено шаблонов: {count}.")
                    elif action == "broadcast":
                        spawn_background(context, broadcast_worker(context, chat_id, pending["text"]))
                        await finish_callback(q, context, "📢 Рассылка запущена в фоне.")
                    elif action == "usagereset":
                        await asyncio.to_thread(usage_reset)
                        await finish_callback(q, context, "♻️ Счётчики обнулены.")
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
            await update.effective_message.reply_text("❌ Внутренняя ошибка. Попробуй /start.")
        except TelegramError:
            pass
def prepare_environment() -> None:
    setup_dirs()
    for name in ("bot.log", "bot.log.1", "bot.log.2", "bot.log.3"):
        remove_file(os.path.join(DATA_DIR, name))
def restore_templates_from_supabase() -> int:
    if not (SUPABASE_ENABLED and SUPABASE_RESTORE) or list_templates():
        return 0
    if not sb_ensure_bucket():
        return 0
    restored = 0
    for obj in sb_list_sync("templates"):
        name = os.path.basename(obj)
        if not name.lower().endswith((".jpg", ".jpeg", ".png")):
            continue
        data = sb_download_sync(obj)
        if not data:
            continue
        try:
            final = os.path.join(USER_TEMPLATES_DIR, name)
            with open(final, "wb") as f:
                f.write(data)
            ensure_preview(final)
            restored += 1
        except Exception:
            continue
    invalidate_template_cache()
    return restored
async def state_flusher() -> None:
    while True:
        await asyncio.sleep(30)
        try:
            await asyncio.to_thread(sb_state_flush)
        except Exception:
            pass
async def warmup_caches() -> None:
    try:
        restored = await asyncio.to_thread(restore_state_from_supabase)
        if restored:
            print(f"☁️ Восстановлено состояние: {', '.join(restored)}", flush=True)
    except Exception:
        pass
    try:
        if await asyncio.to_thread(restore_phrases_from_supabase):
            print("☁️ Банк фраз восстановлен из Supabase", flush=True)
    except Exception:
        pass
    try:
        restored = await asyncio.to_thread(restore_templates_from_supabase)
        if restored:
            print(f"☁️ Восстановлено шаблонов: {restored}", flush=True)
    except Exception:
        pass
    try:
        restore_admins_from_supabase()
    except Exception:
        pass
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
    return web.Response(text="OK", content_type="text/plain",
                        headers={"Cache-Control": "no-store", "Connection": "keep-alive"})
async def start_health_server() -> None:
    try:
        port = int(os.getenv("PORT", "10000").strip())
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
    await web.TCPSite(runner, host="0.0.0.0", port=port, reuse_address=True).start()
    print(f"✅ Health на :{port}", flush=True)
def build_memo_app() -> Application:
    app = (Application.builder().token(MEMO_TOKEN).concurrent_updates(32)
           .read_timeout(30).write_timeout(120).connect_timeout(10).pool_timeout(10).build())
    app.add_handler(CommandHandler(["start", "help"], start))
    app.add_handler(CommandHandler("meme", cmd_meme))
    app.add_handler(CommandHandler("ai", cmd_ai))
    app.add_handler(CommandHandler("ask", cmd_ask))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CommandHandler("addadmin", cmd_addadmin))
    app.add_handler(CommandHandler("rmadmin", cmd_rmadmin))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(~filters.COMMAND, on_message))
    app.add_error_handler(memo_error_handler)
    return app
async def run_all() -> None:
    await asyncio.to_thread(prepare_environment)
    await start_health_server()
    await warmup_caches()
    global MEMO_TOKEN
    if not MEMO_TOKEN or len(MEMO_TOKEN) < 20:
        print("❌ Токен не задан. Проверь BOT_TOKEN.", flush=True)
        await asyncio.Event().wait()
        return
    apps = [build_memo_app()]
    initialized: list[Application] = []
    flusher = asyncio.create_task(state_flusher())
    try:
        for app in apps:
            await app.initialize()
            initialized.append(app)
        await apps[0].bot.set_my_commands([
            BotCommand("start", "Запустить бота"),
            BotCommand("help", "Справка"),
            BotCommand("meme", "Мем: /meme ВЕРХ | НИЗ"),
            BotCommand("ai", "Нейро-мем"),
            BotCommand("ask", "Нейрофей: /ask вопрос"),
            BotCommand("reset", "Очистить свой контекст"),
            BotCommand("addadmin", "Назначить админа"),
            BotCommand("rmadmin", "Снять админа"),
        ])
        for app in apps:
            await app.start()
            await app.updater.start_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)
        s = get_user_settings(SUPER_ADMIN)
        print(
            f"✅ Мемофей v10.12. Модель: {provider_config(s)['label']}. Админов: {len(ADMIN_IDS)}. "
            f"HEIC: {'вкл' if HEIC_SUPPORTED else 'выкл'}. "
            f"docx {'✓' if has_docx() else '✗'} xlsx {'✓' if has_xlsx() else '✗'} pptx {'✓' if has_pptx() else '✗'}. "
            f"Supabase: {'вкл' if SUPABASE_ENABLED else 'выкл'}. "
            f"Текстовые презентации: {'вкл' if has_pptx() else 'fallback html/pdf'}.",
            flush=True,
        )
        await asyncio.Event().wait()
    finally:
        flusher.cancel()
        try:
            await asyncio.to_thread(sb_state_flush)
        except Exception:
            pass
        with CONTEXT_LOCK:
            for uid, ctx in list(_CONTEXT_CACHE.items()):
                _ctx_save_disk(uid, ctx)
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
    token = (os.getenv("BOT_TOKEN") or os.getenv("MEMO_TOKEN") or MEMO_TOKEN or "").strip().strip('"\'')
    print("=" * 60, flush=True)
    print(f"🔑 Длина токена: {len(token)}", flush=True)
    print(f"💾 DATA_DIR: {DATA_DIR}", flush=True)
    print(f"☁️ Supabase: {'вкл' if SUPABASE_ENABLED else 'выкл'}", flush=True)
    print("=" * 60, flush=True)
    MEMO_TOKEN = token
    while True:
        try:
            asyncio.run(run_all())
            return
        except (KeyboardInterrupt, SystemExit):
            return
        except Exception as exc:
            print(f"⚠️ Сбой: {str(exc)[:200]}. Перезапуск через 10 секунд…", flush=True)
            try:
                time.sleep(10)
            except KeyboardInterrupt:
                return
if __name__ == "__main__":
    main()
