"""
execution/zuperior_bridge_client.py
-----------------------------------
Python client that dispatches validated trading signals to the local
Zuperior Puppeteer Web Terminal bridge (http://127.0.0.1:8787).
Converts crypto/index sizing into Zuperior MT5 lot sizes and broker symbols.
"""

import logging
import os
from typing import Any, Dict, List, Optional

import requests

from config.symbols import SYMBOL_BROKER_MAP

logger = logging.getLogger("ZuperiorBridge")

# Standard Zuperior MT5 contract sizes per 1.00 lot
MT5_CONTRACT_SIZES: Dict[str, float] = {
    "BTCUSDT": 1.0,     # 1 BTC per 1.00 lot (verified on Zuperior BTCUSDm)
    "ETHUSDT": 10.0,    # 10 ETH per 1.00 lot (verified on Zuperior ETHUSDm)
    "PAXGUSDT": 100.0,  # 100 troy oz Gold per 1.00 lot (verified on Zuperior XAUUSDm)
    "USTEC": 20.0,      # $20 per index point per 1.00 lot
}


class ZuperiorBridgeClient:
    """
    HTTP client for the local Zuperior Web Terminal Puppeteer bridge.
    """

    def __init__(
        self,
        bridge_url: Optional[str] = None,
        terminal_url: Optional[str] = None,
        dry_run: bool = True,
    ):
        self.bridge_url = (
            bridge_url or os.getenv("ZUPERIOR_BRIDGE_URL", "http://127.0.0.1:8787")
        ).rstrip("/")
        self.terminal_url = terminal_url or os.getenv(
            "ZUPERIOR_TERMINAL_URL",
            "https://trade.zuperior.com/terminal?accountId=20315234",
        )
        self.dry_run = dry_run

    @staticmethod
    def calculate_mt5_lot_size(
        symbol: str,
        dollar_risk: float,
        entry_price: float,
        stop_loss: float,
    ) -> float:
        """
        Calculates Zuperior MT5 lot size rounded down to 0.01 lot step (min 0.01).
        """
        risk_dist = abs(entry_price - stop_loss)
        if risk_dist <= 0 or dollar_risk <= 0:
            return 0.01
        contract_size = MT5_CONTRACT_SIZES.get(symbol, 1.0)
        raw_lots = dollar_risk / (risk_dist * contract_size)
        # Round down to 0.01 lot step, minimum 0.01
        lots = max(0.01, int(raw_lots * 100) / 100.0)
        return round(lots, 2)

    def health(self, timeout: int = 3) -> Dict[str, Any]:
        try:
            resp = requests.get(f"{self.bridge_url}/health", timeout=timeout)
            return resp.json()
        except Exception as e:
            return {
                "ok": False,
                "browser_open": False,
                "logged_in": False,
                "error": f"Bridge unreachable at {self.bridge_url}: {e}",
            }

    def open_terminal(self, timeout: int = 20) -> Dict[str, Any]:
        try:
            resp = requests.post(
                f"{self.bridge_url}/open",
                json={"terminal_url": self.terminal_url},
                timeout=timeout,
            )
            return resp.json()
        except Exception as e:
            return {
                "ok": False,
                "error": f"Could not launch Zuperior browser bridge: {e}",
            }

    def test_ticket(self) -> Dict[str, Any]:
        """Runs a safe dry-run ticket fill on Zuperior to verify DOM selectors & screenshot."""
        payload = {
            "symbol": "BTCUSDT",
            "primary_mt5": "BTCUSDm",
            "mt5_symbols": ["BTCUSDm", "BTCUSD.pro", "BTCUSD"],
            "direction": "BUY",
            "volume": 0.01,
            "sl_distance": 300.0,
            "tp_distance": 750.0,
            "dry_run": True,
            "terminal_url": self.terminal_url,
        }
        try:
            resp = requests.post(f"{self.bridge_url}/order", json=payload, timeout=20)
            return resp.json()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def place_order(self, signal: Any, sizing: Any) -> Dict[str, Any]:
        broker = SYMBOL_BROKER_MAP.get(sizing.symbol, {})
        mt5_symbols: List[str] = broker.get("mt5_symbols", [sizing.symbol])
        primary_mt5: str = broker.get("primary_mt5", sizing.symbol)

        lot_size = self.calculate_mt5_lot_size(
            symbol=sizing.symbol,
            dollar_risk=sizing.dollar_risk,
            entry_price=sizing.entry_price,
            stop_loss=sizing.stop_loss,
        )

        payload = {
            "symbol": sizing.symbol,
            "primary_mt5": primary_mt5,
            "mt5_symbols": mt5_symbols,
            "direction": sizing.direction,
            "volume": lot_size,
            "stop_loss": round(float(sizing.stop_loss), 2),
            "take_profit": round(float(sizing.take_profit_1), 2),
            "sl_distance": round(abs(float(sizing.entry_price) - float(sizing.stop_loss)), 2),
            "tp_distance": round(abs(float(sizing.take_profit_1) - float(sizing.entry_price)), 2),
            "dry_run": self.dry_run,
            "terminal_url": self.terminal_url,
        }

        try:
            resp = requests.post(
                f"{self.bridge_url}/order",
                json=payload,
                timeout=20,
            )
            data = resp.json()
            if data.get("ok"):
                logger.info(f"[ZuperiorBridge] {data.get('message')}")
            else:
                logger.warning(f"[ZuperiorBridge] Order skipped/failed: {data.get('error')}")
            return data
        except Exception as e:
            logger.error(f"[ZuperiorBridge] Bridge request failed: {e}")
            return {"ok": False, "error": str(e)}
