"""
ui/bot_controller.py
--------------------
Thread-safe / asyncio-native controller bridging the BinanceQuantitativeEngine
with the Web Dashboard UI. Manages:
- Persistent runtime configuration (account balance, risk %, R:R, active symbols, Telegram)
- Bot lifecycle (Start / Stop async market stream from UI)
- Real-time log streaming and WebSocket event broadcasting
- Signal history retrieval from SQLite (trades.db) enriched with Zuperior MT5 mappings
"""

import asyncio
import json
import logging
import os
import sqlite3
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set

import pandas as pd

from backtest.validator import EventDrivenBacktester
from config.settings import ExecutionEnvironment, settings
from config.symbols import SYMBOL_BROKER_MAP, SYMBOL_REGISTRY
from core.exchange_metadata import ExchangeMetadata
from core.market_stream import MarketStreamManager
from core.regime_filter import RegimeFilter
from core.risk_manager import RiskManager, SizingResult
from core.signal_engine import SignalEngine, SignalEvent
from execution.binance_router import BinanceOrderRouter
from execution.zuperior_bridge_client import ZuperiorBridgeClient
from notifier import TradeNotifier

logger = logging.getLogger("BotController")

UI_CONFIG_PATH = os.path.join("data", "ui_config.json")


class UILogHandler(logging.Handler):
    """Captures engine logs into a bounded deque and notifies UI listeners."""

    def __init__(self, controller: "BotController", maxlen: int = 250):
        super().__init__()
        self.controller = controller
        self.buffer: deque = deque(maxlen=maxlen)
        self.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))

    def emit(self, record: logging.LogRecord):
        try:
            msg = self.format(record)
            entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                "message": msg,
            }
            self.buffer.append(entry)
            self.controller.schedule_broadcast({"type": "log", "data": entry})
        except Exception:
            pass


class BotController:
    """
    Central controller for the Web UI Dashboard.
    """

    def __init__(self):
        self.metadata = ExchangeMetadata()
        self.regime_filter = RegimeFilter()
        self.signal_engine = SignalEngine(regime_filter=self.regime_filter)
        self.risk_manager = RiskManager(metadata=self.metadata, db_path=settings.db_path)
        self.router = BinanceOrderRouter()
        self.notifier = TradeNotifier()
        self.enable_zuperior_bridge: bool = False
        self.zuperior_bridge = ZuperiorBridgeClient(dry_run=True)

        self.account_equity: float = 10000.0
        self.active_symbols: List[str] = ["BTCUSDT", "PAXGUSDT", "USTEC"]
        self.stream_manager = MarketStreamManager(symbols=self.active_symbols)

        self._bot_task: Optional[asyncio.Task] = None
        self._is_running: bool = False
        self._started_at: Optional[float] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._ws_clients: Set[Any] = set()

        # Latest market snapshot per symbol
        self.market_snapshots: Dict[str, Dict[str, Any]] = {}
        # Recent in-memory signals (with confluences)
        self.recent_signals: deque = deque(maxlen=50)

        # Install log handler on root logger
        self.log_handler = UILogHandler(self)
        root_logger = logging.getLogger()
        if not any(isinstance(h, UILogHandler) for h in root_logger.handlers):
            root_logger.addHandler(self.log_handler)

        # Load persisted UI config if present
        self._load_persisted_config()

    def set_event_loop(self, loop: asyncio.AbstractEventLoop):
        self._loop = loop

    def register_ws(self, ws: Any):
        self._ws_clients.add(ws)

    def unregister_ws(self, ws: Any):
        self._ws_clients.discard(ws)

    def schedule_broadcast(self, payload: Dict[str, Any]):
        """Schedules a JSON broadcast to all connected WebSocket UI clients."""
        if not self._loop or not self._ws_clients:
            return
        try:
            if self._loop.is_running():
                asyncio.run_coroutine_threadsafe(self._broadcast(payload), self._loop)
        except Exception:
            pass

    async def _broadcast(self, payload: Dict[str, Any]):
        if not self._ws_clients:
            return
        msg = json.dumps(payload, default=str)
        dead = []
        for ws in list(self._ws_clients):
            try:
                await ws.send_str(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._ws_clients.discard(ws)

    # ------------------------------------------------------------------
    # Configuration Management
    # ------------------------------------------------------------------
    def get_config(self) -> Dict[str, Any]:
        return {
            "account_equity": round(self.account_equity, 2),
            "risk_percent": settings.risk_percent,
            "max_risk_usd": settings.max_risk_usd,
            "min_rr_ratio": settings.min_rr_ratio,
            "tp1_rr_ratio": settings.tp1_rr_ratio,
            "tp2_rr_ratio": settings.tp2_rr_ratio,
            "max_daily_drawdown_percent": settings.max_daily_drawdown_percent,
            "max_open_positions": settings.max_open_positions,
            "execution_env": settings.execution_env.value,
            "enable_telegram": self.notifier.enable_telegram,
            "enable_zuperior_bridge": self.enable_zuperior_bridge,
            "zuperior_dry_run": self.zuperior_bridge.dry_run,
            "zuperior_terminal_url": self.zuperior_bridge.terminal_url,
            "active_symbols": list(self.active_symbols),
            "available_symbols": [
                {
                    "symbol": sym,
                    "asset_name": SYMBOL_BROKER_MAP.get(sym, {}).get("asset_name", sym),
                    "primary_mt5": SYMBOL_BROKER_MAP.get(sym, {}).get("primary_mt5", sym),
                    "mt5_symbols": SYMBOL_BROKER_MAP.get(sym, {}).get("mt5_symbols", [sym]),
                }
                for sym in SYMBOL_REGISTRY.keys()
            ],
        }

    def apply_config(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Validates, applies, and persists configuration updates."""
        if "account_equity" in data:
            eq = float(data["account_equity"])
            if eq <= 0:
                raise ValueError("Account balance must be greater than 0.")
            self.account_equity = eq
            self.risk_manager.set_account_equity(eq)

        if "risk_percent" in data:
            rp = float(data["risk_percent"])
            if not (0.05 <= rp <= 10.0):
                raise ValueError("Risk % must be between 0.05% and 10.0%.")
            settings.risk_percent = rp
            self.risk_manager.risk_percent = rp

        if "max_risk_usd" in data:
            mru = float(data["max_risk_usd"])
            if mru <= 0:
                raise ValueError("Max Risk USD must be > 0.")
            settings.max_risk_usd = mru
            self.risk_manager.max_risk_usd = mru

        if "min_rr_ratio" in data:
            rr = float(data["min_rr_ratio"])
            if rr < 1.0:
                raise ValueError("Minimum R:R ratio must be >= 1.0.")
            settings.min_rr_ratio = rr
            self.risk_manager.min_rr_ratio = rr

        if "tp1_rr_ratio" in data:
            settings.tp1_rr_ratio = max(1.0, float(data["tp1_rr_ratio"]))

        if "tp2_rr_ratio" in data:
            settings.tp2_rr_ratio = max(settings.tp1_rr_ratio, float(data["tp2_rr_ratio"]))

        if "max_daily_drawdown_percent" in data:
            dd = float(data["max_daily_drawdown_percent"])
            if not (0.5 <= dd <= 25.0):
                raise ValueError("Max daily drawdown % must be between 0.5% and 25.0%.")
            settings.max_daily_drawdown_percent = dd
            self.risk_manager.max_daily_dd = dd

        if "max_open_positions" in data:
            mop = int(data["max_open_positions"])
            if not (1 <= mop <= 20):
                raise ValueError("Max open positions must be between 1 and 20.")
            settings.max_open_positions = mop
            self.risk_manager.max_positions = mop

        if "execution_env" in data:
            env_str = str(data["execution_env"]).upper()
            if env_str in ("PAPER", "LIVE"):
                settings.execution_env = ExecutionEnvironment(env_str)

        if "enable_telegram" in data:
            enabled = bool(data["enable_telegram"])
            settings.enable_telegram = enabled
            self.notifier.enable_telegram = enabled

        if "enable_zuperior_bridge" in data:
            self.enable_zuperior_bridge = bool(data["enable_zuperior_bridge"])

        if "zuperior_dry_run" in data:
            self.zuperior_bridge.dry_run = bool(data["zuperior_dry_run"])

        if "zuperior_terminal_url" in data and str(data["zuperior_terminal_url"]).strip():
            self.zuperior_bridge.terminal_url = str(data["zuperior_terminal_url"]).strip()

        if "active_symbols" in data and isinstance(data["active_symbols"], list):
            valid_syms = [s for s in data["active_symbols"] if s in SYMBOL_REGISTRY]
            if not valid_syms:
                raise ValueError("At least one valid symbol must be active.")
            self.active_symbols = valid_syms
            self.stream_manager.symbols = list(valid_syms)

        self._save_persisted_config()
        cfg = self.get_config()
        logger.info(
            f"Configuration updated: Equity=${self.account_equity:,.2f}, "
            f"Risk={settings.risk_percent}%, MinRR=1:{settings.min_rr_ratio}, "
            f"Mode={settings.execution_env.value}, Symbols={self.active_symbols}"
        )
        self.schedule_broadcast({"type": "config", "data": cfg})
        return cfg

    def _save_persisted_config(self):
        try:
            os.makedirs(os.path.dirname(UI_CONFIG_PATH), exist_ok=True)
            cfg = {
                "account_equity": self.account_equity,
                "risk_percent": settings.risk_percent,
                "max_risk_usd": settings.max_risk_usd,
                "min_rr_ratio": settings.min_rr_ratio,
                "tp1_rr_ratio": settings.tp1_rr_ratio,
                "tp2_rr_ratio": settings.tp2_rr_ratio,
                "max_daily_drawdown_percent": settings.max_daily_drawdown_percent,
                "max_open_positions": settings.max_open_positions,
                "execution_env": settings.execution_env.value,
                "enable_telegram": self.notifier.enable_telegram,
                "enable_zuperior_bridge": self.enable_zuperior_bridge,
                "zuperior_dry_run": self.zuperior_bridge.dry_run,
                "zuperior_terminal_url": self.zuperior_bridge.terminal_url,
                "active_symbols": self.active_symbols,
            }
            with open(UI_CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
        except Exception as e:
            logger.warning(f"Could not persist UI config: {e}")

    def _load_persisted_config(self):
        if not os.path.exists(UI_CONFIG_PATH):
            return
        try:
            with open(UI_CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.apply_config(data)
        except Exception as e:
            logger.warning(f"Could not load persisted UI config: {e}")

    # ------------------------------------------------------------------
    # Bot Lifecycle (Start / Stop)
    # ------------------------------------------------------------------
    def get_status(self) -> Dict[str, Any]:
        uptime_sec = int(time.time() - self._started_at) if (self._is_running and self._started_at) else 0
        return {
            "running": self._is_running,
            "uptime_seconds": uptime_sec,
            "execution_env": settings.execution_env.value,
            "account_equity": round(self.account_equity, 2),
            "risk_percent": settings.risk_percent,
            "risk_dollar": round(min(self.account_equity * (settings.risk_percent / 100.0), settings.max_risk_usd), 2),
            "enable_telegram": self.notifier.enable_telegram,
            "active_symbols": list(self.active_symbols),
            "trading_halted": self.risk_manager.is_trading_halted,
        }

    async def start_bot(self) -> Dict[str, Any]:
        if self._is_running and self._bot_task and not self._bot_task.done():
            return {"status": "already_running", **self.get_status()}

        self._loop = asyncio.get_running_loop()
        self.stream_manager = MarketStreamManager(symbols=list(self.active_symbols))
        self.stream_manager.add_closed_bar_listener(self._on_closed_candle)

        self._is_running = True
        self._started_at = time.time()
        logger.info(f"Starting Quantitative Engine via UI in {settings.execution_env.value} mode (Equity: ${self.account_equity:,.2f})...")

        # Warm up in background thread so HTTP response returns immediately
        self._bot_task = asyncio.create_task(self._run_bot_loop())
        await self._broadcast({"type": "status", "data": self.get_status()})
        return {"status": "started", **self.get_status()}

    async def _run_bot_loop(self):
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(None, self.router.sync_server_time)
            await loop.run_in_executor(None, self.metadata.refresh)
            await loop.run_in_executor(None, self.stream_manager.warm_up_history, 300)
            await loop.run_in_executor(None, self._evaluate_all_snapshots)
            await self.stream_manager.start()
        except asyncio.CancelledError:
            logger.info("Bot stream task cancelled cleanly.")
        except Exception as e:
            logger.error(f"Bot stream loop error: {e}", exc_info=True)
        finally:
            self._is_running = False
            self._started_at = None
            await self._broadcast({"type": "status", "data": self.get_status()})

    async def stop_bot(self) -> Dict[str, Any]:
        if not self._is_running:
            return {"status": "already_stopped", **self.get_status()}

        logger.info("Stopping Quantitative Engine via UI...")
        self.stream_manager.stop()
        if self._bot_task and not self._bot_task.done():
            self._bot_task.cancel()
            try:
                await self._bot_task
            except asyncio.CancelledError:
                pass
        self._is_running = False
        self._started_at = None
        await self._broadcast({"type": "status", "data": self.get_status()})
        return {"status": "stopped", **self.get_status()}

    # ------------------------------------------------------------------
    # Signal Evaluation & Market Snapshots
    # ------------------------------------------------------------------
    def _on_closed_candle(self, symbol: str, df_closed: pd.DataFrame):
        """Triggered on confirmed closed candle (kline.x == True)."""
        self._evaluate_symbol(symbol, df_closed, execute=True)

    def _evaluate_symbol(self, symbol: str, df_closed: pd.DataFrame, execute: bool = True) -> Dict[str, Any]:
        last_close = float(df_closed["close"].iloc[-1])
        spread_bps = self.stream_manager.get_live_spread_bps(symbol)
        mark = self.stream_manager.mark_prices.get(symbol, {})
        funding_rate = mark.get("funding_rate", 0.0001)

        df_htf = self.stream_manager.get_htf_df(symbol)
        verdict = self.regime_filter.classify_regime(
            symbol=symbol,
            df_ltf=df_closed,
            df_htf=df_htf,
            spread_bps=spread_bps,
            funding_rate=funding_rate,
        )

        signal = self.signal_engine.evaluate(
            symbol=symbol,
            df_ltf=df_closed,
            df_htf=df_htf,
            spread_bps=spread_bps,
            funding_rate=funding_rate,
        )

        # Compute RSI(14) and EMA21 distance for trader pre-trade context
        delta = df_closed["close"].diff()
        gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
        loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
        rs = gain / loss.replace(0, float("nan"))
        rsi_val = 100.0 - (100.0 / (1.0 + float(rs.iloc[-1]))) if float(loss.iloc[-1]) != 0 else 50.0
        ema21_val = float(verdict.metrics.get("ema21", last_close))
        ema21_dist_pct = ((last_close - ema21_val) / ema21_val * 100.0) if ema21_val > 0 else 0.0

        broker = SYMBOL_BROKER_MAP.get(symbol, {})
        snapshot = {
            "symbol": symbol,
            "asset_name": broker.get("asset_name", symbol),
            "primary_mt5": broker.get("primary_mt5", symbol),
            "price": round(last_close, 2),
            "spread_bps": round(spread_bps, 2),
            "funding_bps": round(funding_rate * 10000.0, 2),
            "rsi": round(rsi_val, 1),
            "ema21": round(ema21_val, 2),
            "ema21_dist_pct": round(ema21_dist_pct, 2),
            "regime": verdict.regime.value,
            "is_tradeable": verdict.is_tradeable,
            "adx": verdict.metrics.get("adx", 0.0),
            "ema50": verdict.metrics.get("ema50", 0.0),
            "ema200": verdict.metrics.get("ema200", 0.0),
            "reason": verdict.reason,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "signal_fired": False,
        }

        if signal is not None:
            sizing = self.risk_manager.calculate_order_sizing(signal, self.account_equity)
            if sizing.is_valid:
                snapshot["signal_fired"] = True
                if execute:
                    logger.info(
                        f"[{symbol}] 🚀 SIGNAL FIRED: {signal.direction} @ {sizing.entry_price} "
                        f"| SL: {sizing.stop_loss} | TP1: {sizing.take_profit_1} | Qty: {sizing.quantity}"
                    )
                    res_exec = self.router.execute_bracket(sizing, int(signal.bar_time.timestamp()))
                    self.notifier.notify_binance(signal, sizing, self.account_equity)
                    z_fill = None
                    slip_bps = 0.0
                    if self.enable_zuperior_bridge:
                        z_res = self.zuperior_bridge.place_order(signal, sizing)
                        z_fill = z_res.get("fill_price") if isinstance(z_res, dict) else None
                        if z_fill and sizing.entry_price > 0:
                            slip_bps = ((float(z_fill) - sizing.entry_price) / sizing.entry_price) * 10000.0
                    c_id = f"SIG_{symbol}_{int(signal.bar_time.timestamp())}_{signal.direction}"
                    self.risk_manager.register_position_opened(symbol, {
                        "direction": signal.direction,
                        "entry_price": sizing.entry_price,
                        "stop_loss": sizing.stop_loss,
                        "take_profit_1": sizing.take_profit_1,
                        "take_profit_2": sizing.take_profit_2,
                        "opened_at": datetime.now(timezone.utc).isoformat(),
                    })
                    self.risk_manager.record_trade_outcome(
                        client_order_id=c_id,
                        symbol=symbol,
                        direction=signal.direction,
                        entry_price=sizing.entry_price,
                        stop_loss=sizing.stop_loss,
                        take_profit_1=sizing.take_profit_1,
                        take_profit_2=sizing.take_profit_2,
                        outcome="OPEN",
                        zuperior_fill_price=z_fill,
                        slippage_bps=slip_bps,
                    )

                sig_payload = {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "symbol": symbol,
                    "asset_name": broker.get("asset_name", symbol),
                    "primary_mt5": broker.get("primary_mt5", symbol),
                    "direction": signal.direction,
                    "archetype": signal.archetype,
                    "entry_price": sizing.entry_price,
                    "stop_loss": sizing.stop_loss,
                    "take_profit_1": sizing.take_profit_1,
                    "take_profit_2": sizing.take_profit_2,
                    "quantity": sizing.quantity,
                    "notional_value": sizing.notional_value,
                    "dollar_risk": sizing.dollar_risk,
                    "risk_reward_ratio": sizing.risk_reward_ratio,
                    "confluences": signal.confluences,
                    "order_status": f"FILLED_{settings.execution_env.value}",
                    "environment": settings.execution_env.value,
                }
                self.recent_signals.appendleft(sig_payload)
                self.schedule_broadcast({"type": "signal", "data": sig_payload})
            else:
                logger.warning(f"[{symbol}] Signal throttled: {sizing.rejection_reason}")
                snapshot["reason"] = f"Throttled: {sizing.rejection_reason}"

        self.market_snapshots[symbol] = snapshot
        self.schedule_broadcast({"type": "market", "data": snapshot})
        return snapshot

    def _evaluate_all_snapshots(self) -> List[Dict[str, Any]]:
        results = []
        for sym in self.active_symbols:
            df = self.stream_manager.klines_buffer.get(sym)
            if df is not None and len(df) >= 50:
                results.append(self._evaluate_symbol(sym, df, execute=True))
            else:
                broker = SYMBOL_BROKER_MAP.get(sym, {})
                snap = {
                    "symbol": sym,
                    "asset_name": broker.get("asset_name", sym),
                    "primary_mt5": broker.get("primary_mt5", sym),
                    "price": self.stream_manager.latest_prices.get(sym, 0.0),
                    "spread_bps": 0.0,
                    "funding_bps": 0.0,
                    "regime": "OFFLINE_OR_BUFFERING",
                    "is_tradeable": False,
                    "adx": 0.0,
                    "ema50": 0.0,
                    "ema200": 0.0,
                    "reason": "Waiting for live market feed / historical bars",
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "signal_fired": False,
                }
                self.market_snapshots[sym] = snap
                results.append(snap)
        return results

    async def run_manual_scan(self) -> List[Dict[str, Any]]:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self.stream_manager.warm_up_history, 300)
        return await loop.run_in_executor(None, self._evaluate_all_snapshots)

    def get_markets(self) -> List[Dict[str, Any]]:
        out = []
        for sym in self.active_symbols:
            if sym in self.market_snapshots:
                snap = dict(self.market_snapshots[sym])
                if sym in self.stream_manager.latest_prices:
                    snap["price"] = round(self.stream_manager.latest_prices[sym], 2)
                out.append(snap)
            else:
                broker = SYMBOL_BROKER_MAP.get(sym, {})
                out.append({
                    "symbol": sym,
                    "asset_name": broker.get("asset_name", sym),
                    "primary_mt5": broker.get("primary_mt5", sym),
                    "price": round(self.stream_manager.latest_prices.get(sym, 0.0), 2),
                    "spread_bps": 0.0,
                    "funding_bps": 0.0,
                    "regime": "IDLE",
                    "is_tradeable": False,
                    "adx": 0.0,
                    "ema50": 0.0,
                    "ema200": 0.0,
                    "reason": "Engine idle — click Start Bot or Scan Now",
                    "updated_at": None,
                    "signal_fired": False,
                })
        return out

    def get_signals(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Reads persisted trade signals from SQLite trades.db and enriches with Zuperior MT5 metadata."""
        rows: List[Dict[str, Any]] = []
        db_path = settings.db_path
        if os.path.exists(db_path):
            try:
                conn = sqlite3.connect(db_path)
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute(
                    """
                    SELECT id, timestamp, symbol, direction, entry_price, stop_loss,
                           take_profit_1, take_profit_2, quantity, notional_value,
                           dollar_risk, client_order_id, order_status, environment
                    FROM trades
                    WHERE symbol != 'SOLUSDT'
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                )
                for r in cur.fetchall():
                    sym = r["symbol"]
                    broker = SYMBOL_BROKER_MAP.get(sym, {})
                    risk_dist = abs(r["entry_price"] - r["stop_loss"])
                    reward_dist = abs(r["take_profit_1"] - r["entry_price"])
                    rr = round(reward_dist / risk_dist, 2) if risk_dist > 0 else 2.5
                    rows.append({
                        "id": r["id"],
                        "timestamp": r["timestamp"],
                        "symbol": sym,
                        "asset_name": broker.get("asset_name", sym),
                        "primary_mt5": broker.get("primary_mt5", sym),
                        "mt5_symbols": broker.get("mt5_symbols", [sym]),
                        "direction": r["direction"],
                        "entry_price": r["entry_price"],
                        "stop_loss": r["stop_loss"],
                        "take_profit_1": r["take_profit_1"],
                        "take_profit_2": r["take_profit_2"],
                        "quantity": r["quantity"],
                        "notional_value": r["notional_value"],
                        "dollar_risk": r["dollar_risk"],
                        "risk_reward_ratio": rr,
                        "client_order_id": r["client_order_id"],
                        "order_status": r["order_status"],
                        "environment": r["environment"],
                    })
                conn.close()
            except Exception as e:
                logger.error(f"Error reading signals from SQLite: {e}")
        return rows

    async def run_backtest(self, symbol: str, days: int = 14) -> Dict[str, Any]:
        if symbol not in SYMBOL_REGISTRY:
            raise ValueError(f"Unsupported symbol: {symbol}")

        loop = asyncio.get_running_loop()

        def _exec():
            validator = EventDrivenBacktester()
            df = self.stream_manager.fetch_historical_bars(symbol, days=days)
            if df is None or len(df) < 50:
                from main import BinanceQuantitativeEngine
                tmp_engine = BinanceQuantitativeEngine()
                df = tmp_engine._generate_backtest_dataset(symbol, days=days)
            report = validator.run(symbol, df, initial_equity=self.account_equity)
            return {
                "symbol": report.symbol,
                "timeframe": report.timeframe,
                "days": days,
                "initial_equity": self.account_equity,
                "total_trades": report.total_trades,
                "winning_trades": report.winning_trades,
                "losing_trades": report.losing_trades,
                "win_rate": report.win_rate,
                "profit_factor": report.profit_factor,
                "gross_profit": round(report.gross_profit, 2),
                "gross_loss": round(report.gross_loss, 2),
                "total_fees": round(report.total_fees, 2),
                "total_funding": round(report.total_funding, 2),
                "net_pnl": round(report.net_pnl, 2),
                "ending_equity": round(report.ending_equity, 2),
                "max_drawdown_pct": report.max_drawdown_pct,
                "max_drawdown_usd": round(report.max_drawdown_usd, 2),
                "expectancy_usd": round(report.expectancy_usd, 2),
                "expectancy_r": report.expectancy_r,
                "sharpe_ratio": report.sharpe_ratio,
            }

        return await loop.run_in_executor(None, _exec)

    def send_sample_alert(self) -> Dict[str, Any]:
        """Generates a sample signal sized dynamically to the current configured Account Balance."""
        entry = 60250.0
        sl = 59400.0
        risk_dist = abs(entry - sl)
        tp1 = entry + (settings.tp1_rr_ratio * risk_dist)
        tp2 = entry + (settings.tp2_rr_ratio * risk_dist)

        sig = SignalEvent(
            symbol="BTCUSDT",
            direction="BUY",
            archetype="TREND_PULLBACK",
            entry_price=entry,
            stop_loss=sl,
            take_profit_1=tp1,
            take_profit_2=tp2,
            risk_reward_ratio=settings.tp1_rr_ratio,
            confluences=[
                f"Sized for Account Equity: ${self.account_equity:,.2f} ({settings.risk_percent}% risk)",
                "EMA 21/50 Dynamic Value Pullback + Absorption Wick",
                "Macro H1 50 EMA > 200 EMA alignment",
            ],
            bar_time=datetime.now(timezone.utc),
            metrics={"spread_bps": 1.2, "funding_rate": 0.0001},
        )
        sizing = self.risk_manager.calculate_order_sizing(sig, self.account_equity)
        if not sizing.is_valid:
            return {"success": False, "message": sizing.rejection_reason}

        self.notifier.notify_binance(sig, sizing, equity=self.account_equity)
        return {
            "success": True,
            "message": f"Sample signal dispatched (Qty: {sizing.quantity} BTC, Risk: ${sizing.dollar_risk:.2f} on ${self.account_equity:,.2f} equity)",
        }
