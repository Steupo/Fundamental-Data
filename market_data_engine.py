import io
import time
import urllib.request
from datetime import datetime, timedelta
import duckdb
import numpy as np
import pandas as pd
import yfinance as yf

BENCHMARK_PROXIES = {
    "MSCI World NR": "URTH",
    "MSDEWIN Index": "URTH",
    "MSCI World": "URTH",
    "MSCI Europe NR": "IMAE.AS",
    "S&P 500 NR": "SPY",
    "NASDAQ 100 NR": "QQQ",
    "MSCI EM NR": "EEM",
    "CAC 40 GR": "CACC.PA",
}

FX_TICKERS = {
    "USD": "EURUSD=X",
    "GBP": "EURGBP=X",
    "CHF": "EURCHF=X",
    "SEK": "EURSEK=X",
    "NOK": "EURNOK=X",
    "DKK": "EURDKK=X",
    "JPY": "EURJPY=X",
    "CAD": "EURCAD=X",
    "AUD": "EURAUD=X",
}

ECB_ESTR_URL = "https://data-api.ecb.europa.eu/service/data/EST/B.EU000A2X2A25.WT?format=csvdata"


def init_market_tables(db_path: str = "market_risk.duckdb"):
    con = duckdb.connect(db_path)
    con.execute("""
        CREATE TABLE IF NOT EXISTS market_prices_history (
            date DATE NOT NULL,
            ticker VARCHAR NOT NULL,
            adj_close DOUBLE,
            close_raw DOUBLE,
            currency VARCHAR,
            updated_at TIMESTAMP,
            PRIMARY KEY (date, ticker)
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS risk_free_history (
            date DATE PRIMARY KEY,
            estr_pct DOUBLE
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS market_dividends_ttm (
            ticker VARCHAR PRIMARY KEY,
            ttm_div DOUBLE,
            updated_at TIMESTAMP
        )
    """)
    con.close()


def sync_ttm_dividends(tickers: list, db_path: str = "market_risk.duckdb") -> dict:
    try:
        _c_chk = duckdb.connect(db_path, read_only=True)
        _tbls = {r[0] for r in _c_chk.execute("SHOW TABLES").fetchall()}
        _c_chk.close()
        if not {"market_prices_history", "risk_free_history"}.issubset(_tbls):
            init_market_tables(db_path)
    except Exception:
        pass
    clean_tkrs = sorted(set(t.strip() for t in tickers if t and str(t).strip() and not t.endswith("=X") and not t.upper().startswith("CASH_")))
    if not clean_tkrs:
        return {}

    cutoff = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=365)
    now_ts = datetime.now()
    records = []
    out_map = {}

    for sym in clean_tkrs:
        try:
            divs = yf.Ticker(sym).dividends
            if divs is not None and not divs.empty:
                divs.index = divs.index.tz_convert("UTC") if divs.index.tz else divs.index.tz_localize("UTC")
                ttm_val = float(divs[divs.index >= cutoff].sum())
            else:
                ttm_val = 0.0
            records.append((sym, ttm_val, now_ts))
            out_map[sym] = ttm_val
        except Exception:
            continue

    if records:
        con = duckdb.connect(db_path)
        df_d = pd.DataFrame(records, columns=["ticker", "ttm_div", "updated_at"])
        con.register("df_div_tmp", df_d)
        con.execute("""
            INSERT OR REPLACE INTO market_dividends_ttm (ticker, ttm_div, updated_at)
            SELECT ticker, ttm_div, updated_at FROM df_div_tmp
        """)
        con.close()

    return out_map


def get_ttm_dividends_map(tickers: list, db_path: str = "market_risk.duckdb", auto_fetch_missing: bool = True) -> dict:
    init_market_tables(db_path)
    clean_tkrs = sorted(set(t.strip() for t in tickers if t and str(t).strip() and not t.endswith("=X") and not t.upper().startswith("CASH_")))
    if not clean_tkrs:
        return {}

    con = duckdb.connect(db_path, read_only=True)
    placeholders = ",".join(["?"] * len(clean_tkrs))
    rows = con.execute(
        f"SELECT ticker, ttm_div FROM market_dividends_ttm WHERE ticker IN ({placeholders})",
        clean_tkrs,
    ).fetchall()
    con.close()

    res = dict(rows)
    if auto_fetch_missing:
        missing = [t for t in clean_tkrs if t not in res]
        if missing:
            fetched = sync_ttm_dividends(missing, db_path=db_path)
            res.update(fetched)
    return res


def sync_ecb_risk_free_rate(db_path: str = "market_risk.duckdb") -> int:
    init_market_tables(db_path)
    try:
        req = urllib.request.Request(ECB_ESTR_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw_csv = resp.read().decode("utf-8")
        df_ecb = pd.read_csv(io.StringIO(raw_csv))
        df_clean = df_ecb[["TIME_PERIOD", "OBS_VALUE"]].dropna().copy()
        df_clean.columns = ["date", "estr_pct"]
        df_clean["date"] = pd.to_datetime(df_clean["date"]).dt.date
        df_clean["estr_pct"] = pd.to_numeric(df_clean["estr_pct"], errors="coerce")
        df_clean = df_clean.dropna()

        con = duckdb.connect(db_path)
        con.register("df_estr_tmp", df_clean)
        con.execute("""
            INSERT OR REPLACE INTO risk_free_history (date, estr_pct)
            SELECT date, estr_pct FROM df_estr_tmp
        """)
        con.close()
        return len(df_clean)
    except Exception as e:
        print(f"[ECB €STR] Avertissement : {e}")
        return 0


def sync_market_history(
    tickers: list,
    db_path: str = "market_risk.duckdb",
    lookback_years: int = 6,
    batch_size: int = 25,
) -> int:
    init_market_tables(db_path)
    all_symbols = sorted(
        set(
            [t.strip() for t in tickers if t and str(t).strip() and not str(t).strip().upper().startswith("CASH_")]
            + list(FX_TICKERS.values())
            + list(BENCHMARK_PROXIES.values())
        )
    )

    con = duckdb.connect(db_path)
    last_dates = dict(
        con.execute("SELECT ticker, MAX(date) FROM market_prices_history GROUP BY ticker").fetchall()
    )

    default_start = (datetime.today() - timedelta(days=int(lookback_years * 365.25))).strftime("%Y-%m-%d")
    today_str = (datetime.today() + timedelta(days=1)).strftime("%Y-%m-%d")

    to_download = {}
    for sym in all_symbols:
        last_dt = last_dates.get(sym)
        if last_dt is None:
            to_download[sym] = default_start
        else:
            overlap_dt = (pd.to_datetime(last_dt) - timedelta(days=7)).strftime("%Y-%m-%d")
            if overlap_dt < today_str:
                to_download[sym] = overlap_dt

    if not to_download:
        con.close()
        return 0

    symbols_list = list(to_download.keys())
    total_inserted = 0

    for i in range(0, len(symbols_list), batch_size):
        chunk = symbols_list[i : i + batch_size]
        min_start = min(to_download[s] for s in chunk)
        try:
            df_dl = yf.download(
                tickers=chunk,
                start=min_start,
                end=today_str,
                interval="1d",
                auto_adjust=False,
                group_by="ticker",
                progress=False,
                threads=True,
            )
        except Exception as e:
            print(f"[yfinance] Erreur batch : {e}")
            time.sleep(2)
            continue

        records = []
        now_ts = datetime.now()
        for sym in chunk:
            try:
                if len(chunk) == 1:
                    sub = df_dl
                else:
                    if sym not in df_dl.columns.get_level_values(0):
                        continue
                    sub = df_dl[sym]
                if sub.empty or "Close" not in sub.columns:
                    continue
                adj_col = "Adj Close" if "Adj Close" in sub.columns else "Close"
                sub_clean = sub[[adj_col, "Close"]].dropna(how="all")
                for dt_idx, row in sub_clean.iterrows():
                    adj_v = float(row[adj_col]) if pd.notna(row[adj_col]) else float(row["Close"])
                    raw_v = float(row["Close"]) if pd.notna(row["Close"]) else adj_v
                    if np.isfinite(adj_v) and adj_v > 0:
                        records.append((dt_idx.date(), sym, adj_v, raw_v, "", now_ts))
            except Exception:
                continue

        if records:
            df_rec = pd.DataFrame(
                records,
                columns=["date", "ticker", "adj_close", "close_raw", "currency", "updated_at"],
            )
            con.register("df_px_batch", df_rec)
            con.execute("""
                INSERT OR REPLACE INTO market_prices_history
                (date, ticker, adj_close, close_raw, currency, updated_at)
                SELECT date, ticker, adj_close, close_raw, currency, updated_at
                FROM df_px_batch
            """)
            total_inserted += len(df_rec)
        time.sleep(0.5)

    con.close()
    equity_tkrs = [t for t in tickers if t and not t.endswith("=X") and not t.upper().startswith("CASH_") and t not in BENCHMARK_PROXIES.values()]
    if equity_tkrs:
        sync_ttm_dividends(equity_tkrs, db_path=db_path)
    return total_inserted


def load_eur_price_matrix(
    tickers_currency_map: dict,
    benchmark_name: str = "MSCI World NR",
    db_path: str = "market_risk.duckdb",
    auto_sync_missing: bool = True,
) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    try:
        _c_test = duckdb.connect(db_path, read_only=True)
        _tbls = {r[0] for r in _c_test.execute("SHOW TABLES").fetchall()}
        _c_test.close()
        if not {"market_prices_history", "risk_free_history"}.issubset(_tbls):
            init_market_tables(db_path)
    except Exception:
        pass
    bmk_ticker = BENCHMARK_PROXIES.get(benchmark_name, benchmark_name)
    all_needed = list(tickers_currency_map.keys()) + [bmk_ticker] + list(FX_TICKERS.values())

    con = duckdb.connect(db_path, read_only=True)
    placeholders = ",".join(["?"] * len(all_needed))
    df_raw = con.execute(
        f"SELECT date, ticker, adj_close FROM market_prices_history WHERE ticker IN ({placeholders}) ORDER BY date",
        all_needed,
    ).df()
    df_rf = con.execute("SELECT date, estr_pct FROM risk_free_history ORDER BY date").df()
    con.close()

    if df_raw.empty:
        return pd.DataFrame(), pd.Series(dtype=float), pd.Series(dtype=float)

    piv = df_raw.pivot(index="date", columns="ticker", values="adj_close")
    piv.index = pd.to_datetime(piv.index)
    piv = piv.sort_index().ffill()

    fx_df = pd.DataFrame(index=piv.index)
    fx_df["EUR"] = 1.0
    for ccy, fx_sym in FX_TICKERS.items():
        if fx_sym in piv.columns:
            fx_df[ccy] = piv[fx_sym].ffill().bfill()

    eur_cols = {}
    for tkr, ccy in tickers_currency_map.items():
        if tkr not in piv.columns:
            continue
        s_px = piv[tkr].copy()
        clean_ccy = (ccy or "USD").strip()
        if clean_ccy == "GBp":
            s_px = s_px / 100.0
            clean_ccy = "GBP"
        if clean_ccy in fx_df.columns:
            eur_cols[tkr] = s_px / fx_df[clean_ccy]
        else:
            eur_cols[tkr] = s_px

    df_prices_eur = pd.DataFrame(eur_cols, index=piv.index).ffill()
    s_bmk_eur = piv[bmk_ticker].ffill() if bmk_ticker in piv.columns else pd.Series(dtype=float)

    if not df_rf.empty:
        s_rf = df_rf.set_index(pd.to_datetime(df_rf["date"]))["estr_pct"] / 100.0 / 360.0
        s_rf = s_rf.reindex(piv.index).ffill().fillna(0.0)
    else:
        s_rf = pd.Series(np.nan, index=piv.index)

    return df_prices_eur, s_bmk_eur, s_rf


def _ols_beta(x: pd.Series, y: pd.Series, min_obs: int = 10) -> float:
    df = pd.concat([x, y], axis=1).dropna()
    if len(df) < min_obs:
        return np.nan
    vx = np.var(df.iloc[:, 0].to_numpy(), ddof=1)
    if vx == 0:
        return np.nan
    cov = np.cov(df.iloc[:, 0].to_numpy(), df.iloc[:, 1].to_numpy(), ddof=1)[0, 1]
    return float(cov / vx)


def _dimson_beta(bmk_ret: pd.Series, asset_ret: pd.Series, min_obs: int = 60) -> float:
    df = pd.DataFrame({"y": asset_ret, "x0": bmk_ret, "x1": bmk_ret.shift(1)}).dropna()
    if len(df) < min_obs:
        return np.nan
    X = np.column_stack([np.ones(len(df)), df["x0"].to_numpy(), df["x1"].to_numpy()])
    coeffs, _, _, _ = np.linalg.lstsq(X, df["y"].to_numpy(), rcond=None)
    return float(coeffs[1] + coeffs[2])


def compute_full_risk_analytics(
    weights_map: dict,
    df_prices_eur: pd.DataFrame,
    s_bmk_eur: pd.Series,
    s_rf_daily: pd.Series,
    pct_invested: float = 1.0,
) -> tuple[pd.DataFrame, dict]:
    if df_prices_eur.empty or s_bmk_eur.empty:
        return pd.DataFrame(), {}

    end_dt = min(df_prices_eur.index.max(), s_bmk_eur.index.max())
    start_5y = end_dt - pd.DateOffset(years=5)
    start_3y = end_dt - pd.DateOffset(years=3)
    start_1y = end_dt - pd.DateOffset(years=1)
    start_3m = end_dt - pd.DateOffset(months=3)
    start_1m = end_dt - pd.DateOffset(months=1)

    px = df_prices_eur.loc[start_5y:end_dt].ffill()
    bmk = s_bmk_eur.reindex(px.index).ffill()

    px_m, bmk_m = px.resample("ME").last().ffill(), bmk.resample("ME").last().ffill()
    ret_5y_m, bmk_ret_5y_m = px_m.pct_change(), bmk_m.pct_change()

    px_w = px.loc[start_3y:end_dt].resample("W-WED").last().ffill()
    bmk_w = bmk.loc[start_3y:end_dt].resample("W-WED").last().ffill()
    ret_3y_w, bmk_ret_3y_w = px_w.pct_change(), bmk_w.pct_change()

    ret_3y_d = px.loc[start_3y:end_dt].pct_change()
    ret_1y_d = px.loc[start_1y:end_dt].pct_change()
    bmk_ret_1y_d = bmk.loc[start_1y:end_dt].pct_change()
    ret_3m_d = px.loc[start_3m:end_dt].pct_change()
    bmk_ret_3m_d = bmk.loc[start_3m:end_dt].pct_change()
    ret_1m_d = px.loc[start_1m:end_dt].pct_change()
    bmk_ret_1m_d = bmk.loc[start_1m:end_dt].pct_change()

    valid_tickers = [t for t in weights_map.keys() if t in ret_3y_d.columns]
    if not valid_tickers:
        return pd.DataFrame(), {}

    w_vec = np.array([weights_map[t] for t in valid_tickers], dtype=float)
    cov_3y = ret_3y_d[valid_tickers].cov() * 260.0
    port_var_3y = float(w_vec.T @ cov_3y.to_numpy() @ w_vec)
    port_vol_3y = np.sqrt(port_var_3y) if port_var_3y > 0 else np.nan
    marg_vol_contrib = (cov_3y.to_numpy() @ w_vec) / port_vol_3y if (port_vol_3y and port_vol_3y > 0) else np.zeros_like(w_vec)

    per_ticker_rows = []
    for idx, tkr in enumerate(valid_tickers):
        w = weights_map[tkr]
        b_5y_m = _ols_beta(bmk_ret_5y_m, ret_5y_m[tkr], min_obs=24)
        b_3y_w_raw = _ols_beta(bmk_ret_3y_w, ret_3y_w[tkr], min_obs=52)
        b_3y_w_adj = (2.0 / 3.0) * b_3y_w_raw + (1.0 / 3.0) * 1.0 if pd.notna(b_3y_w_raw) else np.nan
        b_1y_d = _ols_beta(bmk_ret_1y_d, ret_1y_d[tkr], min_obs=120)
        b_1y_dim = _dimson_beta(bmk_ret_1y_d, ret_1y_d[tkr], min_obs=120)
        b_3m_d = _ols_beta(bmk_ret_3m_d, ret_3m_d[tkr], min_obs=30)
        b_1m_d = _ols_beta(bmk_ret_1m_d, ret_1m_d[tkr], min_obs=12)

        r3 = ret_3y_d[tkr].dropna()
        vol_3y = float(r3.std(ddof=1) * np.sqrt(260)) if len(r3) >= 120 else np.nan
        var_95_1d = float(np.percentile(r3, 5)) if len(r3) >= 60 else np.nan

        s3 = px[tkr].loc[start_3y:end_dt].dropna()
        mdd_3y = float(((s3 / s3.cummax()) - 1.0).min()) if not s3.empty else np.nan

        per_ticker_rows.append({
            "Ticker": tkr,
            "Beta": b_3y_w_adj,
            "Beta 5Y (M)": b_5y_m,
            "Beta 1Y (D)": b_1y_d,
            "Beta 1Y Dimson": b_1y_dim,
            "Beta 3M (D)": b_3m_d,
            "Beta 1M (D)": b_1m_d,
            "Volatility": vol_3y,
            "Volatility Contribution": w * marg_vol_contrib[idx],
            "Max Drawdown": mdd_3y,
            "VaR": var_95_1d,
        })

    df_ticker_risk = pd.DataFrame(per_ticker_rows).set_index("Ticker")

    cash_weight = max(0.0, 1.0 - pct_invested)
    rf_3y_d = s_rf_daily.reindex(ret_3y_d.index).fillna(0.0)

    port_ret_3y_d = (ret_3y_d[valid_tickers].fillna(0.0) @ w_vec) + (cash_weight * rf_3y_d)
    port_ret_3y_d = port_ret_3y_d.iloc[1:]

    port_nav_3y = 100.0 * (1.0 + port_ret_3y_d).cumprod()
    port_mdd_3y = float(((port_nav_3y / port_nav_3y.cummax()) - 1.0).min())

    port_ret_1y_d = port_ret_3y_d.loc[start_1y:end_dt]
    rf_1y_d = rf_3y_d.loc[port_ret_1y_d.index]
    excess_ret_1y_d = port_ret_1y_d - rf_1y_d

    ann_return_1y = float((1.0 + port_ret_1y_d).prod() ** (260.0 / max(len(port_ret_1y_d), 1)) - 1.0)
    ann_rf_1y = float((1.0 + rf_1y_d).prod() ** (260.0 / max(len(rf_1y_d), 1)) - 1.0)
    ann_vol_1y = float(port_ret_1y_d.std(ddof=1) * np.sqrt(260))

    downside_diff = np.minimum(0.0, excess_ret_1y_d)
    downside_dev_1y = float(np.sqrt(np.mean(downside_diff ** 2)) * np.sqrt(260))

    _s_beta = df_ticker_risk["Beta"].dropna()
    _w_beta = pd.Series(weights_map).reindex(_s_beta.index).fillna(0.0)
    port_beta_3y_w = float((_s_beta * _w_beta).sum() / _w_beta.sum()) if _w_beta.sum() > 0 else np.nan

    port_nav_w = port_nav_3y.resample("W-WED").last().ffill()
    port_ret_3y_w = port_nav_w.pct_change().dropna()
    active_ret_w = (port_ret_3y_w - bmk_ret_3y_w.reindex(port_ret_3y_w.index)).dropna()

    tracking_error_3y = float(active_ret_w.std(ddof=1) * np.sqrt(52)) if len(active_ret_w) >= 26 else np.nan
    ann_active_ret_3y = float(active_ret_w.mean() * 52) if len(active_ret_w) >= 26 else np.nan

    sharpe_1y = (ann_return_1y - ann_rf_1y) / ann_vol_1y if ann_vol_1y > 0 else np.nan
    sortino_1y = (ann_return_1y - ann_rf_1y) / downside_dev_1y if downside_dev_1y > 0 else np.nan
    treynor_1y = (ann_return_1y - ann_rf_1y) / port_beta_3y_w if port_beta_3y_w != 0 else np.nan
    info_ratio_3y = ann_active_ret_3y / tracking_error_3y if (tracking_error_3y and tracking_error_3y > 0) else np.nan

    var_95_hist_1d = float(np.percentile(port_ret_3y_d, 5))
    var_99_hist_1d = float(np.percentile(port_ret_3y_d, 1))

    portfolio_summary = {
        "beta": port_beta_3y_w,
        "volatility": port_vol_3y,
        "max_dd": port_mdd_3y,
        "var": var_95_hist_1d,
        "var_99": var_99_hist_1d,
        "sharpe": sharpe_1y,
        "sortino": sortino_1y,
        "treynor": treynor_1y,
        "tracking_error": tracking_error_3y,
        "information_ratio": info_ratio_3y,
    }

    return df_ticker_risk, portfolio_summary
