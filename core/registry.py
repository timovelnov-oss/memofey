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
        note="Топовая модель. Множитель 15.",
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
        note="Octav. Множитель 1.",
    ),
    Model(
        key="octav-qwen-3.8-max",
        label="Qwen 3.8 Max (Octav)",
        provider="octav",
        model_id="qwen-3.8-max",
        multiplier=1.0,
        note="Octav. Множитель 1.",
    ),
    Model(
        key="octav-deepseek-v4.1-flash",
        label="DeepSeek 4.1 Flash (Octav)",
        provider="octav",
        model_id="deepseek-v4.1-flash",
        multiplier=1.0,
        note="Octav. Множитель 1.",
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


def get_model(key: Optional[str]) -> Model:
    return MODELS.get(key or "") or MODELS[DEFAULT_MODEL]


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