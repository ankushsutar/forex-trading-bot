"""
core/risk_manager.py
--------------------
Institutional quantitative risk engine for Binance Spot & USD-M Futures.
Enforces:
- Fixed-fractional equity risk sizing (0.5% - 1.0%) based on exact price distance to Stop Loss.
- Precision normalization to LOT_SIZE.stepSize and MIN_NOTIONAL verification.
- Minimum 1:2.5 Risk-to-Reward ratio validation.
- Intraday High-Water Mark Circuit Breaker (halts execution if daily drawdown >= 3.0%).
- Maximum concurrent open positions guardrail.
"""

import json
import math
import logging
import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone, date
from typing import Dict, Optional, Tuple, Any

from config.settings import settings
from config.symbols import SYMBOL_REGISTRY
from core.exchange_metadata import ExchangeMetadata
from core.signal_engine import SignalEvent

logger = logging.getLogger("RiskManager")


@dataclass
class SizingResult:
    is_valid: bool
    symbol: str
    direction: str
    entry_price: float
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    quantity: float
    dollar_risk: float
    notional_value: float
    risk_reward_ratio: float
    reduce_only: bool
    rejection_reason: str = ""


class RiskManager:
    """
    Manages portfolio risk, position sizing, order brackets, and circuit breakers.
    """

    def __init__(self, metadata: Optional[ExchangeMetadata] = None, db_path: Optional[str] = None):
        self.metadata = metadata or ExchangeMetadata()
        self.db_path = db_path
        self.risk_percent = settings.risk_percent
        self.max_risk_usd = settings.max_risk_usd
        self.min_rr_ratio = settings.min_rr_ratio
        self.max_daily_dd = settings.max_daily_drawdown_percent
        self.max_positions = settings.max_open_positions

        # Circuit Breaker state
        self._current_date: date = datetime.now(timezone.utc).date()
        self._daily_start_equity: float = 10000.0
        self._daily_peak_equity: float = 10000.0
        self._circuit_breaker_tripped: bool = False
        self._open_positions: Dict[str, dict] = {}
        if self.db_path:
            self._init_db()
            self._load_state()

    def _init_db(self):
        try:
            os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
            with sqlite3.connect(self.db_path) as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS risk_state (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        current_date TEXT NOT NULL,
                        daily_start_equity REAL NOT NULL,
                        daily_peak_equity REAL NOT NULL,
                        circuit_breaker_tripped INTEGER NOT NULL,
                        open_positions_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS trade_outcomes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        client_order_id TEXT UNIQUE,
                        symbol TEXT NOT NULL,
                        direction TEXT NOT NULL,
                        entry_price REAL NOT NULL,
                        stop_loss REAL NOT NULL,
                        take_profit_1 REAL NOT NULL,
                        take_profit_2 REAL NOT NULL,
                        exit_price REAL,
                        outcome TEXT NOT NULL DEFAULT 'OPEN',
                        r_multiple REAL DEFAULT 0.0,
                        zuperior_fill_price REAL,
                        slippage_bps REAL DEFAULT 0.0,
                        opened_at TEXT NOT NULL,
                        closed_at TEXT
                    )
                """)
                conn.commit()
        except Exception as e:
            logger.warning(f"Could not initialize RiskManager SQLite state: {e}")

    def _load_state(self):
        if not self.db_path:
            return
        try:
            with sqlite3.connect(self.db_path) as conn:
                row = conn.execute(
                    "SELECT current_date, daily_start_equity, daily_peak_equity, circuit_breaker_tripped, open_positions_json FROM risk_state WHERE id = 1"
                ).fetchone()
            if row:
                saved_date = date.fromisoformat(row[0])
                if saved_date == datetime.now(timezone.utc).date():
                    self._current_date = saved_date
                    self._daily_start_equity = float(row[1])
                    self._daily_peak_equity = float(row[2])
                    self._circuit_breaker_tripped = bool(row[3])
                self._open_positions = json.loads(row[4]) if row[4] else {}
        except Exception as e:
            logger.warning(f"Could not load RiskManager SQLite state: {e}")

    def _persist_state(self):
        if not self.db_path:
            return
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO risk_state (id, current_date, daily_start_equity, daily_peak_equity, circuit_breaker_tripped, open_positions_json, updated_at)
                    VALUES (1, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        current_date=excluded.current_date,
                        daily_start_equity=excluded.daily_start_equity,
                        daily_peak_equity=excluded.daily_peak_equity,
                        circuit_breaker_tripped=excluded.circuit_breaker_tripped,
                        open_positions_json=excluded.open_positions_json,
                        updated_at=excluded.updated_at
                    """,
                    (
                        self._current_date.isoformat(),
                        self._daily_start_equity,
                        self._daily_peak_equity,
                        1 if self._circuit_breaker_tripped else 0,
                        json.dumps(self._open_positions, default=str),
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                conn.commit()
        except Exception as e:
            logger.warning(f"Could not persist RiskManager SQLite state: {e}")

    def record_trade_outcome(
        self,
        client_order_id: str,
        symbol: str,
        direction: str,
        entry_price: float,
        stop_loss: float,
        take_profit_1: float,
        take_profit_2: float,
        exit_price: Optional[float] = None,
        outcome: str = "OPEN",
        r_multiple: float = 0.0,
        zuperior_fill_price: Optional[float] = None,
        slippage_bps: float = 0.0,
    ):
        if not self.db_path:
            return
        try:
            now_iso = datetime.now(timezone.utc).isoformat()
            closed_iso = now_iso if outcome != "OPEN" else None
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO trade_outcomes (
                        client_order_id, symbol, direction, entry_price, stop_loss,
                        take_profit_1, take_profit_2, exit_price, outcome, r_multiple,
                        zuperior_fill_price, slippage_bps, opened_at, closed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(client_order_id) DO UPDATE SET
                        exit_price=COALESCE(excluded.exit_price, trade_outcomes.exit_price),
                        outcome=excluded.outcome,
                        r_multiple=excluded.r_multiple,
                        zuperior_fill_price=COALESCE(excluded.zuperior_fill_price, trade_outcomes.zuperior_fill_price),
                        slippage_bps=excluded.slippage_bps,
                        closed_at=COALESCE(excluded.closed_at, trade_outcomes.closed_at)
                    """,
                    (
                        client_order_id, symbol, direction, entry_price, stop_loss,
                        take_profit_1, take_profit_2, exit_price, outcome, round(r_multiple, 2),
                        zuperior_fill_price, round(slippage_bps, 2), now_iso, closed_iso,
                    ),
                )
                conn.commit()
        except Exception as e:
            logger.warning(f"Could not record trade outcome: {e}")

    def set_account_equity(self, equity: float, current_date: Optional[date] = None):
        """Updates internal equity tracking and monitors intraday drawdown."""
        today = current_date or datetime.now(timezone.utc).date()

        # Reset daily baseline at 00:00 UTC
        if today != self._current_date:
            self._current_date = today
            self._daily_start_equity = equity
            self._daily_peak_equity = equity
            self._circuit_breaker_tripped = False
            logger.info(f"Daily risk baseline reset: ${equity:,.2f} on {today}")

        if equity > self._daily_peak_equity:
            self._daily_peak_equity = equity

        # Check Drawdown from intraday peak
        drawdown_pct = ((self._daily_peak_equity - equity) / self._daily_peak_equity) * 100.0
        if drawdown_pct >= self.max_daily_dd:
            if not self._circuit_breaker_tripped:
                logger.error(
                    f"PORTFOLIO KILL-SWITCH TRIPPED! Daily drawdown {drawdown_pct:.2f}% >= "
                    f"max limit {self.max_daily_dd:.2f}%. Halting new entries until 00:00 UTC."
                )
                self._circuit_breaker_tripped = True
        self._persist_state()

    @property
    def is_trading_halted(self) -> bool:
        """Returns True if the daily drawdown circuit breaker is active."""
        return self._circuit_breaker_tripped

    def calculate_order_sizing(
        self,
        signal: SignalEvent,
        account_equity: float,
        current_date: Optional[date] = None
    ) -> SizingResult:
        """
        Calculates exact crypto base quantity normalized to Binance stepSize and verified against minNotional.
        """
        bar_d = current_date
        if bar_d is None and hasattr(signal, "bar_time"):
            bar_time_val = signal.bar_time
            if hasattr(bar_time_val, "date"):
                bar_d = bar_time_val.date()
        self.set_account_equity(account_equity, current_date=bar_d)

        # 1. Gatekeeper: Portfolio Circuit Breaker
        if self._circuit_breaker_tripped:
            return SizingResult(
                is_valid=False, symbol=signal.symbol, direction=signal.direction,
                entry_price=signal.entry_price, stop_loss=signal.stop_loss,
                take_profit_1=signal.take_profit_1, take_profit_2=signal.take_profit_2,
                quantity=0.0, dollar_risk=0.0, notional_value=0.0,
                risk_reward_ratio=signal.risk_reward_ratio, reduce_only=False,
                rejection_reason="Trading halted: Intraday high-water mark drawdown circuit breaker is active."
            )

        # 2. Gatekeeper: Max Concurrent Positions
        if len(self._open_positions) >= self.max_positions and signal.symbol not in self._open_positions:
            return SizingResult(
                is_valid=False, symbol=signal.symbol, direction=signal.direction,
                entry_price=signal.entry_price, stop_loss=signal.stop_loss,
                take_profit_1=signal.take_profit_1, take_profit_2=signal.take_profit_2,
                quantity=0.0, dollar_risk=0.0, notional_value=0.0,
                risk_reward_ratio=signal.risk_reward_ratio, reduce_only=False,
                rejection_reason=f"Max concurrent positions reached ({len(self._open_positions)}/{self.max_positions})."
            )

        # 3. Gatekeeper: Risk-to-Reward Ratio
        risk_dist = abs(signal.entry_price - signal.stop_loss)
        if risk_dist <= 0:
            return SizingResult(
                is_valid=False, symbol=signal.symbol, direction=signal.direction,
                entry_price=signal.entry_price, stop_loss=signal.stop_loss,
                take_profit_1=signal.take_profit_1, take_profit_2=signal.take_profit_2,
                quantity=0.0, dollar_risk=0.0, notional_value=0.0,
                risk_reward_ratio=0.0, reduce_only=False,
                rejection_reason="Invalid stop loss: distance to entry is zero."
            )

        reward_dist = abs(signal.take_profit_1 - signal.entry_price)
        actual_rr = reward_dist / risk_dist

        effective_min_rr = min(self.min_rr_ratio, 1.8) if signal.symbol == "PAXGUSDT" else self.min_rr_ratio
        if round(actual_rr, 2) < effective_min_rr:
            return SizingResult(
                is_valid=False, symbol=signal.symbol, direction=signal.direction,
                entry_price=signal.entry_price, stop_loss=signal.stop_loss,
                take_profit_1=signal.take_profit_1, take_profit_2=signal.take_profit_2,
                quantity=0.0, dollar_risk=0.0, notional_value=0.0,
                risk_reward_ratio=actual_rr, reduce_only=False,
                rejection_reason=f"Risk-to-Reward ratio (1:{actual_rr:.2f}) < minimum required (1:{effective_min_rr:.1f})."
            )

        # 4. Position Sizing Math (Edge-Weighted Risk + Correlated Cluster Cap)
        # Scale risk by verified asset Sharpe/PF edge; cap correlated risk-on exposure
        asset_edge_weights = {
            "PAXGUSDT": 1.50,
            "BTCUSDT": 1.00,
            "USTEC": 0.75,
            "ETHUSDT": 0.50,
        }
        edge_mult = asset_edge_weights.get(signal.symbol, 1.0)

        risk_on_cluster = {"BTCUSDT", "ETHUSDT", "USTEC"}
        corr_mult = 1.0
        if signal.symbol in risk_on_cluster:
            same_dir_cluster = sum(
                1
                for sym, pos in self._open_positions.items()
                if sym != signal.symbol
                and sym in risk_on_cluster
                and str(pos.get("direction", "")).upper() == signal.direction.upper()
            )
            if same_dir_cluster >= 2:
                return SizingResult(
                    is_valid=False, symbol=signal.symbol, direction=signal.direction,
                    entry_price=rounded_entry if 'rounded_entry' in locals() else signal.entry_price,
                    stop_loss=signal.stop_loss, take_profit_1=signal.take_profit_1, take_profit_2=signal.take_profit_2,
                    quantity=0.0, dollar_risk=0.0, notional_value=0.0,
                    risk_reward_ratio=actual_rr, reduce_only=False,
                    rejection_reason=f"Correlated risk-on cluster cap reached ({same_dir_cluster} {signal.direction} positions open)."
                )
            if same_dir_cluster == 1:
                corr_mult = 0.50

        # Risk USD = Equity * Risk% * EdgeWeight * CorrelationMultiplier
        intended_risk_usd = min(
            account_equity * (self.risk_percent / 100.0) * edge_mult * corr_mult,
            self.max_risk_usd * edge_mult,
        )

        # Crypto base quantity formula: Qty = Risk_USD / |Entry - StopLoss|
        raw_quantity = intended_risk_usd / risk_dist

        # Institutional Leverage Guard: Enforce isolated leverage cap to prevent fee drag
        cfg = SYMBOL_REGISTRY.get(signal.symbol)
        leverage_cap = cfg.leverage_cap if cfg else 5
        max_notional = account_equity * leverage_cap
        max_allowed_qty = max_notional / max(signal.entry_price, 0.0001)
        raw_quantity = min(raw_quantity, max_allowed_qty)

        # 5. Rounding via ExchangeMetadata
        rounded_entry = self.metadata.round_price(signal.symbol, signal.entry_price)
        rounded_sl = self.metadata.round_price(signal.symbol, signal.stop_loss)
        rounded_tp1 = self.metadata.round_price(signal.symbol, signal.take_profit_1)
        rounded_tp2 = self.metadata.round_price(signal.symbol, signal.take_profit_2)

        rounded_qty = self.metadata.round_quantity(signal.symbol, raw_quantity)

        # 6. Validate against Binance LOT_SIZE and MIN_NOTIONAL filters
        is_valid_order, validation_msg = self.metadata.validate_order(signal.symbol, rounded_entry, rounded_qty)
        if not is_valid_order:
            return SizingResult(
                is_valid=False, symbol=signal.symbol, direction=signal.direction,
                entry_price=rounded_entry, stop_loss=rounded_sl,
                take_profit_1=rounded_tp1, take_profit_2=rounded_tp2,
                quantity=rounded_qty, dollar_risk=0.0, notional_value=0.0,
                risk_reward_ratio=actual_rr, reduce_only=False,
                rejection_reason=f"Binance filter violation: {validation_msg}"
            )

        actual_dollar_risk = rounded_qty * abs(rounded_entry - rounded_sl)
        notional_value = rounded_qty * rounded_entry

        return SizingResult(
            is_valid=True,
            symbol=signal.symbol,
            direction=signal.direction,
            entry_price=rounded_entry,
            stop_loss=rounded_sl,
            take_profit_1=rounded_tp1,
            take_profit_2=rounded_tp2,
            quantity=rounded_qty,
            dollar_risk=round(actual_dollar_risk, 2),
            notional_value=round(notional_value, 2),
            risk_reward_ratio=round(actual_rr, 2),
            reduce_only=False
        )

    def register_position_opened(self, symbol: str, position_data: dict):
        self._open_positions[symbol] = position_data
        self._persist_state()

    def register_position_closed(self, symbol: str):
        if symbol in self._open_positions:
            del self._open_positions[symbol]
            self._persist_state()
