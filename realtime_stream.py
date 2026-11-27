import json
import os
import threading
import time
from datetime import datetime
import pandas as pd
import streamlit as st
import websocket
import yfinance as yf


class LiveMarketStreamer:
    def __init__(self):
        self.prices: dict[str, dict] = {}
        self.prev_closes: dict[str, float] = {}
        self.wtd_refs: dict[str, float] = {}
        self.mtd_refs: dict[str, float] = {}
        self.ytd_refs: dict[str, float] = {}
        self.subscribed_tickers: set[str] = set()
        self._lock = threading.Lock()
        self._ws = None
        self._ws_thread = None
        self._bg_thread = None
        self._running = False
        self.finnhub_key = os.environ.get("FINNHUB_API_KEY", "").strip()
        self.last_tick_ts = "Initialisation..."

    def start(self, tickers: list[str]):
        clean = {t.strip() for t in tickers if t and str(t).strip()}
        new_tickers = clean - self.subscribed_tickers

        if new_tickers:
            with self._lock:
                self.subscribed_tickers.update(new_tickers)
            threading.Thread(
                target=self._bootstrap_references, args=(list(new_tickers),), daemon=True
            ).start()

        if not self._running:
            self._running = True
            if self.finnhub_key:
                self._ws_thread = threading.Thread(target=self._run_finnhub_ws, daemon=True)
                self._ws_thread.start()
            self._bg_thread = threading.Thread(target=self._run_non_ws_poller, daemon=True)
            self._bg_thread.start()
        elif self._ws and new_tickers and self.finnhub_key:
            for t in new_tickers:
                if "." not in t:
                    try:
                        self._ws.send(json.dumps({"type": "subscribe", "symbol": t}))
                    except Exception:
                        pass

    def _bootstrap_references(self, tickers: list[str]):
        try:
            df_ytd = yf.download(
                tickers, period="ytd", interval="1d", auto_adjust=False, progress=False, threads=True
            )
            if df_ytd.empty:
                return
            today_date = pd.Timestamp.now().date()

            for tkr in tickers:
                try:
                    s_c = df_ytd["Close"][tkr].dropna() if len(tickers) > 1 else df_ytd["Close"].dropna()
                    if s_c.empty:
                        continue
                    prev_1d = (
                        float(s_c.iloc[-2])
                        if (s_c.index[-1].date() == today_date and len(s_c) >= 2)
                        else float(s_c.iloc[-1])
                    )
                    first_ytd = float(s_c.iloc[0])

                    last_dt = s_c.index[-1]
                    w_start = last_dt - pd.Timedelta(days=last_dt.weekday())
                    s_bw = s_c[s_c.index < w_start]
                    prev_wtd = (
                        float(s_bw.iloc[-1])
                        if not s_bw.empty
                        else float(s_c[s_c.index >= w_start].iloc[0])
                    )

                    m_start = last_dt.replace(day=1)
                    s_bm = s_c[s_c.index < m_start]
                    prev_mtd = (
                        float(s_bm.iloc[-1])
                        if not s_bm.empty
                        else float(s_c[s_c.index >= m_start].iloc[0])
                    )

                    spot = float(s_c.iloc[-1])
                    with self._lock:
                        self.prev_closes[tkr] = prev_1d
                        self.wtd_refs[tkr] = prev_wtd
                        self.mtd_refs[tkr] = prev_mtd
                        self.ytd_refs[tkr] = first_ytd
                        if tkr not in self.prices:
                            self.prices[tkr] = {
                                "price": spot,
                                "source": "Init Close",
                                "updated": datetime.now().strftime("%H:%M:%S"),
                            }
                except Exception:
                    continue
        except Exception:
            pass

    def _run_finnhub_ws(self):
        ws_url = f"wss://ws.finnhub.io?token={self.finnhub_key}"

        def on_open(ws):
            with self._lock:
                tkrs = list(self.subscribed_tickers)
            for t in tkrs:
                if "." not in t:
                    ws.send(json.dumps({"type": "subscribe", "symbol": t}))
            for fx in ["OANDA:EUR_USD", "OANDA:EUR_GBP", "OANDA:EUR_CHF", "OANDA:EUR_JPY"]:
                ws.send(json.dumps({"type": "subscribe", "symbol": fx}))

        def on_message(ws, message):
            try:
                payload = json.loads(message)
                if payload.get("type") == "trade":
                    now_str = datetime.now().strftime("%H:%M:%S.%f")[:-4]
                    with self._lock:
                        for trade in payload.get("data", []):
                            sym = trade["s"]
                            px = float(trade["p"])
                            if sym.startswith("OANDA:EUR_"):
                                sym = f"EUR{sym.split('_')[1]}=X"
                            self.prices[sym] = {
                                "price": px,
                                "source": "WS Live",
                                "updated": now_str,
                            }
                        self.last_tick_ts = now_str
            except Exception:
                pass

        while self._running:
            try:
                self._ws = websocket.WebSocketApp(ws_url, on_open=on_open, on_message=on_message)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except Exception:
                pass
            time.sleep(3)

    def _run_non_ws_poller(self):
        while self._running:
            with self._lock:
                if self.finnhub_key:
                    tkrs = [t for t in self.subscribed_tickers if "." in t]
                else:
                    tkrs = list(self.subscribed_tickers)

            if tkrs:
                try:
                    df_1m = yf.download(
                        tkrs, period="1d", interval="1m", auto_adjust=False, progress=False, threads=True
                    )
                    now_str = datetime.now().strftime("%H:%M:%S")
                    if not df_1m.empty and "Close" in df_1m.columns:
                        with self._lock:
                            for t in tkrs:
                                try:
                                    s = df_1m["Close"][t].dropna() if len(tkrs) > 1 else df_1m["Close"].dropna()
                                    if not s.empty:
                                        self.prices[t] = {
                                            "price": float(s.iloc[-1]),
                                            "source": "Batch 1m" if "." not in t else "EU 15m Delay",
                                            "updated": now_str,
                                        }
                                except Exception:
                                    continue
                            if not self.finnhub_key:
                                self.last_tick_ts = now_str
                except Exception:
                    pass
            time.sleep(10)

    def get_snapshot(self, tickers: list[str]) -> tuple[dict, str]:
        out = {}
        with self._lock:
            for t in tickers:
                info = self.prices.get(t)
                if not info:
                    continue
                spot = info["price"]
                p1d = self.prev_closes.get(t, spot)
                pwtd = self.wtd_refs.get(t, spot)
                pmtd = self.mtd_refs.get(t, spot)
                pytd = self.ytd_refs.get(t, spot)
                out[t] = {
                    "real_time_price": spot,
                    "perf_1d": (spot / p1d - 1.0) if p1d > 0 else 0.0,
                    "perf_wtd": (spot / pwtd - 1.0) if pwtd > 0 else 0.0,
                    "perf_mtd": (spot / pmtd - 1.0) if pmtd > 0 else 0.0,
                    "perf_ytd": (spot / pytd - 1.0) if pytd > 0 else 0.0,
                    "feed_source": info["source"],
                    "updated": info["updated"],
                }
            ts = self.last_tick_ts
        return out, ts


@st.cache_resource
def get_global_streamer() -> LiveMarketStreamer:
    return LiveMarketStreamer()
