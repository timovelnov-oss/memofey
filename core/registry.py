"""Реестр провайдеров и моделей. Всё настраивается переменными окружения."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Optional

from . import config


@dataclass(frozen=True)
class Provider:
    key: str
    label: str
    url: str
    api_key: str
    env_name: str

    @property
    def available(self) -> bool:
        return bool(self.api_key)


@dataclass
class Model:
    key: str
    label: str
    provider: str
    model_id: str
    multiplier: float = 1.0
    free: bool = False
    vision: bool = True
    tools: bool = True
    max_tokens: int = 0
    context_tokens: int = 0
    note: str = ""
    extra: dict = field(default_factory=dict)

    def as_public(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "provider": self.provider,
            "model_id": self.model_id,
            "multiplier": self.multiplier,
            "free": self.free,
            "vision": self.vision,
            "tools": self.tools,
            "max_tokens": self.max_tokens,
            "context_tokens": self.context_tokens,
            "note": self.note,
            "available": PROVIDERS[self.provider].available,
        }


PROVIDERS: dict[str, Provider] = {
    "groq": Provider("groq", "Groq", config.GROQ_API_URL, config.GROQ_API_KEY, "GROQ_API_KEY"),
    "apilsin": Provider("apilsin", "Apilsin", config.APILSIN_API_URL,
                        config.APILSIN_API_KEY, "APILSIN_API_KEY"),
    "octav": Provider("octav", "Octav", config.OCTAV_API_URL,
                      config.OCTAV_API_KEY, "OCTAV_API_KEY"),
}

GROQ_QWEN = os.getenv("QWEN_MODEL", "qwen/qwen3.8-27b").strip()

_DEFAULT_MODELS: list[Model] = [
    Model(
        key="qwen-3.8-27b",
        label="Qwen 3.8 27B",
        provider="groq",
        model_id=GROQ_QWEN,
        multiplier=0.0,
        free=True,
        note="Бесплатная модель Groq. Не тратит платные токены.",
    ),
    Model(
        key="gpt-6.3-astra",
        label="GPT 6.3 Astra",
        provider="apilsin",
        model_id=os.getenv("APILSIN_MODEL_ASTRA", "gpt-6.3-astra"),
        multiplier=15.0,
        note="Топовая модель. Дорогая: одна поездка съедает много лимита.",
    ),
    Model(
        key="qwen-3.8-max",
        label="Qwen 3.8 Max",
        provider="apilsin",
        model_id=os.getenv("APILSIN_MODEL_QMAX", "qwen3.8-max"),
        multiplier=1.0,
    ),
    Model(
        key="deepseek-v4.1-flash-1017",
        label="DeepSeek 4.1 Flash 1017",
        provider="apilsin",
        model_id=os.getenv("APILSIN_MODEL_DSF", "deepseek-v4.1-flash-1017"),
        multiplier=1.0,
    ),
    Model(
        key="octav-gpt-6.3-astra",
        label="GPT 6.3 Astra (Octav)",
        provider="octav",
        model_id="gpt-6.3-astra",
        multiplier=1.0,
        note="Octav.",
    ),
    Model(
        key="octav-qwen-3.8-max",
        label="Qwen 3.8 Max (Octav)",
        provider="octav",
        model_id="qwen-3.8-max",
        multiplier=1.0,
        note="Octav.",
    ),
    Model(
        key="octav-deepseek-v4.1-flash",
        label="DeepSeek 4.1 Flash (Octav)",
        provider="octav",
        model_id="deepseek-v4.1-flash",
        multiplier=1.0,
        note="Octav.",
    ),
]

MODELS: dict[str, Model] = {m.key: m for m in _DEFAULT_MODELS}


def _apply_overrides() -> None:
    """NEURO_MODELS_JSON — список объектов, переопределяющих модели."""
    raw = os.getenv("NEURO_MODELS_JSON", "").strip()
    if not raw:
        return
    try:
        data = json.loads(raw)
    except ValueError:
        return
    if not isinstance(data, list):
        return
    for item in data:
        if not isinstance(item, dict) or not item.get("key"):
            continue
        key = str(item["key"])
        base = MODELS.get(key)
        fields = {k: v for k, v in item.items() if k in Model.__dataclass_fields__}
        if base:
            for k, v in fields.items():
                setattr(base, k, v)
        else:
            MODELS[key] = Model(**fields)


_apply_overrides()

DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "qwen-3.8-27b").strip()
if DEFAULT_MODEL not in MODELS:
    DEFAULT_MODEL = "qwen-3.8-27b"


def _usable(key: str) -> bool:
    model = MODELS.get(key)
    return bool(model) and PROVIDERS[model.provider].available


# Модель по умолчанию не должна упираться в неподключённого провайдера:
# иначе первый же запрос нового пользователя падает с 401/403 провайдера.
if not _usable(DEFAULT_MODEL):
    _fallback_order = [
        "deepseek-v4.1-flash-1017",
        "qwen-3.8-max",
        "gpt-6.3-astra",
        "octav-deepseek-v4.1-flash",
        "octav-qwen-3.8-max",
        "octav-gpt-6.3-astra",
    ]
    for _candidate in _fallback_order:
        if _usable(_candidate):
            DEFAULT_MODEL = _candidate
            break
    else:
        # Совсем нет ключей — оставляем как есть, ошибка будет понятной.
        pass


def get_model(key: Optional[str]) -> Model:
    return MODELS.get(key or "") or MODELS[DEFAULT_MODEL]


# --------------------------------------------------------------------------
# Провайдеры, которые отказали по авторизации (401/403).
#
# Наличие ключа в env ещё не значит, что ключ живой: отозванный или
# заблокированный ключ отдаёт 403 на каждый запрос. Если доверять только
# наличию переменной, новый пользователь получает мёртвую модель по умолчанию
# и «чат не отвечает». Поэтому запоминаем отказ и уводим запросы на живого
# провайдера до перезапуска процесса.
# --------------------------------------------------------------------------

_dead: dict[str, str] = {}


def mark_dead(provider: str, reason: str = "") -> None:
    if provider and provider not in _dead:
        _dead[provider] = reason[:200] or "отказ авторизации"


def mark_alive(provider: str) -> None:
    _dead.pop(provider, None)


def is_dead(provider: str) -> bool:
    return provider in _dead


def dead_providers() -> dict[str, str]:
    return dict(_dead)


def usable_models(exclude: Optional[set[str]] = None) -> list[Model]:
    """Модели, у которых есть ключ и провайдер не отказал по авторизации."""
    skip = exclude or set()
    return [m for m in MODELS.values()
            if PROVIDERS[m.provider].available
            and m.provider not in _dead
            and m.key not in skip]


def pick_fallback(current: Model, exclude: Optional[set[str]] = None) -> Optional[Model]:
    """Замена отказавшей модели: сначала та же цена/класс, потом любая живая."""
    skip = set(exclude or ())
    skip.add(current.key)

    candidates = usable_models(skip)
    if not candidates:
        return None

    # Порядок: тот же провайдер (если жив) → бесплатная → дешёвая по множителю.
    def score(m: Model) -> tuple:
        return (m.provider != current.provider, not m.free, m.multiplier, m.key)

    candidates.sort(key=score)
    return candidates[0]


def paid_models() -> list[Model]:
    return [m for m in MODELS.values() if not m.free]


def free_models() -> list[Model]:
    return [m for m in MODELS.values() if m.free]


def public_catalog() -> list[dict]:
    """Каталог для приложения, сгруппированный по провайдеру."""
    out = []
    for m in MODELS.values():
        prov = PROVIDERS[m.provider]
        item = m.as_public()
        item["provider_label"] = prov.label
        item["provider_env"] = prov.env_name
        out.append(item)
    return out


def price_key(model: Model) -> str:
    return model.model_id if model.provider == "apilsin" else f"{model.provider}:{model.model_id}"


# --------------------------------------------------------------------------
# Множители: их правит супер-админ из приложения.
#
# Значение живёт в базе и накладывается поверх значений из кода при старте,
# а при правке — сразу на объект модели, поэтому новый множитель начинает
# действовать на следующий же запрос, без перезапуска сервера.
# Шаг — 0,1: админке незачем ловить хвосты вида 1.3000000000000003.
# --------------------------------------------------------------------------

MULTIPLIER_STEP = 0.1
# Пол не нулевой: при множителе 0 weighted всегда 0 и дневной лимит
# не исчерпывается никогда — платная модель стала бы безлимитной.
MULTIPLIER_MIN = 0.1
MULTIPLIER_MAX = 100.0


def round_multiplier(value: float) -> float:
    """Округление до одного знака: 1.24 → 1.2, 1.25 → 1.3."""
    return round(float(value) / MULTIPLIER_STEP) * MULTIPLIER_STEP


def set_multiplier(model_key: str, value: float) -> Optional[Model]:
    """Применить множитель к модели. None — такой модели нет."""
    model = MODELS.get(model_key)
    if not model:
        return None
    model.multiplier = round_multiplier(
        max(MULTIPLIER_MIN, min(MULTIPLIER_MAX, float(value))))
    return model


def apply_stored_multipliers(stored: dict) -> None:
    """Наложить множители из базы при старте сервера."""
    for key, value in (stored or {}).items():
        try:
            set_multiplier(str(key), float(value))
        except (TypeError, ValueError):
            continue