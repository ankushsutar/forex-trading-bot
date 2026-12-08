"""
core/signal_engine.py
---------------------
Zero-repaint quantitative signal generator operating strictly on closed candles.
Evaluates:
1. Volatility Squeeze Breakout (Bollinger / Keltner expansion + volume spike)
2. Liquidity Sweep Reversals (Session high/low sweep + wick rejection + MSS)
Ensures full alignment with RegimeFilter verdicts and multi-timeframe structure.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any
import pandas as pd
import numpy as np

from config.symbols import SymbolConfig, SYMBOL_REGISTRY
from indicators import (
    calculate_bollinger_bands,
    calculate_keltner_channels,
    detect_squeeze,
    calculate_squeeze_momentum,
    calculate_atr,
    calculate_sma,
    calculate_ema,
    get_session_high_low
)
from core.regime_filter import RegimeFilter, MarketRegime, RegimeVerdict


@dataclass
class SignalEvent:
    symbol: str
    direction: str          # "BUY" or "SELL"
    archetype: str          # "SQUEEZE_BREAKOUT" or "LIQUIDITY_SWEEP"
    entry_price: float
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    risk_reward_ratio: float
    confluences: List[str]
    bar_time: datetime
    metrics: Dict[str, Any] = field(default_factory=dict)


class SignalEngine:
    """
    Evaluates closed bars and regime verdicts to generate validated trading signals.
    """

    def __init__(self, regime_filter: Optional[RegimeFilter] = None, cooldown_minutes: int = 30):
        self.regime_filter = regime_filter or RegimeFilter()
        self.cooldown_minutes = cooldown_minutes
        self._last_signal_bar: Dict[str, datetime] = {}

    def _is_in_session(self, symbol: str, bar_time: Any) -> bool:
        """Enforces institutional liquidity windows for Gold while keeping Crypto & Index Futures active."""
        if not hasattr(bar_time, "hour"):
            return True
        mins = bar_time.hour * 60 + bar_time.minute
        if symbol == "PAXGUSDT":
            # Gold: London + NY Overlap (07:00 - 18:00 UTC)
            return (7 * 60) <= mins <= (18 * 60)
        return True

    def _emit_signal(self, sig: SignalEvent) -> SignalEvent:
        """Records signal timestamp for post-signal cooldown before returning."""
        self._last_signal_bar[sig.symbol] = sig.bar_time
        return sig

    def evaluate(
        self,
        symbol: str,
        df_ltf: pd.DataFrame,
        df_htf: Optional[pd.DataFrame] = None,
        spread_bps: float = 0.0,
        funding_rate: float = 0.0,
        mark_price: Optional[float] = None
    ) -> Optional[SignalEvent]:
        """
        Evaluates strictly closed bars.
        df_ltf must contain completed closed candles (latest row is last closed bar).
        """
        if len(df_ltf) < 50:
            return None

        bar_time = df_ltf.index[-1]

        # Post-signal cooldown guard (60m for Gold M15, 30m for M5 assets)
        cooldown_mins = 60 if symbol == "PAXGUSDT" else self.cooldown_minutes
        last_sig_time = self._last_signal_bar.get(symbol)
        if last_sig_time is not None and hasattr(bar_time, "timestamp") and hasattr(last_sig_time, "timestamp"):
            elapsed_sec = bar_time.timestamp() - last_sig_time.timestamp()
            if 0 < elapsed_sec < (cooldown_mins * 60):
                return None

        # Asset-specific institutional session filter
        if not self._is_in_session(symbol, bar_time):
            return None

        # Gold (PAXGUSDT) executes cleaner on M15 than noisy M5: auto-resample 5m -> 15m when sufficient history exists
        eval_df = df_ltf
        if symbol == "PAXGUSDT" and isinstance(df_ltf.index, pd.DatetimeIndex) and len(df_ltf) >= 180:
            # Only evaluate on 15m boundary (5m bar open at minute 10, 25, 40, 55) to avoid partial 15m evaluation
            if hasattr(bar_time, "minute") and (bar_time.minute % 15 != 10):
                return None
            vol_col_raw = 'volume' if 'volume' in df_ltf.columns else 'tick_volume'
            resampled = df_ltf.resample("15min").agg({
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                vol_col_raw: "sum",
            }).dropna()
            if len(resampled) >= 60:
                eval_df = resampled

        # 1. Evaluate Quantitative Market Regime
        verdict = self.regime_filter.classify_regime(
            symbol=symbol,
            df_ltf=eval_df,
            df_htf=df_htf,
            spread_bps=spread_bps,
            funding_rate=funding_rate
        )

        if not verdict.is_tradeable:
            return None

        cfg = SYMBOL_REGISTRY.get(symbol)
        atr_mult = cfg.atr_stop_multiplier if cfg else 1.5

        # 2. Extract Indicator Matrices on Closed Bars
        atr_series = calculate_atr(eval_df, period=14)
        latest_atr = float(atr_series.iloc[-1])

        # Dual Moving Average Ribbon for Dynamic Value & Trend Alignment
        ema9_s = calculate_ema(eval_df['close'], 9)
        ema21_s = calculate_ema(eval_df['close'], 21)
        ema50_s = calculate_ema(eval_df['close'], 50)
        ema200_s = calculate_ema(eval_df['close'], 200)

        curr_ema9 = float(ema9_s.iloc[-1])
        curr_ema21 = float(ema21_s.iloc[-1])
        curr_ema50 = float(ema50_s.iloc[-1])
        curr_ema200 = float(ema200_s.iloc[-1])

        # Squeeze Momentum Oscillators
        bb_df = calculate_bollinger_bands(eval_df['close'], 20, 2.0)
        kc_df = calculate_keltner_channels(eval_df, 20, 1.5, 14)
        squeeze_series = detect_squeeze(eval_df, 20, 2.0, 20, 1.5)
        momentum_series = calculate_squeeze_momentum(eval_df, 20, 20)

        # RSI(14) for overbought/oversold exhaustion filtering
        delta = eval_df['close'].diff()
        gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
        loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
        rs = gain / loss.replace(0, np.nan)
        rsi_series = 100 - (100 / (1 + rs))
        curr_rsi = float(rsi_series.iloc[-1]) if not np.isnan(rsi_series.iloc[-1]) else 50.0

        latest_mom = float(momentum_series.iloc[-1])
        prev_mom = float(momentum_series.iloc[-2])
        upper_bb = float(bb_df['bb_upper'].iloc[-1])
        lower_bb = float(bb_df['bb_lower'].iloc[-1])

        # Current closed bar is index -1
        bar = eval_df.iloc[-1]
        prev_bar = eval_df.iloc[-2]
        close = float(bar['close'])
        open_p = float(bar['open'])
        high = float(bar['high'])
        low = float(bar['low'])
        candle_range = max(high - low, 0.0001)

        # Volume Profile
        vol_col = 'volume' if 'volume' in eval_df.columns else 'tick_volume'
        vol_sma = calculate_sma(eval_df[vol_col].astype(float), 20)
        curr_vol = float(bar[vol_col])
        avg_vol = float(vol_sma.iloc[-1]) if not np.isnan(vol_sma.iloc[-1]) else curr_vol
        vol_ratio = curr_vol / avg_vol if avg_vol > 0 else 1.0

        # Multi-Hour Swing Liquidity Extremes (60-bar M5 ~5h for Crypto, 24-bar M15 ~6h for Gold)
        sweep_bars = 24 if symbol == "PAXGUSDT" else 60
        lookback = min(len(eval_df) - 2, sweep_bars)
        swing_high = float(eval_df['high'].iloc[-lookback-1:-1].max())
        swing_low = float(eval_df['low'].iloc[-lookback-1:-1].min())

        # Current closed bar metrics
        lower_wick = min(open_p, close) - low
        upper_wick = high - max(open_p, close)
        lower_wick_ratio = lower_wick / candle_range
        upper_wick_ratio = upper_wick / candle_range

        # Asset-calibrated minimum structural stop distance (>= 2.2 ATR and asset-specific % floor)
        # Prevents both M5 noise stop-outs and unreachable multi-day TP1 targets on Gold/Nasdaq
        min_pct_map = {
            "BTCUSDT": 0.0040,
            "ETHUSDT": 0.0040,
            "PAXGUSDT": 0.0022,
            "USTEC": 0.0022,
        }
        min_stop_pct = min_pct_map.get(symbol, 0.0040)
        min_stop_dist = max(2.2 * latest_atr, close * min_stop_pct)
        tp1_mult = 1.8 if symbol == "PAXGUSDT" else 2.5
        tp2_mult = 3.0 if symbol == "PAXGUSDT" else 4.0

        # ---------------------------------------------------------------------
        # STRATEGY 1: INSTITUTIONAL SWING LIQUIDITY SWEEP (Crypto & Gold M15)
        # ---------------------------------------------------------------------
        # Never catch a falling knife: block BUY sweeps during active bearish cascades
        # (EMA9 < EMA21 < EMA50 and negative momentum) and block SELL sweeps during bullish cascades.
        if symbol in ("BTCUSDT", "ETHUSDT", "PAXGUSDT"):
            in_bear_cascade = (curr_ema9 < curr_ema21 < curr_ema50) and (latest_mom < 0)
            in_bull_cascade = (curr_ema9 > curr_ema21 > curr_ema50) and (latest_mom > 0)

            swept_low = (low < swing_low) and (close > swing_low)
            rejection_bull = (
                (lower_wick_ratio >= 0.35)
                and (close > open_p)
                and (curr_rsi <= 48.0)
                and (not in_bear_cascade)
            )

            if "BUY" in verdict.allowed_directions and swept_low and rejection_bull:
                sl = min(low - (0.5 * latest_atr), close - min_stop_dist)
                risk_dist = abs(close - sl)
                if risk_dist >= min_stop_dist * 0.95:
                    tp1 = close + (tp1_mult * risk_dist)
                    tp2 = max(swing_high, close + (tp2_mult * risk_dist))
                    confluences = [
                        f"Liquidity swept below {lookback}-bar low (${swing_low:,.2f})",
                        f"Institutional absorption wick ({lower_wick_ratio:.1%}) + bullish reclaim",
                        f"RSI exhaustion filter passed ({curr_rsi:.1f} <= 48) | No bear cascade",
                        f"Spread healthy ({spread_bps:.1f} bps <= {cfg.max_spread_bps if cfg else 8.0} bps)"
                    ]
                    return self._emit_signal(SignalEvent(
                        symbol=symbol,
                        direction="BUY",
                        archetype="LIQUIDITY_SWEEP",
                        entry_price=close,
                        stop_loss=sl,
                        take_profit_1=tp1,
                        take_profit_2=tp2,
                        risk_reward_ratio=tp1_mult,
                        confluences=confluences,
                        bar_time=bar_time,
                        metrics={
                            "swept_level": swing_low,
                            "wick_ratio": lower_wick_ratio,
                            "rsi": round(curr_rsi, 2),
                            "regime": verdict.regime.value,
                            "spread_bps": spread_bps,
                            "funding_rate": funding_rate
                        }
                    ))

            swept_high = (high > swing_high) and (close < swing_high)
            rejection_bear = (
                (upper_wick_ratio >= 0.35)
                and (close < open_p)
                and (curr_rsi >= 52.0)
                and (not in_bull_cascade)
            )

            if "SELL" in verdict.allowed_directions and swept_high and rejection_bear:
                sl = max(high + (0.5 * latest_atr), close + min_stop_dist)
                risk_dist = abs(close - sl)
                if risk_dist >= min_stop_dist * 0.95:
                    tp1 = close - (tp1_mult * risk_dist)
                    tp2 = min(swing_low, close - (tp2_mult * risk_dist))
                    confluences = [
                        f"Liquidity swept above {lookback}-bar high (${swing_high:,.2f})",
                        f"Institutional exhaustion wick ({upper_wick_ratio:.1%}) + bearish reclaim",
                        f"RSI exhaustion filter passed ({curr_rsi:.1f} >= 52)",
                        f"Spread healthy ({spread_bps:.1f} bps)"
                    ]
                    return self._emit_signal(SignalEvent(
                        symbol=symbol,
                        direction="SELL",
                        archetype="LIQUIDITY_SWEEP",
                        entry_price=close,
                        stop_loss=sl,
                        take_profit_1=tp1,
                        take_profit_2=tp2,
                        risk_reward_ratio=tp1_mult,
                        confluences=confluences,
                        bar_time=bar_time,
                        metrics={
                            "swept_level": swing_high,
                            "wick_ratio": upper_wick_ratio,
                            "rsi": round(curr_rsi, 2),
                            "regime": verdict.regime.value,
                            "spread_bps": spread_bps,
                            "funding_rate": funding_rate
                        }
                    ))

        # ---------------------------------------------------------------------
        # STRATEGY 2: INSTITUTIONAL TREND PULLBACK & VALUE RETEST
        # ---------------------------------------------------------------------
        adx_val = float(verdict.metrics.get("adx", 0.0))
        min_adx = 20.0 if symbol == "PAXGUSDT" else 25.0
        min_vol = 0.0 if symbol == "PAXGUSDT" else 1.15
        if verdict.regime in (MarketRegime.TRENDING_BULL, MarketRegime.TRENDING_BEAR) and adx_val >= min_adx and vol_ratio >= min_vol:
            recent_low_3 = float(eval_df['low'].iloc[-3:].min())
            recent_high_3 = float(eval_df['high'].iloc[-3:].max())
            prev_high = float(prev_bar['high'])
            prev_low = float(prev_bar['low'])

            # Bullish Pullback to Value Zone + Confirmed Break Above Prior Bar High
            if "BUY" in verdict.allowed_directions:
                is_bull_ribbon = (curr_ema9 > curr_ema21) and (curr_ema21 > curr_ema50)
                tested_value = recent_low_3 <= curr_ema21 * 1.001
                bull_reclaim = (close > open_p) and (close > prev_high) and (close > curr_ema21)
                healthy_rsi = 48.0 <= curr_rsi <= 65.0
                mom_rising = (latest_mom > 0) and (latest_mom > prev_mom)

                if is_bull_ribbon and tested_value and bull_reclaim and healthy_rsi and mom_rising:
                    sl = min(recent_low_3 - (0.5 * latest_atr), close - min_stop_dist)
                    risk_dist = abs(close - sl)
                    if risk_dist >= min_stop_dist * 0.95:
                        tp1 = close + (tp1_mult * risk_dist)
                        tp2 = close + (tp2_mult * risk_dist)
                        confluences = [
                            "EMA 9 > 21 > 50 institutional bullish ribbon aligned",
                            "Pullback into EMA 21 value zone + break above prior bar high",
                            f"Momentum expanding ({latest_mom:+.2f}) | RSI healthy ({curr_rsi:.1f})",
                            f"Macro Trend: {verdict.regime.value} (ADX: {verdict.metrics.get('adx')})"
                        ]
                        return self._emit_signal(SignalEvent(
                            symbol=symbol,
                            direction="BUY",
                            archetype="TREND_PULLBACK",
                            entry_price=close,
                            stop_loss=sl,
                            take_profit_1=tp1,
                            take_profit_2=tp2,
                            risk_reward_ratio=tp1_mult,
                            confluences=confluences,
                            bar_time=bar_time,
                            metrics={
                                "ema21": curr_ema21,
                                "ema50": curr_ema50,
                                "rsi": round(curr_rsi, 2),
                                "momentum": latest_mom,
                                "regime": verdict.regime.value
                            }
                        ))

            # Bearish Pullback to Value Zone + Confirmed Break Below Prior Bar Low
            if "SELL" in verdict.allowed_directions:
                is_bear_ribbon = (curr_ema9 < curr_ema21) and (curr_ema21 < curr_ema50)
                tested_value = recent_high_3 >= curr_ema21 * 0.999
                bear_reclaim = (close < open_p) and (close < prev_low) and (close < curr_ema21)
                healthy_rsi = 35.0 <= curr_rsi <= 52.0
                mom_falling = (latest_mom < 0) and (latest_mom < prev_mom)

                if is_bear_ribbon and tested_value and bear_reclaim and healthy_rsi and mom_falling:
                    sl = max(recent_high_3 + (0.5 * latest_atr), close + min_stop_dist)
                    risk_dist = abs(close - sl)
                    if risk_dist >= min_stop_dist * 0.95:
                        tp1 = close - (tp1_mult * risk_dist)
                        tp2 = close - (tp2_mult * risk_dist)
                        confluences = [
                            "EMA 9 < 21 < 50 institutional bearish ribbon aligned",
                            "Pullback into EMA 21 resistance + break below prior bar low",
                            f"Negative momentum expanding ({latest_mom:+.2f}) | RSI healthy ({curr_rsi:.1f})",
                            f"Macro Trend: {verdict.regime.value} (ADX: {verdict.metrics.get('adx')})"
                        ]
                        return self._emit_signal(SignalEvent(
                            symbol=symbol,
                            direction="SELL",
                            archetype="TREND_PULLBACK",
                            entry_price=close,
                            stop_loss=sl,
                            take_profit_1=tp1,
                            take_profit_2=tp2,
                            risk_reward_ratio=tp1_mult,
                            confluences=confluences,
                            bar_time=bar_time,
                            metrics={
                                "ema21": curr_ema21,
                                "ema50": curr_ema50,
                                "rsi": round(curr_rsi, 2),
                                "momentum": latest_mom,
                                "regime": verdict.regime.value
                            }
                        ))

        # ---------------------------------------------------------------------
        # STRATEGY 3: ASIAN RANGE BREAKOUT (Gold London/NY Opening Range)
        # ---------------------------------------------------------------------
        if (
            symbol == "PAXGUSDT"
            and isinstance(eval_df.index, pd.DatetimeIndex)
            and hasattr(bar_time, "hour")
            and (7 <= bar_time.hour <= 15)
            and adx_val >= 18.0
        ):
            asian_bars = eval_df[
                (eval_df.index.date == bar_time.date())
                & (eval_df.index.hour >= 0)
                & (eval_df.index.hour < 7)
            ]
            if len(asian_bars) >= 4:
                asian_high = float(asian_bars['high'].max())
                asian_low = float(asian_bars['low'].min())
                prev_close = float(prev_bar['close'])

                if "BUY" in verdict.allowed_directions and prev_close <= asian_high and close > asian_high and curr_rsi <= 68.0:
                    sl = min(close - min_stop_dist, asian_high - (0.5 * latest_atr))
                    risk_dist = abs(close - sl)
                    if risk_dist >= min_stop_dist * 0.95:
                        tp1 = close + (tp1_mult * risk_dist)
                        tp2 = close + (tp2_mult * risk_dist)
                        return self._emit_signal(SignalEvent(
                            symbol=symbol,
                            direction="BUY",
                            archetype="ASIAN_RANGE_BREAKOUT",
                            entry_price=close,
                            stop_loss=sl,
                            take_profit_1=tp1,
                            take_profit_2=tp2,
                            risk_reward_ratio=tp1_mult,
                            confluences=[
                                f"Confirmed M15 breakout above Asian High (${asian_high:,.2f})",
                                f"London/NY momentum active (ADX: {adx_val:.1f} >= 18) | RSI {curr_rsi:.1f}",
                                f"Macro Regime: {verdict.regime.value}"
                            ],
                            bar_time=bar_time,
                            metrics={
                                "asian_high": asian_high,
                                "asian_low": asian_low,
                                "rsi": round(curr_rsi, 2),
                                "adx": round(adx_val, 2),
                                "regime": verdict.regime.value
                            }
                        ))

                if "SELL" in verdict.allowed_directions and prev_close >= asian_low and close < asian_low and curr_rsi >= 32.0:
                    sl = max(close + min_stop_dist, asian_low + (0.5 * latest_atr))
                    risk_dist = abs(close - sl)
                    if risk_dist >= min_stop_dist * 0.95:
                        tp1 = close - (tp1_mult * risk_dist)
                        tp2 = close - (tp2_mult * risk_dist)
                        return self._emit_signal(SignalEvent(
                            symbol=symbol,
                            direction="SELL",
                            archetype="ASIAN_RANGE_BREAKOUT",
                            entry_price=close,
                            stop_loss=sl,
                            take_profit_1=tp1,
                            take_profit_2=tp2,
                            risk_reward_ratio=tp1_mult,
                            confluences=[
                                f"Confirmed M15 breakdown below Asian Low (${asian_low:,.2f})",
                                f"London/NY momentum active (ADX: {adx_val:.1f} >= 18) | RSI {curr_rsi:.1f}",
                                f"Macro Regime: {verdict.regime.value}"
                            ],
                            bar_time=bar_time,
                            metrics={
                                "asian_high": asian_high,
                                "asian_low": asian_low,
                                "rsi": round(curr_rsi, 2),
                                "adx": round(adx_val, 2),
                                "regime": verdict.regime.value
                            }
                        ))

        return None
