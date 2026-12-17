"""Ожидающие подтверждения входа: код → будущее событие.

Приложение после показа кода опрашивает /api/auth/claim. Если хочется
мгновенной реакции, бот будит ожидающий запрос через этот реестр.
"""
from __future__ import annotations

import asyncio
from typing import Dict

waiters: Dict[int, asyncio.Future] = {}


def register(user_id: int) -> asyncio.Future:
    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    waiters[user_id] = fut
    return fut


def pop(user_id: int):
    return waiters.pop(user_id, None)


def wake_all() -> None:
    for fut in list(waiters.values()):
        if not fut.done():
            fut.set_result(True)
    waiters.clear()