"""Мост между исходным ботом Memofey и базой приложения.

Файл bot/memofey.py не меняется. Вместо этого подменяем две его функции:
  • ctx_append — кроме локального JSON-контекста пишет сообщение в общую базу;
  • ctx_clear  — очищает и чат бота в приложении.

Благодаря этому:
  • сообщения из бота видны в приложении;
  • сообщения из приложения попадают в контекст бота;
  • /reset и удаление чата синхронны.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from contextlib import contextmanager
from typing import Optional

from . import store

log = logging.getLogger("bridge")

_memofey = None
_loop: Optional[asyncio.AbstractEventLoop] = None
_orig_append = None
_orig_clear = None
_patched = False

# Пока флаг стоит, ctx_append не зеркалит в базу. Нужно, когда сообщение
# пришло из приложения: оно уже записано в store, дубль не нужен.
_local = threading.local()


def _muted() -> bool:
    return bool(getattr(_local, "mute", False))


@contextmanager
def muted():
    prev = getattr(_local, "mute", False)
    _local.mute = True
    try:
        yield
    finally:
        _local.mute = prev


def memofey():
    """Ленивый импорт бота: он тяжёлый и требует переменные окружения."""
    global _memofey
    if _memofey is None:
        from bot import memofey as module
        # memofey.py глушит все логи (logging.disable(CRITICAL)) — возвращаем.
        logging.disable(logging.NOTSET)
        _memofey = module
    return _memofey


def attach(loop: asyncio.AbstractEventLoop) -> None:
    global _loop
    _loop = loop


def _run(coro) -> None:
    """Выполнить корутину в основном цикле.

    Вызывается из рабочих потоков бота (через asyncio.to_thread), поэтому
    обычный путь — run_coroutine_threadsafe. Если же мы уже внутри цикла,
    планируем задачу напрямую: иначе она может потеряться.
    """
    if _loop is None or _loop.is_closed():
        return
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is _loop:
        _loop.create_task(coro)
        return
    try:
        asyncio.run_coroutine_threadsafe(coro, _loop)
    except Exception as exc:  # noqa: BLE001
        log.info("bridge schedule failed: %s", exc)


async def _mirror(user_id: int, role: str, content: str,
                  images: Optional[list] = None) -> None:
    try:
        chat = await store.bot_chat(user_id)
        meta = {"images": len(images)} if images else {}
        await store.add_message(chat["id"], role, content or "", meta)
    except Exception as exc:  # noqa: BLE001
        log.info("mirror failed: %s", exc)


async def _wipe(user_id: int) -> None:
    try:
        chat = await store.bot_chat(user_id, create=False)
        if chat:
            await store.delete_chat(chat["id"], user_id)
    except Exception as exc:  # noqa: BLE001
        log.info("wipe failed: %s", exc)


def _patched_append(user_id: int, role: str, content: str,
                    images: Optional[list] = None) -> None:
    if _orig_append is not None:
        _orig_append(user_id, role, content, images)
    if not _muted():
        _run(_mirror(user_id, role, content, images))


def _patched_clear(user_id: int) -> None:
    if _orig_clear is not None:
        _orig_clear(user_id)
    if not _muted():
        _run(_wipe(user_id))


def patch() -> bool:
    """Подменить ctx_append и ctx_clear. Повторный вызов безопасен."""
    global _orig_append, _orig_clear, _patched
    if _patched:
        return True
    bot = memofey()
    _orig_append = bot.ctx_append
    _orig_clear = bot.ctx_clear
    bot.ctx_append = _patched_append
    bot.ctx_clear = _patched_clear
    _patched = True
    log.info("связал контекст бота с базой приложения")
    return True


# --------------------------------------------------------------------------
# Приложение → контекст бота
# --------------------------------------------------------------------------

def feed_user(user_id: int, text: str) -> None:
    try:
        with muted():
            memofey().ctx_append(user_id, "user", text)
    except Exception as exc:  # noqa: BLE001
        log.info("feed user failed: %s", exc)


def feed_assistant(user_id: int, text: str) -> None:
    try:
        with muted():
            memofey().ctx_append(user_id, "assistant", text)
    except Exception as exc:  # noqa: BLE001
        log.info("feed assistant failed: %s", exc)


def reset_context(user_id: int) -> None:
    try:
        with muted():
            memofey().ctx_clear(user_id)
    except Exception as exc:  # noqa: BLE001
        log.info("reset context failed: %s", exc)


def bot_module():
    return memofey()