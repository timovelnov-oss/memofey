"""Единое хранилище: юзеры, чаты, сообщения, настройки, лимиты, файлы, устройства.

SQLite в одном процессе на Render. Бот и приложение читают/пишут одни и те же
таблицы, поэтому синхронизация получается бесплатно.
"""
from __future__ import annotations

import asyncio
import json
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

import aiosqlite

from . import config, prices, registry

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    username      TEXT,
    first_name    TEXT,
    role          TEXT NOT NULL DEFAULT 'user',
    banned        INTEGER NOT NULL DEFAULT 0,
    ban_reason    TEXT,
    bonus_tokens  INTEGER NOT NULL DEFAULT 0,
    age_confirmed INTEGER NOT NULL DEFAULT 0,
    consent_at    REAL,
    created_at    REAL NOT NULL,
    last_seen     REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    data    TEXT NOT NULL,
    updated REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS chats (
    id         TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title      TEXT NOT NULL DEFAULT 'Новый чат',
    source     TEXT NOT NULL DEFAULT 'app',
    pinned     INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chats_user ON chats(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    id         TEXT PRIMARY KEY,
    chat_id    TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role       TEXT NOT NULL,
    content    TEXT NOT NULL DEFAULT '',
    meta       TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    seq        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id, created_at);

CREATE TABLE IF NOT EXISTS usage (
    user_id   INTEGER NOT NULL,
    day       TEXT NOT NULL,
    model_key TEXT NOT NULL,
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    weighted  REAL NOT NULL DEFAULT 0,
    requests  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day, model_key)
);
CREATE INDEX IF NOT EXISTS idx_usage_day ON usage(day);

CREATE TABLE IF NOT EXISTS provider_balance (
    provider   TEXT PRIMARY KEY,
    amount     REAL NOT NULL DEFAULT 0,
    note       TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL DEFAULT 0
);

-- Множители моделей, которые супер-админ меняет из приложения.
-- Значение хранится отдельно от кода: перезапуск сервера его не сбрасывает.
CREATE TABLE IF NOT EXISTS model_multiplier (
    model_key  TEXT PRIMARY KEY,
    multiplier REAL NOT NULL,
    updated_at REAL NOT NULL DEFAULT 0,
    updated_by INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS usage_events (
    id         TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    chat_id    TEXT,
    chat_title TEXT,
    model_key  TEXT NOT NULL,
    provider   TEXT NOT NULL DEFAULT '',
    tokens_in  INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    cost_rub   REAL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_events_time ON usage_events(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_usage_events_user ON usage_events(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS support_messages (
    id         TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    from_admin INTEGER NOT NULL DEFAULT 0,
    text       TEXT NOT NULL,
    created_at REAL NOT NULL,
    read_at    REAL
);
CREATE INDEX IF NOT EXISTS idx_support_user ON support_messages(user_id, created_at);

CREATE TABLE IF NOT EXISTS files (
    id         TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    chat_id    TEXT,
    name       TEXT NOT NULL,
    path       TEXT NOT NULL,
    size       INTEGER NOT NULL DEFAULT 0,
    mime       TEXT NOT NULL DEFAULT 'application/octet-stream',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_files_user ON files(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS login_codes (
    code       TEXT PRIMARY KEY,
    user_id    INTEGER,
    created_at REAL NOT NULL,
    used_at    REAL,
    attempts   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS devices (
    id         TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       TEXT NOT NULL DEFAULT 'Android',
    created_at REAL NOT NULL,
    last_seen  REAL NOT NULL,
    revoked    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_devices_user ON devices(user_id);

CREATE TABLE IF NOT EXISTS audit (
    id         TEXT PRIMARY KEY,
    actor      INTEGER,
    action     TEXT NOT NULL,
    target     INTEGER,
    data       TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_time ON audit(created_at DESC);
"""

DEFAULT_SETTINGS: dict[str, Any] = {
    "model": registry.DEFAULT_MODEL,
    "temperature": 0.4,
    "top_p": 1.0,
    "thinking": False,
    "effort": "auto",
    "answer_length": "normal",
    "agent": True,
    "search": False,
    "max_tokens": config.NEURO_MAX_TOKENS,
    "system_prompt": "",
    "theme": "dark",
    "accent": "#7c5cff",
    "font_size": 15,
    "send_on_enter": True,
    "stream": True,
    "agent_max_steps": config.MAX_AGENT_STEPS,
    "agent_auto_zip": True,
    "agent_allow_delete": True,
    "agent_workspace_quota_mb": 200,
    "agent_allow_any_ext": False,
    "agent_disabled_tools": [],
    "max_upload_mb": 25,
    "reasoning_view": True,
}

_conn: Optional[aiosqlite.Connection] = None
_lock = asyncio.Lock()


def now() -> float:
    return time.time()


def today_str() -> str:
    tz = timezone(timedelta(hours=config.LIMIT_TZ_OFFSET_HOURS))
    return datetime.now(tz).strftime("%Y-%m-%d")


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


async def init(db_path: Optional[str] = None) -> None:
    global _conn
    if _conn is not None:
        return
    path = str(db_path or config.DB_PATH)
    _conn = await aiosqlite.connect(path)
    _conn.row_factory = aiosqlite.Row
    await _conn.executescript(SCHEMA)
    await _migrate()
    await _conn.commit()


async def _migrate() -> None:
    """Догоняем схему для баз, созданных прошлыми версиями.

    ALTER TABLE ... ADD COLUMN в SQLite не умеет IF NOT EXISTS, поэтому
    пробуем и молча пропускаем ошибку «колонка уже есть».

    Согласие спрашиваем у всех, кому оно ещё не записано, — включая
    аккаунты, созданные до обновления: политика новая, и молча считать
    её принятой нельзя.
    """
    assert _conn is not None
    for sql in (
        "ALTER TABLE users ADD COLUMN age_confirmed INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN consent_at REAL",
    ):
        try:
            await _conn.execute(sql)
        except Exception:  # noqa: BLE001 — колонка уже есть
            pass


async def close() -> None:
    global _conn
    if _conn is not None:
        await _conn.close()
        _conn = None


def conn() -> aiosqlite.Connection:
    if _conn is None:
        raise RuntimeError("store.init() не вызван")
    return _conn


@asynccontextmanager
async def tx():
    async with _lock:
        c = conn()
        try:
            yield c
            await c.commit()
        except Exception:
            await c.rollback()
            raise


# --------------------------------------------------------------------------
# Пользователи
# --------------------------------------------------------------------------

def _role_for(tg_id: int) -> str:
    return "superadmin" if config.SUPER_ADMIN_ID and tg_id == config.SUPER_ADMIN_ID else "user"


async def upsert_user(tg_id: int, username: Optional[str] = None,
                      first_name: Optional[str] = None) -> dict:
    ts = now()
    async with tx() as c:
        await c.execute(
            """INSERT INTO users (id, username, first_name, role, created_at, last_seen)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 username=COALESCE(excluded.username, users.username),
                 first_name=COALESCE(excluded.first_name, users.first_name),
                 last_seen=excluded.last_seen""",
            (tg_id, username, first_name, _role_for(tg_id), ts, ts),
        )
        if config.SUPER_ADMIN_ID and tg_id == config.SUPER_ADMIN_ID:
            await c.execute("UPDATE users SET role='superadmin', banned=0 WHERE id=?", (tg_id,))
    return await get_user(tg_id)  # type: ignore[return-value]


async def get_user(tg_id: int) -> Optional[dict]:
    c = conn()
    cur = await c.execute("SELECT * FROM users WHERE id=?", (tg_id,))
    row = await cur.fetchone()
    return dict(row) if row else None


async def ensure_user(tg_id: int) -> dict:
    user = await get_user(tg_id)
    if user:
        return user
    return await upsert_user(tg_id)


async def set_role(tg_id: int, role: str, actor: int) -> None:
    if role not in ("user", "admin", "superadmin"):
        raise ValueError("bad role")
    if role == "superadmin" and not (config.SUPER_ADMIN_ID and tg_id == config.SUPER_ADMIN_ID):
        raise ValueError("superadmin только владелец")
    async with tx() as c:
        await c.execute("UPDATE users SET role=? WHERE id=?", (role, tg_id))
        await c.execute(
            "INSERT INTO audit (id, actor, action, target, data, created_at) VALUES (?,?,?,?,?,?)",
            (uuid.uuid4().hex, actor, "set_role", tg_id, json.dumps({"role": role}), now()),
        )


async def set_ban(tg_id: int, banned: bool, reason: str, actor: int) -> None:
    async with tx() as c:
        await c.execute(
            "UPDATE users SET banned=?, ban_reason=? WHERE id=?",
            (1 if banned else 0, reason or None, tg_id),
        )
        await c.execute(
            "INSERT INTO audit (id, actor, action, target, data, created_at) VALUES (?,?,?,?,?,?)",
            (uuid.uuid4().hex, actor, "ban" if banned else "unban", tg_id,
             json.dumps({"reason": reason}), now()),
        )


async def add_bonus_tokens(tg_id: int, amount: int, actor: int, note: str = "") -> int:
    async with tx() as c:
        await c.execute(
            "UPDATE users SET bonus_tokens = MAX(0, bonus_tokens + ?) WHERE id=?",
            (int(amount), tg_id),
        )
        await c.execute(
            "INSERT INTO audit (id, actor, action, target, data, created_at) VALUES (?,?,?,?,?,?)",
            (uuid.uuid4().hex, actor, "bonus_tokens", tg_id,
             json.dumps({"amount": amount, "note": note}), now()),
        )
    user = await get_user(tg_id)
    return int(user["bonus_tokens"]) if user else 0


async def list_users(limit: int = 100, offset: int = 0, query: str = "") -> list[dict]:
    c = conn()
    if query.strip():
        q = f"%{query.strip()}%"
        cur = await c.execute(
            """SELECT * FROM users
               WHERE CAST(id AS TEXT) LIKE ? OR COALESCE(username,'') LIKE ? OR COALESCE(first_name,'') LIKE ?
               ORDER BY last_seen DESC LIMIT ? OFFSET ?""",
            (q, q, q, limit, offset),
        )
    else:
        cur = await c.execute(
            "SELECT * FROM users ORDER BY last_seen DESC LIMIT ? OFFSET ?", (limit, offset))
    return [dict(r) for r in await cur.fetchall()]


async def all_user_ids() -> list[int]:
    c = conn()
    cur = await c.execute("SELECT id FROM users WHERE banned=0")
    return [int(r["id"]) for r in await cur.fetchall()]


# --------------------------------------------------------------------------
# Настройки
# --------------------------------------------------------------------------

async def get_settings(tg_id: int) -> dict:
    c = conn()
    cur = await c.execute("SELECT data FROM settings WHERE user_id=?", (tg_id,))
    row = await cur.fetchone()
    data = dict(DEFAULT_SETTINGS)
    if row:
        try:
            stored = json.loads(row["data"])
            if isinstance(stored, dict):
                data.update({k: v for k, v in stored.items() if k in DEFAULT_SETTINGS})
        except ValueError:
            pass
    if data.get("model") not in registry.MODELS:
        data["model"] = registry.DEFAULT_MODEL
    return data


async def update_settings(tg_id: int, patch: dict) -> dict:
    current = await get_settings(tg_id)
    clean = {k: v for k, v in patch.items() if k in DEFAULT_SETTINGS}
    current.update(clean)
    async with tx() as c:
        await c.execute(
            """INSERT INTO settings (user_id, data, updated) VALUES (?,?,?)
               ON CONFLICT(user_id) DO UPDATE SET data=excluded.data, updated=excluded.updated""",
            (tg_id, json.dumps(current, ensure_ascii=False), now()),
        )
    return current


# --------------------------------------------------------------------------
# Чаты и сообщения
# --------------------------------------------------------------------------

async def create_chat(tg_id: int, title: str = "Новый чат", source: str = "app",
                      chat_id: Optional[str] = None) -> dict:
    cid = chat_id or uuid.uuid4().hex
    ts = now()
    async with tx() as c:
        await c.execute(
            "INSERT INTO chats (id, user_id, title, source, created_at, updated_at) VALUES (?,?,?,?,?,?)",
            (cid, tg_id, title[:120] or "Новый чат", source, ts, ts),
        )
    return await get_chat(cid)  # type: ignore[return-value]


async def get_chat(chat_id: str) -> Optional[dict]:
    c = conn()
    cur = await c.execute(
        """SELECT ch.*, (SELECT COUNT(*) FROM messages m WHERE m.chat_id=ch.id) AS msg_count
           FROM chats ch WHERE ch.id=?""", (chat_id,))
    row = await cur.fetchone()
    return dict(row) if row else None


async def bot_chat(tg_id: int, create: bool = True) -> Optional[dict]:
    """Активный чат, в который пишет бот."""
    c = conn()
    cur = await c.execute(
        "SELECT * FROM chats WHERE user_id=? AND source='bot' ORDER BY updated_at DESC LIMIT 1",
        (tg_id,),
    )
    row = await cur.fetchone()
    if row:
        return dict(row)
    if not create:
        return None
    return await create_chat(tg_id, "Чат из бота", "bot")


async def list_chats(tg_id: int) -> list[dict]:
    c = conn()
    cur = await c.execute(
        """SELECT ch.*, (SELECT COUNT(*) FROM messages m WHERE m.chat_id=ch.id) AS msg_count,
                  (SELECT content FROM messages m WHERE m.chat_id=ch.id AND m.role='user'
                   ORDER BY m.created_at ASC LIMIT 1) AS preview
           FROM chats ch WHERE ch.user_id=?
           ORDER BY ch.pinned DESC, ch.updated_at DESC""",
        (tg_id,),
    )
    out = []
    for r in await cur.fetchall():
        d = dict(r)
        d["created_at"] = iso(d["created_at"])
        d["updated_at"] = iso(d["updated_at"])
        preview = (d.get("preview") or "").replace("\n", " ").strip()
        d["preview"] = preview[:90]
        out.append(d)
    return out


async def rename_chat(chat_id: str, tg_id: int, title: str) -> None:
    async with tx() as c:
        await c.execute(
            "UPDATE chats SET title=?, updated_at=? WHERE id=? AND user_id=?",
            (title[:120] or "Новый чат", now(), chat_id, tg_id),
        )


async def delete_chat(chat_id: str, tg_id: int) -> None:
    async with tx() as c:
        await c.execute("DELETE FROM chats WHERE id=? AND user_id=?", (chat_id, tg_id))


async def touch_chat(chat_id: str) -> None:
    async with tx() as c:
        await c.execute("UPDATE chats SET updated_at=? WHERE id=?", (now(), chat_id))


async def set_pinned(chat_id: str, tg_id: int, pinned: bool) -> None:
    async with tx() as c:
        await c.execute("UPDATE chats SET pinned=? WHERE id=? AND user_id=?",
                        (1 if pinned else 0, chat_id, tg_id))


async def add_message(chat_id: str, role: str, content: str,
                      meta: Optional[dict] = None,
                      message_id: Optional[str] = None) -> dict:
    mid = message_id or uuid.uuid4().hex
    ts = now()
    async with tx() as c:
        cur = await c.execute("SELECT COALESCE(MAX(seq),0)+1 AS s FROM messages WHERE chat_id=?",
                              (chat_id,))
        seq = int((await cur.fetchone())["s"])
        await c.execute(
            """INSERT INTO messages (id, chat_id, role, content, meta, created_at, seq)
               VALUES (?,?,?,?,?,?,?)""",
            (mid, chat_id, role, content, json.dumps(meta or {}, ensure_ascii=False), ts, seq),
        )
        await c.execute("UPDATE chats SET updated_at=? WHERE id=?", (ts, chat_id))
    return {"id": mid, "chat_id": chat_id, "role": role, "content": content,
            "meta": meta or {}, "created_at": iso(ts), "seq": seq}


async def list_messages(chat_id: str, limit: int = 500) -> list[dict]:
    """Хвост переписки, а не её начало.

    Раньше `ORDER BY created_at ASC LIMIT 500` отдавал первые 500 сообщений:
    в длинном чате последние ответы не приходили, и пользователь видел
    «чат не открывается» — история на месте, а свежего ответа нет.
    """
    c = conn()
    cur = await c.execute(
        """SELECT * FROM (SELECT * FROM messages WHERE chat_id=?
                 ORDER BY created_at DESC, seq DESC LIMIT ?)
           ORDER BY created_at ASC, seq ASC""",
        (chat_id, limit),
    )
    out = []
    for r in await cur.fetchall():
        d = dict(r)
        try:
            d["meta"] = json.loads(d.get("meta") or "{}")
        except ValueError:
            d["meta"] = {}
        d["created_at"] = iso(d["created_at"])
        out.append(d)
    return out


async def history_for_model(chat_id: str, max_messages: int) -> list[dict]:
    msgs = await list_messages(chat_id)
    trimmed = msgs[-max_messages:] if len(msgs) > max_messages else msgs
    return [{"role": m["role"], "content": m["content"]} for m in trimmed
            if m["role"] in ("user", "assistant") and m["content"]]


async def delete_messages_from(chat_id: str, message_id: str) -> int:
    c = conn()
    cur = await c.execute("SELECT seq FROM messages WHERE id=?", (message_id,))
    row = await cur.fetchone()
    if not row:
        return 0
    async with tx() as c2:
        cur2 = await c2.execute("DELETE FROM messages WHERE chat_id=? AND seq>=?",
                                (chat_id, int(row["seq"])))
        return cur2.rowcount or 0


async def drop_last_answer(chat_id: str) -> int:
    """Убирает последний ответ ассистента: для «перегенерировать».

    Без этого повторный ответ добавлялся к чату вторым сообщением, и в
    истории оставались оба варианта — переписка пухла, а модель на
    следующем шаге видела два противоречащих ответа подряд.
    """
    msgs = await list_messages(chat_id)
    cut = None
    for msg in reversed(msgs):
        if msg["role"] == "assistant":
            cut = msg["id"]
            break
        if msg["role"] == "user":
            break
    if not cut:
        return 0
    return await delete_messages_from(chat_id, cut)


async def last_user_message(chat_id: str) -> Optional[dict]:
    """Последнее сообщение пользователя — что повторить при перегенерации."""
    c = conn()
    cur = await c.execute(
        """SELECT * FROM messages WHERE chat_id=? AND role='user'
           ORDER BY seq DESC LIMIT 1""", (chat_id,))
    row = await cur.fetchone()
    if not row:
        return None
    out = dict(row)
    try:
        out["meta"] = json.loads(out.get("meta") or "{}")
    except ValueError:
        out["meta"] = {}
    return out


# --------------------------------------------------------------------------
# Лимиты
# --------------------------------------------------------------------------

def limits_for(user: dict) -> dict:
    role = user.get("role") or "user"
    if role == "superadmin":
        return {"tier": "unlimited", "daily_soft": None, "daily_hard": None,
                "bonus": int(user.get("bonus_tokens") or 0), "unlimited": True}
    if role == "admin":
        return {"tier": "admin", "daily_soft": config.ADMIN_PAID_TOKENS_PER_DAY,
                "daily_hard": config.ADMIN_HARD_TOKENS_PER_DAY,
                "bonus": int(user.get("bonus_tokens") or 0), "unlimited": False}
    return {"tier": "free", "daily_soft": config.FREE_PAID_TOKENS_PER_DAY,
            "daily_hard": config.FREE_PAID_TOKENS_PER_DAY,
            "bonus": int(user.get("bonus_tokens") or 0), "unlimited": False}


async def usage_today(tg_id: int, day: Optional[str] = None) -> dict:
    day = day or today_str()
    c = conn()
    cur = await c.execute(
        "SELECT * FROM usage WHERE user_id=? AND day=?", (tg_id, day))
    rows = [dict(r) for r in await cur.fetchall()]
    total_weighted = sum(float(r["weighted"] or 0) for r in rows)
    total_in = sum(int(r["tokens_in"] or 0) for r in rows)
    total_out = sum(int(r["tokens_out"] or 0) for r in rows)
    by_model = []
    for r in rows:
        model = registry.MODELS.get(r["model_key"])
        by_model.append({
            "model_key": r["model_key"],
            "label": model.label if model else r["model_key"],
            "tokens_in": int(r["tokens_in"]),
            "tokens_out": int(r["tokens_out"]),
            "weighted": float(r["weighted"]),
            "requests": int(r["requests"]),
        })
    by_model.sort(key=lambda x: -x["weighted"])
    return {"day": day, "weighted": total_weighted, "tokens_in": total_in,
            "tokens_out": total_out, "by_model": by_model}


async def record_usage(tg_id: int, model_key: str, tokens_in: int, tokens_out: int,
                       chat_id: Optional[str] = None,
                       chat_title: Optional[str] = None) -> dict:
    model = registry.get_model(model_key)
    weighted = 0.0 if model.free else (tokens_in + tokens_out) * float(model.multiplier)
    day = today_str()
    cost = prices.cost_rub(model, int(tokens_in), int(tokens_out))
    async with tx() as c:
        await c.execute(
            """INSERT INTO usage (user_id, day, model_key, tokens_in, tokens_out, weighted, requests)
               VALUES (?,?,?,?,?,?,1)
               ON CONFLICT(user_id, day, model_key) DO UPDATE SET
                 tokens_in=usage.tokens_in+excluded.tokens_in,
                 tokens_out=usage.tokens_out+excluded.tokens_out,
                 weighted=usage.weighted+excluded.weighted,
                 requests=usage.requests+1""",
            (tg_id, day, model_key, int(tokens_in), int(tokens_out), weighted),
        )
        # Журнал запросов: «кто, когда, какая модель, сколько токенов и рублей».
        # Из него админка строит подробную статистику по времени.
        await c.execute(
            """INSERT INTO usage_events (id, user_id, chat_id, chat_title, model_key,
                                         provider, tokens_in, tokens_out, cost_rub, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (uuid.uuid4().hex, tg_id, chat_id, (chat_title or "")[:120] or None,
             model_key, model.provider, int(tokens_in), int(tokens_out), cost, now()),
        )
    return {"weighted": weighted, "day": day, "cost_rub": cost}


async def admin_usage_events(days: int = 7, limit: int = 300,
                             user_id: Optional[int] = None) -> list[dict]:
    """Последние запросы: кто, когда, какая модель, токены и цена."""
    c = conn()
    since = now() - max(1, int(days)) * 86400 if days > 0 else 0
    sql = ("SELECT e.*, u.username, u.first_name FROM usage_events e "
           "LEFT JOIN users u ON u.id = e.user_id WHERE e.created_at >= ?")
    args: list = [since]
    if user_id:
        sql += " AND e.user_id = ?"
        args.append(int(user_id))
    sql += " ORDER BY e.created_at DESC LIMIT ?"
    args.append(max(1, min(int(limit), 2000)))
    cur = await c.execute(sql, tuple(args))
    out = []
    for r in await cur.fetchall():
        d = dict(r)
        d["created_at"] = iso(float(d["created_at"]))
        d["model_label"] = registry.get_model(d.get("model_key")).label
        out.append(d)
    return out


# --------------------------------------------------------------------------
# Техподдержка: переписка пользователя с админом
# --------------------------------------------------------------------------

async def add_support_message(tg_id: int, text: str, from_admin: bool = False,
                              read_at: Optional[float] = None) -> dict:
    """Новое сообщение в поддержку.

    read_at — момент, когда его прочитала *другая* сторона: NULL значит
    «ещё не прочитано». Поэтому сообщение пользователя админ видит
    непрочитанным, а ответ админа — непрочитанным у пользователя.
    """
    mid = uuid.uuid4().hex
    ts = now()
    async with tx() as c:
        await c.execute(
            """INSERT INTO support_messages (id, user_id, from_admin, text, created_at, read_at)
               VALUES (?,?,?,?,?,?)""",
            (mid, tg_id, 1 if from_admin else 0, text[:8000], ts, read_at),
        )
    return {"id": mid, "user_id": tg_id, "from_admin": from_admin,
            "text": text[:8000], "created_at": iso(ts)}


async def support_thread(tg_id: int, limit: int = 200) -> list[dict]:
    c = conn()
    cur = await c.execute(
        "SELECT * FROM support_messages WHERE user_id=? ORDER BY created_at LIMIT ?",
        (tg_id, limit))
    out = []
    for r in await cur.fetchall():
        d = dict(r)
        d["from_admin"] = bool(d["from_admin"])
        d["created_at"] = iso(float(d["created_at"]))
        out.append(d)
    return out


async def support_threads(query: str = "", limit: int = 100) -> list[dict]:
    """Список обращений: последнее сообщение и непрочитанные для админа."""
    c = conn()
    q = f"%{query.strip()}%" if query.strip() else None
    if q:
        cur = await c.execute(
            """SELECT s.user_id, MAX(s.created_at) last_at,
                      SUM(CASE WHEN s.from_admin=0 THEN 1 ELSE 0 END) total,
                      SUM(CASE WHEN s.from_admin=0 AND s.read_at IS NULL THEN 1 ELSE 0 END) unread
               FROM support_messages s
               LEFT JOIN users u ON u.id=s.user_id
               WHERE COALESCE(u.username,'') LIKE ? OR COALESCE(u.first_name,'') LIKE ?
                  OR CAST(s.user_id AS TEXT) LIKE ?
               GROUP BY s.user_id ORDER BY last_at DESC LIMIT ?""",
            (q, q, q, limit))
    else:
        cur = await c.execute(
            """SELECT user_id, MAX(created_at) last_at,
                      SUM(CASE WHEN from_admin=0 THEN 1 ELSE 0 END) total,
                      SUM(CASE WHEN from_admin=0 AND read_at IS NULL THEN 1 ELSE 0 END) unread
               FROM support_messages GROUP BY user_id ORDER BY last_at DESC LIMIT ?""",
            (limit,))
    rows = [dict(r) for r in await cur.fetchall()]
    for d in rows:
        uid = int(d["user_id"])
        user = await get_user(uid) or {}
        d["username"] = user.get("username")
        d["first_name"] = user.get("first_name")
        d["last_at"] = iso(float(d["last_at"]))
        d["unread"] = int(d["unread"] or 0)
        cur = await c.execute(
            "SELECT text, from_admin FROM support_messages WHERE user_id=? "
            "ORDER BY created_at DESC LIMIT 1", (uid,))
        last = await cur.fetchone()
        if last:
            d["last_text"] = str(last["text"])[:120]
            d["last_from_admin"] = bool(last["from_admin"])
    return rows


async def mark_support_read(tg_id: Optional[int] = None,
                            as_admin: bool = True) -> int:
    """Отмечает прочитанные сообщения с одной из сторон.

    read_at у сообщения — это «когда его прочитал получатель». Значит,
    админ читает сообщения пользователя (from_admin=0), а пользователь —
    ответы админа (from_admin=1). Раньше помечались оба направления сразу,
    и счётчик непрочитанных всегда был нулевым.
    """
    c = conn()
    target = 0 if as_admin else 1
    if tg_id is None:
        cur = await c.execute(
            "UPDATE support_messages SET read_at=? WHERE from_admin=? AND read_at IS NULL",
            (now(), target))
    else:
        cur = await c.execute(
            "UPDATE support_messages SET read_at=? WHERE user_id=? AND from_admin=? "
            "AND read_at IS NULL",
            (now(), tg_id, target))
    await c.commit()
    return cur.rowcount or 0


async def support_unread(tg_id: int) -> dict:
    """Сколько непрочитанных с каждой стороны — для бейджа в приложении."""
    c = conn()
    cur = await c.execute(
        "SELECT SUM(CASE WHEN from_admin=0 AND read_at IS NULL THEN 1 ELSE 0 END) for_admin, "
        "SUM(CASE WHEN from_admin=1 AND read_at IS NULL THEN 1 ELSE 0 END) for_user "
        "FROM support_messages WHERE user_id=?", (tg_id,))
    row = await cur.fetchone()
    return {"for_admin": int((row and row["for_admin"]) or 0),
            "for_user": int((row and row["for_user"]) or 0)}


async def confirm_consent(tg_id: int) -> dict:
    """Галочка «мне есть 14 лет» + принятие политики."""
    async with tx() as c:
        await c.execute(
            "UPDATE users SET age_confirmed=1, consent_at=? WHERE id=?",
            (now(), tg_id))
    return await get_user(tg_id) or {}


async def limit_state(tg_id: int) -> dict:
    user = await ensure_user(tg_id)
    lim = limits_for(user)
    used = await usage_today(tg_id)
    spent = used["weighted"]
    budget = lim["daily_hard"]
    bonus = lim["bonus"]
    if lim["unlimited"]:
        remaining = None
        pct = 0.0
    else:
        remaining = max(0.0, float(budget) + bonus - spent)
        pct = 0.0 if not (budget + bonus) else min(100.0, spent / (budget + bonus) * 100)
    soft = lim["daily_soft"]
    warn = bool(soft is not None and not lim["unlimited"]
                and spent >= soft and lim["tier"] == "admin")
    exhausted = bool(not lim["unlimited"] and remaining is not None and remaining <= 0)
    return {
        "tier": lim["tier"],
        "unlimited": lim["unlimited"],
        "daily_soft": soft,
        "daily_hard": budget,
        "bonus": bonus,
        "used": spent,
        "remaining": remaining,
        "percent": pct,
        "warn": warn,
        "exhausted": exhausted,
        "tokens_in": used["tokens_in"],
        "tokens_out": used["tokens_out"],
        "by_model": used["by_model"],
        "day": used["day"],
    }


async def can_spend(tg_id: int, model_key: str, estimate: int = 0) -> tuple[bool, str]:
    model = registry.get_model(model_key)
    if model.free:
        return True, ""
    state = await limit_state(tg_id)
    if state["unlimited"] or state["remaining"] is None:
        return True, ""
    if state["remaining"] <= 0:
        return False, "Дневной лимит исчерпан. Бесплатная модель доступна без ограничений."
    if estimate and estimate > state["remaining"]:
        return False, f"Не хватает лимита: нужно ~{estimate}, осталось {int(state['remaining'])}."
    return True, ""


async def usage_history(tg_id: int, days: int = 14) -> list[dict]:
    c = conn()
    tz = timezone(timedelta(hours=config.LIMIT_TZ_OFFSET_HOURS))
    out = []
    for i in range(days - 1, -1, -1):
        day = (datetime.now(tz) - timedelta(days=i)).strftime("%Y-%m-%d")
        cur = await c.execute(
            "SELECT COALESCE(SUM(weighted),0) AS w, COALESCE(SUM(tokens_in),0) AS ti, "
            "COALESCE(SUM(tokens_out),0) AS to_, COALESCE(SUM(requests),0) AS r "
            "FROM usage WHERE user_id=? AND day=?", (tg_id, day))
        row = await cur.fetchone()
        out.append({"day": day, "weighted": float(row["w"]), "tokens_in": int(row["ti"]),
                    "tokens_out": int(row["to_"]), "requests": int(row["r"])})
    return out


def _since_day(days: int) -> str:
    """Начало периода в днях: 0 — сегодня, 7 — последние 7 дней, и т.д."""
    tz = timezone(timedelta(hours=config.LIMIT_TZ_OFFSET_HOURS))
    span = max(1, int(days))
    return (datetime.now(tz) - timedelta(days=span - 1)).strftime("%Y-%m-%d")


async def admin_usage(days: int = 7) -> dict:
    """Статистика для админки: по пользователям, моделям и дням."""
    c = conn()
    first_day = _since_day(days) if days > 0 else "0000-00-00"
    where = "WHERE u.day >= ?" if days > 0 else ""
    args: tuple = (first_day,) if days > 0 else ()

    cur = await c.execute(
        f"""SELECT u.user_id, u.model_key,
                   SUM(u.tokens_in) ti, SUM(u.tokens_out) to_,
                   SUM(u.weighted) w, SUM(u.requests) r
            FROM usage u {where}
            GROUP BY u.user_id, u.model_key""", args)
    rows = [dict(r) for r in await cur.fetchall()]

    # Имена пользователей: одним запросом, чтобы не бить базу в цикле.
    users: dict[int, dict] = {}
    if rows:
        ids = sorted({int(r["user_id"]) for r in rows})
        marks = ",".join("?" * len(ids))
        cur = await c.execute(
            f"""SELECT id, username, first_name, role FROM users WHERE id IN ({marks})""",
            tuple(ids))
        for r in await cur.fetchall():
            users[int(r["id"])] = dict(r)

    by_user: dict[int, dict] = {}
    by_model: dict[str, dict] = {}
    by_provider: dict[str, dict] = {}

    for r in rows:
        uid = int(r["user_id"])
        key = str(r["model_key"])
        model = registry.get_model(key)
        cost = prices.cost_rub(model, int(r["ti"]), int(r["to_"])) or 0.0
        priced = bool(prices.prices_for(model)[2])

        info = users.get(uid) or {}
        u = by_user.setdefault(uid, {
            "user_id": uid,
            "username": info.get("username"),
            "first_name": info.get("first_name"),
            "role": info.get("role") or "user",
            "tokens_in": 0, "tokens_out": 0, "weighted": 0.0,
            "requests": 0, "cost_rub": 0.0, "models": {},
            "has_price": False,
        })
        u["tokens_in"] += int(r["ti"])
        u["tokens_out"] += int(r["to_"])
        u["weighted"] += float(r["w"])
        u["requests"] += int(r["r"])
        u["cost_rub"] += cost
        u["has_price"] = bool(u["has_price"]) or priced
        u["models"][key] = {
            "tokens_in": int(r["ti"]), "tokens_out": int(r["to_"]),
            "requests": int(r["r"]), "cost_rub": round(cost, 4),
            "has_price": priced,
        }

        m = by_model.setdefault(key, {
            "model": key, "label": model.label, "provider": model.provider,
            "tokens_in": 0, "tokens_out": 0, "requests": 0,
            "weighted": 0.0, "cost_rub": 0.0, "free": model.free,
            "has_price": priced,
        })
        m["tokens_in"] += int(r["ti"])
        m["tokens_out"] += int(r["to_"])
        m["requests"] += int(r["r"])
        m["weighted"] += float(r["w"])
        m["cost_rub"] += cost
        m["has_price"] = bool(m["has_price"]) or priced

        p = by_provider.setdefault(model.provider, {
            "provider": model.provider, "label": registry.PROVIDERS[model.provider].label,
            "tokens_in": 0, "tokens_out": 0, "requests": 0, "cost_rub": 0.0,
            "has_price": priced,
        })
        p["tokens_in"] += int(r["ti"])
        p["tokens_out"] += int(r["to_"])
        p["requests"] += int(r["r"])
        p["cost_rub"] += cost
        p["has_price"] = bool(p["has_price"]) or priced

    for bucket in list(by_user.values()) + list(by_model.values()) + list(by_provider.values()):
        bucket["cost_rub"] = round(float(bucket["cost_rub"]), 4)
        bucket["weighted"] = round(float(bucket.get("weighted") or 0), 2)

    # Дневной ряд — для графика.
    dwhere = "WHERE day >= ?" if days > 0 else ""
    cur = await c.execute(
        f"""SELECT day, SUM(tokens_in) ti, SUM(tokens_out) to_,
                   SUM(weighted) w, SUM(requests) r
            FROM usage {dwhere} GROUP BY day ORDER BY day""", args)
    by_day = [{
        "day": r["day"], "tokens_in": int(r["ti"]), "tokens_out": int(r["to_"]),
        "weighted": round(float(r["w"]), 2), "requests": int(r["r"]),
    } for r in await cur.fetchall()]

    return {
        "days": days,
        "since": first_day if days > 0 else None,
        "users": sorted(by_user.values(), key=lambda x: -x["cost_rub"]),
        "models": sorted(by_model.values(), key=lambda x: -x["cost_rub"]),
        "providers": sorted(by_provider.values(), key=lambda x: -x["cost_rub"]),
        "by_day": by_day,
        "totals": {
            "cost_rub": round(sum(float(x["cost_rub"]) for x in by_model.values()), 4),
            "tokens_in": sum(int(x["tokens_in"]) for x in by_model.values()),
            "tokens_out": sum(int(x["tokens_out"]) for x in by_model.values()),
            "requests": sum(int(x["requests"]) for x in by_model.values()),
            # Токены моделей без цены: их нельзя перевести в рубли, но считать нужно.
            "unpriced_tokens": sum(int(x["tokens_in"]) + int(x["tokens_out"])
                                   for x in by_model.values() if not x.get("has_price")),
        },
    }


# --------------------------------------------------------------------------
# Балансы провайдеров: ручные значения, которые админ вводит сам
# --------------------------------------------------------------------------

async def provider_balance(provider: str) -> Optional[dict]:
    c = conn()
    cur = await c.execute("SELECT * FROM provider_balance WHERE provider=?", (provider,))
    row = await cur.fetchone()
    if not row:
        return None
    d = dict(row)
    if d.get("updated_at"):
        d["updated_at"] = iso(float(d["updated_at"]))
    return d


async def set_provider_balance(provider: str, amount: float, note: str,
                               actor: int) -> dict:
    async with tx() as c:
        await c.execute(
            """INSERT INTO provider_balance (provider, amount, note, updated_at)
               VALUES (?,?,?,?)
               ON CONFLICT(provider) DO UPDATE SET
                 amount=excluded.amount, note=excluded.note,
                 updated_at=excluded.updated_at""",
            (provider, float(amount), note[:200], now()),
        )
        await c.execute(
            "INSERT INTO audit (id, actor, action, target, data, created_at) VALUES (?,?,?,?,?,?)",
            (uuid.uuid4().hex, actor, "provider_balance", None,
             json.dumps({"provider": provider, "amount": amount}), now()),
        )
    return {**(await provider_balance(provider) or {}), "provider": provider}


async def all_provider_balances() -> dict[str, dict]:
    c = conn()
    cur = await c.execute("SELECT * FROM provider_balance")
    out: dict[str, dict] = {}
    for r in await cur.fetchall():
        d = dict(r)
        if d.get("updated_at"):
            d["updated_at"] = iso(float(d["updated_at"]))
        out[d["provider"]] = d
    return out


# --------------------------------------------------------------------------
# Множители моделей: значение правит супер-админ, хранится в базе
# --------------------------------------------------------------------------

async def model_multipliers() -> dict[str, float]:
    """Сохранённые множители. Нет записи — действует значение из кода."""
    c = conn()
    cur = await c.execute("SELECT model_key, multiplier FROM model_multiplier")
    return {r["model_key"]: float(r["multiplier"]) for r in await cur.fetchall()}


async def set_model_multiplier(model_key: str, multiplier: float,
                               actor: int) -> dict:
    async with tx() as c:
        await c.execute(
            """INSERT INTO model_multiplier (model_key, multiplier, updated_at, updated_by)
               VALUES (?,?,?,?)
               ON CONFLICT(model_key) DO UPDATE SET
                 multiplier=excluded.multiplier,
                 updated_at=excluded.updated_at,
                 updated_by=excluded.updated_by""",
            (model_key, float(multiplier), now(), int(actor)),
        )
        await c.execute(
            "INSERT INTO audit (id, actor, action, target, data, created_at) VALUES (?,?,?,?,?,?)",
            (uuid.uuid4().hex, int(actor), "model_multiplier", None,
             json.dumps({"model_key": model_key, "multiplier": multiplier}), now()),
        )
    return {"model_key": model_key, "multiplier": float(multiplier)}


# --------------------------------------------------------------------------
# Файлы
# --------------------------------------------------------------------------

async def add_file(tg_id: int, name: str, path: str, size: int,
                   mime: str, chat_id: Optional[str] = None) -> dict:
    fid = uuid.uuid4().hex
    async with tx() as c:
        await c.execute(
            """INSERT INTO files (id, user_id, chat_id, name, path, size, mime, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (fid, tg_id, chat_id, name, path, size, mime, now()),
        )
    return {"id": fid, "name": name, "size": size, "mime": mime,
            "chat_id": chat_id, "path": path}


async def list_files(tg_id: int, chat_id: Optional[str] = None) -> list[dict]:
    c = conn()
    if chat_id:
        cur = await c.execute(
            "SELECT * FROM files WHERE user_id=? AND chat_id=? ORDER BY created_at DESC",
            (tg_id, chat_id))
    else:
        cur = await c.execute(
            "SELECT * FROM files WHERE user_id=? ORDER BY created_at DESC LIMIT 500", (tg_id,))
    out = []
    for r in await cur.fetchall():
        d = dict(r)
        d["created_at"] = iso(d["created_at"])
        out.append(d)
    return out


async def get_file(fid: str, tg_id: int) -> Optional[dict]:
    c = conn()
    cur = await c.execute("SELECT * FROM files WHERE id=? AND user_id=?", (fid, tg_id))
    row = await cur.fetchone()
    return dict(row) if row else None


async def delete_file(fid: str, tg_id: int) -> Optional[dict]:
    row = await get_file(fid, tg_id)
    if not row:
        return None
    async with tx() as c:
        await c.execute("DELETE FROM files WHERE id=? AND user_id=?", (fid, tg_id))
    return row


async def files_usage(tg_id: int) -> tuple[int, int]:
    c = conn()
    cur = await c.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(size),0) AS s FROM files WHERE user_id=?", (tg_id,))
    row = await cur.fetchone()
    return int(row["n"]), int(row["s"])


# --------------------------------------------------------------------------
# Авторизация через бота
# --------------------------------------------------------------------------

def _code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


async def create_login_code(tg_id: Optional[int] = None) -> str:
    """Код создаёт приложение (без владельца) или бот (с владельцем)."""
    code = _code()
    async with tx() as c:
        await c.execute("DELETE FROM login_codes WHERE created_at<?", (now() - 86400,))
        if tg_id:
            await c.execute("DELETE FROM login_codes WHERE user_id=?", (tg_id,))
        await c.execute("INSERT INTO login_codes (code, user_id, created_at) VALUES (?,?,?)",
                        (code, tg_id, now()))
    return code


async def bind_login_code(code: str, tg_id: int) -> bool:
    """Бот подтверждает код: привязывает его к юзеру и заводит аккаунт."""
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(code) != 6:
        return False
    c = conn()
    cur = await c.execute("SELECT * FROM login_codes WHERE code=?", (code,))
    row = await cur.fetchone()
    if not row or row["used_at"]:
        return False
    if now() - float(row["created_at"]) > 1800:
        return False
    await ensure_user(tg_id)
    async with tx() as c2:
        await c2.execute("UPDATE login_codes SET user_id=? WHERE code=?", (tg_id, code))
    return True


async def redeem_login_code(code: str, device_name: str = "Android") -> Optional[dict]:
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(code) != 6:
        return None
    c = conn()
    cur = await c.execute("SELECT * FROM login_codes WHERE code=?", (code,))
    row = await cur.fetchone()
    if not row or row["used_at"] or not row["user_id"]:
        return None
    if now() - float(row["created_at"]) > 1800:
        return None
    tg_id = int(row["user_id"])
    user = await ensure_user(tg_id)
    if user.get("banned"):
        return None
    did = uuid.uuid4().hex
    ts = now()
    async with tx() as c2:
        await c2.execute("UPDATE login_codes SET used_at=? WHERE code=?", (ts, code))
        await c2.execute(
            "INSERT INTO devices (id, user_id, name, created_at, last_seen) VALUES (?,?,?,?,?)",
            (did, tg_id, device_name[:60], ts, ts),
        )
    return {"device_id": did, "user": user}


async def get_device(device_id: str) -> Optional[dict]:
    c = conn()
    cur = await c.execute("SELECT * FROM devices WHERE id=? AND revoked=0", (device_id,))
    row = await cur.fetchone()
    return dict(row) if row else None


async def touch_device(device_id: str) -> None:
    async with tx() as c:
        await c.execute("UPDATE devices SET last_seen=? WHERE id=?", (now(), device_id))


async def list_devices(tg_id: int) -> list[dict]:
    c = conn()
    cur = await c.execute(
        "SELECT * FROM devices WHERE user_id=? AND revoked=0 ORDER BY last_seen DESC", (tg_id,))
    out = []
    for r in await cur.fetchall():
        d = dict(r)
        d["created_at"] = iso(d["created_at"])
        d["last_seen"] = iso(d["last_seen"])
        out.append(d)
    return out


async def revoke_device(tg_id: int, device_id: str) -> None:
    async with tx() as c:
        await c.execute("UPDATE devices SET revoked=1 WHERE id=? AND user_id=?",
                        (device_id, tg_id))


# --------------------------------------------------------------------------
# Аудит и статистика
# --------------------------------------------------------------------------

async def audit(actor: Optional[int], action: str, target: Optional[int] = None,
                data: Optional[dict] = None) -> None:
    async with tx() as c:
        await c.execute(
            "INSERT INTO audit (id, actor, action, target, data, created_at) VALUES (?,?,?,?,?,?)",
            (uuid.uuid4().hex, actor, action, target,
             json.dumps(data or {}, ensure_ascii=False), now()),
        )


async def audit_log(limit: int = 100) -> list[dict]:
    c = conn()
    cur = await c.execute("SELECT * FROM audit ORDER BY created_at DESC LIMIT ?", (limit,))
    out = []
    for r in await cur.fetchall():
        d = dict(r)
        try:
            d["data"] = json.loads(d.get("data") or "{}")
        except ValueError:
            d["data"] = {}
        d["created_at"] = iso(d["created_at"])
        out.append(d)
    return out


async def global_stats() -> dict:
    c = conn()
    async def one(sql: str, args: Iterable = ()) -> Any:
        cur = await c.execute(sql, tuple(args))
        row = await cur.fetchone()
        return row[0] if row else 0
    users_count = await one("SELECT COUNT(*) FROM users")
    chats_count = await one("SELECT COUNT(*) FROM chats")
    msgs_count = await one("SELECT COUNT(*) FROM messages")
    files_count = await one("SELECT COUNT(*) FROM files")
    files_size = await one("SELECT COALESCE(SUM(size),0) FROM files")
    day = today_str()
    today_weighted = await one("SELECT COALESCE(SUM(weighted),0) FROM usage WHERE day=?", (day,))
    today_requests = await one("SELECT COALESCE(SUM(requests),0) FROM usage WHERE day=?", (day,))
    banned = await one("SELECT COUNT(*) FROM users WHERE banned=1")
    admins = await one("SELECT COUNT(*) FROM users WHERE role IN ('admin','superadmin')")
    cur = await c.execute(
        """SELECT model_key, SUM(tokens_in) ti, SUM(tokens_out) to_, SUM(weighted) w, SUM(requests) r
           FROM usage WHERE day=? GROUP BY model_key ORDER BY w DESC""", (day,))
    by_model = [dict(r) for r in await cur.fetchall()]
    return {
        "users": users_count, "chats": chats_count, "messages": msgs_count,
        "files": files_count, "files_bytes": files_size, "banned": banned, "admins": admins,
        "today_weighted": float(today_weighted), "today_requests": int(today_requests),
        "by_model_today": by_model, "day": day,
    }