"""
core/market_stream.py
---------------------
Resilient asynchronous WebSocket client managing Binance market data streams:
- <symbol>@kline_<interval>: filters strictly for closed bars (kline.x == True) to prevent repainting.
- <symbol>@markPrice: real-time mark price and 8-hour funding rate skew surveillance.
- get_live_spread_bps: low-latency cached REST / ticker spread monitoring to eliminate socket flooding.
Built on Python's native `websockets` library with exponential backoff reconnects and RFC 6455 ping compliance.
"""

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Callable, Any
import pandas as pd
import requests
import websockets

from config.settings import settings, TradingMode
from config.symbols import SYMBOL_REGISTRY

logger = logging.getLogger("MarketStream")


class MarketStreamManager:
    """
    Manages multiplexed WebSocket subscriptions and maintains real-time closed-bar buffers.
    """

    def __init__(self, symbols: Optional[List[str]] = None, timeframe: str = "5m"):
        self.symbols = [s.upper() for s in (symbols or list(SYMBOL_REGISTRY.keys()))]
        self.timeframe = timeframe
        self.ws_base_url = settings.endpoints.ws_url
        self.rest_base_url = settings.endpoints.rest_url

        # In-memory storage of latest market state
        self.book_tickers: Dict[str, dict] = {}    # symbol -> {bid, ask, spread_bps, time}
        self.mark_prices: Dict[str, dict] = {}     # symbol -> {mark_price, funding_rate, time}
        self.latest_prices: Dict[str, float] = {}   # symbol -> live forming price
        self.klines_buffer: Dict[str, pd.DataFrame] = {} # symbol -> DataFrame of closed bars
        self.htf_buffers: Dict[str, pd.DataFrame] = {}   # symbol -> DataFrame of closed 1H bars

        # Event listeners / callbacks
        self._on_closed_bar_callbacks: List[Callable[[str, pd.DataFrame], Any]] = []

        self._running = False

    def add_closed_bar_listener(self, callback: Callable[[str, pd.DataFrame], Any]):
        """Registers a callback to be triggered whenever a kline closes (kline.x == True)."""
        self._on_closed_bar_callbacks.append(callback)

    def warm_up_history(self, count: int = 150):
        """
        Synchronously fetches historical closed candles via REST to pre-warm indicator buffers.
        """
        endpoint = "/fapi/v1/klines" if settings.trading_mode == TradingMode.USD_M_FUTURES else "/api/v3/klines"
        url = f"{self.rest_base_url}{endpoint}"

        for sym in self.symbols:
            if sym not in {"BTCUSDT", "ETHUSDT", "PAXGUSDT"}:
                self._warm_up_external_symbol(sym, count)
                continue

            params = {
                "symbol": sym,
                "interval": self.timeframe,
                "limit": count
            }
            try:
                resp = requests.get(url, params=params, timeout=5)
                if resp.status_code == 200:
                    raw_bars = resp.json()
                    records = []
                    # All except possibly the very latest (unclosed) bar
                    for b in raw_bars[:-1]:
                        bar_time = pd.to_datetime(b[0], unit='ms', utc=True)
                        records.append({
                            'time': bar_time,
                            'open': float(b[1]),
                            'high': float(b[2]),
                            'low': float(b[3]),
                            'close': float(b[4]),
                            'volume': float(b[5]),
                            'tick_volume': int(b[8]),
                            'spread': 10
                        })
                    df = pd.DataFrame(records).set_index('time')
                    self.klines_buffer[sym] = df
                    if len(df) > 0:
                        self.latest_prices[sym] = float(df['close'].iloc[-1])
                    logger.info(f"Warmed up {len(df)} historical {self.timeframe} closed bars for {sym}")
            except Exception as e:
                logger.warning(f"Could not warm up history for {sym}: {e}")

        self.warm_up_htf(count=120)

    def warm_up_htf(self, count: int = 120):
        """Fetches true 1H closed bars for institutional higher-timeframe regime alignment."""
        endpoint = "/fapi/v1/klines" if settings.trading_mode == TradingMode.USD_M_FUTURES else "/api/v3/klines"
        url = f"{self.rest_base_url}{endpoint}"

        for sym in self.symbols:
            if sym not in {"BTCUSDT", "ETHUSDT", "PAXGUSDT"}:
                try:
                    ext_url = "https://query1.finance.yahoo.com/v8/finance/chart/NQ=F?interval=1h&range=1mo"
                    resp = requests.get(ext_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
                    if resp.status_code == 200:
                        data = resp.json()["chart"]["result"][0]
                        ts_list = data["timestamp"]
                        quote = data["indicators"]["quote"][0]
                        records = []
                        for i in range(len(ts_list) - 1):
                            if quote.get("close", [None])[i] is not None:
                                records.append({
                                    'time': pd.to_datetime(ts_list[i], unit='s', utc=True),
                                    'open': float(quote["open"][i]),
                                    'high': float(quote["high"][i]),
                                    'low': float(quote["low"][i]),
                                    'close': float(quote["close"][i]),
                                    'volume': float(quote.get("volume", [100])[i] or 100),
                                })
                        if records:
                            self.htf_buffers[sym] = pd.DataFrame(records).set_index('time').tail(count)
                except Exception as e:
                    logger.debug(f"Could not warm up 1H external feed for {sym}: {e}")
                continue

            try:
                resp = requests.get(url, params={"symbol": sym, "interval": "1h", "limit": count}, timeout=5)
                if resp.status_code == 200:
                    raw_bars = resp.json()
                    records = []
                    for b in raw_bars[:-1]:
                        records.append({
                            'time': pd.to_datetime(b[0], unit='ms', utc=True),
                            'open': float(b[1]),
                            'high': float(b[2]),
                            'low': float(b[3]),
                            'close': float(b[4]),
                            'volume': float(b[5]),
                        })
                    if records:
                        self.htf_buffers[sym] = pd.DataFrame(records).set_index('time')
            except Exception as e:
                logger.warning(f"Could not warm up 1H history for {sym}: {e}")

    def get_htf_df(self, symbol: str) -> Optional[pd.DataFrame]:
        """Returns up-to-date closed 1H bars by merging REST 1H warmup with resampled live 5m bars."""
        htf = self.htf_buffers.get(symbol)
        ltf = self.klines_buffer.get(symbol)
        if ltf is not None and isinstance(ltf.index, pd.DatetimeIndex) and len(ltf) >= 12:
            vol_col = 'volume' if 'volume' in ltf.columns else 'tick_volume'
            resampled = ltf.resample('1h').agg({
                'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', vol_col: 'sum'
            }).dropna()
            if len(resampled) > 1:
                # Drop potentially incomplete current hour
                resampled = resampled.iloc[:-1]
            if htf is not None and len(htf) > 0:
                combined = pd.concat([htf, resampled])
                combined = combined[~combined.index.duplicated(keep='last')].sort_index()
                return combined.tail(150)
            return resampled
        return htf

    def _warm_up_external_symbol(self, sym: str, count: int = 150):
        """Warm up non-Binance symbols (e.g. Nasdaq/USTEC) via index futures feed."""
        try:
            range_map = {"5m": "1mo" if count > 1000 else "5d", "15m": "1mo", "1h": "3mo"}
            r_val = range_map.get(self.timeframe, "5d")
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/NQ=F?interval={self.timeframe}&range={r_val}"
            headers = {"User-Agent": "Mozilla/5.0"}
            resp = requests.get(url, headers=headers, timeout=5)
            if resp.status_code == 200:
                data = resp.json()["chart"]["result"][0]
                ts_list = data["timestamp"]
                quote = data["indicators"]["quote"][0]
                records = []
                for i in range(len(ts_list)):
                    if quote.get("close", [None])[i] is not None:
                        bar_time = pd.to_datetime(ts_list[i], unit='s', utc=True)
                        records.append({
                            'time': bar_time,
                            'open': float(quote["open"][i]),
                            'high': float(quote["high"][i]),
                            'low': float(quote["low"][i]),
                            'close': float(quote["close"][i]),
                            'volume': float(quote.get("volume", [100])[i] or 100),
                            'tick_volume': int(quote.get("volume", [100])[i] or 100),
                            'spread': 10
                        })
                df = pd.DataFrame(records).set_index('time')
                self.klines_buffer[sym] = df
                if len(df) > 0:
                    self.latest_prices[sym] = float(df['close'].iloc[-1])
                logger.info(f"Warmed up {len(df)} historical {self.timeframe} closed bars for {sym}")
        except Exception as e:
            logger.debug(f"Could not warm up external feed for {sym}: {e}")

    def fetch_historical_bars(self, symbol: str, days: int = 14) -> Optional[pd.DataFrame]:
        """
        Fetches up to `days` of 5m historical closed bars using paginated REST calls
        (overcoming Binance's 1000-bar single-request cap).
        """
        if symbol not in {"BTCUSDT", "ETHUSDT", "PAXGUSDT"}:
            self._warm_up_external_symbol(symbol, count=min(days * 288, 2000))
            return self.klines_buffer.get(symbol)

        endpoint = "/fapi/v1/klines" if settings.trading_mode == TradingMode.USD_M_FUTURES else "/api/v3/klines"
        url = f"{self.rest_base_url}{endpoint}"
        target_bars = days * 288
        all_bars = []
        end_time = None

        try:
            while len(all_bars) < target_bars:
                limit = min(1000, target_bars - len(all_bars))
                params: Dict[str, Any] = {
                    "symbol": symbol,
                    "interval": self.timeframe,
                    "limit": limit,
                }
                if end_time is not None:
                    params["endTime"] = end_time

                resp = requests.get(url, params=params, timeout=6)
                if resp.status_code != 200:
                    break
                batch = resp.json()
                if not batch:
                    break
                raw_len = len(batch)
                # Exclude latest potentially unclosed bar on first page
                if end_time is None and raw_len > 1:
                    batch = batch[:-1]
                all_bars = batch + all_bars
                end_time = int(batch[0][0]) - 1
                if raw_len < limit:
                    break

            if not all_bars:
                return None

            records = []
            for b in all_bars[-target_bars:]:
                records.append({
                    'time': pd.to_datetime(b[0], unit='ms', utc=True),
                    'open': float(b[1]),
                    'high': float(b[2]),
                    'low': float(b[3]),
                    'close': float(b[4]),
                    'volume': float(b[5]),
                    'tick_volume': int(b[8]),
                    'spread': 10,
                })
            df = pd.DataFrame(records).set_index('time')
            df = df[~df.index.duplicated(keep='last')].sort_index()
            self.klines_buffer[symbol] = df
            return df
        except Exception as e:
            logger.warning(f"Could not paginate historical bars for {symbol}: {e}")
            return None

    def get_live_spread_bps(self, symbol: str) -> float:
        """
        Retrieves real-time top-of-book bid-ask spread in basis points.
        Cached for up to 5 seconds to eliminate socket flooding, otherwise refreshes from REST (Weight: 1).
        """
        now = time.time()
        cached = self.book_tickers.get(symbol)
        if cached and (now - cached.get("time", 0.0) < 5.0):
            return cached.get("spread_bps", 1.0)

        endpoint = "/fapi/v1/ticker/bookTicker" if settings.trading_mode == TradingMode.USD_M_FUTURES else "/api/v3/ticker/bookTicker"
        url = f"{self.rest_base_url}{endpoint}"

        try:
            resp = requests.get(url, params={"symbol": symbol}, timeout=3)
            if resp.status_code == 200:
                d = resp.json()
                bid = float(d.get("bidPrice", 0.0))
                ask = float(d.get("askPrice", 0.0))
                spread_bps = ((ask - bid) / ask * 10000.0) if ask > 0 else 1.0
                self.book_tickers[symbol] = {
                    "bid": bid,
                    "ask": ask,
                    "spread_bps": spread_bps,
                    "time": now
                }
                return spread_bps
        except Exception as e:
            logger.debug(f"Could not fetch REST bookTicker for {symbol}: {e}")

        return cached.get("spread_bps", 1.0) if cached else 1.0

    def build_stream_url(self) -> str:
        """Constructs multiplex stream URL for all registered symbols."""
        streams = []
        binance_symbols = [s for s in self.symbols if s in {"BTCUSDT", "ETHUSDT", "PAXGUSDT"}]
        for s in binance_symbols:
            s_lower = s.lower()
            streams.append(f"{s_lower}@kline_{self.timeframe}")
            if settings.trading_mode == TradingMode.USD_M_FUTURES:
                streams.append(f"{s_lower}@markPrice")

        stream_path = "/".join(streams)
        if "/stream" in self.ws_base_url:
            return f"{self.ws_base_url}?streams={stream_path}"
        return f"{self.ws_base_url}/stream?streams={stream_path}"

    async def _poll_external_symbols_loop(self):
        """Polls external non-Binance symbols (e.g. USTEC / Nasdaq) on bar closes."""
        external_syms = [s for s in self.symbols if s not in {"BTCUSDT", "ETHUSDT", "PAXGUSDT"}]
        if not external_syms:
            return

        last_check_bar: Dict[str, int] = {}
        while self._running:
            try:
                for sym in external_syms:
                    if sym == "USTEC":
                        url = "https://query1.finance.yahoo.com/v8/finance/chart/NQ=F?interval=5m&range=1d"
                        headers = {"User-Agent": "Mozilla/5.0"}
                        resp = requests.get(url, headers=headers, timeout=5)
                        if resp.status_code == 200:
                            data = resp.json()["chart"]["result"][0]
                            ts_list = data.get("timestamp", [])
                            quote = data.get("indicators", {}).get("quote", [{}])[0]
                            if len(ts_list) >= 2:
                                prev_idx = -2
                                bar_ts = int(ts_list[prev_idx])
                                if bar_ts != last_check_bar.get(sym):
                                    last_check_bar[sym] = bar_ts
                                    bar_time = pd.to_datetime(bar_ts, unit='s', utc=True)
                                    c_val = quote.get("close", [])[prev_idx]
                                    if c_val is not None:
                                        new_row = pd.DataFrame([{
                                            'open': float(quote["open"][prev_idx]),
                                            'high': float(quote["high"][prev_idx]),
                                            'low': float(quote["low"][prev_idx]),
                                            'close': float(c_val),
                                            'volume': float(quote.get("volume", [100])[prev_idx] or 100),
                                            'tick_volume': int(quote.get("volume", [100])[prev_idx] or 100),
                                            'spread': 10
                                        }], index=[bar_time])
                                        if sym in self.klines_buffer:
                                            self.klines_buffer[sym] = pd.concat([self.klines_buffer[sym], new_row])
                                            if len(self.klines_buffer[sym]) > 500:
                                                self.klines_buffer[sym] = self.klines_buffer[sym].iloc[-500:]
                                        else:
                                            self.klines_buffer[sym] = new_row
                                        self.latest_prices[sym] = float(new_row['close'].iloc[0])
                                        logger.info(f"[{sym}] Confirmed CLOSED {self.timeframe} bar @ {new_row['close'].iloc[0]}")
                                        for cb in self._on_closed_bar_callbacks:
                                            try:
                                                cb(sym, self.klines_buffer[sym])
                                            except Exception as cb_err:
                                                logger.error(f"Error in closed bar listener callback for {sym}: {cb_err}")
            except Exception as e:
                logger.debug(f"External poll loop: {e}")
            await asyncio.sleep(25)

    async def _heartbeat_loop(self):
        """Emits periodic telemetry so users have continuous visibility of socket health and countdown to next closed bar."""
        await asyncio.sleep(10)
        while self._running:
            try:
                now = int(time.time())
                tf_seconds = 300 if self.timeframe == "5m" else 900
                secs_remaining = tf_seconds - (now % tf_seconds)

                prices_summary = " | ".join([
                    f"{sym.replace('USDT', '')}: ${self.latest_prices.get(sym, 0.0):,.2f}"
                    for sym in self.symbols if sym in self.latest_prices
                ])
                if prices_summary:
                    logger.info(f"💓 [Heartbeat] Live Prices: {prices_summary} | Next {self.timeframe} candle close in ~{secs_remaining}s")
            except Exception as e:
                logger.debug(f"Heartbeat loop error: {e}")
            await asyncio.sleep(30)

    async def start(self):
        """Starts the persistent WebSocket connection with exponential backoff reconnects."""
        self._running = True
        backoff = 1
        heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        external_task = asyncio.create_task(self._poll_external_symbols_loop())

        try:
            while self._running:
                url = self.build_stream_url()
                binance_count = len([s for s in self.symbols if s in {"BTCUSDT", "ETHUSDT", "PAXGUSDT"}])
                logger.info(f"Connecting to Binance WebSocket multiplex stream ({binance_count} pairs)...")
                try:
                    # ping_interval=None relies on automatic RFC 6455 pong replies to server pings,
                    # preventing spurious client-side timeouts and transport write contention.
                    async with websockets.connect(url, ping_interval=None, close_timeout=5.0) as ws:
                        logger.info("WebSocket connected. Subscribed to live market stream.")
                        backoff = 1  # Reset backoff upon successful connection

                        while self._running:
                            try:
                                msg = await ws.recv()
                                self._handle_stream_message(msg)
                            except websockets.ConnectionClosed:
                                logger.warning("Binance WebSocket stream closed by remote server.")
                                break

                except Exception as e:
                    logger.warning(f"WebSocket disconnected: {e}. Reconnecting in {backoff}s...")
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 2, 60)
        finally:
            heartbeat_task.cancel()
            external_task.cancel()

    def stop(self):
        """Stops the market stream."""
        self._running = False

    def _handle_stream_message(self, raw_data: str):
        """Dispatches multiplexed stream payloads to appropriate state handlers."""
        try:
            payload = json.loads(raw_data)
            stream_name = payload.get("stream", "")
            data = payload.get("data", {})

            if "@kline" in stream_name:
                self._process_kline(data)
            elif "@markPrice" in stream_name:
                self._process_mark_price(data)

        except Exception as e:
            logger.debug(f"Error handling stream message: {e}")

    def _process_mark_price(self, d: dict):
        """Tracks Futures Mark Price and current 8-hour funding rate."""
        sym = d.get("s")
        if not sym:
            return
        mark = float(d.get("p", 0.0))
        funding_rate = float(d.get("r", 0.0))
        funding_bps = funding_rate * 10000.0

        self.mark_prices[sym] = {
            "mark_price": mark,
            "funding_rate": funding_rate,
            "funding_bps": funding_bps,
            "time": time.time()
        }

    def _process_kline(self, d: dict):
        """
        Processes kline updates.
        CRITICAL: Only triggers strategy callbacks when kline.x == True (closed candle).
        """
        k = d.get("k", {})
        sym = d.get("s")
        if sym and "c" in k:
            self.latest_prices[sym] = float(k["c"])

        is_closed = k.get("x", False)

        if not is_closed or not sym:
            return  # Ignore intra-candle forming updates to prevent repainting

        bar_time = pd.to_datetime(k.get("t"), unit='ms', utc=True)
        new_row = pd.DataFrame([{
            'open': float(k.get("o")),
            'high': float(k.get("h")),
            'low': float(k.get("l")),
            'close': float(k.get("c")),
            'volume': float(k.get("v")),
            'tick_volume': int(k.get("n")),
            'spread': 10
        }], index=[bar_time])

        if sym in self.klines_buffer:
            self.klines_buffer[sym] = pd.concat([self.klines_buffer[sym], new_row])
            # Keep last 500 closed bars
            if len(self.klines_buffer[sym]) > 500:
                self.klines_buffer[sym] = self.klines_buffer[sym].iloc[-500:]
        else:
            self.klines_buffer[sym] = new_row

        logger.info(f"[{sym}] Confirmed CLOSED {self.timeframe} bar @ {new_row['close'].iloc[0]} (Vol: {new_row['volume'].iloc[0]})")

        # Notify listeners with guaranteed non-repainting closed dataframe
        for cb in self._on_closed_bar_callbacks:
            try:
                cb(sym, self.klines_buffer[sym])
            except Exception as e:
                logger.error(f"Error in closed bar listener callback: {e}", exc_info=True)
