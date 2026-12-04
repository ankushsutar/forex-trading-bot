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
from datetime import datetime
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

    def __init__(self, regime_filter: Optional[RegimeFilter] = None):
        self.regime_filter = regime_filter or RegimeFilter()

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

        # 1. Evaluate Quantitative Market Regime
        verdict = self.regime_filter.classify_regime(
            symbol=symbol,
            df_ltf=df_ltf,
            df_htf=df_htf,
            spread_bps=spread_bps,
            funding_rate=funding_rate
        )

        if not verdict.is_tradeable:
            return None

        cfg = SYMBOL_REGISTRY.get(symbol)
        atr_mult = cfg.atr_stop_multiplier if cfg else 1.5

        # 2. Extract Indicator Matrices on Closed Bars
        atr_series = calculate_atr(df_ltf, period=14)
        latest_atr = float(atr_series.iloc[-1])

        # Dual Moving Average Ribbon for Dynamic Value & Trend Alignment
        ema9_s = calculate_ema(df_ltf['close'], 9)
        ema21_s = calculate_ema(df_ltf['close'], 21)
        ema50_s = calculate_ema(df_ltf['close'], 50)
        ema200_s = calculate_ema(df_ltf['close'], 200)

        curr_ema9 = float(ema9_s.iloc[-1])
        curr_ema21 = float(ema21_s.iloc[-1])
        curr_ema50 = float(ema50_s.iloc[-1])
        curr_ema200 = float(ema200_s.iloc[-1])

        # Squeeze Momentum Oscillators
        bb_df = calculate_bollinger_bands(df_ltf['close'], 20, 2.0)
        kc_df = calculate_keltner_channels(df_ltf, 20, 1.5, 14)
        squeeze_series = detect_squeeze(df_ltf, 20, 2.0, 20, 1.5)
        momentum_series = calculate_squeeze_momentum(df_ltf, 20, 20)

        latest_mom = float(momentum_series.iloc[-1])
        prev_mom = float(momentum_series.iloc[-2])
        upper_bb = float(bb_df['bb_upper'].iloc[-1])
        lower_bb = float(bb_df['bb_lower'].iloc[-1])

        # Current closed bar is index -1
        bar = df_ltf.iloc[-1]
        prev_bar = df_ltf.iloc[-2]
        close = float(bar['close'])
        open_p = float(bar['open'])
        high = float(bar['high'])
        low = float(bar['low'])
        bar_time = df_ltf.index[-1]
        candle_range = max(high - low, 0.0001)

        # Volume Profile
        vol_col = 'volume' if 'volume' in df_ltf.columns else 'tick_volume'
        vol_sma = calculate_sma(df_ltf[vol_col].astype(float), 20)
        curr_vol = float(bar[vol_col])
        avg_vol = float(vol_sma.iloc[-1]) if not np.isnan(vol_sma.iloc[-1]) else curr_vol
        vol_ratio = curr_vol / avg_vol if avg_vol > 0 else 1.0

        # Multi-Hour Swing Liquidity Extremes (50-bar lookback ~ 4.2 hours on M5)
        lookback = min(len(df_ltf) - 2, 50)
        swing_high = float(df_ltf['high'].iloc[-lookback-1:-1].max())
        swing_low = float(df_ltf['low'].iloc[-lookback-1:-1].min())

        # Current closed bar metrics
        lower_wick = min(open_p, close) - low
        upper_wick = high - max(open_p, close)
        lower_wick_ratio = lower_wick / candle_range
        upper_wick_ratio = upper_wick / candle_range

        # ---------------------------------------------------------------------
        # STRATEGY 1: INSTITUTIONAL SESSION / SWING LIQUIDITY SWEEP (Reversal)
        # ---------------------------------------------------------------------
        # Bullish Sweep of Lows: Pierced prior swing low, but closed back above with absorption wick
        swept_low = (low < swing_low) and (close > swing_low)
        rejection_bull = (lower_wick_ratio >= 0.28) and (close >= open_p or close >= (low + 0.45 * candle_range))

        if "BUY" in verdict.allowed_directions and swept_low and rejection_bull:
            sl = min(low - (0.35 * latest_atr), close - (atr_mult * latest_atr))
            risk_dist = abs(close - sl)
            if risk_dist >= 0.8 * latest_atr:
                tp1 = close + (2.5 * risk_dist)
                tp2 = max(swing_high, close + (3.5 * risk_dist))
                confluences = [
                    f"Liquidity swept below 50-bar low (${swing_low:,.2f})",
                    f"Institutional absorption wick printed ({lower_wick_ratio:.1%})",
                    f"Reclaim of key structure (Close ${close:,.2f} > Swing Low)",
                    f"Spread healthy ({spread_bps:.1f} bps <= {cfg.max_spread_bps if cfg else 8.0} bps)"
                ]
                return SignalEvent(
                    symbol=symbol,
                    direction="BUY",
                    archetype="LIQUIDITY_SWEEP",
                    entry_price=close,
                    stop_loss=sl,
                    take_profit_1=tp1,
                    take_profit_2=tp2,
                    risk_reward_ratio=2.5,
                    confluences=confluences,
                    bar_time=bar_time,
                    metrics={
                        "swept_level": swing_low,
                        "wick_ratio": lower_wick_ratio,
                        "regime": verdict.regime.value,
                        "spread_bps": spread_bps,
                        "funding_rate": funding_rate
                    }
                )

        # Bearish Sweep of Highs: Pierced prior swing high, but closed back below with rejection wick
        swept_high = (high > swing_high) and (close < swing_high)
        rejection_bear = (upper_wick_ratio >= 0.28) and (close <= open_p or close <= (high - 0.45 * candle_range))

        if "SELL" in verdict.allowed_directions and swept_high and rejection_bear:
            sl = max(high + (0.35 * latest_atr), close + (atr_mult * latest_atr))
            risk_dist = abs(close - sl)
            if risk_dist >= 0.8 * latest_atr:
                tp1 = close - (2.5 * risk_dist)
                tp2 = min(swing_low, close - (3.5 * risk_dist))
                confluences = [
                    f"Liquidity swept above 50-bar high (${swing_high:,.2f})",
                    f"Institutional exhaustion wick printed ({upper_wick_ratio:.1%})",
                    f"Reclaim of key structure (Close ${close:,.2f} < Swing High)",
                    f"Spread healthy ({spread_bps:.1f} bps)"
                ]
                return SignalEvent(
                    symbol=symbol,
                    direction="SELL",
                    archetype="LIQUIDITY_SWEEP",
                    entry_price=close,
                    stop_loss=sl,
                    take_profit_1=tp1,
                    take_profit_2=tp2,
                    risk_reward_ratio=2.5,
                    confluences=confluences,
                    bar_time=bar_time,
                    metrics={
                        "swept_level": swing_high,
                        "wick_ratio": upper_wick_ratio,
                        "regime": verdict.regime.value,
                        "spread_bps": spread_bps,
                        "funding_rate": funding_rate
                    }
                )

        # ---------------------------------------------------------------------
        # STRATEGY 2: INSTITUTIONAL TREND PULLBACK & VALUE RETEST (Continuation)
        # ---------------------------------------------------------------------
        if verdict.regime in (MarketRegime.TRENDING_BULL, MarketRegime.TRENDING_BEAR):
            # Bullish Pullback to Value Zone (EMA21 / EMA50)
            if "BUY" in verdict.allowed_directions:
                is_bull_structure = (curr_ema21 >= curr_ema50 * 0.998) and (close > curr_ema50 * 0.995)
                tested_value = low <= curr_ema21 * 1.002
                buyer_defended = (lower_wick_ratio >= 0.22) and (close >= open_p) and (close >= curr_ema21 * 0.998)
                mom_positive = (latest_mom > 0) or (latest_mom > prev_mom)

                if is_bull_structure and tested_value and buyer_defended and mom_positive:
                    sl = min(low, curr_ema50, close - (atr_mult * latest_atr))
                    risk_dist = abs(close - sl)
                    if risk_dist >= 0.8 * latest_atr:
                        tp1 = close + (2.5 * risk_dist)
                        tp2 = close + (4.0 * risk_dist)
                        confluences = [
                            f"Trend Pullback test of dynamic EMA 21/50 value zone",
                            f"Buyer absorption wick printed ({lower_wick_ratio:.1%})",
                            f"Momentum aligned (Oscillator {latest_mom:+.2f})",
                            f"Macro Trend: {verdict.regime.value} (ADX: {verdict.metrics.get('adx')})"
                        ]
                        return SignalEvent(
                            symbol=symbol,
                            direction="BUY",
                            archetype="TREND_PULLBACK",
                            entry_price=close,
                            stop_loss=sl,
                            take_profit_1=tp1,
                            take_profit_2=tp2,
                            risk_reward_ratio=2.5,
                            confluences=confluences,
                            bar_time=bar_time,
                            metrics={
                                "ema21": curr_ema21,
                                "ema50": curr_ema50,
                                "momentum": latest_mom,
                                "regime": verdict.regime.value
                            }
                        )

            # Bearish Pullback to Value Zone (EMA21 / EMA50)
            if "SELL" in verdict.allowed_directions:
                is_bear_structure = (curr_ema21 <= curr_ema50 * 1.002) and (close < curr_ema50 * 1.005)
                tested_value = high >= curr_ema21 * 0.998
                seller_defended = (upper_wick_ratio >= 0.22) and (close <= open_p) and (close <= curr_ema21 * 1.002)
                mom_negative = (latest_mom < 0) or (latest_mom < prev_mom)

                if is_bear_structure and tested_value and seller_defended and mom_negative:
                    sl = max(high, curr_ema50, close + (atr_mult * latest_atr))
                    risk_dist = abs(close - sl)
                    if risk_dist >= 0.8 * latest_atr:
                        tp1 = close - (2.5 * risk_dist)
                        tp2 = close - (4.0 * risk_dist)
                        confluences = [
                            f"Bearish Pullback test of dynamic EMA 21/50 resistance",
                            f"Seller rejection wick printed ({upper_wick_ratio:.1%})",
                            f"Negative momentum acceleration ({latest_mom:+.2f})",
                            f"Macro Trend: {verdict.regime.value} (ADX: {verdict.metrics.get('adx')})"
                        ]
                        return SignalEvent(
                            symbol=symbol,
                            direction="SELL",
                            archetype="TREND_PULLBACK",
                            entry_price=close,
                            stop_loss=sl,
                            take_profit_1=tp1,
                            take_profit_2=tp2,
                            risk_reward_ratio=2.5,
                            confluences=confluences,
                            bar_time=bar_time,
                            metrics={
                                "ema21": curr_ema21,
                                "ema50": curr_ema50,
                                "momentum": latest_mom,
                                "regime": verdict.regime.value
                            }
                        )

        # ---------------------------------------------------------------------
        # STRATEGY 3: VOLATILITY SQUEEZE BREAKOUT RELEASE (Controlled Entry)
        # ---------------------------------------------------------------------
        prior_squeeze = bool(squeeze_series.iloc[-6:-1].any())
        currently_in_squeeze = bool(squeeze_series.iloc[-1])
        squeeze_fired = prior_squeeze and not currently_in_squeeze
        volume_spike = vol_ratio >= 1.35

        # Bullish Squeeze Breakout: requires volume spike and controlled distance from band
        if "BUY" in verdict.allowed_directions and (squeeze_fired or (not currently_in_squeeze and prior_squeeze)):
            if (close >= upper_bb * 0.998) and (latest_mom > 0) and volume_spike:
                sl = min(curr_ema21, close - (atr_mult * latest_atr))
                risk_dist = abs(close - sl)
                if risk_dist >= 0.8 * latest_atr:
                    tp1 = close + (2.5 * risk_dist)
                    tp2 = close + (4.0 * risk_dist)
                    confluences = [
                        f"Volatility squeeze expansion release (Vol ratio: {vol_ratio:.2f}x)",
                        f"Squeeze momentum positive ({latest_mom:.2f})",
                        f"Regime confirmed: {verdict.regime.value} (ADX: {verdict.metrics.get('adx')})",
                        f"Spread healthy ({spread_bps:.1f} bps <= {cfg.max_spread_bps if cfg else 8.0} bps)"
                    ]
                    return SignalEvent(
                        symbol=symbol,
                        direction="BUY",
                        archetype="SQUEEZE_BREAKOUT",
                        entry_price=close,
                        stop_loss=sl,
                        take_profit_1=tp1,
                        take_profit_2=tp2,
                        risk_reward_ratio=2.5,
                        confluences=confluences,
                        bar_time=bar_time,
                        metrics={
                            "vol_ratio": vol_ratio,
                            "momentum": latest_mom,
                            "regime": verdict.regime.value
                        }
                    )

        # Bearish Squeeze Breakdown
        if "SELL" in verdict.allowed_directions and (squeeze_fired or (not currently_in_squeeze and prior_squeeze)):
            if (close <= lower_bb * 1.002) and (latest_mom < 0) and volume_spike:
                sl = max(curr_ema21, close + (atr_mult * latest_atr))
                risk_dist = abs(close - sl)
                if risk_dist >= 0.8 * latest_atr:
                    tp1 = close - (2.5 * risk_dist)
                    tp2 = close - (4.0 * risk_dist)
                    confluences = [
                        f"Volatility squeeze breakdown release (Vol ratio: {vol_ratio:.2f}x)",
                        f"Squeeze momentum negative ({latest_mom:.2f})",
                        f"Regime confirmed: {verdict.regime.value} (ADX: {verdict.metrics.get('adx')})",
                        f"Spread healthy ({spread_bps:.1f} bps)"
                    ]
                    return SignalEvent(
                        symbol=symbol,
                        direction="SELL",
                        archetype="SQUEEZE_BREAKOUT",
                        entry_price=close,
                        stop_loss=sl,
                        take_profit_1=tp1,
                        take_profit_2=tp2,
                        risk_reward_ratio=2.5,
                        confluences=confluences,
                        bar_time=bar_time,
                        metrics={
                            "vol_ratio": vol_ratio,
                            "momentum": latest_mom,
                            "regime": verdict.regime.value
                        }
                    )

        return None
