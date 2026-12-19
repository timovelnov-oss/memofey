"""Нейрофей: API + веб-версия + Telegram-бот в одном процессе."""
from __future__ import annotations

import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import config, registry, store  # noqa: E402
from api import admin, auth_routes, chats, core_routes, files, support  # noqa: E402

# Бот и приложение должны смотреть в одну папку данных (контекст бота + база).
os.environ.setdefault("MEMOFEY_DIR", str(config.DATA_DIR))

logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("neurofey")

bot_app = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global bot_app
    await store.init()
    # Множители живут в базе: без этого правка из админки пропадала бы
    # после перезапуска Render и модель снова считалась бы по коду.
    try:
        registry.apply_stored_multipliers(await store.model_multipliers())
    except Exception as exc:  # noqa: BLE001
        log.warning("множители не применены: %s", exc)
    problems = config.validate()
    for problem in problems:
        log.warning("конфиг: %s", problem)

    if config.BOT_TOKEN:
        try:
            import bot_runner
            bot_app = await bot_runner.start(config.BOT_TOKEN)
            log.info("бот запущен")
        except Exception as exc:  # noqa: BLE001
            log.error("бот не стартовал: %s", exc)
            bot_app = None
    else:
        log.warning("BOT_TOKEN пуст — работает только API")

    log.info("Нейрофей %s | beta=%s | supabase=%s", config.APK_VERSION,
             config.BETA_MODE, config.SUPABASE_ENABLED)
    try:
        yield
    finally:
        if bot_app is not None:
            import bot_runner
            try:
                await bot_runner.stop(bot_app)
            except Exception:  # noqa: BLE001
                pass
        await store.close()


app = FastAPI(title="Нейрофей API", version=config.APK_VERSION, lifespan=lifespan,
              docs_url="/api/docs", openapi_url="/api/openapi.json")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_routes.router)
app.include_router(chats.router)
app.include_router(core_routes.router)
app.include_router(files.router)
app.include_router(support.router)
app.include_router(admin.router)


@app.get("/api/version")
async def version() -> dict:
    return {"name": "neurofey", "version": config.APK_VERSION,
            "beta": config.BETA_MODE, "bot": config.BOT_USERNAME}


@app.get("/api/apk")
async def apk_info() -> dict:
    path = config.APK_PATH
    if not path.exists():
        return {"available": False, "version": config.APK_VERSION}
    return {"available": True, "version": config.APK_VERSION,
            "size": path.stat().st_size, "url": "/download/apk"}


@app.get("/download/apk")
async def download_apk():
    path = config.APK_PATH
    if not path.exists():
        return JSONResponse({"error": "APK ещё не собран"}, status_code=404)
    return FileResponse(path, media_type="application/vnd.android.package-archive",
                        filename=f"neurofey-{config.APK_VERSION}.apk")


@app.get("/health")
@app.get("/ping")
@app.get("/")
async def health() -> Response:
    if (config.WEB_DIR / "index.html").exists():
        return FileResponse(config.WEB_DIR / "index.html")
    return Response("OK", media_type="text/plain", headers={"Cache-Control": "no-store"})


# Render и балансировщики проверяют живость HEAD-запросом. FastAPI на GET
# отвечает на HEAD только для статики, поэтому добавляем явно: иначе сервис
# видится мёртвым и Render держит старую копию рядом с новой — а два бота
# на одном токене конфликтуют в getUpdates.
@app.head("/")
@app.head("/health")
@app.head("/ping")
@app.head("/api/health")
async def head_probe() -> Response:
    return Response(status_code=200, headers={"Cache-Control": "no-store"})


# --- Статика веб-версии -----------------------------------------------------
if config.WEB_DIR.exists():
    assets = config.WEB_DIR / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")


@app.get("/{path:path}")
async def spa(path: str):
    if path.startswith("api/"):
        return JSONResponse({"error": "not found"}, status_code=404)
    target = config.WEB_DIR / path
    if target.is_file():
        return FileResponse(target)
    index = config.WEB_DIR / "index.html"
    if index.exists():
        return FileResponse(index)
    return JSONResponse({"error": "web не собран"}, status_code=404)


def main() -> None:
    import uvicorn
    uvicorn.run(app, host=config.HOST, port=config.PORT,
                log_level=config.LOG_LEVEL.lower(), proxy_headers=True,
                forwarded_allow_ips="*")


if __name__ == "__main__":
    main()