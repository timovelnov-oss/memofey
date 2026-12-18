"""Модели, настройки, лимиты, статистика."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from core import auth, config, llm, registry, store, workspace
from .schemas import SettingsPatch

router = APIRouter(prefix="/api", tags=["core"])


@router.get("/models")
async def models(user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    state = await store.limit_state(uid)
    catalog = []
    for item in registry.public_catalog():
        entry = dict(item)
        if item["free"]:
            entry["access"] = "ok"
        elif state["unlimited"]:
            entry["access"] = "unlimited"
        elif state["remaining"] and state["remaining"] > 0:
            entry["access"] = "ok"
        else:
            entry["access"] = "limit"
        catalog.append(entry)
    return {
        "models": catalog,
        "providers": {k: {"label": v.label, "available": v.available, "env": v.env_name}
                      for k, v in registry.PROVIDERS.items()},
        "default": registry.DEFAULT_MODEL,
        "selected": (await store.get_settings(uid)).get("model"),
        "limits": state,
        "search_available": bool(config.TAVILY_API_KEY),
    }


@router.get("/settings")
async def get_settings(user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    settings = await store.get_settings(uid)
    model = registry.get_model(settings.get("model"))
    return {
        "settings": settings,
        "model": model.as_public(),
        "limits": await store.limit_state(uid),
        "search_available": bool(config.TAVILY_API_KEY),
        "hints": {
            "max_tokens_limit": 65536,
            "workspace_quota_mb": workspace.quota_bytes(uid) // 1024 // 1024,
            "workspace_quota_max_mb": config.WORKSPACE_QUOTA_MAX_BYTES // 1024 // 1024,
            "max_upload_mb": config.MAX_UPLOAD_BYTES_MAX // 1024 // 1024,
            "default_upload_mb": config.MAX_UPLOAD_BYTES // 1024 // 1024,
        },
    }


@router.patch("/settings")
async def patch_settings(payload: SettingsPatch,
                         user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    patch = {k: v for k, v in payload.model_dump(exclude_none=True).items()}
    role = user.get("role")
    if "effort" in patch:
        allowed = ("auto", "off", "low", "medium", "high")
        value = str(patch["effort"]).strip().lower()
        if value not in allowed:
            raise HTTPException(400, "Неизвестный уровень усилий")
        patch["effort"] = value
    if "answer_length" in patch:
        allowed = ("auto", "short", "normal", "detailed", "max")
        value = str(patch["answer_length"]).strip().lower()
        if value not in allowed:
            raise HTTPException(400, "Неизвестная длина ответа")
        patch["answer_length"] = value
    if "search" in patch and patch["search"] and not config.TAVILY_API_KEY:
        raise HTTPException(400, "Поиск недоступен: не задан TAVILY_API_KEY")
    if "model" in patch:
        model = registry.get_model(patch["model"])
        if model.key not in registry.MODELS:
            raise HTTPException(400, "Неизвестная модель")
        if not model.free and role == "user":
            state = await store.limit_state(uid)
            if state["exhausted"]:
                raise HTTPException(402, "Лимит на сегодня исчерпан")
    if "agent_workspace_quota_mb" in patch:
        # Потолок задаёт владелец сервера — выше него квоту не поднять.
        ceiling = config.WORKSPACE_QUOTA_MAX_BYTES // 1024 // 1024
        try:
            wanted = int(patch["agent_workspace_quota_mb"])
        except (TypeError, ValueError):
            wanted = 0
        if wanted > ceiling:
            patch["agent_workspace_quota_mb"] = ceiling
    if "max_upload_mb" in patch:
        ceiling = config.MAX_UPLOAD_BYTES_MAX // 1024 // 1024
        try:
            wanted = int(patch["max_upload_mb"])
        except (TypeError, ValueError):
            wanted = 0
        patch["max_upload_mb"] = max(1, min(wanted or 1, ceiling))
    if "agent_disabled_tools" in patch:
        from core.agent import TOOLS as _TOOLS
        known = {t.get("function", {}).get("name") for t in _TOOLS}
        patch["agent_disabled_tools"] = [n for n in (patch["agent_disabled_tools"] or [])
                                         if n in known]
    settings = await store.update_settings(uid, patch)
    return {"settings": settings, "limits": await store.limit_state(uid)}


@router.get("/limits")
async def limits(user: dict = Depends(auth.current_user)) -> dict:
    uid = int(user["id"])
    ws_count, ws_bytes = workspace.stats(uid)
    return {
        "limits": await store.limit_state(uid),
        "history": await store.usage_history(uid, 14),
        "files": [ws_count, ws_bytes],
    }


@router.get("/health")
async def health() -> dict:
    return {"ok": True, "beta": config.BETA_MODE, "version": config.APK_VERSION}


@router.get("/diagnostics")
async def diagnostics(user: dict = Depends(auth.current_user)) -> dict:
    return {
        "providers": await llm.probe_models(),
        "config_problems": config.validate(),
        "supabase": config.SUPABASE_ENABLED,
        "beta": config.BETA_MODE,
    }