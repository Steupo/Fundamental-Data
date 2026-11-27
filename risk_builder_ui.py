import uuid
from datetime import datetime
import numpy as np
import pandas as pd
import duckdb
import streamlit as st
import plotly.graph_objects as go
from scipy.optimize import minimize

from market_data_engine import load_eur_price_matrix, FX_TICKERS
from realtime_stream import get_global_streamer

HORIZON_OFFSETS = {
    "1 mois": pd.DateOffset(months=1),
    "3 mois": pd.DateOffset(months=3),
    "6 mois": pd.DateOffset(months=6),
    "1 an": pd.DateOffset(years=1),
    "2 ans": pd.DateOffset(years=2),
    "3 ans": pd.DateOffset(years=3),
    "5 ans": pd.DateOffset(years=5),
    "10 ans": pd.DateOffset(years=10),
}

BENCHMARK_PROFILES = {
    "MSCI World (IWDA.AS / URTH)": {
        "tickers": ["IWDA.AS", "URTH", "CW8.PA", "SPY"],
        "fx": {"USD": 71.5, "EUR": 8.6, "JPY": 5.5, "GBP": 3.6, "CAD": 3.0, "CHF": 2.4, "AUD": 1.8, "SEK": 0.9, "DKK": 0.8, "Autres": 1.9},
        "gics_l3": {
            "Semiconductors & Semiconductor Equipment": 13.51, "Banks": 7.34, "Software": 6.95,
            "Technology Hardware, Storage & Peripherals": 5.99, "Interactive Media & Services": 5.30,
            "Pharmaceuticals": 4.40, "Oil, Gas & Consumable Fuels": 3.97, "Capital Markets": 3.20,
            "Broadline Retail": 3.13, "Insurance": 2.79, "Financial Services": 2.56,
            "Aerospace & Defense": 2.48, "Machinery": 1.90, "Automobiles": 1.77,
            "Biotechnology": 1.75, "Metals & Mining": 1.66, "Electrical Equipment": 1.66,
            "Consumer Staples Distribution & Retail": 1.54, "Electric Utilities": 1.47,
            "Hotels, Restaurants & Leisure": 1.40, "Health Care Equipment & Supplies": 1.34,
            "Specialty Retail": 1.23, "Chemicals": 1.23, "Health Care Providers & Services": 1.22,
            "IT Services": 1.08, "Electronic Equipment, Instruments & Components": 1.06,
            "Communications Equipment": 1.03, "Beverages": 1.00, "Entertainment": 0.98,
            "Diversified Telecommunication Services": 0.94, "Ground Transportation": 0.87,
            "Trading Companies & Distributors": 0.80, "Life Sciences Tools & Services": 0.71,
            "Food Products": 0.71, "Professional Services": 0.68, "Industrial Conglomerates": 0.67,
            "Tobacco": 0.65, "Multi-Utilities": 0.62, "Household Products": 0.61,
            "Textiles, Apparel & Luxury Goods": 0.55, "Specialized REITs": 0.51,
            "Construction & Engineering": 0.45, "Building Products": 0.43,
            "Household Durables": 0.41, "Commercial Services & Supplies": 0.41,
            "Wireless Telecommunication Services": 0.41, "Consumer Finance": 0.39,
            "Personal Care Products": 0.38, "Air Freight & Logistics": 0.32,
            "Energy Equipment & Services": 0.24, "Construction Materials": 0.24,
            "Real Estate Management & Development": 0.24, "Health Care REITs": 0.24,
            "Retail REITs": 0.22, "Industrial REITs": 0.21, "Media": 0.20,
            "Automobile Components": 0.16, "Independent Power and Renewable Electricity Producers": 0.14,
            "Gas Utilities": 0.12, "Residential REITs": 0.12, "Distributors": 0.10,
            "Containers & Packaging": 0.09, "Marine Transportation": 0.09,
            "Transportation Infrastructure": 0.08, "Passenger Airlines": 0.07,
            "Water Utilities": 0.06, "Health Care Technology": 0.05,
            "Paper & Forest Products": 0.04, "Diversified REITs": 0.04,
            "Leisure Products": 0.04, "Mortgage Real Estate Investment Trusts": 0.02,
            "Office REITs": 0.01, "Diversified Consumer Services": 0.01,
        },
    },
    "S&P 500 (SPY / VOO)": {
        "tickers": ["SPY", "VOO", "IVV", "^GSPC"],
        "fx": {"USD": 100.0},
        "gics_l3": {
            "Semiconductors & Semiconductor Equipment": 15.20, "Software": 10.40,
            "Technology Hardware, Storage & Peripherals": 7.80, "Interactive Media & Services": 7.40,
            "Banks": 4.90, "Pharmaceuticals": 4.60, "Broadline Retail": 4.30,
            "Financial Services": 3.80, "Capital Markets": 3.40,
            "Oil, Gas & Consumable Fuels": 3.30, "Health Care Equipment & Supplies": 2.60,
            "Health Care Providers & Services": 2.50, "Aerospace & Defense": 2.30,
            "Insurance": 2.20, "Biotechnology": 2.10, "Specialty Retail": 1.90,
            "Machinery": 1.80, "Hotels, Restaurants & Leisure": 1.80,
            "Automobiles": 1.70, "Electric Utilities": 1.50,
        },
    },
    "STOXX Europe 600 (EXSA.DE / MEUD.PA)": {
        "tickers": ["EXSA.DE", "MEUD.PA", "VGK", "^STOXX"],
        "fx": {"EUR": 53.5, "GBP": 22.8, "CHF": 14.5, "SEK": 4.8, "DKK": 3.4, "NOK": 1.0},
        "gics_l3": {
            "Pharmaceuticals": 11.40, "Banks": 10.80, "Insurance": 6.10,
            "Aerospace & Defense": 5.40, "Oil, Gas & Consumable Fuels": 5.10,
            "Electrical Equipment": 4.60, "Semiconductors & Semiconductor Equipment": 4.30,
            "Textiles, Apparel & Luxury Goods": 4.20, "Food Products": 3.80,
            "Capital Markets": 3.60, "Chemicals": 3.20, "Software": 3.10,
            "Machinery": 2.90, "Electric Utilities": 2.80, "Beverages": 2.60,
            "Metals & Mining": 2.50, "Automobiles": 2.30,
            "Diversified Telecommunication Services": 2.20, "Construction & Engineering": 2.00,
        },
    },
    "Nasdaq 100 (QQQ / UST.PA)": {
        "tickers": ["QQQ", "UST.PA", "^NDX"],
        "fx": {"USD": 98.5, "EUR": 1.0, "GBP": 0.5},
        "gics_l3": {
            "Semiconductors & Semiconductor Equipment": 24.50, "Software": 18.20,
            "Technology Hardware, Storage & Peripherals": 13.80, "Interactive Media & Services": 12.10,
            "Broadline Retail": 7.90, "Biotechnology": 4.20, "Automobiles": 3.40,
            "Beverages": 2.60, "Consumer Staples Distribution & Retail": 2.50,
            "Entertainment": 2.30, "Communications Equipment": 2.10,
            "Hotels, Restaurants & Leisure": 1.80,
        },
    },
}

def _infer_ccy(ticker, raw_ccy):
    if raw_ccy and str(raw_ccy).strip() not in ("", "None", "nan", "N/A"):
        return str(raw_ccy).strip().upper()
    t = str(ticker).upper()
    if t.endswith((".PA", ".DE", ".AS", ".BR", ".MC", ".MI", ".HE", ".IR", ".LS", ".VI", ".F")):
        return "EUR"
    if t.endswith((".L", ".IL")):
        return "USD" if t.endswith(".IL") else "GBP"
    if t.endswith(".SW"):
        return "CHF"
    if t.endswith(".ST"):
        return "SEK"
    if t.endswith(".CO"):
        return "DKK"
    if t.endswith(".OL"):
        return "NOK"
    if t.endswith(".T"):
        return "JPY"
    return "USD"

def _build_live_eur_matrix(tickers_tuple, bench_tickers_tuple, horizon_label, ccy_lookup):
    """Charge la matrice historique Total Return en EUR et injecte le tick live en continu."""
    all_tkrs = list(set(tickers_tuple) | set(bench_tickers_tuple))
    if not all_tkrs:
        return pd.DataFrame(), pd.Series(dtype=float)

    # 1. Historique officiel EUR Total Return depuis market_data_engine
    piv_eur = load_eur_price_matrix(all_tkrs, db_path="market_risk.duckdb")
    if piv_eur.empty:
        return pd.DataFrame(), pd.Series(dtype=float)

    piv_eur.index = pd.to_datetime(piv_eur.index)
    piv_eur = piv_eur.sort_index()

    # 2. Injection automatique du dernier tick live du streamer (zéro clic requis)
    streamer = get_global_streamer()
    streamer.start(all_tkrs + list(FX_TICKERS.values()))
    snap_q, _ = streamer.get_snapshot(all_tkrs + list(FX_TICKERS.values()))

    fx_live_eur_per_unit = {"EUR": 1.0}
    for ccy_code, fx_tkr in FX_TICKERS.items():
        q_fx = snap_q.get(fx_tkr, {})
        rate = q_fx.get("real_time_price") or q_fx.get("price")
        if rate and float(rate) > 0:
            fx_live_eur_per_unit[ccy_code] = 1.0 / float(rate)

    today_ts = pd.Timestamp.now().normalize()
    if today_ts not in piv_eur.index:
        piv_eur.loc[today_ts] = np.nan

    for t in all_tkrs:
        q_t = snap_q.get(t, {})
        rt_px = q_t.get("real_time_price") or q_t.get("price")
        if rt_px and float(rt_px) > 0 and t in piv_eur.columns:
            loc_c = ccy_lookup.get(t, _infer_ccy(t, ""))
            fx_mult = fx_live_eur_per_unit.get(loc_c, 1.0)
            piv_eur.loc[today_ts, t] = float(rt_px) * fx_mult

    piv_eur = piv_eur.sort_index()
    max_dt = piv_eur.index.max()
    start_dt = max_dt - HORIZON_OFFSETS.get(horizon_label, pd.DateOffset(years=2))
    piv_eur = piv_eur[piv_eur.index >= start_dt]

    piv_sub = piv_eur[[c for c in tickers_tuple if c in piv_eur.columns]]
    bench_ret = pd.Series(dtype=float)
    avail_b = [b for b in bench_tickers_tuple if b in piv_eur.columns and piv_eur[b].dropna().shape[0] > 15]
    if avail_b:
        bench_ret = piv_eur[avail_b[0]].dropna().pct_change().dropna()

    return piv_sub, bench_ret

def _build_matching_table(port_weights_dict, bench_weights_dict, label_col_name):
    all_keys = sorted(set(port_weights_dict.keys()) | set(bench_weights_dict.keys()))
    rows = []
    for k in all_keys:
        w_p = float(port_weights_dict.get(k, 0.0))
        w_b = float(bench_weights_dict.get(k, 0.0))
        diff_signed = w_p - w_b
        rows.append({
            label_col_name: k,
            "Weight PTF (%)": round(w_p, 2),
            "Weight Index (%)": round(w_b, 3),
            "Écart (+/- %)": round(diff_signed, 3),
            "Difference |Δ| (%)": round(abs(diff_signed), 4),
        })
    df_res = pd.DataFrame(rows)
    if not df_res.empty:
        df_res = df_res.sort_values(by=["Weight PTF (%)", "Weight Index (%)"], ascending=[False, False]).reset_index(drop=True)
    return df_res

def _compute_full_analytics(weights_series, prices_eur_df, bench_ret, univ_df, gics_col, bench_fx_map, bench_gics_map):
    valid_tkrs = [t for t in weights_series.index if t in prices_eur_df.columns and weights_series[t] > 0]
    if not valid_tkrs:
        return None

    w = weights_series[valid_tkrs].astype(float) / 100.0
    invested_weight = float(w.sum())
    cash_weight = max(0.0, 1.0 - invested_weight)

    px = prices_eur_df[valid_tkrs].dropna(how="any")
    rets = px.pct_change().dropna()
    if len(rets) < 10:
        return None

    port_ret = (rets * w).sum(axis=1)
    cum_curve = (1.0 + port_ret).cumprod() * 100.0
    n_days = len(port_ret)
    ann_ret = float((cum_curve.iloc[-1] / 100.0) ** (252.0 / max(n_days, 1)) - 1.0)
    ann_vol = float(port_ret.std() * np.sqrt(252))
    sharpe = (ann_ret - 0.03) / ann_vol if ann_vol > 1e-8 else 0.0

    dd_series = (cum_curve / cum_curve.cummax()) - 1.0
    max_dd = float(dd_series.min())
    var_95 = float(np.percentile(port_ret, 5))

    beta, tracking_error, info_ratio = np.nan, np.nan, np.nan
    bench_curve = pd.Series(dtype=float)
    indiv_betas = {t: np.nan for t in valid_tkrs}

    if not bench_ret.empty:
        aligned = pd.concat([port_ret.rename("p"), bench_ret.rename("b"), rets], axis=1).dropna()
        if len(aligned) >= 10 and aligned["b"].var() > 1e-12:
            b_var = float(aligned["b"].var())
            beta = float(aligned["p"].cov(aligned["b"]) / b_var)
            for t in valid_tkrs:
                indiv_betas[t] = float(aligned[t].cov(aligned["b"]) / b_var)
            active_ret = aligned["p"] - aligned["b"]
            tracking_error = float(active_ret.std() * np.sqrt(252))
            ann_act = float((1.0 + active_ret).prod() ** (252.0 / len(aligned)) - 1.0)
            info_ratio = ann_act / tracking_error if tracking_error > 1e-8 else np.nan
            bench_curve = (1.0 + aligned["b"]).cumprod() * 100.0

    cov_ann = rets.cov() * 252
    port_std = np.sqrt(max(float(np.dot(w.values, np.dot(cov_ann.values, w.values))), 1e-12))
    ctr = w.values * (np.dot(cov_ann.values, w.values) / port_std)
    pct_risk = ctr / port_std

    u_sub = univ_df.set_index("yahoo_ticker")
    df_risk_decomp = pd.DataFrame({
        "Ticker": valid_tkrs,
        "Société": [u_sub.loc[t, "name"] if t in u_sub.index else t for t in valid_tkrs],
        "Devise Locale": [u_sub.loc[t, "currency"] if t in u_sub.index else "USD" for t in valid_tkrs],
        "GICS L3": [u_sub.loc[t, "gics_l3"] if t in u_sub.index else "Non classé" for t in valid_tkrs],
        "Poids Réel (%)": np.round(w.values * 100, 2),
        "Vol. Ann. EUR (%)": np.round(np.sqrt(np.diag(cov_ann.values)) * 100, 2),
        "Bêta Ligne (EUR)": [round(indiv_betas[t], 2) if not np.isnan(indiv_betas[t]) else np.nan for t in valid_tkrs],
        "Contrib. Bêta": [round(w[t] * indiv_betas[t], 3) if not np.isnan(indiv_betas[t]) else np.nan for t in valid_tkrs],
        "Contrib. Risque (%)": np.round(pct_risk * 100, 2),
    }).sort_values("Contrib. Risque (%)", ascending=False)

    port_fx_map, port_gics_map = {}, {}
    for t, wt in w.items():
        ccy = u_sub.loc[t, "currency"] if t in u_sub.index else "USD"
        sec = u_sub.loc[t, gics_col] if t in u_sub.index else "Non classé"
        port_fx_map[ccy] = port_fx_map.get(ccy, 0.0) + wt * 100.0
        port_gics_map[sec] = port_gics_map.get(sec, 0.0) + wt * 100.0

    if cash_weight > 1e-4:
        port_gics_map["Cash / Liquidités non investies"] = cash_weight * 100.0
        port_fx_map["EUR"] = port_fx_map.get("EUR", 0.0) + cash_weight * 100.0

    gics_label = {"gics_l3": "GICS Level 3", "gics_l2": "GICS Level 2", "gics_l1": "GICS Level 1"}[gics_col]
    df_gics_match = _build_matching_table(port_gics_map, bench_gics_map, gics_label)
    df_fx_match = _build_matching_table(port_fx_map, bench_fx_map, "Devise (FX)")

    return {
        "ann_ret": ann_ret, "ann_vol": ann_vol, "sharpe": sharpe, "beta": beta,
        "tracking_error": tracking_error, "info_ratio": info_ratio, "max_dd": max_dd, "var_95": var_95,
        "cum_curve": cum_curve, "bench_curve": bench_curve,
        "df_risk_decomp": df_risk_decomp, "df_gics_match": df_gics_match, "df_fx_match": df_fx_match,
        "active_share_gics": float(df_gics_match["Difference |Δ| (%)"].sum() / 2.0) if not df_gics_match.empty else 0.0,
        "active_share_fx": float(df_fx_match["Difference |Δ| (%)"].sum() / 2.0) if not df_fx_match.empty else 0.0,
        "n_sessions": n_days,
    }

def _render_analytics_block(res, bench_label, gics_col, prefix):
    st.markdown("---")
    r1, r2, r3, r4 = st.columns(4)
    r1.metric("Rendement Ann. (EUR)", f"{res['ann_ret']*100:+.2f} %")
    r2.metric("Volatilité Ann. (EUR)", f"{res['ann_vol']*100:.2f} %")
    r3.metric("Ratio de Sharpe", f"{res['sharpe']:.2f}")
    r4.metric("Max Drawdown", f"{res['max_dd']*100:.2f} %")

    r5, r6, r7, r8 = st.columns(4)
    r5.metric("Bêta (vs Indice EUR)", f"{res['beta']:.2f}" if not np.isnan(res["beta"]) else "N/A")
    r6.metric("Tracking Error", f"{res['tracking_error']*100:.2f} %" if not np.isnan(res["tracking_error"]) else "N/A")
    r7.metric("Active Share Sectoriel", f"{res['active_share_gics']:.2f} %")
    r8.metric("VaR 95% Journalière", f"{res['var_95']*100:.2f} %")

    st.caption(f"Calculs temps réel homogènes en **EUR Total Return** (conversion FX continue + dernier tick live) sur **{res['n_sessions']} séances communes**.")

    fig_c = go.Figure()
    fig_c.add_trace(go.Scatter(x=res["cum_curve"].index, y=res["cum_curve"].values, mode="lines", name="Portefeuille (EUR, Base 100)", line=dict(width=2.5, color="#00CC96")))
    if not res["bench_curve"].empty:
        fig_c.add_trace(go.Scatter(x=res["bench_curve"].index, y=res["bench_curve"].values, mode="lines", name=f"Benchmark ({bench_label.split(' ')[0]} EUR)", line=dict(width=1.8, dash="dot", color="#636EFA")))
    fig_c.update_layout(title="Performance Historique & Live vs Indice de Référence en EUR (Base 100)", height=320, margin=dict(l=10, r=10, t=40, b=10))
    st.plotly_chart(fig_c, use_container_width=True, key=f"{prefix}_perf_chart")

    st.markdown("### 📊 Matching Sectoriel (GICS) & Exposition Devises vs Indice de Référence")
    c_gics, c_fx = st.columns([1.45, 1.0])
    with c_gics:
        st.markdown(f"**Répartition Sectorielle ({gics_col.upper()}) — Active Share : {res['active_share_gics']:.2f} %**")
        st.dataframe(res["df_gics_match"], use_container_width=True, height=440, hide_index=True)
    with c_fx:
        st.markdown(f"**Répartition Devises (Forex) — Active Share FX : {res['active_share_fx']:.2f} %**")
        st.dataframe(res["df_fx_match"], use_container_width=True, height=230, hide_index=True)
        fig_fx = go.Figure(data=[
            go.Bar(name="Weight PTF (%)", x=res["df_fx_match"]["Devise (FX)"], y=res["df_fx_match"]["Weight PTF (%)"], marker_color="#00CC96"),
            go.Bar(name="Weight Index (%)", x=res["df_fx_match"]["Devise (FX)"], y=res["df_fx_match"]["Weight Index (%)"], marker_color="#636EFA"),
        ])
        fig_fx.update_layout(barmode="group", height=220, margin=dict(l=5, r=5, t=25, b=5), title="PTF vs Index par Devise")
        st.plotly_chart(fig_fx, use_container_width=True, key=f"{prefix}_fx_chart")

    with st.expander("🔍 Décomposition du Bêta et du Risque Marginal par Ligne (Audit Transparence)", expanded=True):
        st.dataframe(res["df_risk_decomp"], use_container_width=True, hide_index=True)

def render_risk_portfolio_builder():
    st.title("⚖️ Construction & Optimisation de Portefeuille Ajusté au Risque")
    st.caption("Création ex-nihilo connectée en continu au flux temps réel (EUR Total Return), matching GICS & Devises vs Indice de référence, et optimisation intégrale.")

    con_rc = duckdb.connect("market_risk.duckdb", read_only=True)
    df_univ_rc = con_rc.execute("""
        SELECT yahoo_ticker,
               COALESCE(name, yahoo_ticker) AS name,
               COALESCE(gics_l1, 'Non classé') AS gics_l1,
               COALESCE(gics_l2, 'Non classé') AS gics_l2,
               COALESCE(gics_l3, 'Non classé') AS gics_l3,
               COALESCE(currency, '') AS currency
        FROM investable_universe
        ORDER BY yahoo_ticker
    """).df()
    df_ptfs_rc = con_rc.execute("SELECT id, name FROM user_portfolios ORDER BY created_at DESC").df()
    con_rc.close()

    if not df_univ_rc.empty:
        df_univ_rc["currency"] = [_infer_ccy(r.yahoo_ticker, r.currency) for r in df_univ_rc.itertuples()]
    ccy_lookup = dict(zip(df_univ_rc["yahoo_ticker"], df_univ_rc["currency"]))

    bench_choices = list(BENCHMARK_PROFILES.keys()) + [f"PTF Référence : {r.name} (#{r.id})" for r in df_ptfs_rc.itertuples()]
    cfg1, cfg2, cfg3 = st.columns([1.5, 1.1, 0.9])
    selected_bench_label = cfg1.selectbox("🎯 Indice de Référence (Benchmark)", bench_choices, index=0, key="rc_bench_select")
    gics_granularity = cfg2.selectbox(
        "Granularité Sectorielle GICS",
        ["gics_l3", "gics_l2", "gics_l1"],
        format_func=lambda x: {"gics_l3": "GICS Level 3 (Sub-Industry)", "gics_l2": "GICS Level 2 (Industry Group)", "gics_l1": "GICS Level 1 (Sector)"}[x],
        index=0,
        key="rc_gics_lvl",
    )
    horizon_label = cfg3.selectbox("Fenêtre Historique", list(HORIZON_OFFSETS.keys()), index=4, key="rc_horizon_sel")

    if selected_bench_label.startswith("PTF Référence :"):
        b_uuid = selected_bench_label.split("#")[-1].rstrip(")")
        con_b = duckdb.connect("market_risk.duckdb", read_only=True)
        df_bp = con_b.execute("SELECT ticker, weight FROM user_portfolio_positions WHERE portfolio_id = ?", [b_uuid]).df()
        con_b.close()
        if not df_bp.empty:
            df_bp["weight"] = df_bp["weight"] / df_bp["weight"].sum() * 100.0
            m_df = df_bp.merge(df_univ_rc, left_on="ticker", right_on="yahoo_ticker", how="left")
            bench_fx_weights = m_df.groupby("currency")["weight"].sum().to_dict()
            bench_gics_weights = m_df.groupby(gics_granularity)["weight"].sum().to_dict()
            bench_proxy_tickers = df_bp["ticker"].tolist()
        else:
            bench_fx_weights, bench_gics_weights, bench_proxy_tickers = {}, {}, []
    else:
        prof = BENCHMARK_PROFILES[selected_bench_label]
        bench_fx_weights = dict(prof["fx"])
        bench_proxy_tickers = prof["tickers"]
        if gics_granularity == "gics_l3":
            bench_gics_weights = dict(prof["gics_l3"])
        else:
            map_l3 = df_univ_rc[df_univ_rc["gics_l3"] != "Non classé"].groupby("gics_l3")[gics_granularity].first().to_dict()
            bench_gics_weights = {}
            for k_l3, v_w in prof["gics_l3"].items():
                grp = map_l3.get(k_l3, "Autres / Non mappé")
                bench_gics_weights[grp] = bench_gics_weights.get(grp, 0.0) + v_w

    tab_scratch, tab_quant = st.tabs([
        "✍️ 1. Création de Portefeuille à Partir de Zéro (Temps Réel)",
        "🤖 2. Simulation & Optimisation Intégrale (Base de Données)",
    ])

    with tab_scratch:
        st.subheader("Construction Ex-Nihilo & Risk Management Temps Réel")
        if "scratch_ptf_df" not in st.session_state:
            st.session_state["scratch_ptf_df"] = pd.DataFrame(columns=["Ticker", "Poids (%)"])

        c1, c2, c3 = st.columns([1.8, 1.1, 0.7])
        univ_labels = {f"{r.yahoo_ticker} — {r.name} [{r.currency} | {r.gics_l3}]": r.yahoo_ticker for r in df_univ_rc.itertuples()}
        sel_add = c1.multiselect("Rechercher et ajouter des titres de la base :", options=list(univ_labels.keys()), key="sc_ms_add")
        if c1.button("➕ Ajouter au portefeuille", type="primary", key="btn_sc_add") and sel_add:
            cur = st.session_state["scratch_ptf_df"].copy()
            ex = set(cur["Ticker"].dropna().astype(str))
            new_r = [{"Ticker": univ_labels[lbl], "Poids (%)": 5.0} for lbl in sel_add if univ_labels[lbl] not in ex]
            if new_r:
                st.session_state["scratch_ptf_df"] = pd.concat([cur, pd.DataFrame(new_r)], ignore_index=True)
                st.rerun()

        load_opt = c2.selectbox("Ou pré-remplir depuis un portefeuille :", ["— Portefeuille vierge (0 ligne) —"] + [f"{r.name} (#{r.id})" for r in df_ptfs_rc.itertuples()], key="sc_load_sel")
        if c2.button("📥 Charger / Réinitialiser", key="btn_sc_load"):
            if load_opt.startswith("—"):
                st.session_state["scratch_ptf_df"] = pd.DataFrame(columns=["Ticker", "Poids (%)"])
            else:
                sel_u = load_opt.split("#")[-1].rstrip(")")
                con_m = duckdb.connect("market_risk.duckdb", read_only=True)
                st.session_state["scratch_ptf_df"] = con_m.execute(
                    "SELECT ticker AS Ticker, ROUND(weight * 100, 2) AS 'Poids (%)' FROM user_portfolio_positions WHERE portfolio_id = ?",
                    [sel_u],
                ).df()
                con_m.close()
            st.rerun()

        with c3:
            st.write("")
            if st.button("🗑️ Vider", use_container_width=True, key="btn_sc_clr"):
                st.session_state["scratch_ptf_df"] = pd.DataFrame(columns=["Ticker", "Poids (%)"])
                st.rerun()

        edited_sc = st.data_editor(
            st.session_state["scratch_ptf_df"],
            num_rows="dynamic",
            use_container_width=True,
            column_config={
                "Ticker": st.column_config.SelectboxColumn("Ticker Yahoo", options=df_univ_rc["yahoo_ticker"].tolist(), required=True),
                "Poids (%)": st.column_config.NumberColumn("Pondération (%)", min_value=0.0, max_value=100.0, step=0.25, format="%.2f %%", required=True),
            },
            key="ed_sc_ptf",
        )

        clean_sc = edited_sc.dropna(subset=["Ticker", "Poids (%)"]).copy()
        clean_sc = clean_sc[clean_sc["Poids (%)"] > 0]
        tot_w = float(clean_sc["Poids (%)"].sum()) if not clean_sc.empty else 0.0

        a1, a2, a3 = st.columns([1.2, 1.0, 1.0])
        a1.metric(
            "Somme des poids investis",
            f"{tot_w:.2f} %",
            delta=f"Cash : {max(0.0, 100.0 - tot_w):.2f} %" if tot_w < 99.99 else f"{tot_w - 100.0:+.2f} % vs 100%",
        )
        if a2.button("⚖️ Équipondérer", use_container_width=True, key="btn_sc_eq2") and not clean_sc.empty:
            clean_sc["Poids (%)"] = round(100.0 / len(clean_sc), 2)
            st.session_state["scratch_ptf_df"] = clean_sc
            st.rerun()
        if a3.button("🎯 Normaliser à 100 %", use_container_width=True, key="btn_sc_nrm2") and tot_w > 0:
            clean_sc["Poids (%)"] = np.round(clean_sc["Poids (%)"] / tot_w * 100.0, 2)
            st.session_state["scratch_ptf_df"] = clean_sc
            st.rerun()

        if clean_sc.empty:
            st.info("Ajoute une ou plusieurs valeurs ci-dessus pour démarrer ton portefeuille à partir de zéro et visualiser en temps réel les indicateurs de risque, la répartition GICS et l'exposition devises.")
        else:
            w_ser = clean_sc.groupby("Ticker")["Poids (%)"].sum()
            px_sc, bench_sc = _build_live_eur_matrix(tuple(sorted(w_ser.index.tolist())), tuple(bench_proxy_tickers), horizon_label, ccy_lookup)
            res_sc = _compute_full_analytics(w_ser, px_sc, bench_sc, df_univ_rc, gics_granularity, bench_fx_weights, bench_gics_weights)
            if res_sc:
                _render_analytics_block(res_sc, selected_bench_label, gics_granularity, "sc")
                st.markdown("### 💾 Sauvegarder ce Nouveau Portefeuille")
                sv1, sv2 = st.columns([2.2, 1.0])
                new_ptf_name = sv1.text_input("Nom du portefeuille (ex: Compte titres Croissance, Compte titres Défensif...)", value="Compte titres Croissance", key="sc_sv_name")
                with sv2:
                    st.write("")
                    if st.button("💾 Enregistrer en Base", type="primary", use_container_width=True, key="btn_sc_sv"):
                        if new_ptf_name.strip():
                            con_w = duckdb.connect("market_risk.duckdb")
                            nid = str(uuid.uuid4())
                            con_w.execute("INSERT INTO user_portfolios (id, name, created_at) VALUES (?, ?, ?)", [nid, new_ptf_name.strip(), datetime.utcnow()])
                            wn = w_ser / w_ser.sum()
                            for tk, wt in wn.items():
                                con_w.execute("INSERT INTO user_portfolio_positions (portfolio_id, ticker, weight) VALUES (?, ?, ?)", [nid, tk, float(wt)])
                            con_w.close()
                            st.success(f"✅ Portefeuille '{new_ptf_name.strip()}' sauvegardé (ID : {nid}).")
            else:
                st.warning("Historique de cours commun insuffisant sur les titres saisis pour calculer la matrice de covariance.")

    with tab_quant:
        st.subheader("Simulation & Optimisation Intégrale sur Toute la Base de Données")
        o1, o2, o3, o4 = st.columns(4)
        n_lines_opt = o1.slider("Nombre cible de lignes", 8, 60, 25, 1, key="q_n_lines")
        max_w_opt = o2.slider("Plafond par ligne (%)", 2.0, 20.0, 8.0, 0.5, key="q_max_w") / 100.0
        pen_vol = o3.slider("Poids Volatilité", 0.0, 2.0, 1.0, 0.1, key="q_pen_vol")
        pen_mdd_b = o4.slider("Poids MaxDD & Bêta", 0.0, 2.0, 0.8, 0.1, key="q_pen_mdd")

        f1, f2, f3 = st.columns(3)
        min_eur = f1.slider("Exposition EUR minimum (%)", 0, 100, 0, 5, key="q_min_eur") / 100.0
        max_usd = f2.slider("Plafond exposition USD (%)", 0, 100, 100, 5, key="q_max_usd") / 100.0
        max_sec = f3.slider("Plafond secteur GICS L1 (%)", 10, 100, 35, 5, key="q_max_sec") / 100.0

        if st.button("🚀 Lancer la Simulation Intégrale sur Toute la Base", type="primary", key="btn_q_opt"):
            with st.spinner("Analyse complète de la base DuckDB (EUR Total Return + Live) et résolution du portefeuille optimal..."):
                all_tkrs = df_univ_rc["yahoo_ticker"].tolist()
                px_all, bench_all = _build_live_eur_matrix(tuple(sorted(all_tkrs)), tuple(bench_proxy_tickers), horizon_label, ccy_lookup)
                if not px_all.empty and px_all.shape[1] >= 5:
                    px_clean = px_all.dropna(axis=1, thresh=int(len(px_all) * 0.85)).ffill().bfill()
                    rets_all = px_clean.pct_change().dropna()
                    ann_r = (1.0 + rets_all.mean()) ** 252 - 1.0
                    ann_v = rets_all.std() * np.sqrt(252)
                    cum_a = (1.0 + rets_all).cumprod()
                    mdd_a = ((cum_a / cum_a.cummax()) - 1.0).min().abs()
                    betas_a = pd.Series(1.0, index=rets_all.columns)
                    if not bench_all.empty:
                        al = pd.concat([rets_all, bench_all.rename("__B__")], axis=1).dropna()
                        if len(al) > 20 and al["__B__"].var() > 1e-10:
                            bv = al["__B__"].var()
                            for c in rets_all.columns:
                                betas_a[c] = max(0.15, al[c].cov(al["__B__"]) / bv)

                    score_i = (ann_r - 0.03) / (pen_vol * ann_v + pen_mdd_b * (0.5 * mdd_a + 0.5 * betas_a * 0.15)).replace(0, 1e-6)
                    cand_cols = score_i.sort_values(ascending=False).head(min(len(score_i), max(n_lines_opt * 3, 60))).index.tolist()
                    rets_sub = rets_all[cand_cols]
                    mu = ((1.0 + rets_sub.mean()) ** 252 - 1.0).values
                    cov_m = (rets_sub.cov() * 252).values
                    b_sub, mdd_sub = betas_a[cand_cols].values, mdd_a[cand_cols].values
                    n_c = len(cand_cols)

                    u_idx = df_univ_rc.set_index("yahoo_ticker")
                    is_eur = np.array([1.0 if (t in u_idx.index and u_idx.loc[t, "currency"] == "EUR") else 0.0 for t in cand_cols])
                    is_usd = np.array([1.0 if (t in u_idx.index and u_idx.loc[t, "currency"] == "USD") else 0.0 for t in cand_cols])
                    sec_cons = []
                    for s_name in set(u_idx.loc[t, "gics_l1"] for t in cand_cols if t in u_idx.index):
                        s_mask = np.array([1.0 if (t in u_idx.index and u_idx.loc[t, "gics_l1"] == s_name) else 0.0 for t in cand_cols])
                        sec_cons.append({"type": "ineq", "fun": lambda w, m=s_mask: max_sec - np.dot(w, m)})

                    def _obj(w):
                        pr = float(np.dot(w, mu))
                        pv = float(np.sqrt(max(np.dot(w, np.dot(cov_m, w)), 1e-10)))
                        pb, pd_v = float(np.dot(w, b_sub)), float(np.dot(w, mdd_sub))
                        return -((pr - 0.03) / max(pen_vol * pv + pen_mdd_b * (0.5 * pd_v + 0.5 * pb * 0.15), 1e-8))

                    cons = [
                        {"type": "eq", "fun": lambda w: np.sum(w) - 1.0},
                        {"type": "ineq", "fun": lambda w: np.dot(w, is_eur) - min_eur},
                        {"type": "ineq", "fun": lambda w: max_usd - np.dot(w, is_usd)},
                    ] + sec_cons
                    bnds = [(0.0, max(max_w_opt, 1.0 / max(1, n_lines_opt) + 0.01)) for _ in range(n_c)]
                    w0 = np.ones(n_c) / n_c
                    res_m = minimize(_obj, w0, method="SLSQP", bounds=bnds, constraints=cons, options={"maxiter": 500})
                    s_best = pd.Series(res_m.x if res_m.success else w0, index=cand_cols).sort_values(ascending=False)
                    s_best = s_best[s_best > 0.002].head(n_lines_opt)
                    st.session_state["q_opt_res"] = s_best / s_best.sum()
                    st.session_state["q_opt_cnt"] = px_clean.shape[1]

        if "q_opt_res" in st.session_state:
            s_best = st.session_state["q_opt_res"]
            st.success(f"Simulation réalisée sur {st.session_state.get('q_opt_cnt', 0)} titres éligibles $\\rightarrow$ {len(s_best)} lignes optimales.")
            px_o, bench_o = _build_live_eur_matrix(tuple(sorted(s_best.index.tolist())), tuple(bench_proxy_tickers), horizon_label, ccy_lookup)
            res_o = _compute_full_analytics(s_best * 100.0, px_o, bench_o, df_univ_rc, gics_granularity, bench_fx_weights, bench_gics_weights)
            if res_o:
                u_q = df_univ_rc.set_index("yahoo_ticker")
                st.dataframe(pd.DataFrame({
                    "Ticker": s_best.index,
                    "Société": [u_q.loc[t, "name"] if t in u_q.index else t for t in s_best.index],
                    "Secteur GICS L3": [u_q.loc[t, "gics_l3"] if t in u_q.index else "Non classé" for t in s_best.index],
                    "Devise": [u_q.loc[t, "currency"] if t in u_q.index else "USD" for t in s_best.index],
                    "Poids Optimal (%)": np.round(s_best.values * 100, 2),
                }), use_container_width=True, hide_index=True)
                _render_analytics_block(res_o, selected_bench_label, gics_granularity, "opt")

                st.markdown("### 💾 Enregistrer ce Portefeuille Optimal en Base")
                sq1, sq2 = st.columns([2.2, 1.0])
                q_sv_name = sq1.text_input("Nom du portefeuille optimisé", value="Compte titres Optimal Risk-Return", key="q_sv_name")
                with sq2:
                    st.write("")
                    if st.button("💾 Enregistrer en Base", type="primary", use_container_width=True, key="btn_q_sv"):
                        if q_sv_name.strip():
                            con_w = duckdb.connect("market_risk.duckdb")
                            nid = str(uuid.uuid4())
                            con_w.execute("INSERT INTO user_portfolios (id, name, created_at) VALUES (?, ?, ?)", [nid, q_sv_name.strip(), datetime.utcnow()])
                            for tk, wt in s_best.items():
                                con_w.execute("INSERT INTO user_portfolio_positions (portfolio_id, ticker, weight) VALUES (?, ?, ?)", [nid, tk, float(wt)])
                            con_w.close()
                            st.success(f"✅ Portefeuille '{q_sv_name.strip()}' sauvegardé (ID : {nid}).")
