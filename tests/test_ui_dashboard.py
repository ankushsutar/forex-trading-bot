"""
tests/test_ui_dashboard.py
--------------------------
Verification tests for the Web Dashboard UI, REST API endpoints,
live configuration persistence (including Account Balance sizing),
and bot start/stop lifecycle.
"""

import json
import os
from unittest.mock import patch

import pytest
from aiohttp.test_utils import AioHTTPTestCase

from ui.bot_controller import BotController
from ui.server import create_app


class TestDashboardUI(AioHTTPTestCase):

    async def get_application(self):
        from core.risk_manager import RiskManager
        self.ctrl = BotController()
        self.ctrl.risk_manager = RiskManager(metadata=self.ctrl.metadata)
        return create_app(self.ctrl)

    async def test_index_serves_html(self):
        resp = await self.client.request("GET", "/")
        assert resp.status == 200
        text = await resp.text()
        assert "Quantitative Signal Engine" in text
        assert '<div id="root"></div>' in text

        resp_health = await self.client.request("GET", "/api/health")
        assert resp_health.status == 200
        health = await resp_health.json()
        assert health["ok"] is True

    async def test_status_and_config_endpoints(self):
        resp = await self.client.request("GET", "/api/status")
        assert resp.status == 200
        status = await resp.json()
        assert "running" in status
        assert "account_equity" in status

        resp_cfg = await self.client.request("GET", "/api/config")
        assert resp_cfg.status == 200
        cfg = await resp_cfg.json()
        assert "active_symbols" in cfg
        assert "SOLUSDT" not in cfg["active_symbols"]

    async def test_update_account_balance_scales_signal_sizing(self):
        # Update account balance to $25,000 and 2.0% risk ($500 risk per trade)
        resp = await self.client.request(
            "POST",
            "/api/config",
            json={
                "account_equity": 25000.0,
                "risk_percent": 2.0,
                "max_risk_usd": 1000.0,
                "min_rr_ratio": 2.5,
                "active_symbols": ["BTCUSDT", "ETHUSDT", "PAXGUSDT", "USTEC"],
                "enable_telegram": False,
            },
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["ok"] is True
        assert data["config"]["account_equity"] == 25000.0
        assert data["status"]["risk_dollar"] == 500.0

        # Sample alert should size dynamically to $25,000 equity ($500 risk / $850 SL dist = 0.588 BTC, actual risk $499.80)
        with patch.object(self.ctrl.notifier, "notify_binance", return_value=True):
            res = self.ctrl.send_sample_alert()
            assert res["success"] is True
            assert "0.588 BTC" in res["message"]
            assert "$499.80" in res["message"]
            assert "$25,000.00" in res["message"]

    async def test_signals_endpoint_excludes_solana(self):
        resp = await self.client.request("GET", "/api/signals?limit=50")
        assert resp.status == 200
        data = await resp.json()
        assert "signals" in data
        for sig in data["signals"]:
            assert sig["symbol"] != "SOLUSDT"

    async def test_bot_start_and_stop_lifecycle(self):
        # Mock network calls so start/stop runs cleanly offline in tests
        with patch.object(self.ctrl.router, "sync_server_time", return_value=True), \
             patch.object(self.ctrl.metadata, "refresh", return_value=True), \
             patch.object(self.ctrl.stream_manager, "warm_up_history", return_value=None):
            resp_start = await self.client.request("POST", "/api/bot/start")
            assert resp_start.status == 200
            st_start = await resp_start.json()
            assert st_start["running"] is True

            resp_stop = await self.client.request("POST", "/api/bot/stop")
            assert resp_stop.status == 200
            st_stop = await resp_stop.json()
            assert st_stop["running"] is False

    async def test_zuperior_bridge_lot_sizing_and_endpoints(self):
        from execution.zuperior_bridge_client import ZuperiorBridgeClient

        # Gold: $100 risk / ($10 SL * 100 oz) = 0.10 lots
        assert ZuperiorBridgeClient.calculate_mt5_lot_size("PAXGUSDT", 100.0, 2650.0, 2640.0) == 0.10
        # BTC: $100 risk / ($1000 SL * 1.0 BTC) = 0.10 lots
        assert ZuperiorBridgeClient.calculate_mt5_lot_size("BTCUSDT", 100.0, 60000.0, 59000.0) == 0.10

        with patch.object(self.ctrl.zuperior_bridge, "health", return_value={"ok": True, "logged_in": False}):
            resp = await self.client.request("GET", "/api/zuperior/health")
            assert resp.status == 200
            data = await resp.json()
            assert data["ok"] is True
