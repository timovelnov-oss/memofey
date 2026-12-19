"""HTTP-клиент к провайдерам: стрим, tools, ретраи, деградация payload."""
from __future__ import annotations

import json
import time
from typing import AsyncIterator, Optional

import httpx

from . import config, registry

_HEADERS = {"User-Agent": "Neurofey/0.1 (+app)"}


class LLMError(Exception):
    def __init__(self, message: str, status: int = 0, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


def _payload(model: registry.Model, messages: list, temperature: float, top_p: float,
             max_tokens: Optional[int], thinking: bool, stream: bool,
             tools: Optional[list] = None, effort: str = "") -> dict:
    body: dict = {
        "model": model.model_id,
        "messages": messages,
        "temperature": max(0.0, min(2.0, float(temperature))),
        "top_p": max(0.01, min(1.0, float(top_p))),
        "stream": stream,
    }
    # max_tokens=None — режим «авто»: лимит длины выбирает провайдер.
    if max_tokens is not None:
        body["max_tokens"] = int(max_tokens)

    level = (effort or "").strip().lower()
    if level not in ("none", "low", "medium", "high"):
        level = "medium" if thinking else ""
    if level:
        if model.provider == "groq":
            body["reasoning_effort"] = "low" if level in ("low", "medium") else level
            body["reasoning_format"] = "hidden"
        else:
            body["reasoning_effort"] = level

    if stream:
        body["stream_options"] = {"include_usage": True}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    return body


def _degrade(body: dict, err: str) -> bool:
    low = err.lower()
    changed = False
    if any(k in low for k in ("reasoning", "effort")):
        for k in ("reasoning_effort", "reasoning_format"):
            if body.pop(k, None) is not None:
                changed = True
    if "max_tokens" in low and "max_tokens" in body:
        # «max_tokens is too large: 16384 > 8192» — это не повод менять имя
        # поля, а повод его уменьшить. Иначе агент с запасом на инструменты
        # (16384) не работает с провайдером, у которого потолок 8192.
        limit = _limit_from_error(err)
        if limit and int(body.get("max_tokens") or 0) > limit:
            body["max_tokens"] = limit
            changed = True
        else:
            body["max_completion_tokens"] = body.pop("max_tokens")
            changed = True
    if "max_completion_tokens" in low:
        body["max_tokens"] = body.pop("max_completion_tokens", body.get("max_tokens", 2048))
        changed = True
    if "stream_options" in low or "include_usage" in low:
        if body.pop("stream_options", None) is not None:
            changed = True
    if "top_p" in low and "top_p" in body:
        body.pop("top_p")
        changed = True
    if "temperature" in low and "unsupported" in low:
        body.pop("temperature", None)
        changed = True
    if not changed and any(k in low for k in ("unsupported", "unknown", "unrecognized", "invalid")):
        for k in ("reasoning_effort", "reasoning_format", "stream_options", "top_p"):
            if body.pop(k, None) is not None:
                changed = True
    return changed


def _limit_from_error(err: str) -> Optional[int]:
    """Достаёт потолок из «max_tokens is too large: 16384 > 8192»."""
    import re

    low = (err or "").lower()
    if not any(k in low for k in ("too large", "exceeds", "maximum", "max is", "greater")):
        return None
    match = re.search(r">\s*(\d+)", err or "")
    if not match:
        match = re.search(r"(?:maximum|max)\D{0,20}(\d{3,6})", err or "", re.IGNORECASE)
    if not match:
        return None
    try:
        value = int(match.group(1))
    except (TypeError, ValueError):
        return None
    return value if 256 <= value <= 200_000 else None


def _provider(model: registry.Model) -> registry.Provider:
    return registry.PROVIDERS[model.provider]


def _headers(provider: registry.Provider) -> dict:
    return {**_HEADERS, "Authorization": f"Bearer {provider.api_key}",
            "Content-Type": "application/json"}


def _extract_error(status: int, text: str) -> str:
    try:
        data = json.loads(text)
        err = data.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("type") or ""
            code = err.get("code")
            return f"HTTP {status}: {msg}" + (f" ({code})" if code else "")
        if isinstance(err, str):
            return f"HTTP {status}: {err}"
    except ValueError:
        pass
    return f"HTTP {status}: {(text or '')[:200]}"


def estimate_tokens(text: str) -> int:
    return max(1, len(text or "") // 3)


def messages_tokens(messages: list) -> int:
    total = 0
    for m in messages:
        content = m.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        elif isinstance(content, list):
            for part in content:
                if part.get("type") == "text":
                    total += estimate_tokens(part.get("text", ""))
                elif part.get("type") == "image_url":
                    total += 900
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") or {}
            total += estimate_tokens(str(fn.get("arguments") or "")) + 10
    return total


async def stream_chat(model: registry.Model, messages: list, *,
                      temperature: float = 0.4, top_p: float = 1.0,
                      max_tokens: Optional[int] = 4096, thinking: bool = False,
                      tools: Optional[list] = None,
                      effort: str = "") -> AsyncIterator[dict]:
    """Отдаёт события: delta / reasoning / usage / tool_calls / done / error.

    Стрим идёт от провайдера как есть; вызывающий слой решает, что показывать.
    max_tokens=None означает «авто»: поле не отправляем вовсе.
    """
    provider = _provider(model)
    if not provider.available:
        raise LLMError(f"Не задан {provider.env_name}.", status=0)

    body = _payload(model, messages, temperature, top_p, max_tokens, thinking,
                    stream=True, tools=tools, effort=effort)
    last_error = "Неизвестная ошибка провайдера."
    timeout = httpx.Timeout(config.AI_REQUEST_TIMEOUT, connect=config.AI_CONNECT_TIMEOUT)

    for attempt in range(3):
        text_parts: list[str] = []
        reasoning_chars = 0
        usage: dict = {}
        tool_acc: dict[int, dict] = {}
        finished = False
        shown = False
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream("POST", provider.url, headers=_headers(provider),
                                         json=body) as resp:
                    if resp.status_code != 200:
                        raw = await resp.aread()
                        err = _extract_error(resp.status_code, raw.decode("utf-8", "replace"))
                        if resp.status_code in (400,) and attempt < 2 and _degrade(body, err):
                            last_error = err
                            continue
                        raise LLMError(
                            err, status=resp.status_code,
                            retryable=resp.status_code == 429 or resp.status_code >= 500)
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            finished = True
                            break
                        try:
                            chunk = json.loads(data)
                        except ValueError:
                            continue
                        if chunk.get("error"):
                            raise LLMError(str(chunk["error"])[:200], status=400)
                        if chunk.get("usage"):
                            usage = chunk["usage"]
                        for choice in chunk.get("choices") or []:
                            delta = choice.get("delta") or {}
                            rp = delta.get("reasoning_content") or delta.get("reasoning") or ""
                            if rp:
                                reasoning_chars += len(rp)
                                yield {"type": "reasoning", "text": rp}
                            piece = delta.get("content") or ""
                            if piece:
                                text_parts.append(piece)
                                shown = True
                                yield {"type": "delta", "text": piece}
                            for tc in delta.get("tool_calls") or []:
                                idx = int(tc.get("index") or 0)
                                slot = tool_acc.setdefault(
                                    idx, {"id": "", "name": "", "arguments": ""})
                                if tc.get("id"):
                                    slot["id"] = tc["id"]
                                fn = tc.get("function") or {}
                                if fn.get("name"):
                                    slot["name"] += fn["name"]
                                if fn.get("arguments"):
                                    slot["arguments"] += fn["arguments"]
            finished = True
        except LLMError as exc:
            if exc.status == 400 and attempt < 2 and _degrade(body, str(exc)):
                last_error = str(exc)
                # Уже отправленный в чат текст повтором не исправить:
                # он остался на экране, и новый ответ пристроится к нему.
                if shown:
                    yield {"type": "reset"}
                continue
            if exc.retryable and attempt < 2:
                last_error = str(exc)
                if shown:
                    yield {"type": "reset"}
                await _sleep(2.0 + attempt * 2)
                continue
            raise
        except httpx.HTTPError as exc:
            last_error = f"Сеть: {str(exc)[:150]}"
            if attempt < 2:
                if shown:
                    yield {"type": "reset"}
                await _sleep(2.0)
                continue
            raise LLMError(last_error, status=0, retryable=True) from exc

        text = "".join(text_parts).strip()
        tool_calls = []
        for idx in sorted(tool_acc):
            slot = tool_acc[idx]
            if slot["name"]:
                tool_calls.append({
                    "id": slot["id"] or f"call_{idx}",
                    "type": "function",
                    "function": {"name": slot["name"],
                                 "arguments": slot["arguments"] or "{}"},
                })
        tin, tout, treas = _usage_numbers(usage)
        if not usage and text:
            tin = messages_tokens(messages)
            tout = estimate_tokens(text) + reasoning_chars // 3
        if treas and tout < treas:
            tout = treas
        yield {"type": "done", "text": text, "tool_calls": tool_calls,
               "usage": {"tokens_in": tin, "tokens_out": tout, "tokens_reason": treas,
                         "estimated": not usage},
               "finished": finished}
        return

    raise LLMError(last_error, retryable=True)


async def _sleep(seconds: float) -> None:
    import asyncio
    await asyncio.sleep(seconds)


def _usage_numbers(usage: dict) -> tuple[int, int, int]:
    tin = int(usage.get("prompt_tokens") or 0)
    tout = int(usage.get("completion_tokens") or 0)
    det = usage.get("completion_tokens_details") or {}
    return tin, tout, int(det.get("reasoning_tokens") or 0)


async def complete(model: registry.Model, messages: list, *,
                   temperature: float = 0.4, top_p: float = 1.0,
                   max_tokens: int = 2048, thinking: bool = False,
                   tools: Optional[list] = None) -> dict:
    """Нестримовый вызов — для утилит: заголовки чатов, сжатие контекста."""
    provider = _provider(model)
    if not provider.available:
        raise LLMError(f"Не задан {provider.env_name}.")
    body = _payload(model, messages, temperature, top_p, max_tokens, thinking,
                    stream=False, tools=tools)
    timeout = httpx.Timeout(config.AI_REQUEST_TIMEOUT, connect=config.AI_CONNECT_TIMEOUT)
    last_error = "Неизвестная ошибка."
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(provider.url, headers=_headers(provider), json=body)
            if resp.status_code == 200:
                data = resp.json()
                choice = (data.get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                usage = data.get("usage") or {}
                tin, tout, treas = _usage_numbers(usage)
                text = (msg.get("content") or "").strip()
                if not usage:
                    tin = messages_tokens(messages)
                    tout = estimate_tokens(text)
                calls = []
                for i, tc in enumerate(msg.get("tool_calls") or []):
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        calls.append({"id": tc.get("id") or f"call_{i}", "type": "function",
                                      "function": {"name": fn["name"],
                                                   "arguments": fn.get("arguments") or "{}"}})
                return {"content": text, "tool_calls": calls,
                        "usage": {"tokens_in": tin, "tokens_out": tout,
                                  "tokens_reason": treas, "estimated": not usage}}
            err = _extract_error(resp.status_code, resp.text)
            if resp.status_code == 400 and attempt < 2 and _degrade(body, err):
                last_error = err
                continue
            if (resp.status_code == 429 or resp.status_code >= 500) and attempt < 2:
                last_error = err
                await _sleep(2.0 + attempt * 2)
                continue
            raise LLMError(err, status=resp.status_code,
                           retryable=resp.status_code == 429 or resp.status_code >= 500)
        except httpx.HTTPError as exc:
            last_error = f"Сеть: {str(exc)[:150]}"
            if attempt < 2:
                await _sleep(2.0)
                continue
            raise LLMError(last_error, retryable=True) from exc
    raise LLMError(last_error, retryable=True)


async def tavily_search(query: str) -> dict:
    if not config.TAVILY_API_KEY:
        return {"error": "Поиск недоступен: не задан TAVILY_API_KEY."}
    payload = {"query": query[:400], "max_results": config.SEARCH_MAX_RESULTS,
               "search_depth": "basic", "include_answer": False}
    timeout = httpx.Timeout(30.0, connect=config.AI_CONNECT_TIMEOUT)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                config.TAVILY_URL,
                headers={"Authorization": f"Bearer {config.TAVILY_API_KEY}",
                         "Content-Type": "application/json", **_HEADERS},
                json=payload,
            )
    except httpx.HTTPError as exc:
        return {"error": f"Сеть: {str(exc)[:120]}"}
    if resp.status_code != 200:
        return {"error": f"HTTP {resp.status_code}"}
    data = resp.json()
    results = [{"title": str(r.get("title") or "")[:200],
                "url": str(r.get("url") or "")[:300],
                "content": str(r.get("content") or "")[:700]}
               for r in (data.get("results") or [])[:config.SEARCH_MAX_RESULTS]]
    return {"results": results}


async def probe_models(model: Optional[registry.Model] = None) -> dict:
    """Быстрая проверка ключей провайдеров."""
    out = {}
    for key, prov in registry.PROVIDERS.items():
        if not prov.available:
            out[key] = {"ok": False, "error": f"нет {prov.env_name}"}
            continue
        try:
            timeout = httpx.Timeout(20.0)
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(prov.url.replace("/chat/completions", "/models"),
                                        headers=_headers(prov))
            out[key] = {"ok": resp.status_code == 200, "status": resp.status_code}
        except httpx.HTTPError as exc:
            out[key] = {"ok": False, "error": str(exc)[:100]}
    return out


# --------------------------------------------------------------------------
# Остаток на счетах провайдеров.
#
# Провайдеры отдают баланс в разных единицах: Apilsin — рубли, Octav —
# токены. Поэтому наружу уходит не одно число, а «сколько и чего», и
# приложение показывает единицы явно, без догадок.
#
# Любая ошибка сети или неожиданный формат не должны ломать админку:
# возвращаем ok=False и текст причины, остальные блоки экрана рисуются.
# --------------------------------------------------------------------------

def _pick_number(data: dict) -> tuple[Optional[float], str]:
    """Достаёт из ответа провайдера первое похожее на баланс число."""
    if not isinstance(data, dict):
        return None, ""

    # Провайдеры охотно заворачивают полезное в data / result / account.
    sources = [data]
    for key in ("data", "result", "account", "user", "balance", "credits"):
        nested = data.get(key)
        if isinstance(nested, dict):
            sources.append(nested)

    keys = ("balance", "amount", "remaining", "credits", "credit",
            "tokens", "token_balance", "tokens_left", "available", "rub",
            "rubles", "money")
    unit = ""
    for src in sources:
        for key in keys:
            if key not in src:
                continue
            value = src[key]
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                return float(value), unit
            if isinstance(value, str):
                try:
                    return float(value.replace(",", ".")), unit
                except ValueError:
                    continue
            if isinstance(value, dict):
                inner, inner_unit = _pick_number(value)
                if inner is not None:
                    return inner, inner_unit
    # Иногда единицы лежат рядом со значением.
    for src in sources:
        for key in ("currency", "unit", "denomination"):
            if isinstance(src.get(key), str):
                unit = src[key][:12]
                break
        if unit:
            break
    return None, unit


async def provider_balance(provider: str) -> dict:
    """Запрашивает остаток на счёте. Никогда не бросает исключение."""
    # Единицу знаем всегда, даже при ошибке: приложение должно показать
    # «— ₽» или «— токенов», а не угадывать, в чём измеряется остаток.
    unit = {"apilsin": "rub", "octav": "tokens"}.get(provider, "")

    prov = registry.PROVIDERS.get(provider)
    if not prov:
        return {"ok": False, "error": "неизвестный провайдер", "unit": unit}
    if not prov.available:
        return {"ok": False, "error": f"нет {prov.env_name}", "unit": unit}

    if provider == "apilsin":
        url = config.APILSIN_BALANCE_URL
    elif provider == "octav":
        url = config.OCTAV_BALANCE_URL
    else:
        # У Groq бесплатный лимит запросов, денежного счёта нет.
        return {"ok": False, "error": "баланс не ведётся", "unit": ""}

    try:
        timeout = httpx.Timeout(20.0, connect=8.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(
                url, headers={**_HEADERS,
                              "Authorization": f"Bearer {prov.api_key}",
                              "x-api-key": prov.api_key,
                              "Accept": "application/json"})
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"Сеть: {str(exc)[:120]}", "unit": unit}

    if resp.status_code != 200:
        return {"ok": False,
                "error": _extract_error(resp.status_code, resp.text)[:200],
                "unit": unit}

    try:
        data = resp.json()
    except ValueError:
        return {"ok": False, "error": "ответ не JSON", "unit": unit}

    amount, parsed_unit = _pick_number(data)
    if amount is None:
        return {"ok": False, "error": "баланс не найден в ответе", "unit": unit}
    return {"ok": True, "amount": amount, "unit": parsed_unit or unit,
            "raw": data}