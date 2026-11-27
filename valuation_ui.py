from datetime import datetime
import numpy as np
import pandas as pd
import duckdb
import streamlit as st

from quant_scoring_engine import (
    get_shared_peers,
    save_shared_peers,
    extract_company_raw_metrics,
    compute_quant_scores_for_company,
    load_dcf_model_db,
)
from valuation_models import (
    FUND_DB_PATH,
    save_valuation_state_db,
    load_valuation_state_db,
    extract_valuation_inputs_for_ticker,
    compute_peer_multiples_sensitivity_grid,
    compute_rim_and_ddm,
)

VALUATION_SUBVIEWS = [
    "📊 Synthèse de Valorisation (Matrice Globale)",
    "📐 Valorisation DCF (Consolidé & Divisions)",
    "🏢 Valorisation Multiples Peers",
    "🌐 Valorisation Multiples Forward vs Secteur",
    "⏱️ Valorisation Multiples PE Actualisé",
    "🏦 Valorisation RIM (Price-to-Book)",
    "💵 Valorisation Dividend Discount Model (DDM)",
]

def _unpack_10k_10q(raw_res):
    """Extrait proprement (df_10k, df_10q) quelle que soit la structure de retour de load_company_data."""
    if isinstance(raw_res, pd.DataFrame):
        return raw_res, pd.DataFrame()
    if isinstance(raw_res, (tuple, list)):
        dfs = []
        for item in raw_res:
            if isinstance(item, pd.DataFrame):
                dfs.append(item)
            elif isinstance(item, (tuple, list)):
                for sub in item:
                    if isinstance(sub, pd.DataFrame):
                        dfs.append(sub)
        df_k = dfs[0] if len(dfs) > 0 else pd.DataFrame()
        df_q = dfs[1] if len(dfs) > 1 else pd.DataFrame()
        return df_k, df_q
    return pd.DataFrame(), pd.DataFrame()

@st.cache_data(ttl=600, show_spinner=False)
def _get_sector_gics_l3_averages(selected_ticker: str) -> dict:
    """Calcule les multiples moyens du secteur GICS Niveau 3 de la société cible à partir de la base."""
    try:
        from Screener import load_market_universe_map, build_company_sheets
        univ_map = load_market_universe_map()
        t_info = univ_map.get(selected_ticker, {})
        gics_l3 = t_info.get("gics_l3")
        if not gics_l3 or gics_l3 == "NC":
            return {"gics_l3": "NC", "count": 0}
        same_sector_tickers = [tk for tk, inf in univ_map.items() if inf.get("gics_l3") == gics_l3]
        pe_l, ebitda_l, ebit_l, fcf_l, ps_l = [], [], [], [], []
        for tk in same_sector_tickers[:40]:
            inf = univ_map.get(tk, {})
            if inf.get("pe_trailing") and 0 < float(inf["pe_trailing"]) < 150:
                pe_l.append(float(inf["pe_trailing"]))
            if inf.get("ev_ebitda") and 0 < float(inf["ev_ebitda"]) < 100:
                ebitda_l.append(float(inf["ev_ebitda"]))
            if inf.get("ev_ebit") and 0 < float(inf["ev_ebit"]) < 120:
                ebit_l.append(float(inf["ev_ebit"]))
            if inf.get("ev_fcf") and 0 < float(inf["ev_fcf"]) < 150:
                fcf_l.append(float(inf["ev_fcf"]))
            if inf.get("ev_revenue") and 0 < float(inf["ev_revenue"]) < 50:
                ps_l.append(float(inf["ev_revenue"]))
        return {
            "gics_l3": gics_l3,
            "count": len(same_sector_tickers),
            "PER": float(np.mean(pe_l)) if pe_l else np.nan,
            "EV/EBITDA": float(np.mean(ebitda_l)) if ebitda_l else np.nan,
            "EV/EBIT": float(np.mean(ebit_l)) if ebit_l else np.nan,
            "EV/FCF": float(np.mean(fcf_l)) if fcf_l else np.nan,
            "P/Sales": float(np.mean(ps_l)) if ps_l else np.nan,
        }
    except Exception:
        return {"gics_l3": "NC", "count": 0}

@st.cache_data(ttl=300, show_spinner=False)
def _compute_scoring_proxy_ratio(selected_ticker: str, peers_tuple: tuple) -> tuple:
    """Calcule (Note Globale Société, Moyenne Note Globale Peers, Ratio Proxy = Note Société / Moyenne Peers)."""
    try:
        from Screener import load_market_universe_map
        univ_map = load_market_universe_map()
        from app import load_company_data as load_company_data_fn
        all_tks = [selected_ticker] + [p for p in peers_tuple if p != selected_ticker]
        extracted = {}
        for tk in all_tks:
            df_k, df_q = _unpack_10k_10q(load_company_data_fn(tk))
            if not df_k.empty:
                extracted[tk] = extract_company_raw_metrics(tk, df_k, df_q, univ_map.get(tk, {}))
        if selected_ticker not in extracted:
            return np.nan, np.nan, 1.0
        t_bundle = compute_quant_scores_for_company(selected_ticker, peers, extracted)
        t_score = t_bundle.get("global_score", np.nan)
        p_scores = []
        for p in peers_tuple:
            if p in extracted:
                pb = compute_quant_scores_for_company(p, [x for x in all_tks if x != p], extracted)
                if pd.notna(pb.get("global_score")):
                    p_scores.append(float(pb["global_score"]))
        p_mean = float(np.mean(p_scores)) if p_scores else np.nan
        ratio = (float(t_score) / p_mean) if (pd.notna(t_score) and pd.notna(p_mean) and p_mean > 0) else 1.0
        return t_score, p_mean, round(ratio, 3)
    except Exception:
        return np.nan, np.nan, 1.0

def render_valuation_module(
    subview: str,
    selected_ticker: str,
    company_names: dict,
    extracted_tickers: list,
    df_10k: pd.DataFrame,
    df_10q: pd.DataFrame,
    load_company_data_fn,
):
    """Point d'entrée unifié des 6 modules de valorisation hors DCF."""
    if df_10k.empty:
        st.error("Données 10-K requises pour exécuter les modèles de valorisation.")
        return

    if "valuation_state_cache" not in st.session_state:
        st.session_state["valuation_state_cache"] = {}
    if selected_ticker not in st.session_state["valuation_state_cache"]:
        st.session_state["valuation_state_cache"][selected_ticker] = load_valuation_state_db(selected_ticker)

    v_state = st.session_state["valuation_state_cache"][selected_ticker]
    base_data = extract_valuation_inputs_for_ticker(selected_ticker, df_10k, df_10q)
    peers = get_shared_peers(selected_ticker)
    if not peers:
        peers = [t for t in extracted_tickers if t != selected_ticker][:4]

    # Chargement des données Peers
    peers_data = []
    for p in peers:
        pk, pq = _unpack_10k_10q(load_company_data_fn(p))
        if not pk.empty:
            peers_data.append(extract_valuation_inputs_for_ticker(p, pk, pq))

    t_score, p_score_mean, proxy_ratio = _compute_scoring_proxy_ratio(selected_ticker, tuple(peers))
    premium_pct_auto = (proxy_ratio - 1.0) * 100.0
    sector_stats = _get_sector_gics_l3_averages(selected_ticker)
    dcf_saved = load_dcf_model_db(selected_ticker)

    # Bandeau supérieur commun : Proxy Scoring & Cours Actuel
    st.caption(
        f"**{selected_ticker} ({company_names.get(selected_ticker, selected_ticker)})** | "
        f"Cours Actuel : **{base_data['last_price']:,.2f} $** | "
        f"Note Globale Scoring : **{f'{t_score:.2f}/10' if pd.notna(t_score) else 'NC'}** vs "
        f"Moyenne Peers : **{f'{p_score_mean:.2f}/10' if pd.notna(p_score_mean) else 'NC'}** $\\rightarrow$ "
        f"Proxy Prime/Décote Scoring : **{proxy_ratio:.3f}x ({premium_pct_auto:+.1f}%)**"
    )

    # ==========================================================================
    # VUE A : VALORISATION MULTIPLES PEERS (GRILLE SENSIBILITÉ CAPTURE 1)
    # ==========================================================================
    if subview == "🏢 Valorisation Multiples Peers":
        st.title(f"Valorisation Multiples Peers — {selected_ticker}")

        c_p1, c_p2, c_p3 = st.columns([2.2, 1.0, 1.0])
        with c_p1:
            sel_peers = st.multiselect(
                "Peer Group de référence (synchronisé avec Scoring & Peer Group)",
                options=[t for t in extracted_tickers if t != selected_ticker],
                default=[p for p in peers if p in extracted_tickers],
                key=f"val_peers_ms_{selected_ticker}",
            )
            if sel_peers != peers:
                save_shared_peers(selected_ticker, sel_peers)
                st.rerun()
        with c_p2:
            use_auto_proxy = st.checkbox(
                "Utiliser Proxy Scoring Auto",
                value=bool(v_state.get("peers_use_auto_proxy", True)),
                key=f"val_peers_auto_{selected_ticker}",
            )
        with c_p3:
            mult_factor = st.number_input(
                "Multiplicateur Prime / Décote",
                value=float(proxy_ratio if use_auto_proxy else v_state.get("peers_custom_mult", proxy_ratio)),
                min_value=0.10, max_value=3.00, step=0.025, format="%.3f",
                disabled=use_auto_proxy,
                key=f"val_peers_mult_{selected_ticker}",
            )

        res_peers = compute_peer_multiples_sensitivity_grid(base_data, peers_data, custom_multiplier=float(mult_factor))
        moy_peers_px = res_peers["moyenne_valo_peers"]

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Multiplicateur Retenu", f"{mult_factor:.3f}x", f"{(mult_factor - 1.0)*100:+.1f}% vs Moyenne Peers")
        m2.metric("Moyenne Valo Peers (Target)", f"{moy_peers_px:,.2f} $" if pd.notna(moy_peers_px) else "NC")
        upside_p = ((moy_peers_px / base_data["last_price"]) - 1.0) * 100.0 if (pd.notna(moy_peers_px) and base_data["last_price"] > 0) else np.nan
        m3.metric("Potentiel vs Cours Actuel", f"{upside_p:+.1f}%" if pd.notna(upside_p) else "NC")
        m4.metric("Peers Analysés", f"{len(peers_data)} sociétés")

        st.subheader("Matrice de Sensibilité Multiples Peers (0.50x à 2.00x)")
        grid_df = res_peers["grid_df"]
        num_cols = [c for c in grid_df.columns if c != "Scénario / Multiple"]

        def _style_peers_grid(row):
            lbl = str(row["Scénario / Multiple"])
            if "Moyenne (1.00x)" in lbl:
                return ["background-color: #1f4e78; color: white; font-weight: bold"] * len(row)
            if "Multiple Moyen Peers" in lbl or selected_ticker in lbl:
                return ["background-color: #262730; font-weight: bold"] * len(row)
            return [""] * len(row)

        st.dataframe(
            grid_df.style.apply(_style_peers_grid, axis=1).format({c: "{:,.2f}" for c in num_cols}, na_rep="NC"),
            use_container_width=True, height=560
        )

        # Détail par multiple au multiplicateur retenu
        st.subheader(f"Détail des Prix Implicites au Multiplicateur Retenu ({mult_factor:.3f}x)")
        sel_map = res_peers["selected_prices_by_multiple"]
        df_sel_mult = pd.DataFrame([
            {
                "Multiple": k,
                "Multiple Moyen Peers": res_peers["peer_avg_multiples"].get(k),
                f"Multiple Cible ({mult_factor:.3f}x)": (res_peers["peer_avg_multiples"].get(k) * mult_factor if pd.notna(res_peers["peer_avg_multiples"].get(k)) else np.nan),
                "Prix Implicite ($)": v,
            }
            for k, v in sel_map.items()
        ])
        st.dataframe(df_sel_mult.style.format({
            "Multiple Moyen Peers": "{:.2f}x",
            f"Multiple Cible ({mult_factor:.3f}x)": "{:.2f}x",
            "Prix Implicite ($)": "{:,.2f} $",
        }, na_rep="NC"), use_container_width=True)

        v_state["peers_use_auto_proxy"] = use_auto_proxy
        v_state["peers_custom_mult"] = float(mult_factor)
        v_state["moyenne_valo_peers"] = float(moy_peers_px) if pd.notna(moy_peers_px) else None
        v_state["peers_selected_prices"] = {k: (float(v) if pd.notna(v) else None) for k, v in sel_map.items()}

        if st.button("💾 Sauvegarder Valorisation Multiples Peers", type="primary", use_container_width=True, key=f"save_val_peers_{selected_ticker}"):
            v_state["updated_at"] = datetime.now().strftime("%d/%m/%Y %H:%M")
            save_valuation_state_db(selected_ticker, v_state)
            st.success(f"✅ Valorisation Multiples Peers sauvegardée (Moyenne Valo Peers = {moy_peers_px:,.2f} $).")

    # ==========================================================================
    # VUE B : MULTIPLES FORWARD VS SECTEUR GICS L3 & PE ACTUALISÉ (CAPTURE 2)
    # ==========================================================================
    elif subview in ("🌐 Valorisation Multiples Forward vs Secteur", "⏱️ Valorisation Multiples PE Actualisé"):
        st.title(f"{subview.split(' ', 1)[1]} — {selected_ticker}")

        c_s1, c_s2, c_s3 = st.columns(3)
        with c_s1:
            ke_pct = st.number_input(
                "Coût des Fonds Propres / Cost of Equity Ke (%)",
                value=float(v_state.get("cost_of_equity_pct", 8.56)),
                min_value=1.0, max_value=30.0, step=0.10, format="%.2f",
                key=f"val_fwd_ke_{selected_ticker}",
            )
        with c_s2:
            prem_override_pct = st.number_input(
                "Prime / Décote vs Secteur & Peers (%) [Auto = Proxy Scoring]",
                value=float(v_state.get("sector_premium_pct", round(premium_pct_auto, 2))),
                min_value=-80.0, max_value=200.0, step=1.0, format="%.2f",
                key=f"val_fwd_prem_{selected_ticker}",
            )
        with c_s3:
            st.info(f"Secteur GICS L3 : **{sector_stats.get('gics_l3', 'NC')}** ({sector_stats.get('count', 0)} titres en base)")

        prem_mult = 1.0 + (prem_override_pct / 100.0)
        curr_year = datetime.now().year
        proj_years = [curr_year, curr_year + 1, curr_year + 2, curr_year + 3, curr_year + 4]

        # Paramètres de croissance des agrégats sur 4 ans
        g_col1, g_col2, g_col3, g_col4 = st.columns(4)
        with g_col1:
            g_eps_proj = st.number_input("CAGR EPS Forward (%)", value=float(v_state.get("g_eps_proj", round(base_data["g_eps_1y"] * 100, 2))), step=0.5, format="%.2f", key=f"g_eps_p_{selected_ticker}")
        with g_col2:
            g_ebitda_proj = st.number_input("CAGR EBITDA Forward (%)", value=float(v_state.get("g_ebitda_proj", round(base_data["g_ebitda_1y"] * 100, 2))), step=0.5, format="%.2f", key=f"g_ebitda_p_{selected_ticker}")
        with g_col3:
            g_ebit_proj = st.number_input("CAGR EBIT Forward (%)", value=float(v_state.get("g_ebit_proj", round(base_data["g_ebit_1y"] * 100, 2))), step=0.5, format="%.2f", key=f"g_ebit_p_{selected_ticker}")
        with g_col4:
            g_rev_proj = st.number_input("CAGR Sales / FCF Forward (%)", value=float(v_state.get("g_rev_proj", round(base_data["g_rev_1y"] * 100, 2))), step=0.5, format="%.2f", key=f"g_rev_p_{selected_ticker}")

        res_peers_tmp = compute_peer_multiples_sensitivity_grid(base_data, peers_data, custom_multiplier=prem_mult)
        peer_avgs = res_peers_tmp["peer_avg_multiples"]

        blocks_spec = [
            ("PER", "PER", "PER", base_data["eps_0"], g_eps_proj / 100.0, False),
            ("EBITDA Multiple FORWARD", "EV/EBITDA", "EV/EBITDA", base_data["ebitda_0"], g_ebitda_proj / 100.0, True),
            ("EBIT Multiple FORWARD", "EV/EBIT", "EV/EBITDA", base_data["ebit_0"], g_ebit_proj / 100.0, True),
            ("FCF Multiple FORWARD", "EV/FCF", "EV/CF", base_data["fcf_0"], g_rev_proj / 100.0, True),
            ("P / Sales Multiple FORWARD", "P/Sales", "PSR", base_data["rev_0"], g_rev_proj / 100.0, False),
        ]

        fwd_summary_by_block = {}
        pe_discounted_series = {}

        for block_title, sec_key, peer_key, base_metric, g_rate, is_ev_metric in blocks_spec:
            with st.expander(f"📌 {block_title}", expanded=(subview == "🌐 Valorisation Multiples Forward vs Secteur" or block_title == "PER")):
                sec_m = sector_stats.get(sec_key, np.nan)
                sec_m_prem = sec_m * prem_mult if pd.notna(sec_m) else np.nan
                stk_hist_m = base_data["hist_multiples"].get(sec_key if sec_key in base_data["hist_multiples"] else "PSR", np.nan)
                peer_m = peer_avgs.get(peer_key, np.nan)
                peer_m_prem = peer_m * prem_mult if pd.notna(peer_m) else np.nan

                ref_options = {
                    f"Historical Sector Valuation ({sec_m:.2f}x)" if pd.notna(sec_m) else "Historical Sector Valuation (NC)": sec_m,
                    f"Historical Sector Valuation × Prime ({sec_m_prem:.2f}x)" if pd.notna(sec_m_prem) else "Historical Sector Valuation × Prime (NC)": sec_m_prem,
                    f"Stock Historical Valuation ({stk_hist_m:.2f}x)" if pd.notna(stk_hist_m) else "Stock Historical Valuation (NC)": stk_hist_m,
                    f"Peer Group Valuation ({peer_m:.2f}x)" if pd.notna(peer_m) else "Peer Group Valuation (NC)": peer_m,
                    f"Peer Group Valuation × Prime ({peer_m_prem:.2f}x)" if pd.notna(peer_m_prem) else "Peer Group Valuation × Prime (NC)": peer_m_prem,
                }
                opt_labels = list(ref_options.keys())
                saved_idx = int(v_state.get(f"ref_idx_{block_title}", 1 if pd.notna(sec_m_prem) else 4))
                saved_idx = min(saved_idx, len(opt_labels) - 1)

                bc1, bc2 = st.columns([2.2, 1.0])
                with bc1:
                    chosen_lbl = st.selectbox(f"Référentiel de Multiple — {block_title}", opt_labels, index=saved_idx, key=f"sel_ref_{block_title}_{selected_ticker}")
                    v_state[f"ref_idx_{block_title}"] = opt_labels.index(chosen_lbl)
                with bc2:
                    default_mult_val = float(ref_options[chosen_lbl]) if pd.notna(ref_options[chosen_lbl]) else 15.0
                    chosen_mult = st.number_input(f"Multiple Cible Retenu (x)", value=default_mult_val, min_value=0.1, max_value=250.0, step=0.25, format="%.2f", key=f"num_mult_{block_title}_{selected_ticker}")

                proj_rows = []
                for idx_y, yr in enumerate(proj_years):
                    metric_t = base_metric * ((1.0 + g_rate) ** idx_y) if (pd.notna(base_metric) and base_metric > 0) else np.nan
                    if pd.notna(metric_t) and base_data["shares"] > 0:
                        if block_title == "PER":
                            tp_share = chosen_mult * metric_t
                            tp_tot = tp_share * base_data["shares"]
                        elif is_ev_metric:
                            ev_t = chosen_mult * metric_t
                            tp_tot = ev_t - base_data["net_debt"]
                            tp_share = tp_tot / base_data["shares"]
                        else:
                            tp_tot = chosen_mult * metric_t
                            tp_share = tp_tot / base_data["shares"]
                    else:
                        tp_share, tp_tot = np.nan, np.nan

                    tp_disc = (tp_share / ((1.0 + ke_pct / 100.0) ** idx_y)) if pd.notna(tp_share) else np.nan
                    if block_title == "PER":
                        pe_discounted_series[str(yr)] = float(tp_disc) if pd.notna(tp_disc) else None

                    proj_rows.append({
                        "Horizon": "Current" if idx_y == 0 else f"TP Dec {yr}",
                        "Multiple Retenu": f"{chosen_mult:.2f}x",
                        "Agrégat Projeté": metric_t,
                        "Equity Value Implicite ($)": tp_tot,
                        "Target Price / Action ($)": tp_share,
                        "Target Price Actualisé Ke ($)": tp_disc,
                    })

                df_b = pd.DataFrame(proj_rows)
                st.dataframe(df_b.style.format({
                    "Agrégat Projeté": "{:,.2f}",
                    "Equity Value Implicite ($)": "{:,.0f}",
                    "Target Price / Action ($)": "{:,.2f} $",
                    "Target Price Actualisé Ke ($)": "{:,.2f} $",
                }, na_rep="NC"), use_container_width=True)

                fwd_summary_by_block[block_title] = {
                    str(proj_years[i]): (float(proj_rows[i]["Target Price / Action ($)"]) if pd.notna(proj_rows[i]["Target Price / Action ($)"]) else None)
                    for i in range(len(proj_years))
                }

        # Mise en avant spécifique si onglet PE Actualisé ouvert
        if subview == "⏱️ Valorisation Multiples PE Actualisé":
            st.subheader("Synthèse TP PE Actualisé au Coût des Fonds Propres (Ke)")
            pe_cols = st.columns(len(proj_years))
            for i, yr in enumerate(proj_years):
                val_d = pe_discounted_series.get(str(yr))
                pe_cols[i].metric(f"TP PE Actualisé {yr}", f"{val_d:,.2f} $" if val_d else "NC")

        v_state["cost_of_equity_pct"] = float(ke_pct)
        v_state["sector_premium_pct"] = float(prem_override_pct)
        v_state["g_eps_proj"] = float(g_eps_proj)
        v_state["g_ebitda_proj"] = float(g_ebitda_proj)
        v_state["g_ebit_proj"] = float(g_ebit_proj)
        v_state["g_rev_proj"] = float(g_rev_proj)
        v_state["proj_years"] = [str(y) for y in proj_years]
        v_state["fwd_blocks"] = fwd_summary_by_block
        v_state["tp_pe_actualise"] = pe_discounted_series

        if st.button("💾 Sauvegarder Multiples Forward & PE Actualisé", type="primary", use_container_width=True, key=f"save_val_fwd_{selected_ticker}"):
            v_state["updated_at"] = datetime.now().strftime("%d/%m/%Y %H:%M")
            save_valuation_state_db(selected_ticker, v_state)
            st.success("✅ Valorisations Multiples Forward & PE Actualisé sauvegardées et synchronisées avec la Matrice Globale.")

    # ==========================================================================
    # VUE C : RESIDUAL INCOME MODEL (RIM) & DIVIDEND DISCOUNT MODEL (DDM) (CAPTURE 3)
    # ==========================================================================
    elif subview in ("🏦 Valorisation RIM (Price-to-Book)", "💵 Valorisation Dividend Discount Model (DDM)"):
        st.title(f"{subview.split(' ', 1)[1]} — {selected_ticker}")

        c1, c2, c3, c4 = st.columns(4)
        with c1:
            eps_in = st.number_input("Last Basic/Diluted EPS ($)", value=float(v_state.get("rim_eps_0", base_data["eps_0"] if pd.notna(base_data["eps_0"]) else 5.0)), step=0.10, format="%.2f", key=f"rim_eps_{selected_ticker}")
            tbvps_in = st.number_input("Tangible Book Value / Share ($)", value=float(v_state.get("rim_tbvps_0", base_data["tbvps_0"])), step=0.25, format="%.2f", key=f"rim_tbvps_{selected_ticker}")
        with c2:
            amort_ps_in = st.number_input("Amortization / Share ($)", value=float(v_state.get("rim_amort_ps", round(base_data["amort_ps_0"], 3))), step=0.05, format="%.3f", key=f"rim_amort_{selected_ticker}")
            ke_rim = st.number_input("Cost of Equity Ke (%)", value=float(v_state.get("cost_of_equity_pct", 8.56)), step=0.10, format="%.2f", key=f"rim_ke_{selected_ticker}")
        with c3:
            g_5y_rim = st.number_input("EPS CAGR 1–5Y (%)", value=float(v_state.get("rim_g_5y", round(base_data["g_eps_1y"] * 100, 2))), step=0.25, format="%.2f", key=f"rim_g5_{selected_ticker}")
            g_5_10y_rim = st.number_input("EPS CAGR 5–10Y (%)", value=float(v_state.get("rim_g_5_10y", 4.00)), step=0.25, format="%.2f", key=f"rim_g10_{selected_ticker}")
        with c4:
            lt_g_rim = st.number_input("Long-Term Growth Rate (%)", value=float(v_state.get("rim_lt_g", 2.00)), step=0.25, format="%.2f", key=f"rim_lt_{selected_ticker}")
            payout_rim = st.number_input("Payout Ratio DDM (%)", value=float(v_state.get("ddm_payout", round(base_data["payout_auto"], 1))), min_value=0.0, max_value=120.0, step=1.0, format="%.1f", key=f"ddm_pay_{selected_ticker}")

        # Paramètres spécifiques Banques / Assurances (CET1)
        with st.expander("🏦 Paramètres Réglementaires Banques / Assurances (CET1 Ratio & Buffer)", expanded=False):
            b1, b2, b3 = st.columns(3)
            cet1_ratio = b1.number_input("CET1 Ratio (%)", value=float(v_state.get("cet1_ratio", 15.0)), step=0.1, format="%.2f", key=f"cet1_r_{selected_ticker}")
            cet1_req = b2.number_input("CET1 Requirement (%)", value=float(v_state.get("cet1_req", 10.5)), step=0.1, format="%.2f", key=f"cet1_req_{selected_ticker}")
            b3.metric("CET1 Buffer", f"{cet1_ratio - cet1_req:+.2f}%")

        res_rd = compute_rim_and_ddm(
            eps_0=eps_in, tbvps_0=tbvps_in, amort_ps_0=amort_ps_in,
            cost_of_equity_pct=ke_rim, lt_growth_pct=lt_g_rim,
            eps_cagr_5y_pct=g_5y_rim, eps_cagr_5_10y_pct=g_5_10y_rim,
            payout_ratio_pct=payout_rim, rev_0=base_data["rev_0"] if pd.notna(base_data["rev_0"]) else 0.0,
        )

        if "error" in res_rd:
            st.error(res_rd["error"])
        else:
            st.divider()
            k1, k2, k3, k4, k5 = st.columns(5)
            k1.metric("Tangible Book Value / Share", f"{res_rd['tbvps_0']:,.2f} $")
            k2.metric("Somme Surprofits 10Y (RIM)", f"{res_rd['sum_disc_ri']:,.2f} $")
            k3.metric("Valeur Terminale Surprofits", f"{res_rd['pv_tv_ri']:,.2f} $")
            k4.metric("Share Value — RIM (P/B)", f"{res_rd['rim_share_value']:,.2f} $")
            k5.metric("Share Value — DDM", f"{res_rd['ddm_share_value']:,.2f} $")

            if subview == "🏦 Valorisation RIM (Price-to-Book)":
                st.subheader("Projection Residual Income Model (N+1 à N+10)")
                st.dataframe(res_rd["rim_df"].style.format({
                    "EPS": "{:.2f}", "Amort./Share": "{:.3f}", "Tangible EPS": "{:.2f}",
                    "TBVPS (Fin)": "{:.2f}", "Ke × TBVPS": "{:.2f}",
                    "Residual Income": "{:.2f}", "Discounted RI": "{:.2f}",
                }), use_container_width=True)
            else:
                st.subheader("Projection Dividend Discount Model (N+1 à N+10)")
                st.dataframe(res_rd["ddm_df"].style.format({
                    "EPS": "{:.2f}", "Growth (%)": "{:.2f}%", "Payout (%)": "{:.1f}%",
                    "Dividende / Action": "{:.2f} $", "Dividende Actualisé": "{:.2f} $",
                }), use_container_width=True)

            v_state["rim_eps_0"] = float(eps_in)
            v_state["rim_tbvps_0"] = float(tbvps_in)
            v_state["rim_amort_ps"] = float(amort_ps_in)
            v_state["cost_of_equity_pct"] = float(ke_rim)
            v_state["rim_g_5y"] = float(g_5y_rim)
            v_state["rim_g_5_10y"] = float(g_5_10y_rim)
            v_state["rim_lt_g"] = float(lt_g_rim)
            v_state["ddm_payout"] = float(payout_rim)
            v_state["rim_share_value"] = round(float(res_rd["rim_share_value"]), 2)
            v_state["ddm_share_value"] = round(float(res_rd["ddm_share_value"]), 2)

            if st.button("💾 Sauvegarder Valorisations RIM & DDM", type="primary", use_container_width=True, key=f"save_val_rim_{selected_ticker}"):
                v_state["updated_at"] = datetime.now().strftime("%d/%m/%Y %H:%M")
                save_valuation_state_db(selected_ticker, v_state)
                st.success(f"✅ RIM ({res_rd['rim_share_value']:,.2f} $) et DDM ({res_rd['ddm_share_value']:,.2f} $) sauvegardés dans la Matrice Globale.")

    # ==========================================================================
    # VUE D : SYNTHÈSE DE VALORISATION — MATRICE GLOBALE DYNAMIQUE & MODULABLE
    # ==========================================================================
    else:
        st.title(f"📊 Synthèse de Valorisation (Matrice Globale) — {selected_ticker}")

        # 1. Détermination dynamique de l'exercice fiscal de référence (10-K / 10-Q)
        latest_fy_str = str(df_10k.columns[0]) if not df_10k.empty else str(datetime.now().year - 1)
        try:
            base_fy = int("".join(ch for ch in latest_fy_str if ch.isdigit())[:4])
        except Exception:
            base_fy = datetime.now().year - 1
        yrs = [str(base_fy + i) for i in range(5)]
        col_labels = [f"{yrs[0]} (Base)"] + [f"{yrs[i]} (N+{i})" for i in range(1, 5)]

        # Auto-calcul de fallback si les sous-modules n'ont pas encore été ouverts manuellement
        if "moyenne_valo_peers" not in v_state:
            rp_auto = compute_peer_multiples_sensitivity_grid(base_data, peers_data, custom_multiplier=proxy_ratio)
            if pd.notna(rp_auto["moyenne_valo_peers"]):
                v_state["moyenne_valo_peers"] = round(float(rp_auto["moyenne_valo_peers"]), 2)

        # Détection typologie financière / dividende pour pré-configurer les modèles pertinents
        gics_str = str(sector_stats.get("gics_l3", "")).lower()
        is_financial = any(k in gics_str for k in ["bank", "insur", "financ", "capital market", "diversified fin"])
        has_dividend = (base_data.get("ttm_div", 0.0) > 0)

        saved_toggles = v_state.get("active_methods_toggles", {})
        default_toggles = {
            "TP PE FORWARD": saved_toggles.get("TP PE FORWARD", True),
            "TP EBITDA FORWARD": saved_toggles.get("TP EBITDA FORWARD", not is_financial),
            "TP EBIT FORWARD": saved_toggles.get("TP EBIT FORWARD", not is_financial),
            "TP FCF FORWARD": saved_toggles.get("TP FCF FORWARD", not is_financial),
            "TP EV / Sales FORWARD": saved_toggles.get("TP EV / Sales FORWARD", not is_financial),
            "TP PE Actualisé (Ke)": saved_toggles.get("TP PE Actualisé (Ke)", True),
            "Moyenne Valo Peers": saved_toggles.get("Moyenne Valo Peers", True),
            "TP DCF": saved_toggles.get("TP DCF", not is_financial),
            "Dividend Discount Model (DDM)": saved_toggles.get("Dividend Discount Model (DDM)", has_dividend or is_financial),
            "Residual Income Model (RIM / P/B)": saved_toggles.get("Residual Income Model (RIM / P/B)", is_financial),
            "Graham Fair Value": saved_toggles.get("Graham Fair Value", not is_financial),
        }

        with st.expander("⚙️ Modulation des Méthodes Actives (selon profil : Banque/Assurance, Croissance, Value)", expanded=True):
            st.caption(
                f"Exercice fiscal de base détecté : **FY {base_fy}** (projection **{yrs[0]} → {yrs[-1]}**) | "
                f"Profil détecté : **{'Financière / Banque-Assurance' if is_financial else 'Corporate / Non-Financière'}** | "
                f"Dividende TTM : **{'Oui (' + f'{base_data["ttm_div"]:.2f} $)' if has_dividend else 'Non'}**"
            )
            t_cols1 = st.columns(6)
            m_keys = list(default_toggles.keys())
            active_toggles = {}
            for idx_m, mk in enumerate(m_keys[:6]):
                active_toggles[mk] = t_cols1[idx_m].checkbox(mk, value=default_toggles[mk], key=f"tog_{selected_ticker}_{mk}")
            t_cols2 = st.columns(5)
            for idx_m, mk in enumerate(m_keys[6:]):
                active_toggles[mk] = t_cols2[idx_m].checkbox(mk, value=default_toggles[mk], key=f"tog_{selected_ticker}_{mk}")

        # Recalcul dynamique sur les années alignées sur base_fy
        ke_val = float(v_state.get("cost_of_equity_pct", 8.56))
        prem_mult_val = 1.0 + (float(v_state.get("sector_premium_pct", round(premium_pct_auto, 2))) / 100.0)
        fwd_b = v_state.get("fwd_blocks", {})
        pe_disc_b = v_state.get("tp_pe_actualise", {})

        # Si fwd_blocks n'a pas les clés exactes de yrs, recalcul léger à la volée sur base_fy
        rp_tmp = compute_peer_multiples_sensitivity_grid(base_data, peers_data, custom_multiplier=prem_mult_val)
        peer_avgs_tmp = rp_tmp["peer_avg_multiples"]

        def _get_or_compute_fwd_row(block_key: str, sec_k: str, peer_k: str, metric_0: float, g_pct: float, is_ev: bool):
            existing = fwd_b.get(block_key, {})
            if all(y in existing and existing[y] is not None for y in yrs):
                return {y: float(existing[y]) for y in yrs}
            # Fallback calcul direct sur base_fy
            sec_m = sector_stats.get(sec_k, np.nan)
            peer_m = peer_avgs_tmp.get(peer_k, np.nan)
            base_m = (sec_m * prem_mult_val) if pd.notna(sec_m) else ((peer_m * prem_mult_val) if pd.notna(peer_m) else base_data["multiples"].get(peer_k, 15.0))
            out_y = {}
            for idx_y, y in enumerate(yrs):
                if pd.isna(metric_0) or metric_0 <= 0 or pd.isna(base_m) or base_data["shares"] <= 0:
                    out_y[y] = np.nan
                    continue
                m_t = metric_0 * ((1.0 + g_pct / 100.0) ** idx_y)
                if block_key == "PER":
                    out_y[y] = base_m * m_t
                elif is_ev:
                    out_y[y] = ((base_m * m_t) - base_data["net_debt"]) / base_data["shares"]
                else:
                    out_y[y] = (base_m * m_t) / base_data["shares"]
            return out_y

        fwd_specs_dyn = [
            ("TP PE FORWARD", "PER", "PER", "PER", base_data["eps_0"], float(v_state.get("g_eps_proj", base_data["g_eps_1y"] * 100)), False),
            ("TP EBITDA FORWARD", "EBITDA Multiple FORWARD", "EV/EBITDA", "EV/EBITDA", base_data["ebitda_0"], float(v_state.get("g_ebitda_proj", base_data["g_ebitda_1y"] * 100)), True),
            ("TP EBIT FORWARD", "EV/EBIT", "EV/EBIT", "EV/EBITDA", base_data["ebit_0"], float(v_state.get("g_ebit_proj", base_data["g_ebit_1y"] * 100)), True),
            ("TP FCF FORWARD", "FCF Multiple FORWARD", "EV/FCF", "EV/CF", base_data["fcf_0"], float(v_state.get("g_rev_proj", base_data["g_rev_1y"] * 100)), True),
            ("TP EV / Sales FORWARD", "P / Sales Multiple FORWARD", "P/Sales", "PSR", base_data["rev_0"], float(v_state.get("g_rev_proj", base_data["g_rev_1y"] * 100)), False),
        ]

        multi_horizon_rows = []
        pe_fwd_vals = {}
        for disp_lbl, b_key, s_k, p_k, m0, g_p, is_ev_f in fwd_specs_dyn:
            vals_dict = _get_or_compute_fwd_row(b_key, s_k, p_k, m0, g_p, is_ev_f)
            if disp_lbl == "TP PE FORWARD":
                pe_fwd_vals = vals_dict
            if active_toggles.get(disp_lbl, True):
                row_d = {"Méthode Multi-Horizons": disp_lbl}
                for idx_y, y in enumerate(yrs):
                    row_d[col_labels[idx_y]] = vals_dict.get(y, np.nan)
                multi_horizon_rows.append(row_d)

        # Ligne Moyenne Multiples Forward (calculée uniquement sur les multiples Forward cochés)
        moy_mult_row = {"Méthode Multi-Horizons": "Moyenne Multiples Forward"}
        for cl in col_labels:
            v_list = [r[cl] for r in multi_horizon_rows if r[cl] is not None and not pd.isna(r[cl]) and float(r[cl]) > 0]
            moy_mult_row[cl] = float(np.mean(v_list)) if v_list else np.nan
        if multi_horizon_rows:
            multi_horizon_rows.append(moy_mult_row)

        # Ligne TP PE Actualisé (Ke)
        pe_act_row = {"Méthode Multi-Horizons": "TP PE Actualisé (Ke)"}
        for idx_y, y in enumerate(yrs):
            if y in pe_disc_b and pe_disc_b[y] is not None:
                pe_act_row[col_labels[idx_y]] = float(pe_disc_b[y])
            else:
                raw_pe_tp = pe_fwd_vals.get(y, np.nan)
                pe_act_row[col_labels[idx_y]] = (raw_pe_tp / ((1.0 + ke_val / 100.0) ** idx_y)) if pd.notna(raw_pe_tp) else np.nan
        if active_toggles.get("TP PE Actualisé (Ke)", True):
            multi_horizon_rows.append(pe_act_row)

        # Modèles Point-in-Time / Intrinsèques (une valeur unique sans années futures)
        dcf_fv = float(dcf_saved["fair_value"]) if (dcf_saved and dcf_saved.get("fair_value") is not None) else np.nan
        peers_fv = float(v_state["moyenne_valo_peers"]) if v_state.get("moyenne_valo_peers") is not None else np.nan
        ddm_fv = float(v_state["ddm_share_value"]) if v_state.get("ddm_share_value") is not None else np.nan
        rim_fv = float(v_state["rim_share_value"]) if v_state.get("rim_share_value") is not None else np.nan
        graham_fv = float(np.sqrt(22.5 * base_data["eps_0"] * base_data["tbvps_0"])) if (pd.notna(base_data["eps_0"]) and base_data["eps_0"] > 0 and base_data["tbvps_0"] > 0) else np.nan

        intrinsic_items = [
            ("Moyenne Valo Peers (Proxy Scoring)", peers_fv, active_toggles.get("Moyenne Valo Peers", True)),
            ("TP DCF (Modèle Sauvegardé)", dcf_fv, active_toggles.get("TP DCF", True)),
            ("Dividend Discount Model (DDM)", ddm_fv, active_toggles.get("Dividend Discount Model (DDM)", True)),
            ("Residual Income Model (RIM / P/B)", rim_fv, active_toggles.get("Residual Income Model (RIM / P/B)", True)),
            ("Graham Fair Value", graham_fv, active_toggles.get("Graham Fair Value", True)),
        ]
        active_intrinsic_items = [(lbl, val) for lbl, val, is_on in intrinsic_items if is_on]

        # Calcul des cibles de synthèse (Horizon N+1 pour Multiples + Modèles Intrinsèques actifs)
        col_n1 = col_labels[1]
        mult_n1_candidates = []
        if multi_horizon_rows and pd.notna(moy_mult_row.get(col_n1)) and moy_mult_row[col_n1] > 0:
            mult_n1_candidates.append(float(moy_mult_row[col_n1]))
        if active_toggles.get("TP PE Actualisé (Ke)", True) and pd.notna(pe_act_row.get(col_n1)) and pe_act_row[col_n1] > 0:
            mult_n1_candidates.append(float(pe_act_row[col_n1]))
        if active_toggles.get("Moyenne Valo Peers", True) and pd.notna(peers_fv) and peers_fv > 0:
            mult_n1_candidates.append(float(peers_fv))
        synthese_mult_target = float(np.mean(mult_n1_candidates)) if mult_n1_candidates else np.nan

        all_active_targets = []
        if pd.notna(synthese_mult_target) and synthese_mult_target > 0:
            all_active_targets.append(synthese_mult_target)
        for lbl, val in active_intrinsic_items:
            if lbl != "Moyenne Valo Peers (Proxy Scoring)" and pd.notna(val) and val > 0:
                all_active_targets.append(float(val))
        global_fair_value = float(np.mean(all_active_targets)) if all_active_targets else np.nan

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Cours Actuel", f"{base_data['last_price']:,.2f} $")
        c2.metric(f"Synthèse Multiples Target ({yrs[1]})", f"{synthese_mult_target:,.2f} $" if pd.notna(synthese_mult_target) else "NC")
        c3.metric("TP DCF Sauvegardé", f"{dcf_fv:,.2f} $" if (active_toggles.get("TP DCF", True) and pd.notna(dcf_fv)) else "Désactivé / NC")
        up_g = ((global_fair_value / base_data["last_price"]) - 1.0) * 100.0 if (pd.notna(global_fair_value) and base_data["last_price"] > 0) else np.nan
        c4.metric("Fair Value Globale (Méthodes Actives)", f"{global_fair_value:,.2f} $" if pd.notna(global_fair_value) else "NC", f"{up_g:+.1f}%" if pd.notna(up_g) else None)

        # Rendu HTML unifié façon Capture 4 : colonnes années pour Multi-Horizons + cellules fusionnées (colspan=5) pour Intrinsèques
        html_rows = []
        for r in multi_horizon_rows:
            is_bold = r["Méthode Multi-Horizons"] in ("Moyenne Multiples Forward", "TP PE Actualisé (Ke)")
            bg = "background-color: rgba(31, 119, 180, 0.16); font-weight: 700;" if is_bold else ""
            cells = "".join(
                f"<td style='text-align:right; padding:8px 12px; border:1px solid rgba(255,255,255,0.12); {bg}'>"
                f"{f'{r[cl]:,.2f} $' if (r[cl] is not None and not pd.isna(r[cl])) else '—'}</td>"
                for cl in col_labels
            )
            html_rows.append(
                f"<tr><td style='padding:8px 12px; border:1px solid rgba(255,255,255,0.12); {bg}'>{r['Méthode Multi-Horizons']}</td>{cells}</tr>"
            )

        for lbl, val in active_intrinsic_items:
            val_txt = f"{val:,.2f} $" if (val is not None and not pd.isna(val) and val > 0) else "Non calculé (ouvrir le sous-module)"
            html_rows.append(
                f"<tr>"
                f"<td style='padding:8px 12px; border:1px solid rgba(255,255,255,0.12); font-weight:600;'>{lbl}</td>"
                f"<td colspan='5' style='text-align:center; padding:8px 12px; border:1px solid rgba(255,255,255,0.12); font-weight:700; font-size:1.02rem; background-color: rgba(255,255,255,0.03);'>{val_txt}</td>"
                f"</tr>"
            )

        headers_html = "".join(
            f"<th style='text-align:right; padding:9px 12px; border:1px solid rgba(255,255,255,0.18); background-color:#161b22;'>{cl}</th>"
            for cl in col_labels
        )
        table_html = f"""
        <table style="width:100%; border-collapse:collapse; margin-top:0.5rem; font-size:0.92rem;">
            <thead>
                <tr>
                    <th style="text-align:left; padding:9px 12px; border:1px solid rgba(255,255,255,0.18); background-color:#161b22;">{company_names.get(selected_ticker, selected_ticker)} ({selected_ticker})</th>
                    {headers_html}
                </tr>
            </thead>
            <tbody>
                {''.join(html_rows)}
            </tbody>
        </table>
        """
        st.markdown(table_html, unsafe_allow_html=True)
        st.markdown("<br>", unsafe_allow_html=True)

        v_state["active_methods_toggles"] = active_toggles
        v_state["matrix_years"] = yrs
        v_state["matrix_col_labels"] = col_labels
        v_state["multi_horizon_records"] = [
            {k: (float(v) if isinstance(v, (int, float, np.floating)) and not pd.isna(v) else (None if isinstance(v, float) else v)) for k, v in r.items()}
            for r in multi_horizon_rows
        ]
        v_state["intrinsic_records"] = [
            {"Méthode": lbl, "Valeur ($)": (round(float(val), 2) if (val is not None and not pd.isna(val) and val > 0) else None)}
            for lbl, val in active_intrinsic_items
        ]
        v_state["synthese_multiples_target"] = round(synthese_mult_target, 2) if pd.notna(synthese_mult_target) else None
        v_state["global_fair_value"] = round(global_fair_value, 2) if pd.notna(global_fair_value) else None

        if st.button("💾 Enregistrer la Matrice de Valorisation (Synchronisation Scoring & Fiche Valeur)", type="primary", use_container_width=True, key=f"save_matrix_global_{selected_ticker}"):
            v_state["updated_at"] = datetime.now().strftime("%d/%m/%Y %H:%M")
            save_valuation_state_db(selected_ticker, v_state)
            st.success("✅ Matrice de Valorisation sauvegardée et synchronisée avec 🎯 Scoring Quantitatif et 📝 Fiche Valeur & Investment Case !")
