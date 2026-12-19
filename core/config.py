"""Конфигурация Нейрофея: всё через переменные окружения."""
from __future__ import annotations

import os
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name, "1" if default else "0").lower()
    return raw not in ("0", "false", "no", "off", "")


# --- Пути -------------------------------------------------------------------
# Корень проекта ищем сам: код может лежать как в <root>/core/config.py,
# так и в <root>/server/core/config.py. Признак корня — папка web.
_ROOT = Path(__file__).resolve().parents[1]
if not (_ROOT / "web").is_dir() and (_ROOT.parent / "web").is_dir():
    _ROOT = _ROOT.parent
BASE_DIR = Path(_env("NEUROFEEY_DIR", str(_ROOT)) or str(_ROOT))


def _default_data_dir() -> Path:
    """Где хранить базу и файлы.

    На Render диск монтируют в /data — если он есть и доступен на запись,
    берём его: иначе база окажется внутри контейнера и сотрётся при деплое.
    """
    mounted = Path("/data")
    try:
        if mounted.is_dir():
            probe = mounted / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return mounted
    except OSError:
        pass
    return BASE_DIR / "data"


DATA_DIR = Path(_env("MEMOFEY_DIR", str(_default_data_dir()))
                or str(_default_data_dir()))
WORKSPACE_DIR = Path(_env("AGENT_WORKSPACE", str(DATA_DIR / "workspaces"))
                     or str(DATA_DIR / "workspaces"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = Path(_env("NEUROFEEY_DB", str(DATA_DIR / "neurofei.db")) or str(DATA_DIR / "neurofei.db"))

# --- Telegram ---------------------------------------------------------------
BOT_TOKEN = _env("BOT_TOKEN")
BOT_USERNAME = _env("BOT_USERNAME").lstrip("@")

# --- Сервер -----------------------------------------------------------------
HOST = _env("HOST", "0.0.0.0")
PORT = _env_int("PORT", 10000)
PUBLIC_URL = _env("PUBLIC_URL", "").rstrip("/")
JWT_SECRET = _env("JWT_SECRET", "")
JWT_TTL_DAYS = _env_int("JWT_TTL_DAYS", 90)
WEB_DIR = Path(_env("WEB_DIR", str(BASE_DIR / "web" / "dist")) or str(BASE_DIR / "web" / "dist"))

# --- Провайдеры -------------------------------------------------------------
GROQ_API_URL = _env("GROQ_API_URL", "https://api.groq.com/openai/v1/chat/completions")
GROQ_API_KEY = _env("GROQ_API_KEY")

APILSIN_API_URL = _env("APILSIN_API_URL", "https://apils.in/v1/chat/completions")
APILSIN_API_KEY = _env("APILSIN_API_KEY")
# Баланс счёта в рублях. Если провайдер поменяет путь — правится из env.
APILSIN_BALANCE_URL = _env("APILSIN_BALANCE_URL", "https://apils.in/v1/balance")

OCTAV_API_URL = _env("OCTAV_API_URL", "https://octavapi.shop/v1/chat/completions")
OCTAV_API_KEY = _env("OCTAV_API_KEY")
# Остаток токенов на счёте Octav.
OCTAV_BALANCE_URL = _env("OCTAV_BALANCE_URL", "https://octavapi.shop/v1/account")

TAVILY_API_KEY = _env("TAVILY_API_KEY")
TAVILY_URL = "https://api.tavily.com/search"

# --- Supabase ---------------------------------------------------------------
SUPABASE_URL = _env("SUPABASE_URL").rstrip("/")
SUPABASE_API_KEY = _env("SUPABASE_API_KEY") or _env("SUPABASE_SERVICE_KEY")
SUPABASE_BUCKET = _env("SUPABASE_BUCKET", "memofey")
SUPABASE_ENABLED = bool(SUPABASE_URL and SUPABASE_API_KEY)
SUPABASE_PUBLIC = _env_bool("SUPABASE_PUBLIC", True)

# --- Админы ----------------------------------------------------------------
SUPER_ADMIN_ID = _env_int("SUPER_ADMIN_ID", _env_int("ADMIN_ID", 0))
# --- Лимиты -----------------------------------------------------------------
FREE_PAID_TOKENS_PER_DAY = _env_int("FREE_PAID_TOKENS_PER_DAY", 100_000)
ADMIN_PAID_TOKENS_PER_DAY = _env_int("ADMIN_PAID_TOKENS_PER_DAY", 1_000_000)
ADMIN_HARD_TOKENS_PER_DAY = _env_int("ADMIN_HARD_TOKENS_PER_DAY", 2_000_000)
FREE_PAID_MODEL_LABEL = _env("FREE_PAID_MODEL_LABEL", "qwen-3.8-27b")
LIMIT_TZ_OFFSET_HOURS = _env_int("LIMIT_TZ_OFFSET_HOURS", 5)  # МСК

# --- Генерация --------------------------------------------------------------
NEURO_MAX_TOKENS = _env_int("NEURO_MAX_TOKENS", 4096)
AGENT_MAX_TOKENS = _env_int("AGENT_MAX_TOKENS", 16384)
MAX_HISTORY_MESSAGES = _env_int("MAX_HISTORY_MESSAGES", 40)
AI_REQUEST_TIMEOUT = _env_int("AI_REQUEST_TIMEOUT", 180)
AI_CONNECT_TIMEOUT = _env_int("AI_CONNECT_TIMEOUT", 15)
MAX_AGENT_STEPS = _env_int("MAX_AGENT_STEPS", 12)
MAX_UPLOAD_BYTES = _env_int("MAX_UPLOAD_BYTES", 25 * 1024 * 1024)
MAX_FILES_PER_CHAT = _env_int("MAX_FILES_PER_CHAT", 200)
WORKSPACE_QUOTA_BYTES = _env_int("WORKSPACE_QUOTA_BYTES", 200 * 1024 * 1024)
# Потолок, выше которого пользователь не поднимет свою квоту из настроек.
WORKSPACE_QUOTA_MAX_BYTES = _env_int("WORKSPACE_QUOTA_MAX_BYTES",
                                     max(WORKSPACE_QUOTA_BYTES, 2048 * 1024 * 1024))
MAX_UPLOAD_BYTES_MAX = _env_int("MAX_UPLOAD_BYTES_MAX", 100 * 1024 * 1024)
SEARCH_MAX_RESULTS = _env_int("SEARCH_MAX_RESULTS", 5)
SEARCH_MAX_ROUNDS = _env_int("SEARCH_MAX_ROUNDS", 3)

# --- Бета -------------------------------------------------------------------
BETA_MODE = _env_bool("BETA_MODE", True)
# APK лежит в репозитории (data/app) и раздаётся оттуда. Если на диске есть
# своя копия — она важнее: её можно обновлять без передеплоя кода.
def _apk_path() -> Path:
    explicit = _env("APK_PATH")
    if explicit:
        return Path(explicit)
    on_disk = DATA_DIR / "app" / "neurofey.apk"
    in_repo = BASE_DIR / "data" / "app" / "neurofey.apk"
    if on_disk.exists():
        return on_disk
    return in_repo


APK_PATH = _apk_path()
APK_VERSION = _env("APK_VERSION", "0.1.1-beta")

# --- Логи -------------------------------------------------------------------
LOG_LEVEL = _env("LOG_LEVEL", "INFO")


def validate() -> list[str]:
    """Возвращает список проблем конфигурации (пустой = всё ок)."""
    problems: list[str] = []
    if not BOT_TOKEN:
        problems.append("BOT_TOKEN не задан")
    if not JWT_SECRET:
        problems.append("JWT_SECRET не задан (сессии приложения не будут переживать рестарт)")
    if not SUPER_ADMIN_ID:
        problems.append("SUPER_ADMIN_ID не задан (админка недоступна)")
    if not APILSIN_API_KEY and not OCTAV_API_KEY:
        problems.append("нет ни одного платного провайдера (APILSIN/OCTAV)")
    if not GROQ_API_KEY:
        problems.append("GROQ_API_KEY не задан (бесплатная модель недоступна)")
    return problems