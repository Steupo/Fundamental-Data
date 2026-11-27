import os
import time
from datetime import datetime
import requests
import pandas as pd
import streamlit as st
import yfinance as yf

from market_data_engine import FX_TICKERS


def _fetch_finnhub_us_quote(ticker: str, api_key: str) -> dict | None:
    """
    Récupère le cours temps réel pur (0s délai) sur les actions US via Finnhub (gratuit).
    """
    if not api_key or "." in ticker:
        return None
    try:
        url = f"https://finnhub.io/api/v1/quote?symbol={ticker}&token={api_key}"
        resp = requests.get(url, timeout=3)
        if resp.status_code == 200:
            data = resp.json()
            curr_p = float(data.get("c", 0))
            prev_c = float(data.get("pc", 0))
            if curr_p > 0:
                return {
                    "price": curr_p,
                    "prev_close": prev_c if prev_c > 0 else curr_p,
                    "perf_1d": (curr_p / prev_c - 1.0) if prev_c > 0 else 0.0,
                    "source": "Finnhub Live",
                }
    except Exception:
        pass
    return None


@st.cache_data(ttl=45, show_spinner=False)
def get_live_quotes_batch(tickers: list) -> tuple[dict, str]:
    """
    Récupère les cotations spot et variations 1D/WTD/MTD/YTD en un seul appel batch.
    Retourne : (dict_quotes, timestamp_str)
    """
    clean_tickers = sorted(set(t.strip() for t in tickers if t and str(t).strip()))
    if not clean_tickers:
        return {}, datetime.now().strftime("%H:%M:%S")

    finnhub_key = os.environ.get("FINNHUB_API_KEY", "").strip()
    quotes = {}

    # 1. Références YTD + Clôture veille (1 seul appel batch pour tous les tickers)
    df_ytd = yf.download(
        clean_tickers, period="ytd", interval="1d", auto_adjust=False, progress=False, threads=True
    )
    # 2. Dernière bougie intraday 1-minute (1 seul appel batch)
    df_1m = yf.download(
        clean_tickers, period="1d", interval="1m", auto_adjust=False, progress=False, threads=True
    )

    today_date = pd.Timestamp.now().date()

    for tkr in clean_tickers:
        try:
            s_close = df_ytd["Close"][tkr].dropna() if len(clean_tickers) > 1 else df_ytd["Close"].dropna()
            if s_close.empty:
                continue

            # Clôture de la veille
            if s_close.index[-1].date() == today_date and len(s_close) >= 2:
                prev_1d = float(s_close.iloc[-2])
            else:
                prev_1d = float(s_close.iloc[-1])

            first_ytd = float(s_close.iloc[0])

            # Références WTD & MTD
            last_dt = s_close.index[-1]
            week_start = last_dt - pd.Timedelta(days=last_dt.weekday())
            s_bw = s_close[s_close.index < week_start]
            prev_wtd = float(s_bw.iloc[-1]) if not s_bw.empty else float(s_close[s_close.index >= week_start].iloc[0])

            month_start = last_dt.replace(day=1)
            s_bm = s_close[s_close.index < month_start]
            prev_mtd = float(s_bm.iloc[-1]) if not s_bm.empty else float(s_close[s_close.index >= month_start].iloc[0])

            # Prix spot : priorité Finnhub US -> puis bougie 1m Yahoo -> puis dernière clôture
            spot_p = float(s_close.iloc[-1])
            feed_src = "Yahoo Close"

            fh = _fetch_finnhub_us_quote(tkr, finnhub_key)
            if fh:
                spot_p = fh["price"]
                prev_1d = fh["prev_close"]
                feed_src = fh["source"]
            elif not df_1m.empty and "Close" in df_1m.columns:
                s_intra = df_1m["Close"][tkr].dropna() if len(clean_tickers) > 1 else df_1m["Close"].dropna()
                if not s_intra.empty:
                    spot_p = float(s_intra.iloc[-1])
                    feed_src = "Yahoo 1m" if "." not in tkr else "Yahoo 15m Delay"

            quotes[tkr] = {
                "real_time_price": spot_p,
                "perf_1d": (spot_p / prev_1d) - 1.0 if prev_1d > 0 else 0.0,
                "perf_wtd": (spot_p / prev_wtd) - 1.0 if prev_wtd > 0 else 0.0,
                "perf_mtd": (spot_p / prev_mtd) - 1.0 if prev_mtd > 0 else 0.0,
                "perf_ytd": (spot_p / first_ytd) - 1.0 if first_ytd > 0 else 0.0,
                "feed_source": feed_src,
            }
        except Exception:
            continue

    return quotes, datetime.now().strftime("%H:%M:%S")