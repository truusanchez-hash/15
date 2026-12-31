"""
Punto de entrada 15M PRO: servidor HTTP (health-check para Railway) +
scanner en segundo plano. Railway inyecta la variable PORT.
"""
import asyncio
import logging
import os
import sys

import aiohttp
from aiohttp import web

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
log = logging.getLogger("main")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bingx import BingXClient  # noqa: E402
from config import cfg  # noqa: E402
from scanner import Scanner  # noqa: E402


async def health(_request):
    return web.json_response({"status": "ok", "service": "bingx-15m-pro"})


async def start_background(app: web.Application):
    session = aiohttp.ClientSession()
    bingx = BingXClient(session, cfg.BINGX_API_KEY, cfg.BINGX_API_SECRET)
    scanner = Scanner(session, bingx)
    app["task"] = asyncio.create_task(scanner.run_forever(), name="scanner")
    app["session"] = session
    if cfg.TRADE_ENABLED and not cfg.BINGX_API_KEY:
        log.warning("TRADE_ENABLED=true pero faltan BINGX_API_KEY/SECRET: solo senales.")
    if not cfg.TRADE_ENABLED:
        log.info("Modo SENALES ONLY (TRADE_ENABLED=false). Las ordenes no se enviaran.")


async def stop_background(app: web.Application):
    task = app.get("task")
    if task:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    session = app.get("session")
    if session:
        await session.close()


def main():
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    app.on_startup.append(start_background)
    app.on_cleanup.append(stop_background)

    port = int(os.environ.get("PORT", 8080))
    log.info("Servidor HTTP en puerto %d", port)
    web.run_app(app, host="0.0.0.0", port=port, print=None)


if __name__ == "__main__":
    main()