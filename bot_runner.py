"""Запуск исходного бота Memofey + интеграция с приложением.

Логика Нейрофея из bot/memofey.py не меняется: мы вызываем его
build_memo_app(), добавляя лишь две команды — /login и /app — и мост,
который зеркалит сообщения в общую базу.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (Application, ApplicationHandlerStop, CallbackQueryHandler,
                          CommandHandler)

from core import bridge, config, store

log = logging.getLogger("bot")

_app: Optional[Application] = None
_flush_task: Optional[asyncio.Task] = None


# --------------------------------------------------------------------------
# Клавиатура и команды приложения
# --------------------------------------------------------------------------

def _kb_app() -> InlineKeyboardMarkup:
    username = config.BOT_USERNAME or "memofey_bot"
    rows = [[InlineKeyboardButton("📲 Скачать APK", callback_data="neuro:apk")]]
    if config.PUBLIC_URL:
        rows.append([InlineKeyboardButton("🌐 Открыть приложение", url=config.PUBLIC_URL)])
    rows.append([InlineKeyboardButton("🆔 Мой ID", callback_data="neuro:id")])
    return InlineKeyboardMarkup(rows)


async def cmd_login(update: Update, context) -> None:
    """Вход в приложение по 6-значному коду."""
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    await store.upsert_user(user.id, user.username, user.first_name)
    args = context.args or []
    if not args:
        await message.reply_text(
            "Формат: /login 123456\n"
            "Код показывает приложение на экране входа.")
        return
    code = str(args[0]).strip()
    ok = await store.bind_login_code(code, user.id)
    if not ok:
        await message.reply_text(
            "❌ Код неверный или истёк.\n"
            "Нажми в приложении «Обновить код» и повтори.")
        return
    await store.audit(user.id, "login_code_bound", user.id, {"code": code})
    await message.reply_text(
        "✅ Вход подтверждён.\nВернись в приложение — оно подключится само.")
    try:
        import auth_waiters
        auth_waiters.wake_all()
    except Exception:  # noqa: BLE001
        pass


async def cmd_start_gate(update: Update, context) -> None:
    """Перехват /start с deep-link из приложения: /start login_123456.

    Если параметра нет — молча выходим, и дальше сработает обычный /start
    самого бота со всем его приветствием.
    """
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    args = context.args or []
    payload = str(args[0]).strip() if args else ""
    if not payload.startswith("login_"):
        return
    code = payload[len("login_"):].strip()
    await store.upsert_user(user.id, user.username, user.first_name)
    ok = await store.bind_login_code(code, user.id)
    if ok:
        await store.audit(user.id, "login_code_bound", user.id, {"code": code, "via": "deep_link"})
        await message.reply_text(
            "✅ Вход подтверждён.\nВернись в приложение — оно подключится само.")
    else:
        await message.reply_text(
            "❌ Код неверный или истёк.\n"
            "Открой приложение заново и нажми «Обновить код».")
    try:
        import auth_waiters
        auth_waiters.wake_all()
    except Exception:  # noqa: BLE001
        pass
    raise ApplicationHandlerStop


async def cmd_app(update: Update, context) -> None:
    """Карточка приложения: тариф, лимиты, APK."""
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    await store.upsert_user(user.id, user.username, user.first_name)
    limits = await store.limit_state(user.id)
    tier = {"free": "бесплатный", "admin": "админ", "unlimited": "unlimited"}.get(
        limits["tier"], limits["tier"])
    lines = [
        "📲 Нейрофей — приложение",
        "",
        f"Тариф: {tier}",
        f"ID: {user.id}",
    ]
    if limits.get("unlimited"):
        lines.append("Токены: без ограничений")
    else:
        total = int((limits.get("daily_hard") or 0) + (limits.get("bonus") or 0))
        lines.append(f"Сегодня: {int(limits.get('used') or 0)} / {total}")
        lines.append(f"Осталось: {int(limits.get('remaining') or 0)}")
    lines += [
        "",
        "Вход: открой приложение, оно покажет код.",
        "Пришли его сюда: /login КОД",
    ]
    await message.reply_text("\n".join(lines), reply_markup=_kb_app())


async def on_app_callback(update: Update, context) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    data = query.data or ""
    if data == "neuro:apk":
        await _send_apk(query.message.chat_id)
    elif data == "neuro:id":
        await query.message.reply_text(f"🆔 Твой ID: {query.from_user.id}")
    raise ApplicationHandlerStop


async def _send_apk(chat_id: int) -> None:
    if not _app:
        return
    path = config.APK_PATH
    if not path.exists():
        await _app.bot.send_message(
            chat_id, "⏳ APK ещё собирается. Загляни чуть позже.")
        return
    try:
        with open(path, "rb") as fh:
            await _app.bot.send_document(
                chat_id, document=fh,
                filename=f"neurofey-{config.APK_VERSION}.apk",
                caption=(f"📲 Нейрофей {config.APK_VERSION} (бета)\n"
                         "Установи и войди по коду из приложения."))
    except Exception as exc:  # noqa: BLE001
        log.warning("apk send failed: %s", exc)
        await _app.bot.send_message(chat_id, "❌ Не удалось отправить APK.")


async def send_apk(chat_id: int, user_id: int, reply_to: Optional[int] = None) -> bool:
    if not _app:
        return False
    await store.upsert_user(user_id)
    path = config.APK_PATH
    if not path.exists():
        return False
    try:
        with open(path, "rb") as fh:
            await _app.bot.send_document(
                chat_id, document=fh,
                filename=f"neurofey-{config.APK_VERSION}.apk",
                caption=f"📲 Нейрофей {config.APK_VERSION} (бета)",
                reply_to_message_id=reply_to)
        await store.audit(user_id, "apk_download", user_id, None)
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("apk send failed: %s", exc)
        return False


# --------------------------------------------------------------------------
# Запуск
# --------------------------------------------------------------------------

async def start(token: str) -> Application:
    global _app

    # 1. Готовим окружение исходного бота
    memo = bridge.memofey()
    # build_memo_app() берёт токен из глобальной MEMO_TOKEN, которую в самом
    # боте заполняет только его main(). Без этого бот соберётся с пустым
    # токеном и не запустится.
    memo.MEMO_TOKEN = token
    await asyncio.to_thread(memo.prepare_environment)
    try:
        await memo.warmup_caches()
    except Exception as exc:  # noqa: BLE001
        log.info("warmup пропущен: %s", exc)

    # 2. Включаем мост «бот ↔ база приложения»
    bridge.attach(asyncio.get_running_loop())
    bridge.patch()

    # 3. Собираем приложение исходным ботом (вся его логика на месте)
    app = memo.build_memo_app()

    # 4. Добавляем только команды приложения.
    #    Группа -1: наш /start и колбэки разбираются раньше обработчиков бота,
    #    иначе его on_callback перехватит кнопки APK первым.
    app.add_handler(CommandHandler("start", cmd_start_gate), group=-1)
    app.add_handler(CommandHandler("login", cmd_login), group=-1)
    app.add_handler(CommandHandler("app", cmd_app), group=-1)
    app.add_handler(CallbackQueryHandler(on_app_callback, pattern=r"^neuro:"), group=-1)

    await app.initialize()
    try:
        # Полный список как у бота + наши две команды, иначе /meme и /ai
        # пропадут из меню Telegram.
        await app.bot.set_my_commands([
            BotCommand("start", "Запустить бота"),
            BotCommand("help", "Справка"),
            BotCommand("app", "Приложение и APK"),
            BotCommand("login", "Вход в приложение по коду"),
            BotCommand("meme", "Мем: /meme ВЕРХ | НИЗ"),
            BotCommand("ai", "Нейро-мем"),
            BotCommand("ask", "Спросить Нейрофея"),
            BotCommand("reset", "Очистить контекст"),
            BotCommand("addadmin", "Назначить админа"),
            BotCommand("rmadmin", "Снять админа"),
        ])
    except Exception as exc:  # noqa: BLE001
        log.info("set_my_commands: %s", exc)

    await app.start()
    await app.updater.start_polling(drop_pending_updates=True,
                                   allowed_updates=Update.ALL_TYPES)
    _app = app
    # В своём main() бот держит фоновую задачу, которая раз в 30 секунд
    # сохраняет состояние (админы, настройки, фразы) в Supabase. Без неё
    # после рестарта Render всё откатится к значениям из репозитория.
    if getattr(memo, "STATE_SYNC", False):
        _flush_task = asyncio.create_task(memo.state_flusher())
        log.info("фоновая синхронизация состояния запущена")
    log.info("бот запущен: логика Memofey + /login и /app")
    return app


async def stop(app: Application) -> None:
    global _app, _flush_task
    if _flush_task is not None:
        _flush_task.cancel()
        _flush_task = None
    try:
        if app.updater and app.updater.running:
            await app.updater.stop()
    finally:
        try:
            if app.running:
                await app.stop()
        finally:
            await app.shutdown()
        # Как в родном main() бота: перед выходом досылаем состояние в Supabase.
        try:
            await asyncio.to_thread(bridge.memofey().sb_state_flush)
        except Exception:  # noqa: BLE001
            pass
        _app = None


async def notify_owner(text: str) -> None:
    """Сообщение владельцу в Telegram (поддержка, служебные уведомления)."""
    if not _app or not config.SUPER_ADMIN_ID:
        return
    try:
        await _app.bot.send_message(config.SUPER_ADMIN_ID, text[:4000])
    except Exception as exc:  # noqa: BLE001
        log.info("notify_owner: %s", exc)


async def broadcast_message(text: str) -> dict:
    if not _app:
        return {"sent": 0, "failed": 0, "error": "бот не запущен"}
    ids = await store.all_user_ids()
    sent = failed = 0
    for i in range(0, len(ids), 25):
        batch = ids[i:i + 25]
        results = await asyncio.gather(
            *[_app.bot.send_message(uid, text) for uid in batch],
            return_exceptions=True)
        for res in results:
            if isinstance(res, Exception):
                failed += 1
            else:
                sent += 1
        await asyncio.sleep(0.6)
    return {"sent": sent, "failed": failed}