import numpy as np
import pandas as pd
import duckdb
import streamlit as st

from quant_scoring_engine import (
    PROVIDER_AND_OVERRIDE_FIELDS,
    get_shared_peers,
    save_shared_peers,
    get_manual_inputs,
    save_manual_inputs,
    save_scoring_archive,
    list_scoring_archives,
    delete_scoring_archive,
    extract_company_raw_metrics,
    compute_quant_scores_for_company,
    export_scoring_to_excel,
    export_scoring_to_pdf,
)

# Critères Quality exprimés en pourcentage vs multiples/binaires
QUALITY_MULT_CRITERIA = {"Total Debt / EBITDA", "Net Debt / FCF"}
QUALITY_BIN_CRITERIA = {"Is Profitable"}

# Critères Moat exprimés en pourcentage vs multiples/montants
MOAT_NON_PCT_CRITERIA = {"R&D Nominal Amount", "Book to Bill", "Sales / Employee"}


def _fmt_val(v, kind: str = "pct") -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)) or pd.isna(v):
        return "NC"
    val = float(v)
    if kind == "pct":
        return f"{val * 100:.2f}%"
    if kind == "mult":
        return f"{val:.2f}x"
    if kind == "bin":
        return "Oui (>0)" if val > 0 else "Non (<=0)"
    return f"{val:,.2f}"


def _format_page1_df(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out_rows = []
    for _, r in df.iterrows():
        fmt = r.get("Format", "pct")
        out_rows.append({
            "Indicateur": r["Indicateur"],
            "Société": _fmt_val(r["Société"], fmt),
            "Max(Médiane, Moyenne) Peers": _fmt_val(r["Max(Médiane, Moyenne) Peers"], fmt),
            "Maximum Peers": _fmt_val(r["Maximum Peers"], fmt),
            "Qualification Moat": r["Qualification Moat"],
        })
    return pd.DataFrame(out_rows)


def _format_quality_df(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out_rows = []
    for _, r in df.iterrows():
        crit = r["Critère Quality"]
        if crit in QUALITY_MULT_CRITERIA:
            kind = "mult"
        elif crit in QUALITY_BIN_CRITERIA:
            kind = "bin"
        else:
            kind = "pct"
        out_rows.append({
            "Critère Quality": crit,
            "Pondération Max": f"{r['Pondération Max']:.0f}" if pd.notna(r["Pondération Max"]) else "NC",
            "Société": _fmt_val(r["Société"], kind),
            "Moyenne Peers": _fmt_val(r["Moyenne Peers"], kind),
            "Médiane Peers": _fmt_val(r["Médiane Peers"], kind),
            "Benchmark Max/Min Peers": _fmt_val(r["Max Peers"], kind),
            "Points Obtenus": f"{r['Points Obtenus']:.2f}" if pd.notna(r["Points Obtenus"]) else "NC",
            "Qualification": r["Qualification"],
        })
    return pd.DataFrame(out_rows)


def _format_moat_df(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out_rows = []
    for _, r in df.iterrows():
        crit = r["Critère Opérationnel Moat"]
        if crit == "Book to Bill":
            kind = "mult"
        elif crit in MOAT_NON_PCT_CRITERIA:
            kind = "num"
        else:
            kind = "pct"
        out_rows.append({
            "Critère Opérationnel Moat": crit,
            "Société": _fmt_val(r["Société"], kind),
            "Max(Médiane, Moyenne) Peers": _fmt_val(r["Max(Médiane, Moyenne) Peers"], kind),
            "Maximum Peers": _fmt_val(r["Maximum Peers"], kind),
            "Qualification Moat": r["Qualification Moat"],
            "Points (/4)": f"{r['Points (/4)']:.0f}" if pd.notna(r["Points (/4)"]) else "NC",
        })
    return pd.DataFrame(out_rows)


def _build_styled_historical_comparison(
    soc_dict: dict,
    peer_dict: dict,
    ticker: str,
    is_leverage_mode: bool = False,
):
    """
    Construit un tableau à lignes dédoublées :
      - Ligne 1 : <Indicateur> — <Ticker> (Société)
      - Ligne 2 : <Indicateur> — Moyenne Peer Group
    Avec coloration conditionnelle (vert si meilleur que le Peer Group, rouge si inférieur).
    """
    horizons = ["1Y", "2Y", "3Y", "4Y", "5Y", "10Y", "15Y", "20Y", "25Y"]
    lower_is_better_keys = {"Total Debt", "Net Debt", "Total Debt / EBITDA", "Net Debt / FCF"}

    rows = []
    row_meta = []  # (metric_name, is_company_row, raw_soc_vals, raw_peer_vals)

    for metric_lbl, soc_vals in soc_dict.items():
        peer_vals = peer_dict.get(metric_lbl, {})
        is_mult = is_leverage_mode and (metric_lbl in ("Total Debt / EBITDA", "Net Debt / FCF"))
        fmt_kind = "mult" if is_mult else "pct"

        row_soc = {"Indicateur & Entité": f"{metric_lbl} — {ticker} (Société)"}
        row_pg = {"Indicateur & Entité": f"{metric_lbl} — Moyenne Peer Group"}
        raw_s_map, raw_p_map = {}, {}

        for h in horizons:
            vs = soc_vals.get(h, np.nan)
            vp = peer_vals.get(h, np.nan)
            raw_s_map[h] = vs
            raw_p_map[h] = vp
            row_soc[h] = _fmt_val(vs, fmt_kind)
            row_pg[h] = _fmt_val(vp, fmt_kind)

        rows.append(row_soc)
        row_meta.append((metric_lbl, True, raw_s_map, raw_p_map))
        rows.append(row_pg)
        row_meta.append((metric_lbl, False, raw_s_map, raw_p_map))

    df_disp = pd.DataFrame(rows)

    def _style_rows(df_in: pd.DataFrame):
        styles = pd.DataFrame("", index=df_in.index, columns=df_in.columns)
        for idx, (m_lbl, is_comp, s_map, p_map) in enumerate(row_meta):
            if not is_comp:
                styles.loc[idx, :] = "background-color: rgba(148, 163, 184, 0.12); color: #94a3b8; font-style: italic;"
                continue
            styles.loc[idx, "Indicateur & Entité"] = "font-weight: 700;"
            invert = m_lbl in lower_is_better_keys
            for h in horizons:
                vs, vp = s_map.get(h, np.nan), p_map.get(h, np.nan)
                if pd.isna(vs) or pd.isna(vp):
                    continue
                is_better = (vs < vp) if invert else (vs > vp)
                is_worse = (vs > vp) if invert else (vs < vp)
                if is_better:
                    styles.loc[idx, h] = "background-color: rgba(16, 185, 129, 0.22); color: #10b981; font-weight: 700;"
                elif is_worse:
                    styles.loc[idx, h] = "background-color: rgba(239, 68, 68, 0.22); color: #ef4444; font-weight: 700;"
        return styles

    return df_disp.style.apply(_style_rows, axis=None)


def _load_univ_and_divs_readonly():
    con = duckdb.connect("/workspaces/Fundamental-Data/market_risk.duckdb", read_only=True)
    df_u = con.execute("SELECT * FROM investable_universe").df()
    df_d = con.execute("SELECT ticker, ttm_div FROM market_dividends_ttm").df()
    con.close()
    u_map = {}
    for _, r in df_u.iterrows():
        u_map[str(r["yahoo_ticker"]).strip()] = r.to_dict()
    d_map = dict(zip(df_d["ticker"], df_d["ttm_div"])) if not df_d.empty else {}
    return u_map, d_map


def _build_all_scores_context(selected_ticker: str, peer_tickers: list, load_company_data_fn):
    u_map, d_map = _load_univ_and_divs_readonly()
    all_tkrs = [selected_ticker] + [p for p in peer_tickers if p != selected_ticker]
    all_extracted = {}
    for tk in all_tkrs:
        try:
            (dk, _), (dq, _) = load_company_data_fn(tk)
        except Exception:
            dk, dq = pd.DataFrame(), pd.DataFrame()
        all_extracted[tk] = extract_company_raw_metrics(tk, dk, dq, u_map.get(tk, {}), d_map.get(tk, 0.0))

    target_bundle = compute_quant_scores_for_company(selected_ticker, peer_tickers, all_extracted)
    peer_bundles = {}
    for tk in all_tkrs:
        sub_peers = [x for x in all_tkrs if x != tk]
        peer_bundles[tk] = compute_quant_scores_for_company(tk, sub_peers, all_extracted)

    return target_bundle, peer_bundles


def render_peer_selector_bar(selected_ticker: str, extracted_tickers: list, company_names: dict, ticker_snapshots: list, key_suffix: str) -> list:
    state_key = f"peers_sel_{selected_ticker}"
    if state_key not in st.session_state:
        saved_pg = get_shared_peers(selected_ticker)
        if not saved_pg and ticker_snapshots:
            saved_pg = ticker_snapshots[0].get("peers", {}).get("selected_peers", [])
        st.session_state[state_key] = [p for p in saved_pg if p in extracted_tickers and p != selected_ticker][:20]

    available_peers = [t for t in extracted_tickers if t != selected_ticker]
    c1, c2 = st.columns([3.2, 1.0])
    sel_peers = c1.multiselect(
        "⚖️ Sélection du Peer Group (synchronisé avec Fiche Valeur, Scoring Quantitatif & Onglet Peer Group) :",
        options=available_peers,
        format_func=lambda t: f"{t} — {company_names.get(t, '')}",
        key=f"ms_pg_{selected_ticker}_{key_suffix}",
        default=st.session_state[state_key],
    )
    if sel_peers != st.session_state[state_key]:
        st.session_state[state_key] = sel_peers
        save_shared_peers(selected_ticker, sel_peers)

    with c2:
        st.write("")
        if st.button("💾 Enregistrer Peer Group", key=f"btn_save_pg_{selected_ticker}_{key_suffix}", use_container_width=True):
            save_shared_peers(selected_ticker, sel_peers)
            st.success(f"Peer Group ({len(sel_peers)} pairs) sauvegardé.")

    return sel_peers


def render_quant_scoring_page(selected_ticker: str, company_names: dict, extracted_tickers: list, ticker_snapshots: list, load_company_data_fn):
    st.title(f"🎯 Scoring Quantitatif — {selected_ticker} ({company_names.get(selected_ticker, '')})")

    # 1. Affichage automatique des archives existantes dès l'ouverture de la société
    archives = list_scoring_archives(selected_ticker)
    view_mode = "live"
    selected_arch = None
    if archives:
        a_col1, a_col3 = st.columns([3.5, 0.8])
        arch_labels = ["🟢 Calcul Temps Réel (Actif)"] + [
            f"🔒 Archive : {a['version_tag']} ({pd.to_datetime(a['created_at']).strftime('%d/%m/%Y %H:%M')}) — Global: {a['global_score']}/10 | Reco: {a['recommendation']}"
            for a in archives
        ]
        choice_arch = a_col1.selectbox(
            "Source affichée (Dernier scoring archivé disponible automatiquement) :",
            arch_labels,
            index=1 if len(archives) > 0 else 0,
            key=f"arch_sel_{selected_ticker}",
        )
        if choice_arch.startswith("🔒"):
            idx_a = arch_labels.index(choice_arch) - 1
            selected_arch = archives[idx_a]
            view_mode = "archive"
            with a_col3:
                st.write("")
                if st.button("🗑️ Supprimer Archive", key=f"del_arch_{selected_arch['archive_id']}", use_container_width=True):
                    delete_scoring_archive(selected_arch["archive_id"])
                    st.rerun()

    # 2. Sélection / Liaison du Peer Group
    selected_peers = render_peer_selector_bar(selected_ticker, extracted_tickers, company_names, ticker_snapshots, "qscore")

    # 3. Saisie / Complément des données futures non encore en base
    with st.expander("⚙️ Ingestion Data Provider & Overrides Optionnels (Auto-alimenté via Upload / DCF / 10-K)", expanded=False):
        cur_man = get_manual_inputs(selected_ticker)
        with st.form(key=f"form_man_{selected_ticker}"):
            new_payload = {"recommendation": cur_man.get("recommendation") or "Neutral"}
            cols_f = st.columns(3)
            for idx_f, (f_key, f_lbl) in enumerate(PROVIDER_AND_OVERRIDE_FIELDS):
                with cols_f[idx_f % 3]:
                    raw_v = cur_man.get(f_key)
                    s_v = st.text_input(f_lbl, value="" if raw_v is None else str(raw_v), key=f"inp_{selected_ticker}_{f_key}")
                    if s_v.strip() != "":
                        try:
                            new_payload[f_key] = float(s_v.replace(",", "."))
                        except ValueError:
                            new_payload[f_key] = None
                    else:
                        new_payload[f_key] = None

            if st.form_submit_button("💾 Sauvegarder les données complémentaires & Recalculer", type="primary"):
                save_manual_inputs(selected_ticker, new_payload)
                st.success("Données complémentaires enregistrées.")
                st.rerun()

    if not selected_peers:
        st.warning("Sélectionne au moins un pair dans le Peer Group ci-dessus pour calculer les notations relatives Quality, Economic Moat et la Note Globale.")
        return

    with st.spinner("Calcul des scores Quality (/10), Economic Moat (/10) et comparatifs Peer Group..."):
        live_bundle, peer_bundles = _build_all_scores_context(selected_ticker, selected_peers, load_company_data_fn)

    if view_mode == "archive" and selected_arch:
        b = selected_arch["bundle"]
        b["quality_df"] = pd.DataFrame(b.get("quality_df", []))
        b["moat_df"] = pd.DataFrame(b.get("moat_df", []))
        b["page1_df"] = pd.DataFrame(b.get("page1_df", []))
        # Si l'archive est antérieure à peer_cagr_table, on complète avec les moyennes live du Peer Group
        if "peer_cagr_table" not in b:
            b["peer_cagr_table"] = live_bundle.get("peer_cagr_table", {})
        if "peer_margins_table" not in b:
            b["peer_margins_table"] = live_bundle.get("peer_margins_table", {})
        st.info(f"🔒 Affichage de la version archivée **{selected_arch['version_tag']}** (enregistrée le {pd.to_datetime(selected_arch['created_at']).strftime('%d/%m/%Y %H:%M')}). Sélectionne *Calcul Temps Réel* ci-dessus pour basculer sur les données live.")
    else:
        b = live_bundle

    h = b["header"]
    st.markdown("---")

    # Bandeau KPI avec Liste Déroulante directe Buy / Neutral / Sell
    k1, k2, k3, k4, k5, k6 = st.columns([1.25, 1, 1, 1, 1, 1])
    with k1:
        rec_options = ["Buy", "Neutral", "Sell"]
        cur_man = get_manual_inputs(selected_ticker)
        saved_rec = cur_man.get("recommendation") if cur_man.get("recommendation") in rec_options else (b.get("recommendation") if b.get("recommendation") in rec_options else "Neutral")
        chosen_rec = st.selectbox(
            "Recommandation du gérant",
            rec_options,
            index=rec_options.index(saved_rec),
            key=f"rec_dd_{selected_ticker}",
        )
        if chosen_rec != saved_rec:
            cur_man["recommendation"] = chosen_rec
            save_manual_inputs(selected_ticker, cur_man)
            st.rerun()
        b["recommendation"] = chosen_rec
        b["header"]["recommendation"] = chosen_rec

    k2.metric("🏆 Note Globale (/10)", f"{b['global_score']:.2f} / 10" if pd.notna(b.get("global_score")) else "NC")
    k3.metric("💎 Quality Rating (/10)", f"{b['quality_score']:.2f} / 10" if pd.notna(b.get("quality_score")) else "NC", f"{b.get('quality_pts_earned', 0):.1f}/{b.get('quality_pts_obtainable', 73):.0f} pts")
    k4.metric("🏰 Economic Moat (/10)", f"{b['moat_score']:.2f} / 10" if pd.notna(b.get("moat_score")) else "NC", f"{b.get('moat_pts_earned', 0):.0f}/{b.get('moat_pts_obtainable', 88):.0f} pts")
    k5.metric("🌱 Note ESG (/10)", f"{b['esg_score']:.2f} / 10" if pd.notna(b.get("esg_score")) else "NC (Future 20%)")
    k6.metric("Cours Actuel", f"{h.get('last_price', 0):.2f}" if pd.notna(h.get("last_price")) else "N/A")
    st.caption(f"Secteur : **{h.get('gics_l1')} > {h.get('gics_l2')} > {h.get('gics_l3')}** | Pondération Note Globale : **{b.get('weighting_label')}**")

    # Bandeau Valorisation & Cibles (Page 1)
    v1, v2, v3, v4, v5, v6 = st.columns(6)
    v1.metric("Consensus 12M", f"{h['consensus_target']:.2f}" if h.get("consensus_target") else "NC")
    v2.metric("DCF Target", f"{h['dcf_target']:.2f}" if h.get("dcf_target") else "NC")
    v3.metric("Multiples Target", f"{h['multiples_target']:.2f}" if h.get("multiples_target") else "NC")
    v4.metric("Graham Fair Value", f"{h['graham_fair_value']:.2f}" if pd.notna(h.get("graham_fair_value")) else "NC")
    v5.metric("PEG Ratio", f"{h['peg_ratio']:.2f}x" if pd.notna(h.get("peg_ratio")) else "NC")
    v6.metric("Dividend Yield", f"{h['dividend_yield']*100:.2f}%" if pd.notna(h.get("dividend_yield")) else "NC")

    t_p1, t_qual, t_moat, t_hist = st.tabs([
        "📋 Synthèse Page 1 (38 Critères vs Peers)",
        "💎 Notation Quality (24 Critères /10)",
        "🏰 Notation Economic Moat (22 Critères /10)",
        "📈 Historiques CAGR & Marges vs Peers",
    ])

    with t_p1:
        st.dataframe(_format_page1_df(b["page1_df"]), use_container_width=True, height=520, hide_index=True)

    with t_qual:
        st.dataframe(_format_quality_df(b["quality_df"]), use_container_width=True, height=560, hide_index=True)

    with t_moat:
        st.dataframe(_format_moat_df(b["moat_df"]), use_container_width=True, height=540, hide_index=True)

    with t_hist:
        st.markdown(f"**📈 Historical Growth CAGR — {selected_ticker} vs Moyenne Peer Group ({len(selected_peers)} pairs)**")
        st.caption("Code couleur : Vert = Société supérieure à la moyenne du Peer Group (ou dette plus faible) | Rouge = Inférieure.")
        styled_cagr = _build_styled_historical_comparison(
            b.get("cagr_table", {}),
            b.get("peer_cagr_table", {}),
            selected_ticker,
            is_leverage_mode=False,
        )
        st.dataframe(styled_cagr, use_container_width=True, height=620, hide_index=True)

        st.markdown(f"**💰 Historical Margins & Leverage — {selected_ticker} vs Moyenne Peer Group ({len(selected_peers)} pairs)**")
        styled_margins = _build_styled_historical_comparison(
            b.get("margins_table", {}),
            b.get("peer_margins_table", {}),
            selected_ticker,
            is_leverage_mode=True,
        )
        st.dataframe(styled_margins, use_container_width=True, height=430, hide_index=True)

    # Archivage & Exports (Individuel + Dossier Global)
    st.markdown("---")
    st.markdown("### 💾 Archivage en Base & Téléchargements (Excel / PDF / Dossier Global)")
    ar1, ar2 = st.columns([2.2, 1.0])
    v_tag = ar1.text_input("Libellé de version à archiver :", value=f"Scoring Q4 2026 — {len(selected_peers)} pairs", key=f"vtag_{selected_ticker}")
    with ar2:
        st.write("")
        if st.button("🔒 Archiver ce Scoring Quantitatif", type="primary", use_container_width=True, key=f"btn_arch_{selected_ticker}"):
            live_bundle["recommendation"] = chosen_rec
            live_bundle["header"]["recommendation"] = chosen_rec
            save_scoring_archive(selected_ticker, company_names.get(selected_ticker, selected_ticker), v_tag.strip(), live_bundle)
            st.success("✅ Scoring quantitatif archivé en base.")
            st.rerun()

    last_ic = ticker_snapshots[0] if ticker_snapshots else {}
    global_dossier_payload = {
        "version_tag": last_ic.get("version_tag", "Dernier Snapshot / Brouillon"),
        "created_at": last_ic.get("created_at", ""),
        "dcf_target": h.get("dcf_target"),
        "consensus_target": h.get("consensus_target"),
        "thesis_text": last_ic.get("html_content") or last_ic.get("thesis_html") or "Voir onglet Fiche Valeur & Investment Case.",
    }

    dl1, dl2, dl3, dl4 = st.columns(4)
    dl1.download_button(
        "📥 Excel — Scoring & Peers (.xlsx)",
        data=export_scoring_to_excel(b, peer_bundles, None),
        file_name=f"Scoring_Quant_{selected_ticker}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
    dl2.download_button(
        "📄 PDF — Scoring & Peers (.pdf)",
        data=export_scoring_to_pdf(b, peer_bundles, None),
        file_name=f"Scoring_Quant_{selected_ticker}.pdf",
        mime="application/pdf",
        use_container_width=True,
    )
    dl3.download_button(
        "📦 Excel — Dossier Global Complet (.xlsx)",
        data=export_scoring_to_excel(b, peer_bundles, global_dossier_payload),
        file_name=f"Dossier_Global_{selected_ticker}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
    dl4.download_button(
        "📚 PDF — Dossier Global Complet (.pdf)",
        data=export_scoring_to_pdf(b, peer_bundles, global_dossier_payload),
        file_name=f"Dossier_Global_{selected_ticker}.pdf",
        mime="application/pdf",
        use_container_width=True,
    )


def render_peer_group_page(selected_ticker: str, company_names: dict, extracted_tickers: list, ticker_snapshots: list, load_company_data_fn):
    st.title(f"⚖️ Peer Group — Scoring Quantitatif Comparé ({selected_ticker})")
    selected_peers = render_peer_selector_bar(selected_ticker, extracted_tickers, company_names, ticker_snapshots, "pg_tab")

    if not selected_peers:
        st.info("Sélectionne des pairs dans le menu ci-dessus pour afficher le tableau comparatif complet des notations Quality, Economic Moat et Global Score de tout le Peer Group.")
        return

    with st.spinner("Calcul des scorings quantitatifs de chaque société du Peer Group..."):
        _, peer_bundles = _build_all_scores_context(selected_ticker, selected_peers, load_company_data_fn)

    summary_rows = []
    for tk, b in peer_bundles.items():
        h = b["header"]
        summary_rows.append({
            "Rôle": "🎯 Société Analysée" if tk == selected_ticker else "Pair",
            "Ticker": tk,
            "Société": h["name"],
            "Secteur GICS L3": h["gics_l3"],
            "Note Globale (/10)": b["global_score"],
            "Quality Rating (/10)": b["quality_score"],
            "Economic Moat (/10)": b["moat_score"],
            "Note ESG (/10)": b["esg_score"],
            "Recommandation": b["recommendation"],
            "P/E Trailing": f"{h['pe_trailing']:.2f}x" if pd.notna(h.get("pe_trailing")) else "NC",
            "EV/EBITDA": f"{h['ev_ebitda']:.2f}x" if pd.notna(h.get("ev_ebitda")) else "NC",
            "EV/FCF": f"{h['ev_fcf']:.2f}x" if pd.notna(h.get("ev_fcf")) else "NC",
        })
    df_pg_sum = pd.DataFrame(summary_rows).sort_values("Note Globale (/10)", ascending=False).reset_index(drop=True)
    st.subheader("🏆 Classement & Synthèse des Scores Quantitatifs du Peer Group")
    st.dataframe(df_pg_sum, use_container_width=True, hide_index=True)

    st.subheader("🔍 Détail Complet & Téléchargements Individuels par Société du Peer Group")
    chosen_peer = st.selectbox(
        "Inspecter ou télécharger la fiche complète d'un membre du Peer Group :",
        list(peer_bundles.keys()),
        format_func=lambda t: f"{t} — {company_names.get(t, '')} (Global: {peer_bundles[t]['global_score']}/10 | Quality: {peer_bundles[t]['quality_score']}/10 | Moat: {peer_bundles[t]['moat_score']}/10)",
        key=f"inspect_pg_{selected_ticker}",
    )
    pb = peer_bundles[chosen_peer]

    d1, d2 = st.columns(2)
    d1.download_button(
        f"📥 Télécharger Excel ({chosen_peer})",
        data=export_scoring_to_excel(pb, peer_bundles, None),
        file_name=f"Scoring_Quant_{chosen_peer}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
    d2.download_button(
        f"📄 Télécharger PDF ({chosen_peer})",
        data=export_scoring_to_pdf(pb, peer_bundles, None),
        file_name=f"Scoring_Quant_{chosen_peer}.pdf",
        mime="application/pdf",
        use_container_width=True,
    )

    tab_p_q, tab_p_m, tab_p_s = st.tabs([
        f"💎 Quality ({chosen_peer} : {pb['quality_score']}/10)",
        f"🏰 Economic Moat ({chosen_peer} : {pb['moat_score']}/10)",
        f"📋 Synthèse 38 Critères ({chosen_peer})",
    ])
    with tab_p_q:
        st.dataframe(_format_quality_df(pb["quality_df"]), use_container_width=True, hide_index=True)
    with tab_p_m:
        st.dataframe(_format_moat_df(pb["moat_df"]), use_container_width=True, hide_index=True)
    with tab_p_s:
        st.dataframe(_format_page1_df(pb["page1_df"]), use_container_width=True, hide_index=True)
