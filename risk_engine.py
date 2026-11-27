import numpy as np
import pandas as pd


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

import numpy as np
import pandas as pd
import streamlit as st
import yfinance as yf

from market_data_engine import (
    FX_TICKERS,
    load_eur_price_matrix,
    compute_full_risk_analytics,
)
from realtime_stream import get_global_streamer


@st.cache_data(ttl=300)
def _quarter_start_date(dt_ref: pd.Timestamp = None) -> pd.Timestamp:
    now_dt = dt_ref or pd.Timestamp.today()
    q_month = ((now_dt.month - 1) // 3) * 3 + 1
    return pd.Timestamp(year=now_dt.year, month=q_month, day=1)


def get_qtd_reference_prices(tickers: list, db_path: str = "market_risk.duckdb") -> dict:
    """
    Retourne le dernier cours de clôture strictement antérieur au 1er jour du trimestre courant
    (ex. clôture du 30/09/2026 pour le T4 2026) depuis market_risk.duckdb.
    """
    clean_tkrs = sorted({str(t).strip() for t in tickers if t and str(t).strip() and not str(t).upper().startswith("CASH_")})
    if not clean_tkrs:
        return {}
    q_start = _quarter_start_date().strftime("%Y-%m-%d")
    try:
        import duckdb
        con = duckdb.connect(db_path, read_only=True)
        placeholders = ",".join(["?"] * len(clean_tkrs))
        rows = con.execute(
            f"""
            SELECT ticker, close_raw
            FROM (
                SELECT ticker, close_raw,
                       ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY date DESC) AS rn
                FROM market_prices_history
                WHERE ticker IN ({placeholders}) AND date < CAST(? AS DATE) AND close_raw > 0
            )
            WHERE rn = 1
            """,
            clean_tkrs + [q_start],
        ).fetchall()
        con.close()
        return {str(r[0]): float(r[1]) for r in rows if r[1] is not None and float(r[1]) > 0}
    except Exception:
        return {}


def get_fx_rates_df(custom_fx_df: pd.DataFrame = None, db_path: str = "market_risk.duckdb") -> pd.DataFrame:
    if custom_fx_df is not None and not custom_fx_df.empty:
        return custom_fx_df

    streamer = get_global_streamer()
    fx_syms = list(FX_TICKERS.values())
    snap, _ = streamer.get_snapshot(fx_syms)

    # Lecture des derniers fixings et références périodiques dans market_risk.duckdb
    db_fx_last = {}
    db_fx_refs = {}
    try:
        import duckdb
        con = duckdb.connect(db_path, read_only=True)
        placeholders = ",".join(["?"] * len(fx_syms))
        df_hist_fx = con.execute(
            f"""
            SELECT date, ticker, close_raw
            FROM market_prices_history
            WHERE ticker IN ({placeholders}) AND close_raw > 0
            ORDER BY date ASC
            """,
            fx_syms,
        ).fetchall()
        con.close()
        if df_hist_fx:
            df_h = pd.DataFrame(df_hist_fx, columns=["date", "ticker", "close_raw"])
            df_h["date"] = pd.to_datetime(df_h["date"])
            today_ts = pd.Timestamp.today().normalize()
            w_start = today_ts - pd.Timedelta(days=today_ts.weekday())
            m_start = today_ts.replace(day=1)
            q_start = _quarter_start_date(today_ts)
            y_start = today_ts.replace(month=1, day=1)

            for sym, grp in df_h.groupby("ticker"):
                grp = grp.sort_values("date")
                last_val = float(grp["close_raw"].iloc[-1])
                db_fx_last[sym] = last_val
                prev_1d = float(grp["close_raw"].iloc[-2]) if len(grp) >= 2 else last_val
                s_w = grp[grp["date"] < w_start]["close_raw"]
                s_m = grp[grp["date"] < m_start]["close_raw"]
                s_q = grp[grp["date"] < q_start]["close_raw"]
                s_y = grp[grp["date"] < y_start]["close_raw"]
                db_fx_refs[sym] = {
                    "1d": prev_1d,
                    "wtd": float(s_w.iloc[-1]) if not s_w.empty else last_val,
                    "mtd": float(s_m.iloc[-1]) if not s_m.empty else last_val,
                    "qtd": float(s_q.iloc[-1]) if not s_q.empty else last_val,
                    "ytd": float(s_y.iloc[-1]) if not s_y.empty else last_val,
                }
    except Exception:
        pass

    missing_syms = [sym for sym in fx_syms if sym not in snap and sym not in db_fx_last]
    df_fx = pd.DataFrame()
    if missing_syms:
        try:
            df_fx = yf.download(missing_syms, period="5d", interval="1d", progress=False)
        except Exception:
            pass

    defaults = {"USD": 1.09, "GBP": 0.84, "CHF": 0.94, "SEK": 11.4, "NOK": 11.7, "DKK": 7.46, "JPY": 163.0, "CAD": 1.50, "AUD": 1.65}
    rows = [{
        "Devise": "EUR", "Ticker": "EUR", "Last_Price": 1.0,
        "1D %": 0.0, "WTD %": 0.0, "MTD %": 0.0, "QTD %": 0.0, "YTD %": 0.0
    }]
    for ccy, sym in FX_TICKERS.items():
        if sym in snap and snap[sym].get("real_time_price"):
            px = float(snap[sym]["real_time_price"])
        elif sym in db_fx_last:
            px = db_fx_last[sym]
        elif not df_fx.empty and "Close" in df_fx.columns:
            try:
                s = df_fx["Close"][sym].dropna() if len(missing_syms) > 1 else df_fx["Close"].dropna()
                px = float(s.iloc[-1]) if not s.empty else defaults.get(ccy, 1.0)
            except Exception:
                px = defaults.get(ccy, 1.0)
        else:
            px = defaults.get(ccy, 1.0)

        refs = db_fx_refs.get(sym, {})
        rows.append({
            "Devise": ccy,
            "Ticker": sym,
            "Last_Price": round(px, 4),
            "1D %": ((px / refs["1d"]) - 1.0) if refs.get("1d") else 0.0,
            "WTD %": ((px / refs["wtd"]) - 1.0) if refs.get("wtd") else 0.0,
            "MTD %": ((px / refs["mtd"]) - 1.0) if refs.get("mtd") else 0.0,
            "QTD %": ((px / refs["qtd"]) - 1.0) if refs.get("qtd") else 0.0,
            "YTD %": ((px / refs["ytd"]) - 1.0) if refs.get("ytd") else 0.0,
        })

    return pd.DataFrame(rows)


def convert_to_eur(amount_local: float, currency: str, fx_map: dict) -> float:
    curr = (currency or "EUR").strip()
    if curr == "EUR":
        return amount_local
    if curr == "GBp":
        amount_local = amount_local / 100.0
        curr = "GBP"
    rate = float(fx_map.get(curr, 1.0))
    return amount_local / rate if rate != 0 else amount_local


def fetch_realtime_market_data(tickers: list) -> dict:
    clean_tickers = [t.strip() for t in tickers if t and str(t).strip()]
    if not clean_tickers:
        return {}
    streamer = get_global_streamer()
    streamer.start(clean_tickers + list(FX_TICKERS.values()))
    snap, _ = streamer.get_snapshot(clean_tickers)
    return snap


@st.cache_data(ttl=300, show_spinner=False)
def compute_position_risk_metrics(
    tickers: list,
    weights: list,
    benchmark_name: str,
    currencies: list = None,
) -> pd.DataFrame:
    if currencies is None:
        currencies = ["USD"] * len(tickers)
    tkr_ccy_map = dict(zip(tickers, currencies))
    weights_map = dict(zip(tickers, weights))

    df_px_eur, s_bmk_eur, s_rf = load_eur_price_matrix(tkr_ccy_map, benchmark_name=benchmark_name)
    if df_px_eur.empty:
        return pd.DataFrame(
            index=tickers,
            columns=["Beta", "Volatility", "Volatility Contribution", "Max Drawdown", "VaR"],
            dtype=float,
        )

    df_tkr_risk, _ = compute_full_risk_analytics(
        weights_map=weights_map,
        df_prices_eur=df_px_eur,
        s_bmk_eur=s_bmk_eur,
        s_rf_daily=s_rf,
        pct_invested=sum(weights),
    )
    return df_tkr_risk.reindex(tickers)


@st.cache_data(ttl=300, show_spinner=False)
def compute_portfolio_risk_summary(df_calc: pd.DataFrame, pct_invested: float, benchmark_name: str = "MSCI World NR") -> dict:
    if df_calc.empty:
        return {}
    tkr_ccy_map = dict(zip(df_calc["Ticker"], df_calc["Currency"]))
    weights_map = dict(zip(df_calc["Ticker"], df_calc["Weight %"]))

    df_px_eur, s_bmk_eur, s_rf = load_eur_price_matrix(tkr_ccy_map, benchmark_name=benchmark_name)
    if df_px_eur.empty:
        return {"beta": np.nan, "max_dd": np.nan, "volatility": np.nan, "var": np.nan}

    _, summary = compute_full_risk_analytics(
        weights_map=weights_map,
        df_prices_eur=df_px_eur,
        s_bmk_eur=s_bmk_eur,
        s_rf_daily=s_rf,
        pct_invested=pct_invested,
    )
    return summary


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

    # Standard Gestion d'Actifs (UCITS / Institutionnel) : Horizon 1 Mois (21 jours ouvrés glissants) & 1 An (260J)
    port_ret_21d = (1.0 + port_ret_3y_d).rolling(21).apply(np.prod, raw=True) - 1.0
    port_ret_21d = port_ret_21d.dropna()
    if len(port_ret_21d) >= 30:
        var_95_1m = float(np.percentile(port_ret_21d, 5))
        var_99_1m = float(np.percentile(port_ret_21d, 1))
        cvar_95_1m = float(port_ret_21d[port_ret_21d <= var_95_1m].mean())
        cvar_99_1m = float(port_ret_21d[port_ret_21d <= var_99_1m].mean())
    else:
        var_95_1m = float(np.percentile(port_ret_3y_d, 5)) * np.sqrt(21.0)
        var_99_1m = float(np.percentile(port_ret_3y_d, 1)) * np.sqrt(21.0)
        cvar_95_1m = float(port_ret_3y_d[port_ret_3y_d <= np.percentile(port_ret_3y_d, 5)].mean()) * np.sqrt(21.0)
        cvar_99_1m = float(port_ret_3y_d[port_ret_3y_d <= np.percentile(port_ret_3y_d, 1)].mean()) * np.sqrt(21.0)

    # Horizon 1 An (260J) : VaR/CVaR 95% via rendements glissants 252J (ou scaling sqrt(252) si historique < 2Y)
    port_ret_1y_roll = (1.0 + port_ret_3y_d).rolling(252).apply(np.prod, raw=True) - 1.0
    port_ret_1y_roll = port_ret_1y_roll.dropna()
    if len(port_ret_1y_roll) >= 60:
        var_95_1y = float(np.percentile(port_ret_1y_roll, 5))
        cvar_95_1y = float(port_ret_1y_roll[port_ret_1y_roll <= var_95_1y].mean())
    else:
        var_95_1y = var_95_1m * np.sqrt(12.0)
        cvar_95_1y = cvar_95_1m * np.sqrt(12.0)

    bmk_1y_aligned = bmk_ret_1y_d.reindex(port_ret_1y_d.index).fillna(0.0)
    ann_bmk_1y = float((1.0 + bmk_1y_aligned).prod() ** (260.0 / max(len(bmk_1y_aligned), 1)) - 1.0) if len(bmk_1y_aligned) >= 20 else np.nan
    active_ret_1y = float(ann_return_1y - ann_bmk_1y) if np.isfinite(ann_bmk_1y) else np.nan
    jensen_alpha_1y = float((ann_return_1y - ann_rf_1y) - port_beta_3y_w * (ann_bmk_1y - ann_rf_1y)) if np.isfinite(ann_bmk_1y) else np.nan

    portfolio_summary = {
        "beta": port_beta_3y_w,
        "volatility": port_vol_3y,
        "max_dd": port_mdd_3y,
        "var": var_95_1m,
        "cvar_95": cvar_95_1m,
        "var_99": var_99_1m,
        "cvar_99": cvar_99_1m,
        "var_95_1y": var_95_1y,
        "cvar_95_1y": cvar_95_1y,
        "sharpe": sharpe_1y,
        "sortino": sortino_1y,
        "treynor": treynor_1y,
        "tracking_error": tracking_error_3y,
        "information_ratio": info_ratio_3y,
        "alpha": jensen_alpha_1y,
        "active_return": active_ret_1y,
    }

    return df_ticker_risk, portfolio_summary


def get_benchmark_live_perf_eur(benchmark_name: str, fx_map: dict, db_path: str = "market_risk.duckdb") -> dict:
    """
    Calcule les niveaux et performances Total Return en EUR (1D, WTD, MTD, QTD, YTD)
    du proxy benchmark (ex. URTH pour MSCI World NR / MSDEWIN Index) depuis market_risk.duckdb
    combiné au dernier cours temps réel.
    """
    from market_data_engine import BENCHMARK_PROXIES
    sym = BENCHMARK_PROXIES.get(benchmark_name, benchmark_name)
    is_eur_native = sym.endswith((".AS", ".PA", ".DE", ".MI", ".MC", ".BR", ".VI", ".HE", ".IR", ".LS"))

    try:
        import duckdb
        con = duckdb.connect(db_path, read_only=True)
        rows = con.execute(
            "SELECT date, adj_close FROM market_prices_history WHERE ticker = ? AND adj_close > 0 ORDER BY date ASC",
            [sym],
        ).fetchall()
        df_fx = con.execute(
            "SELECT date, close_raw FROM market_prices_history WHERE ticker = 'EURUSD=X' AND close_raw > 0 ORDER BY date ASC"
        ).fetchall()
        con.close()
        if not rows:
            return {}

        s_px = pd.Series({pd.to_datetime(r[0]): float(r[1]) for r in rows}).sort_index()
        if not is_eur_native and df_fx:
            s_fx = pd.Series({pd.to_datetime(r[0]): float(r[1]) for r in df_fx}).sort_index()
            s_fx_aligned = s_fx.reindex(s_px.index).ffill().bfill()
            s_eur = (s_px / s_fx_aligned).dropna()
        else:
            s_eur = s_px

        if s_eur.empty:
            return {}

        last_close_eur = float(s_eur.iloc[-1])
        prev_close_eur = float(s_eur.iloc[-2]) if len(s_eur) >= 2 else last_close_eur

        # Tentative de récupération du cours temps réel du benchmark
        rt_eur = last_close_eur
        streamer = get_global_streamer()
        snap, _ = streamer.get_snapshot([sym])
        if sym in snap and snap[sym].get("real_time_price"):
            rt_local = float(snap[sym]["real_time_price"])
            if is_eur_native:
                rt_eur = rt_local
            else:
                usd_rate = float(fx_map.get("USD", 1.09))
                if usd_rate > 0:
                    rt_eur = rt_local / usd_rate

        today_ts = pd.Timestamp.today().normalize()
        w_start = today_ts - pd.Timedelta(days=today_ts.weekday())
        m_start = today_ts.replace(day=1)
        q_start = _quarter_start_date(today_ts)
        y_start = today_ts.replace(month=1, day=1)

        def _ref(dt_cut):
            sub = s_eur[s_eur.index < dt_cut]
            return float(sub.iloc[-1]) if not sub.empty else last_close_eur

        ref_w = _ref(w_start)
        ref_m = _ref(m_start)
        ref_q = _ref(q_start)
        ref_y = _ref(y_start)

        # Si le dernier point DB est d'aujourd'hui et qu'on n'a pas de tick live distinct,
        # la perf 1D se mesure par rapport à prev_close_eur
        base_1d = prev_close_eur if abs(rt_eur - last_close_eur) < 1e-6 else last_close_eur

        return {
            "proxy_ticker": sym,
            "real_time_price": rt_eur,
            "last_close_price": last_close_eur,
            "perf_1d": (rt_eur / base_1d) - 1.0 if base_1d > 0 else 0.0,
            "perf_wtd": (rt_eur / ref_w) - 1.0 if ref_w > 0 else 0.0,
            "perf_mtd": (rt_eur / ref_m) - 1.0 if ref_m > 0 else 0.0,
            "perf_qtd": (rt_eur / ref_q) - 1.0 if ref_q > 0 else 0.0,
            "perf_ytd": (rt_eur / ref_y) - 1.0 if ref_y > 0 else 0.0,
        }
    except Exception:
        return {}


def get_all_period_ref_prices_eur(
    tickers: list,
    currencies: list,
    fx_map_live: dict,
    db_path: str = "market_risk.duckdb",
) -> dict:
    """
    Calcule pour chaque ticker (y compris CASH_<CCY>) ses prix de référence en EUR
    sur 1D, WTD, MTD, QTD, YTD ainsi que son dernier cours de clôture DB (fallback si streamer vide),
    en intégrant l'évolution historique des taux de change EUR*=X.
    Retourne: {ticker: {"last_db_local": float, "ref_1d_eur": float, "ref_wtd_eur": float, ...}}
    """
    import duckdb
    from market_data_engine import FX_TICKERS

    clean_pairs = []
    for t, c in zip(tickers, currencies):
        if t and str(t).strip():
            clean_pairs.append((str(t).strip(), (str(c).strip() if c else "EUR")))

    if not clean_pairs:
        return {}

    eq_tkrs = sorted({t for t, _ in clean_pairs if not t.upper().startswith("CASH_")})
    fx_syms = list(FX_TICKERS.values())
    all_syms = eq_tkrs + fx_syms

    try:
        con = duckdb.connect(db_path, read_only=True)
        placeholders = ",".join(["?"] * len(all_syms))
        rows = con.execute(
            f"""
            SELECT date, ticker, close_raw
            FROM market_prices_history
            WHERE ticker IN ({placeholders}) AND close_raw > 0
            ORDER BY date ASC
            """,
            all_syms,
        ).fetchall()
        con.close()
    except Exception:
        return {}

    if not rows:
        return {}

    df_h = pd.DataFrame(rows, columns=["date", "ticker", "close_raw"])
    df_h["date"] = pd.to_datetime(df_h["date"])
    piv = df_h.pivot_table(index="date", columns="ticker", values="close_raw", aggfunc="last").sort_index()

    today_ts = pd.Timestamp.today().normalize()
    w_start = today_ts - pd.Timedelta(days=today_ts.weekday())
    m_start = today_ts.replace(day=1)
    q_start = _quarter_start_date(today_ts)
    y_start = today_ts.replace(month=1, day=1)

    def _get_fx_series(ccy: str) -> pd.Series:
        curr = (ccy or "EUR").strip()
        if curr == "EUR":
            return pd.Series(1.0, index=piv.index)
        if curr == "GBp":
            curr = "GBP"
        sym = FX_TICKERS.get(curr)
        if sym and sym in piv.columns:
            s = piv[sym].ffill().bfill()
            if s.notna().any():
                return s
        live_r = float(fx_map_live.get(curr, 1.0)) or 1.0
        return pd.Series(live_r, index=piv.index)

    out = {}
    for tkr, ccy in clean_pairs:
        curr = (ccy or "EUR").strip()
        scale = 100.0 if curr == "GBp" else 1.0
        s_fx = _get_fx_series(curr)

        if tkr.upper().startswith("CASH_"):
            s_eur = (1.0 / s_fx).dropna()
            last_local = 1.0
        else:
            if tkr not in piv.columns or piv[tkr].dropna().empty:
                continue
            s_loc = piv[tkr].dropna()
            last_local = float(s_loc.iloc[-1])
            s_fx_al = s_fx.reindex(s_loc.index).ffill().bfill()
            s_eur = ((s_loc / scale) / s_fx_al).dropna()

        if s_eur.empty:
            continue

        last_eur = float(s_eur.iloc[-1])
        # Si le dernier point DB est d'aujourd'hui, la référence 1D est l'avant-dernière clôture
        if len(s_eur) >= 2 and s_eur.index[-1].normalize() >= today_ts:
            ref_1d = float(s_eur.iloc[-2])
        elif len(s_eur) >= 2:
            ref_1d = float(s_eur.iloc[-2])
        else:
            ref_1d = last_eur

        def _ref_before(dt_cut):
            sub = s_eur[s_eur.index < dt_cut]
            return float(sub.iloc[-1]) if not sub.empty else last_eur

        out[tkr] = {
            "last_db_local": last_local,
            "last_db_eur": last_eur,
            "ref_1d_eur": ref_1d,
            "ref_wtd_eur": _ref_before(w_start),
            "ref_mtd_eur": _ref_before(m_start),
            "ref_qtd_eur": _ref_before(q_start),
            "ref_ytd_eur": _ref_before(y_start),
        }

    return out
