"""Агент Нейрофея: инструменты над рабочей папкой + документы + поиск.

Цикл: модель просит инструмент → выполняем → возвращаем результат → повторяем.
Всё стримится наружу событиями, чтобы приложение рисовало прогресс.
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import AsyncIterator, Optional

from . import config, documents, llm, prices, registry, store, workspace

AGENT_SYSTEM = (
    "Ты — Нейрофей в режиме агента внутри приложения. Отвечай на русском языке, по делу.\n"
    "У тебя есть рабочая папка пользователя и инструменты. Работай инструментами.\n"
    "ПРАВИЛА:\n"
    "1. Новый файл — сразу write_file с полным содержимым. Не пиши код в чат.\n"
    "2. Изменить файл — read_file, потом write_file целиком (или edit_file).\n"
    "3. Документ или презентацию — один вызов create_document: name с расширением, "
    "title и sections = [{heading, bullets: [...]}]. Каждый элемент sections — отдельный "
    "слайд или раздел. Количество слайдов = количество элементов sections.\n"
    "4. Картинку в pptx/docx/pdf — attach_image(document, image). "
    "Можно передать image_paths прямо в create_document.\n"
    "5. Архив — zip_files(paths, zip_name).\n"
    "6. Присланные файлы лежат в uploads/.\n"
    "7. ЗАПРЕЩЕНО: распаковывать собственные документы (pptx/docx/xlsx) для проверки, "
    "создавать одноразовые файлы-проверки, дублировать файл под другим именем. "
    "Библиотеки проверены — файл создаётся корректно с первого раза.\n"
    "8. Ответ = только короткий итог (1-2 предложения). Без markdown и без пересказа кода.\n"
)

CHAT_SYSTEM = (
    "Ты — Нейрофей, ИИ-ассистент. Отвечай на русском языке, по сути, без вступлений. "
    "Если данных не хватает — скажи каких. Не выдумывай факты."
)

TOOLS: list[dict] = [
    {"type": "function", "function": {
        "name": "list_files",
        "description": "Показать файлы и папки в рабочей директории.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Папка, по умолчанию корень"}},
            "required": []},
    }},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Прочитать текстовый файл целиком.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": ["path"]},
    }},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "Создать или перезаписать файл полным содержимым.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "content": {"type": "string", "description": "Полное содержимое файла"}},
            "required": ["path", "content"]},
    }},
    {"type": "function", "function": {
        "name": "edit_file",
        "description": "Заменить точный фрагмент в файле.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "find": {"type": "string", "description": "Точный текст для поиска"},
            "replace": {"type": "string", "description": "Замена"}},
            "required": ["path", "find", "replace"]},
    }},
    {"type": "function", "function": {
        "name": "rename_file",
        "description": "Переименовать или переместить файл.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "new_name": {"type": "string", "description": "Новое имя или новый путь"}},
            "required": ["path", "new_name"]},
    }},
    {"type": "function", "function": {
        "name": "delete_file",
        "description": "Удалить файл или папку.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": ["path"]},
    }},
    {"type": "function", "function": {
        "name": "make_dir",
        "description": "Создать папку.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": ["path"]},
    }},
    {"type": "function", "function": {
        "name": "zip_files",
        "description": "Упаковать файлы и папки в zip-архив.",
        "parameters": {"type": "object", "properties": {
            "paths": {"type": "array", "items": {"type": "string"},
                      "description": "Список путей. Пусто = всё"},
            "zip_name": {"type": "string"}},
            "required": ["zip_name"]},
    }},
    {"type": "function", "function": {
        "name": "unzip",
        "description": "Распаковать zip-архив.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "dest": {"type": "string"}},
            "required": ["path"]},
    }},
    {"type": "function", "function": {
        "name": "create_document",
        "description": ("Собрать документ из заголовков и пунктов. "
                        "Форматы: pdf, docx, xlsx, pptx, html, md, csv, txt."),
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": "Имя файла с расширением"},
            "title": {"type": "string"},
            "sections": {
                "type": "array",
                "description": "Разделы: заголовок + пункты",
                "items": {"type": "object", "properties": {
                    "heading": {"type": "string"},
                    "bullets": {"type": "array", "items": {"type": "string"}}},
                    "required": ["heading", "bullets"]}},
            "image_paths": {"type": "array", "items": {"type": "string"},
                            "description": "Пути к картинкам в рабочей папке"}},
            "required": ["name", "title", "sections"]},
    }},
    {"type": "function", "function": {
        "name": "attach_image",
        "description": ("Вставить картинку в существующий pptx/docx/pdf "
                        "или в html/md вставкой ссылки."),
        "parameters": {"type": "object", "properties": {
            "document": {"type": "string", "description": "Путь к документу"},
            "image": {"type": "string", "description": "Путь к картинке"},
            "slide": {"type": "integer", "description": "Номер слайда (для pptx), -1 = последний"}},
            "required": ["document", "image"]},
    }},
    {"type": "function", "function": {
        "name": "web_search",
        "description": "Поиск актуальной информации в интернете.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}}, "required": ["query"]},
    }},
]

SEARCH_SUFFIX = ("\nУ тебя есть web_search. Используй его для свежих фактов, цен, "
                 "новостей и версий. В конце ответа укажи 1-3 источника.")


class AgentContext:
    def __init__(self, user_id: int, chat_id: str, settings: dict,
                 source: str = "app"):
        self.user_id = user_id
        self.chat_id = chat_id
        self.settings = settings
        self.source = source
        self.files_touched: list[str] = []
        self.sources: list[str] = []

    @property
    def quota_mb(self) -> Optional[int]:
        try:
            value = int(self.settings.get("agent_workspace_quota_mb") or 0)
        except (TypeError, ValueError):
            return None
        return value or None

    @property
    def allow_any_ext(self) -> bool:
        return bool(self.settings.get("agent_allow_any_ext", False))

    def save(self, rel: str, data: bytes) -> dict:
        """Запись с учётом пользовательской квоты и разрешения расширений."""
        return workspace.write_file(self.user_id, rel, data,
                                    quota_mb=self.quota_mb,
                                    allow_any_ext=self.allow_any_ext)

    def save_text(self, rel: str, text: str) -> dict:
        return self.save(rel, text.encode("utf-8"))


async def _run_tool(ctx: AgentContext, name: str, args: dict) -> str:
    try:
        if name == "list_files":
            items = workspace.list_tree(ctx.user_id, str(args.get("path") or ""))
            if not items:
                return json.dumps({"result": "пусто"}, ensure_ascii=False)
            return json.dumps({"items": items}, ensure_ascii=False)

        if name == "read_file":
            return workspace.read_text(ctx.user_id, str(args["path"]))

        if name == "write_file":
            res = ctx.save_text(str(args["path"]), str(args.get("content") or ""))
            ctx.files_touched.append(res["path"])
            return json.dumps({"ok": True, **res}, ensure_ascii=False)

        if name == "edit_file":
            path = str(args["path"])
            find = str(args.get("find") or "")
            repl = str(args.get("replace") or "")
            text = workspace.read_text(ctx.user_id, path)
            if find not in text:
                return json.dumps({"error": "Фрагмент не найден."}, ensure_ascii=False)
            res = ctx.save_text(path, text.replace(find, repl, 1))
            ctx.files_touched.append(res["path"])
            return json.dumps({"ok": True, **res}, ensure_ascii=False)

        if name == "rename_file":
            res = workspace.rename(ctx.user_id, str(args["path"]), str(args["new_name"]))
            ctx.files_touched.append(res["new"])
            return json.dumps({"ok": True, **res}, ensure_ascii=False)

        if name == "delete_file":
            if not ctx.settings.get("agent_allow_delete", True):
                return json.dumps({"error": "Удаление отключено в настройках."},
                                  ensure_ascii=False)
            res = workspace.delete(ctx.user_id, str(args["path"]))
            return json.dumps({"ok": True, **res}, ensure_ascii=False)

        if name == "make_dir":
            return json.dumps({"ok": True, **workspace.make_dir(ctx.user_id, str(args["path"]))},
                              ensure_ascii=False)

        if name == "zip_files":
            paths = args.get("paths") or []
            if isinstance(paths, str):
                paths = [paths]
            res = workspace.zip_files(ctx.user_id, [str(p) for p in paths],
                                      str(args.get("zip_name") or "archive.zip"),
                                      quota_mb=ctx.quota_mb,
                                      allow_any_ext=ctx.allow_any_ext)
            ctx.files_touched.append(res["path"])
            return json.dumps({"ok": True, **res}, ensure_ascii=False)

        if name == "unzip":
            res = workspace.unzip(ctx.user_id, str(args["path"]), str(args.get("dest") or ""))
            return json.dumps({"ok": True, **res}, ensure_ascii=False)

        if name == "create_document":
            name = workspace.sanitize(str(args.get("name") or "document.pptx"), "document.docx")
            ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ".docx"
            title = str(args.get("title") or "Документ")
            sections = args.get("sections") or []
            images: list[bytes] = []
            for rel in args.get("image_paths") or []:
                try:
                    images.append(workspace.read_bytes(ctx.user_id, str(rel)))
                except workspace.WorkspaceError:
                    continue
            data, real_ext = documents.build(ext, title, sections, images)
            if not name.lower().endswith(real_ext):
                name = name.rsplit(".", 1)[0] + real_ext
            res = ctx.save(name, data)
            ctx.files_touched.append(res["path"])
            return json.dumps({"ok": True, **res}, ensure_ascii=False)

        if name == "attach_image":
            doc_rel = str(args["document"])
            img_rel = str(args["image"])
            ext = "." + doc_rel.rsplit(".", 1)[-1].lower()
            if ext == ".pptx":
                res = documents.attach_image_to_pptx(ctx.user_id, doc_rel, img_rel,
                                                     int(args.get("slide") or -1))
            elif ext == ".docx":
                res = documents.attach_image_to_docx(ctx.user_id, doc_rel, img_rel)
            elif ext == ".pdf":
                res = documents.attach_image_to_pdf(ctx.user_id, doc_rel, img_rel)
            elif ext in (".md", ".html", ".htm", ".txt"):
                text = workspace.read_text(ctx.user_id, doc_rel)
                mark = (f"\n![{img_rel}]({img_rel})\n" if ext in (".md", ".html", ".htm")
                        else f"\n[IMG: {img_rel}]\n")
                res = ctx.save_text(doc_rel, text + mark)
            else:
                return json.dumps({"error": f"Не умею вставлять в {ext}"}, ensure_ascii=False)
            ctx.files_touched.append(res["path"])
            return json.dumps({"ok": True, **res}, ensure_ascii=False)

        if name == "web_search":
            query = str(args.get("query") or "").strip()
            if not query:
                return json.dumps({"error": "Пустой запрос."}, ensure_ascii=False)
            res = await llm.tavily_search(query)
            for row in res.get("results") or []:
                if row["url"] and row["url"] not in ctx.sources:
                    ctx.sources.append(row["url"])
            return json.dumps(res, ensure_ascii=False)

        return json.dumps({"error": f"Неизвестный инструмент: {name}"}, ensure_ascii=False)

    except workspace.WorkspaceError as exc:
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
    except documents.DocError as exc:
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"error": f"{type(exc).__name__}: {str(exc)[:160]}"},
                          ensure_ascii=False)


def _active_tools(settings: dict) -> list[dict]:
    """Инструменты с учётом выключенных пользователем и запрета удаления."""
    disabled = set(settings.get("agent_disabled_tools") or [])
    if not settings.get("agent_allow_delete", True):
        disabled.add("delete_file")
    if not settings.get("search"):
        disabled.add("web_search")
    return [t for t in TOOLS if t["function"]["name"] not in disabled]


def _system_prompt(settings: dict, agent: bool, search: bool) -> str:
    base = AGENT_SYSTEM if agent else CHAT_SYSTEM
    custom = (settings.get("system_prompt") or "").strip()
    if custom:
        base += "\nДОПОЛНИТЕЛЬНЫЕ УКАЗАНИЯ ПОЛЬЗОВАТЕЛЯ:\n" + custom[:2000]
    if agent:
        base += ("\nФайлы пользователя доступны по относительным путям, "
                 "например uploads/photo.jpg или отчёт.docx. "
                 "pdf, docx, xlsx и pptx читаются как текст через read_file — "
                 "не пытайся распаковывать их как zip.")
    if search:
        base += SEARCH_SUFFIX
    return base


# Пресеты длины ответа. None — «авто»: поле max_tokens не отправляем.
ANSWER_LENGTH_TOKENS: dict[str, Optional[int]] = {
    "auto": None,
    "short": 1024,
    "normal": 4096,
    "detailed": 8192,
    "max": 16384,
}

# Пресеты усилий. "auto" — модель решает сама, поле не отправляем.
EFFORT_LEVELS = ("auto", "off", "low", "medium", "high")


def _max_tokens_for(settings: dict, agent: bool) -> Optional[int]:
    """Длина ответа: пресет важнее точного числа, «авто» не шлёт лимит."""
    preset = str(settings.get("answer_length") or "").strip().lower()
    if preset in ANSWER_LENGTH_TOKENS:
        limit = ANSWER_LENGTH_TOKENS[preset]
        # Агенту нужен запас на вызовы инструментов, иначе шаги обрываются.
        if agent and limit is not None:
            limit = max(limit, config.AGENT_MAX_TOKENS)
        return limit

    value = settings.get("max_tokens")
    if value in (None, 0, "auto", ""):
        return None
    try:
        tokens = int(value)
    except (TypeError, ValueError):
        return None
    if tokens <= 0:
        return None
    if agent:
        tokens = max(tokens, config.AGENT_MAX_TOKENS)
    return tokens


def _effort_for(settings: dict) -> str:
    """Уровень усилий с совместимостью: старый thinking=true → medium."""
    level = str(settings.get("effort") or "auto").strip().lower()
    if level in EFFORT_LEVELS:
        if level == "auto":
            return ""
        if level == "off":
            return "none"
        return level
    return "medium" if settings.get("thinking") else ""


async def stream_answer(user_id: int, chat_id: str, user_text: str,
                        attachments: Optional[list[dict]] = None,
                        source: str = "app") -> AsyncIterator[dict]:
    """Главный вход. Генерирует события для SSE."""
    user = await store.ensure_user(user_id)
    if user.get("banned"):
        yield {"type": "error", "message": "Доступ заблокирован."}
        return

    settings = await store.get_settings(user_id)
    model = registry.get_model(settings.get("model"))
    agent = bool(settings.get("agent")) and model.tools
    search = bool(settings.get("search")) and bool(config.TAVILY_API_KEY) and agent

    ok, reason = await store.can_spend(user_id, model.key)
    if not ok:
        yield {"type": "error", "message": reason, "code": "limit"}
        return

    ctx = AgentContext(user_id, chat_id, settings, source)
    history = await store.history_for_model(chat_id, config.MAX_HISTORY_MESSAGES)
    prompt = _system_prompt(settings, agent, search)

    content_parts: list[str] = []
    if attachments:
        notes = []
        for item in attachments:
            notes.append(f"[Файл: {item.get('path') or item.get('name')}]")
        content_parts.append("\n".join(notes))
    if user_text:
        content_parts.append(user_text)
    user_content = "\n\n".join(p for p in content_parts if p)

    messages: list[dict] = [{"role": "system", "content": prompt}]
    messages.extend(history)
    if attachments:
        parts: list[dict] = [{"type": "text", "text": user_content or "Посмотри файлы."}]
        for item in attachments:
            if item.get("image_b64"):
                parts.append({"type": "image_url", "image_url": {
                    "url": f"data:{item.get('mime') or 'image/jpeg'};base64,{item['image_b64']}"}})
        messages.append({"role": "user", "content": parts if len(parts) > 1 else user_content})
    else:
        messages.append({"role": "user", "content": user_content})

    await store.add_message(chat_id, "user", user_content or "Посмотри файлы.",
                            {"attachments": [a.get("name") for a in (attachments or [])]})

    # Сообщение из приложения должно попасть и в контекст бота,
    # иначе в Telegram он не будет знать, о чём говорили.
    if source == "app":
        try:
            from . import bridge
            await asyncio.to_thread(bridge.feed_user, user_id,
                                    user_text or "Посмотри файлы.")
        except Exception:  # noqa: BLE001
            pass

    max_tokens = _max_tokens_for(settings, agent)
    effort = _effort_for(settings)
    max_steps = int(settings.get("agent_max_steps") or config.MAX_AGENT_STEPS)

    # Провайдер уже отказывал в этом процессе — не тратим запрос впустую.
    if registry.is_dead(model.provider):
        alt = registry.pick_fallback(model)
        if alt is not None:
            yield {"type": "notice",
                   "message": f"{model.label} недоступна: "
                              f"{registry.PROVIDERS[model.provider].env_name}. "
                              f"Переключаюсь на {alt.label}."}
            model = alt
            agent = bool(settings.get("agent")) and model.tools
            max_tokens = _max_tokens_for(settings, agent)

    totals_in = totals_out = 0
    final_text = ""
    step = 0
    tool_log: list[dict] = []
    swaps = 0
    started = time.monotonic()

    try:
        while step <= (max_steps if agent else 0):
            use_tools = agent
            tool_calls: list[dict] = []
            text_parts: list[str] = []
            usage: dict = {}
            swapped = False

            try:
                async for event in llm.stream_chat(
                    model, messages,
                    temperature=float(settings.get("temperature") or 0.4),
                    top_p=float(settings.get("top_p") or 1.0),
                    max_tokens=max_tokens,
                    thinking=bool(settings.get("thinking")),
                    tools=_active_tools(settings) if use_tools else None,
                    effort=effort,
                ):
                    if event["type"] == "delta":
                        text_parts.append(event["text"])
                        if settings.get("stream", True):
                            yield {"type": "delta", "text": event["text"]}
                    elif event["type"] == "reasoning":
                        if settings.get("reasoning_view", True):
                            yield {"type": "reasoning", "text": event["text"]}
                    elif event["type"] == "done":
                        tool_calls = event.get("tool_calls") or []
                        usage = event.get("usage") or {}
                        final_text = event.get("text") or "".join(text_parts)
            except llm.LLMError as exc:
                # Ключ может быть отозван или заблокирован: наличие переменной
                # окружения ничего не гарантирует. Уводим запрос на живую
                # модель, иначе пользователь видит «чат не отвечает».
                alt = None
                if exc.status in (401, 403) and swaps < 3:
                    registry.mark_dead(model.provider, str(exc))
                    alt = registry.pick_fallback(model)
                if alt is None:
                    raise
                swaps += 1
                yield {"type": "notice",
                       "message": f"{model.label} недоступна: "
                                  f"{registry.PROVIDERS[model.provider].env_name}. "
                                  f"Переключаюсь на {alt.label}."}
                model = alt
                agent = bool(settings.get("agent")) and model.tools
                max_tokens = _max_tokens_for(settings, agent)
                swapped = True

            if swapped:
                # Тот же шаг повторяем на другой модели — прогресс не теряем.
                continue

            registry.mark_alive(model.provider)
            totals_in += int(usage.get("tokens_in") or 0)
            totals_out += int(usage.get("tokens_out") or 0)

            if tool_calls and use_tools:
                messages.append({"role": "assistant", "content": final_text,
                                 "tool_calls": tool_calls})
                for call in tool_calls:
                    fn = call.get("function") or {}
                    name = fn.get("name") or ""
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except ValueError:
                        args = {}
                    yield {"type": "tool", "name": name, "args": args,
                           "label": _tool_label(name, args)}
                    result = await _run_tool(ctx, name, args)
                    ok = not result.strip().startswith('{"error"')
                    tool_log.append({"name": name, "label": _tool_label(name, args),
                                     "ok": ok})
                    yield {"type": "tool_result", "name": name, "ok": ok,
                           "preview": result[:300]}
                    messages.append({"role": "tool", "tool_call_id": call.get("id"),
                                     "content": result})
                step += 1
                continue

            final_text = final_text or "".join(text_parts)
            break

        if not final_text.strip():
            final_text = "Готово."

        _chat_row = await store.get_chat(chat_id) or {}
        await store.record_usage(user_id, model.key, totals_in, totals_out,
                                 chat_id=chat_id,
                                 chat_title=_chat_row.get("title"))
        elapsed_ms = int((time.monotonic() - started) * 1000)
        cost = prices.cost_rub(model, totals_in, totals_out)
        meta = {
            "model": model.key,
            "model_label": model.label,
            "provider": model.provider,
            "files": ctx.files_touched,
            "sources": ctx.sources[:5],
            "usage": {"tokens_in": totals_in, "tokens_out": totals_out},
            "cost_rub": cost,
            "elapsed_ms": elapsed_ms,
            "steps": step,
            "tools": tool_log,
            "params": {
                "temperature": float(settings.get("temperature") or 0.4),
                "top_p": float(settings.get("top_p") or 1.0),
                "effort": effort or "auto",
                "answer_length": str(settings.get("answer_length") or "auto"),
                "max_tokens": max_tokens,
            },
        }
        saved = await store.add_message(chat_id, "assistant", final_text, meta)
        if source == "app":
            try:
                from . import bridge
                await asyncio.to_thread(bridge.feed_assistant, user_id, final_text)
            except Exception:  # noqa: BLE001
                pass
        state = await store.limit_state(user_id)
        yield {"type": "done", "message": saved, "files": ctx.files_touched,
               "sources": ctx.sources[:5], "limits": state,
               "usage": {"tokens_in": totals_in, "tokens_out": totals_out,
                         "model": model.key, "cost_rub": cost,
                         "elapsed_ms": elapsed_ms, "steps": step}}

    except llm.LLMError as exc:
        msg = str(exc)
        if exc.status in (401, 403):
            msg += f" — проверь ключ {registry.PROVIDERS[model.provider].env_name}."
        yield {"type": "error", "message": msg}
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        yield {"type": "error", "message": f"Сбой: {type(exc).__name__}: {str(exc)[:200]}"}


def _tool_label(name: str, args: dict) -> str:
    labels = {
        "list_files": "Смотрю файлы",
        "read_file": "Читаю файл",
        "write_file": "Пишу файл",
        "edit_file": "Правлю файл",
        "rename_file": "Переименовываю",
        "delete_file": "Удаляю",
        "make_dir": "Создаю папку",
        "zip_files": "Собираю архив",
        "unzip": "Распаковываю",
        "create_document": "Собираю документ",
        "attach_image": "Вставляю картинку",
        "web_search": "Ищу в интернете",
    }
    hint = args.get("path") or args.get("name") or args.get("document") or args.get("query") or ""
    base = labels.get(name, name)
    return f"{base}: {hint}" if hint else base


async def suggest_title(user_id: int, user_text: str) -> str:
    """Короткий заголовок чата. Не критично — при ошибке берём первые слова."""
    fallback = " ".join((user_text or "").split())[:60] or "Новый чат"
    try:
        settings = await store.get_settings(user_id)
        model = registry.get_model(settings.get("model"))
        prompt = [
            {"role": "system", "content": "Придумай короткий заголовок чата (2-5 слов, "
                                          "без кавычек и точки) по первому сообщению."},
            {"role": "user", "content": user_text[:500]},
        ]
        res = await llm.complete(model, prompt, temperature=0.3, max_tokens=40)
        title = (res.get("content") or "").strip().strip('"«»').split("\n")[0]
        return title[:60] or fallback
    except Exception:  # noqa: BLE001
        return fallback