"""Цены моделей в рублях за 1M токенов.

Источник — прайс бота (`bot/memofey.py`, DEFAULT_PRICES_RUB). Здесь он вынесен
в отдельный модуль, чтобы сервер мог считать стоимость запроса сам и писать её
в meta сообщения: тогда «баночка» в приложении работает и в истории, и офлайн.

Переопределение без правки кода: NEURO_PRICES_JSON='{"qwen3.8-max": [3.73, 4.98]}'
Значение — пара [цена_входа, цена_выхода] в рублях за 1M токенов.
"""
from __future__ import annotations

import json
import os
from typing import Optional

from .registry import Model, price_key

# Прайс задан для тех моделей, где цены известны точно.
DEFAULT_PRICES_RUB: dict[str, tuple[float, float]] = {
    "qwen3.8-max": (3.73, 4.98),
    "deepseek-v4.1-flash-1017": (1.49, 5.80),
    "deepseek-v4.1-flash": (1.49, 5.80),
}

# Бесплатные провайдеры: цена нулевая, но это не «нет данных».
FREE_PRICES_RUB: dict[str, tuple[float, float]] = {
    "groq:qwen/qwen3.8-27b": (0.0, 0.0),
}


def _load_overrides() -> None:
    raw = (os.getenv("NEURO_PRICES_JSON") or "").strip()
    if not raw:
        return
    try:
        data = json.loads(raw)
    except ValueError:
        return
    if not isinstance(data, dict):
        return
    for key, value in data.items():
        if isinstance(value, (list, tuple)) and len(value) == 2:
            try:
                DEFAULT_PRICES_RUB[str(key)] = (float(value[0]), float(value[1]))
            except (TypeError, ValueError):
                continue


_load_overrides()


def prices_for(model: Model) -> tuple[Optional[float], Optional[float], bool]:
    """(вход, выход, точная ли цена) в рублях за 1M токенов.

    Если цены модели нет в таблице, возвращаем None — честное «цена не задана»,
    как и в боте. Подставлять множитель лимита вместо цены нельзя: это разные
    величины, и пользователь увидел бы выдуманную сумму.
    """
    if model.free:
        exact = FREE_PRICES_RUB.get(price_key(model))
        if exact:
            return exact[0], exact[1], True
        return 0.0, 0.0, True

    exact = DEFAULT_PRICES_RUB.get(price_key(model))
    if exact:
        return exact[0], exact[1], True
    return None, None, False


def cost_rub(model: Model, tokens_in: int, tokens_out: int) -> Optional[float]:
    """Стоимость запроса в рублях. None — если цену посчитать не из чего."""
    p_in, p_out, _ = prices_for(model)
    if p_in is None or p_out is None:
        return None
    cost = (int(tokens_in) / 1_000_000) * p_in + (int(tokens_out) / 1_000_000) * p_out
    return round(cost, 4)


def price_table() -> list[dict]:
    """Прайс для админки: все модели с ценой за 1M токенов."""
    from . import registry

    out = []
    for model in registry.MODELS.values():
        p_in, p_out, exact = prices_for(model)
        out.append({
            "key": model.key,
            "label": model.label,
            "provider": model.provider,
            "free": model.free,
            "multiplier": model.multiplier,
            "price_in": p_in,
            "price_out": p_out,
            "exact": exact,
        })
    return out


def format_rub(value: Optional[float]) -> str:
    """Копейки не показываем, если сумма мелкая — но не округляем в ноль."""
    if value is None:
        return "—"
    if value == 0:
        return "0 ₽"
    if value < 0.01:
        return "<0,01 ₽"
    if value < 1:
        return f"{value:.3f}".replace(".", ",") + " ₽"
    return f"{value:.2f}".replace(".", ",") + " ₽"