"""
ui/server.py
------------
Asynchronous aiohttp Web Server & WebSocket Hub for the Quantitative Trading Dashboard.
Serves the interactive Web UI and exposes REST/WebSocket endpoints for:
- Live signal feed & Zuperior MT5 execution history
- Dynamic runtime configuration (Account Balance, Risk %, R:R, Symbols, Telegram)
- Bot lifecycle controls (Start / Stop / Manual Scan / Backtest)
"""

import asyncio
import json
import logging
import os
from typing import Optional

from aiohttp import WSMsgType, web

from ui.bot_controller import BotController

logger = logging.getLogger("DashboardServer")

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
REACT_DIST_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "frontend", "dist"))
CONTROLLER_KEY = web.AppKey("controller", BotController)


def create_app(controller: Optional[BotController] = None) -> web.Application:
    ctrl = controller or BotController()
    app = web.Application()
    app[CONTROLLER_KEY] = ctrl

    async def index_handler(request: web.Request) -> web.FileResponse:
        react_index = os.path.join(REACT_DIST_DIR, "index.html")
        if os.path.exists(react_index):
            return web.FileResponse(react_index)
        return web.FileResponse(os.path.join(STATIC_DIR, "index.html"))

    async def health_handler(request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "status": "healthy"})

    async def status_handler(request: web.Request) -> web.Response:
        return web.json_response(ctrl.get_status())

    async def get_config_handler(request: web.Request) -> web.Response:
        return web.json_response(ctrl.get_config())

    async def post_config_handler(request: web.Request) -> web.Response:
        try:
            payload = await request.json()
            updated = ctrl.apply_config(payload)
            return web.json_response({"ok": True, "config": updated, "status": ctrl.get_status()})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def start_bot_handler(request: web.Request) -> web.Response:
        res = await ctrl.start_bot()
        return web.json_response({"ok": True, **res})

    async def stop_bot_handler(request: web.Request) -> web.Response:
        res = await ctrl.stop_bot()
        return web.json_response({"ok": True, **res})

    async def scan_handler(request: web.Request) -> web.Response:
        markets = await ctrl.run_manual_scan()
        return web.json_response({"ok": True, "markets": markets})

    async def markets_handler(request: web.Request) -> web.Response:
        return web.json_response({"markets": ctrl.get_markets()})

    async def signals_handler(request: web.Request) -> web.Response:
        limit = int(request.query.get("limit", "100"))
        return web.json_response({"signals": ctrl.get_signals(limit=limit)})

    async def logs_handler(request: web.Request) -> web.Response:
        return web.json_response({"logs": list(ctrl.log_handler.buffer)})

    async def backtest_handler(request: web.Request) -> web.Response:
        try:
            payload = await request.json()
            symbol = payload.get("symbol", "BTCUSDT")
            days = int(payload.get("days", 14))
            days = max(1, min(days, 90))
            report = await ctrl.run_backtest(symbol, days=days)
            return web.json_response({"ok": True, "report": report})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def telegram_test_handler(request: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        ok, msg = await loop.run_in_executor(None, ctrl.notifier.send_test_message)
        return web.json_response({"ok": ok, "message": msg})

    async def telegram_sample_handler(request: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, ctrl.send_sample_alert)
        return web.json_response({"ok": res["success"], "message": res["message"]})

    async def zuperior_health_handler(request: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, ctrl.zuperior_bridge.health)
        return web.json_response(res)

    async def zuperior_open_handler(request: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, ctrl.zuperior_bridge.open_terminal)
        return web.json_response(res)

    async def zuperior_test_handler(request: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, ctrl.zuperior_bridge.test_ticket)
        return web.json_response(res)

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        ctrl.set_event_loop(asyncio.get_running_loop())
        ctrl.register_ws(ws)

        # Send initial state snapshot on connect
        await ws.send_str(json.dumps({
            "type": "init",
            "status": ctrl.get_status(),
            "config": ctrl.get_config(),
            "markets": ctrl.get_markets(),
            "signals": ctrl.get_signals(limit=50),
            "logs": list(ctrl.log_handler.buffer)[-80:],
        }, default=str))

        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    if msg.data == "ping":
                        await ws.send_str(json.dumps({"type": "pong"}))
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            ctrl.unregister_ws(ws)
        return ws

    app.router.add_get("/", index_handler)
    app.router.add_get("/api/health", health_handler)
    app.router.add_get("/api/status", status_handler)
    app.router.add_get("/api/config", get_config_handler)
    app.router.add_post("/api/config", post_config_handler)
    app.router.add_post("/api/bot/start", start_bot_handler)
    app.router.add_post("/api/bot/stop", stop_bot_handler)
    app.router.add_post("/api/scan", scan_handler)
    app.router.add_get("/api/markets", markets_handler)
    app.router.add_get("/api/signals", signals_handler)
    app.router.add_get("/api/logs", logs_handler)
    app.router.add_post("/api/backtest", backtest_handler)
    app.router.add_post("/api/telegram/test", telegram_test_handler)
    app.router.add_post("/api/telegram/sample", telegram_sample_handler)
    app.router.add_get("/api/zuperior/health", zuperior_health_handler)
    app.router.add_post("/api/zuperior/open", zuperior_open_handler)
    app.router.add_post("/api/zuperior/test", zuperior_test_handler)
    app.router.add_get("/ws", ws_handler)

    assets_dir = os.path.join(REACT_DIST_DIR, "assets")
    if os.path.isdir(assets_dir):
        app.router.add_static("/assets/", path=assets_dir, name="assets")

    async def on_startup(app_inst: web.Application):
        ctrl.set_event_loop(asyncio.get_running_loop())

    async def on_shutdown(app_inst: web.Application):
        if ctrl._is_running:
            await ctrl.stop_bot()

    app.on_startup.append(on_startup)
    app.on_shutdown.append(on_shutdown)
    return app


def run_dashboard_server(host: str = "0.0.0.0", port: int = 8080):
    ctrl = BotController()
    app = create_app(ctrl)
    print(f"\n\033[1m\033[96m🚀 Quantitative Trading Dashboard UI running at: http://localhost:{port}\033[0m\n")
    web.run_app(app, host=host, port=port, print=None)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    run_dashboard_server()
