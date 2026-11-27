import time
import subprocess
import os
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import base64
import io
import json
from pathlib import Path
import numpy as np
import pandas as pd
import duckdb
import streamlit as st
from universe_manager import (
    load_universe_df,
    import_excel_universe,
    sync_universe_valuations,
    add_universe_company,
    delete_universe_companies,
    get_company_history_and_implied_multiples,
    get_quarterly_multiples_history,
    sync_full_ipo_price_history,
    get_deep_quarterly_multiples,
    save_technical_scenario,
    list_technical_scenarios,
    delete_technical_scenario,
)
from openpyxl.styles import Font, PatternFill, Alignment
from streamlit_quill import st_quill

from Screener import build_company_sheets, PCT_METRICS, PER_SHARE_METRICS
from Vault_manager import (
    FICHE_TEMPLATE_HTML,
    ROLE_PERMISSIONS,
    init_vault,
    authenticate,
    has_permission,
    lock_and_save_snapshot,
    delete_snapshot,
    get_ticker_snapshots,
    get_audit_logs,
    create_user,
    set_user_status,
    log_event,
    _get_conn as get_vault_conn,
)
from risk_engine import (
    get_fx_rates_df,
    get_qtd_reference_prices,
    get_all_period_ref_prices_eur,
    get_benchmark_live_perf_eur,
    convert_to_eur,
    fetch_realtime_market_data,
    compute_position_risk_metrics,
    compute_portfolio_risk_summary,
    compute_full_risk_analytics
)
from portfolio_manager import (
    delete_portfolio,
    init_portfolio_tables,
    create_portfolio,
    list_portfolios,
    update_portfolio_settings,
    get_portfolio_positions,
    save_portfolio_positions,
)

st.set_page_config(
    page_title="SEC Fundamental & DCF Engine",
    layout="wide",
    initial_sidebar_state="collapsed"
)


st.markdown("""
<style>
    /* 1. Masquage complet de l'en-tête natif sombre et de la barre latérale */
    header[data-testid="stHeader"],
    [data-testid="stToolbar"],
    [data-testid="stDecoration"],
    [data-testid="stSidebar"],
    [data-testid="collapsedControl"] {
        display: none !important;
    }

    /* 2. Exploitation de 100% de la largeur et respiration en haut */
    .block-container {
        padding-top: 1.5rem !important;
        padding-bottom: 2rem !important;
        max-width: 100% !important;
    }
    div[data-testid="stMetricValue"] { font-size: 1.35rem; }

    /* 3. Ciblage CSS pur (sans JS) de la première barre horizontale : Boutons 3D */
    .main .block-container > div > div > div[data-testid="stHorizontalBlock"]:first-of-type button {
        border-radius: 8px !important;
        font-weight: 700 !important;
        letter-spacing: 0.2px;
        transition: all 0.12s ease-in-out !important;
        padding: 0.6rem 0.75rem !important;
        min-height: 2.85rem !important;
    }

    /* Bouton inactif : relief 3D clair */
    .main .block-container > div > div > div[data-testid="stHorizontalBlock"]:first-of-type button[kind="secondary"] {
        background: linear-gradient(180deg, #ffffff 0%, #e2e8f0 100%) !important;
        color: #1e293b !important;
        border: 1px solid #cbd5e1 !important;
        box-shadow: 0 4px 0 #94a3b8, 0 6px 10px rgba(15, 23, 42, 0.25) !important;
    }
    .main .block-container > div > div > div[data-testid="stHorizontalBlock"]:first-of-type button[kind="secondary"]:hover {
        background: linear-gradient(180deg, #f8fafc 0%, #cbd5e1 100%) !important;
        transform: translateY(-1px);
    }
    .main .block-container > div > div > div[data-testid="stHorizontalBlock"]:first-of-type button[kind="secondary"]:active {
        transform: translateY(3px);
        box-shadow: 0 1px 0 #94a3b8 !important;
    }

    /* Bouton actif : bleu institutionnel en relief 3D */
    .main .block-container > div > div > div[data-testid="stHorizontalBlock"]:first-of-type button[kind="primary"] {
        background: linear-gradient(180deg, #2b6cb0 0%, #1f4e78 100%) !important;
        color: #ffffff !important;
        border: 1px solid #1a365d !important;
        box-shadow: 0 4px 0 #0f2942, 0 6px 12px rgba(31, 78, 120, 0.45) !important;
    }

    .locked-doc-box {
        background-color: #ffffff;
        color: #1e293b;
        border: 1px solid #cbd5e1;
        border-left: 5px solid #1f4e78;
        border-radius: 6px;
        padding: 1.5rem 2rem;
        line-height: 1.6;
        box-shadow: 0 1px 3px rgba(0,0,0,0.06);
    }
    .locked-doc-box h3 {
        color: #1f4e78;
        border-bottom: 1px solid #e2e8f0;
        padding-bottom: 0.3rem;
        margin-top: 1.2rem;
    }
    @media (max-width: 768px) {
        .block-container { padding-left: 0.75rem; padding-right: 0.75rem; }
        div[data-testid="stMetricValue"] { font-size: 1.1rem; }
    }
</style>
""", unsafe_allow_html=True)

init_vault()

# ==============================================================================
# AUTHENTIFICATION OBLIGATOIRE (BARRIÈRE RBAC)
# ==============================================================================
if "auth_user" not in st.session_state:
    st.session_state["auth_user"] = None

if st.session_state["auth_user"] is None:
    bg_path = Path("image test.webp")
    if bg_path.exists():
        b64_img = base64.b64encode(bg_path.read_bytes()).decode("utf-8")
        st.markdown(
            f"""
            <style>
                .stApp {{
                    background-image: linear-gradient(rgba(15, 23, 42, 0.25), rgba(15, 23, 42, 0.65)),
                                      url("data:image/webp;base64,{b64_img}") !important;
                    background-size: cover !important;
                    background-position: center 20% !important;
                    background-repeat: no-repeat !important;
                    background-attachment: fixed !important;
                }}
                [data-testid="stAppViewContainer"],
                [data-testid="stMain"],
                .main {{
                    background: transparent !important;
                    background-color: transparent !important;
                }}
                .block-container {{
                    padding-top: 44vh !important;
                    padding-bottom: 1rem !important;
                }}
                [data-testid="stForm"] {{
                    background-color: rgba(15, 23, 42, 0.85) !important;
                    backdrop-filter: blur(10px);
                    border: 1px solid rgba(255, 255, 255, 0.20) !important;
                    border-radius: 12px;
                    padding: 1.5rem 2rem;
                }}
            </style>
            """,
            unsafe_allow_html=True,
        )

    col_l, col_c, col_r = st.columns([1, 1.3, 1])
    with col_c:
        st.markdown(
            "<h3 style='text-align:center; color:#f8fafc; margin-bottom:0.2rem; text-shadow: 0 2px 6px rgba(0,0,0,0.8);'>🔐 SEC Fundamental & Research Vault</h3>"
            "<p style='text-align:center; color:#cbd5e1; font-size:0.85rem; margin-bottom:0.8rem; text-shadow: 0 1px 4px rgba(0,0,0,0.8);'>Accès restreint — Toutes les consultations et modifications sont journalisées.</p>",
            unsafe_allow_html=True,
        )
        with st.form("login_form"):
            username_input = st.text_input("Identifiant")
            password_input = st.text_input("Mot de passe", type="password")
            submitted = st.form_submit_button("Se connecter", use_container_width=True)
            if submitted:
                user_obj = authenticate(username_input, password_input)
                if user_obj:
                    st.session_state["auth_user"] = user_obj
                    st.rerun()
                else:
                    st.error("Identifiant ou mot de passe invalide, ou compte désactivé.")
    st.stop()

# ==============================================================================
# NAVIGATION PRINCIPALE : PORTFOLIO MANAGEMENT vs STOCK DATA (BASE & MULTIPLES)
# ==============================================================================


CURRENT_USER = st.session_state["auth_user"]
USER_ROLE = CURRENT_USER["role"]

DB_PATH = "app_read.duckdb"

@st.cache_data(ttl=300)
def load_universe():
    con = duckdb.connect(DB_PATH, read_only=True)
    tickers = con.execute(
        "SELECT DISTINCT ticker FROM raw_fundamentals ORDER BY ticker"
    ).df()["ticker"].tolist()
    names = dict(
        con.execute("SELECT ticker, company_name FROM universe_metadata").fetchall()
    )
    con.close()
    return tickers, names

@st.cache_data(ttl=300)
def load_company_data(ticker: str):
    con = duckdb.connect(DB_PATH, read_only=True)
    df_10k, styles_10k = build_company_sheets(con, ticker, "10-K")
    df_10q, styles_10q = build_company_sheets(con, ticker, "10-Q")
    con.close()
    return (df_10k, styles_10k), (df_10q, styles_10q)

extracted_tickers, company_names = load_universe()

if not extracted_tickers:
    st.warning("Aucune donnée en base. Exécute d'abord : python3 Dataextractor.py")
    st.stop()

# ==============================================================================
# BANDEAU SUPÉRIEUR : RANGÉE 1 (BOUTONS PÔLES) + RANGÉE 2 (MENUS DÉROULANTS)
# ==============================================================================
VALUATION_SUBPAGES = [
    "📊 Synthèse de Valorisation (Matrice Globale)",
    "📐 Valorisation DCF (Consolidé & Divisions)",
    "🏢 Valorisation Multiples Peers",
    "🌐 Valorisation Multiples Forward vs Secteur",
    "⏱️ Valorisation Multiples PE Actualisé",
    "🏦 Valorisation RIM (Price-to-Book)",
    "💵 Valorisation Dividend Discount Model (DDM)",
]

POLE_STRUCTURE = {
    "📊 Analyse Fondamentale": [
        "Analyse Fondamentale & Synthèse",
        "💰 Valorisation",
        "📝 Fiche Valeur & Investment Case",
        "🎯 Scoring Quantitatif",
        "⚖️ Peer Group",
    ],
    "💼 Portfolio Management": [
        "🛡️ Risk Monitor & Suivi Portefeuille",
        "⚖️ Construction de Portefeuille Ajusté au Risque",
    ],
    "📈 Stock Data": [
        "🗄️ Base Univers & Gestion (CRUD / Sync)",
        "📉 Historiques Cours (Daily/Weekly) & Multiples (Quarterly)",
    ],
}
if USER_ROLE in ("ADMIN", "ANALYST"):
    POLE_STRUCTURE["🛡️ Audit & Administration"] = [
        "🛡️ Audit Trail & Administration"
    ]

pole_names = list(POLE_STRUCTURE.keys())
if "active_pole" not in st.session_state or st.session_state["active_pole"] not in POLE_STRUCTURE:
    st.session_state["active_pole"] = pole_names[0]
if "active_subpage" not in st.session_state or st.session_state["active_subpage"] not in POLE_STRUCTURE[st.session_state["active_pole"]]:
    st.session_state["active_subpage"] = POLE_STRUCTURE[st.session_state["active_pole"]][0]
if "active_val_subpage" not in st.session_state or st.session_state["active_val_subpage"] not in VALUATION_SUBPAGES:
    st.session_state["active_val_subpage"] = VALUATION_SUBPAGES[0]

# RANGÉE 1 : Boutons directs pour les 4 pôles principaux (sans menu déroulant)
p_cols = st.columns(len(pole_names))
for p_idx, p_label in enumerate(pole_names):
    with p_cols[p_idx]:
        is_p_active = (st.session_state["active_pole"] == p_label)
        if st.button(
            p_label,
            key=f"pole_btn_{p_idx}",
            type="primary" if is_p_active else "secondary",
            use_container_width=True,
        ):
            st.session_state["active_pole"] = p_label
            st.session_state["active_subpage"] = POLE_STRUCTURE[p_label][0]
            st.rerun()

# RANGÉE 2 : Sous-dossiers du pôle actif avec menu déroulant sur 💰 Valorisation
active_pole = st.session_state["active_pole"]
active_sub = st.session_state["active_subpage"]
sub_items = POLE_STRUCTURE[active_pole]

if len(sub_items) > 1:
    s_cols = st.columns(len(sub_items))
    for idx_s, s_lbl in enumerate(sub_items):
        with s_cols[idx_s]:
            is_s_active = (active_sub == s_lbl)
            if s_lbl == "💰 Valorisation":
                pop_lbl = f"💰 Valorisation — {st.session_state['active_val_subpage'].split(' ', 1)[1][:18]}…" if is_s_active else "💰 Valorisation"
                with st.popover(pop_lbl, use_container_width=True):
                    for v_idx, v_lbl in enumerate(VALUATION_SUBPAGES):
                        is_v_active = (is_s_active and st.session_state["active_val_subpage"] == v_lbl)
                        if st.button(
                            v_lbl,
                            key=f"val_pop_item_{v_idx}",
                            type="primary" if is_v_active else "secondary",
                            use_container_width=True,
                        ):
                            st.session_state["active_subpage"] = "💰 Valorisation"
                            st.session_state["active_val_subpage"] = v_lbl
                            st.rerun()
            else:
                if st.button(
                    s_lbl,
                    key=f"sub_btn_{idx_s}",
                    type="primary" if is_s_active else "secondary",
                    use_container_width=True,
                ):
                    st.session_state["active_subpage"] = s_lbl
                    st.rerun()

if active_sub == "💰 Valorisation":
    page = st.session_state["active_val_subpage"]
elif active_sub == "🛡️ Risk Monitor & Suivi Portefeuille":
    page = "💼 Portfolio Management"
else:
    page = active_sub

# Ligne 2 : Barre de contrôle contextuelle
if st.session_state["active_pole"] == "📊 Analyse Fondamentale":
    ctrl_col1, ctrl_col2, ctrl_col3, ctrl_col4 = st.columns([2.2, 1.3, 1.5, 1.0])

    with ctrl_col1:
        selected_ticker = st.selectbox(
            "Émetteur analysé",
            extracted_tickers,
            format_func=lambda t: f"{t} — {company_names.get(t, '')}",
            label_visibility="collapsed"
        )

    with ctrl_col2:
        unit_choice = st.selectbox(
            "Échelle",
            ["Millions ($M)", "Milliards ($B)", "Brut ($)"],
            index=0,
            label_visibility="collapsed"
        )
    UNIT_DIVISOR = {"Millions ($M)": 1e6, "Milliards ($B)": 1e9, "Brut ($)": 1.0}[unit_choice]

    ticker_snapshots = get_ticker_snapshots(selected_ticker)
    with ctrl_col3:
        if ticker_snapshots:
            last_snap = ticker_snapshots[0]
            last_date_str = pd.to_datetime(last_snap["created_at"]).strftime("%d/%m/%Y %H:%M")
            st.caption(f"🔒 **{len(ticker_snapshots)} fiche(s)** | Dernière : *{last_snap['version_tag']}* ({last_date_str})")
        else:
            st.caption("📄 Aucune Fiche Valeur archivée sur ce titre")
else:
    selected_ticker = extracted_tickers[0]
    unit_choice = "Millions ($M)"
    UNIT_DIVISOR = 1e6
    ticker_snapshots = []
    _, _, _, ctrl_col4 = st.columns([2.2, 1.3, 1.5, 1.0])

with ctrl_col4:
    u_c1, u_c2 = st.columns([1.4, 1])
    with u_c1:
        st.caption(f"👤 **{CURRENT_USER['full_name']}** ({USER_ROLE})")
    with u_c2:
        if st.button("🚪 Sortir", use_container_width=True):
            log_event(CURRENT_USER["username"], "LOGOUT", "Déconnexion manuelle", role=USER_ROLE)
            st.session_state["auth_user"] = None
            st.rerun()

st.divider()

(df_10k, styles_10k), (df_10q, styles_10q) = load_company_data(selected_ticker)

# ==============================================================================
# UTILITAIRES EXTRACTION & CALCULS FINANCIERS
# ==============================================================================
def get_latest_metric(df_q: pd.DataFrame, df_k: pd.DataFrame, row_candidates: list):
    for source_label, df in [("10-Q", df_q), ("10-K", df_k)]:
        if df.empty:
            continue
        for row_name in row_candidates:
            if row_name in df.index:
                s = pd.to_numeric(df.loc[row_name], errors="coerce").dropna()
                if not s.empty:
                    latest_col = s.index[0]
                    return float(s.iloc[0]), f"{source_label} ({latest_col})"
    return 0.0, "Indisponible"


def extract_current_financials_snapshot(df_k: pd.DataFrame, df_q: pd.DataFrame) -> dict:
    snap = {"as_of_fy": df_k.columns[0] if not df_k.empty else "N/A"}
    metrics_to_capture = [
        "Revenue", "Gross Profit", "Operating Expenses", "EBITDA", "EBIT",
        "Net Income", "EPS Diluted", "Capex", "Free Cash Flow",
        "Total Debt", "Cash and Equivalents", "Net Debt", "Diluted Shares"
    ]
    if not df_k.empty:
        col_k = df_k.columns[0]
        snap["annual_10k"] = {}
        for m in metrics_to_capture:
            if m in df_k.index and pd.notna(df_k.loc[m, col_k]):
                snap["annual_10k"][m] = float(df_k.loc[m, col_k])
    if not df_q.empty:
        col_q = df_q.columns[0]
        snap["latest_10q_period"] = col_q
        snap["latest_10q"] = {}
        for m in metrics_to_capture:
            if m in df_q.index and pd.notna(df_q.loc[m, col_q]):
                snap["latest_10q"][m] = float(df_q.loc[m, col_q])
    return snap


def get_series(df: pd.DataFrame, row_name: str) -> pd.Series:
    if df.empty or row_name not in df.index:
        return pd.Series(dtype=float)
    s = pd.to_numeric(df.loc[row_name], errors="coerce")
    return s.sort_index()


def compute_cagr(series: pd.Series, years: int) -> float:
    if len(series) <= years:
        return np.nan
    end_val = series.iloc[-1]
    start_val = series.iloc[-(years + 1)]
    if pd.isna(end_val) or pd.isna(start_val) or start_val <= 0 or end_val <= 0:
        return np.nan
    return (end_val / start_val) ** (1.0 / years) - 1.0


def compute_avg_ratio(num_series: pd.Series, den_series: pd.Series, window: int) -> float:
    aligned = pd.concat([num_series, den_series], axis=1).dropna()
    if len(aligned) == 0:
        return np.nan
    sub = aligned.iloc[-window:]
    if len(sub) < window:
        return np.nan
    ratios = sub.iloc[:, 0] / sub.iloc[:, 1].replace(0, np.nan)
    return ratios.mean()


def compute_ticker_peer_metrics(ticker: str, ann_window: int = 1, q_window: int = 1) -> dict:
    """
    Calcule les croissances (Revenue, EBITDA, EBIT, Net Income, EPS, FCF)
    et les marges (EBITDA, EBIT, Net Income, FCF) sur base annuelle (CAGR / Moyenne N ans)
    et trimestrielle (YoY / Moyenne N trimestres) pour un ticker donné.
    """
    (dk, _), (dq, _) = load_company_data(ticker)

    # --- BASE ANNUELLE (10-K) ---
    rev_k = get_series(dk, "Revenue")
    ebitda_k = get_series(dk, "EBITDA")
    ebit_k = get_series(dk, "EBIT")
    ni_k = get_series(dk, "Net Income")
    eps_k = get_series(dk, "EPS Diluted")
    if eps_k.dropna().empty:
        eps_k = get_series(dk, "EPS Basic")
    fcf_k = get_series(dk, "Free Cash Flow")

    ann_growth = {
        "Revenue Growth": compute_cagr(rev_k, ann_window),
        "EBITDA Growth": compute_cagr(ebitda_k, ann_window),
        "EBIT Growth": compute_cagr(ebit_k, ann_window),
        "Net Income Growth": compute_cagr(ni_k, ann_window),
        "EPS Growth": compute_cagr(eps_k, ann_window),
        "FCF Growth": compute_cagr(fcf_k, ann_window),
    }

    ann_margins = {
        "EBITDA Margin": compute_avg_ratio(ebitda_k, rev_k, ann_window),
        "EBIT Margin": compute_avg_ratio(ebit_k, rev_k, ann_window),
        "Net Income Margin": compute_avg_ratio(ni_k, rev_k, ann_window),
        "FCF Margin": compute_avg_ratio(fcf_k, rev_k, ann_window),
    }

    # --- BASE TRIMESTRIELLE (10-Q) ---
    rev_q = get_series(dq, "Revenue")
    ebitda_q = get_series(dq, "EBITDA")
    ebit_q = get_series(dq, "EBIT")
    ni_q = get_series(dq, "Net Income")
    eps_q = get_series(dq, "EPS Diluted")
    if eps_q.dropna().empty:
        eps_q = get_series(dq, "EPS Basic")
    fcf_q = get_series(dq, "Free Cash Flow")

    def latest_q_yoy(s: pd.Series, win: int) -> float:
        if len(s) < 4 + win:
            return np.nan
        yoy_vals = []
        for offset in range(win):
            idx = len(s) - 1 - offset
            curr, prev = s.iloc[idx], s.iloc[idx - 4]
            if pd.notna(curr) and pd.notna(prev) and prev > 0:
                yoy_vals.append((curr / prev) - 1.0)
        return float(np.mean(yoy_vals)) if yoy_vals else np.nan

    q_growth = {
        "Revenue Growth (YoY)": latest_q_yoy(rev_q, q_window),
        "EBITDA Growth (YoY)": latest_q_yoy(ebitda_q, q_window),
        "EBIT Growth (YoY)": latest_q_yoy(ebit_q, q_window),
        "Net Income Growth (YoY)": latest_q_yoy(ni_q, q_window),
        "EPS Growth (YoY)": latest_q_yoy(eps_q, q_window),
        "FCF Growth (YoY)": latest_q_yoy(fcf_q, q_window),
    }

    q_margins = {
        "EBITDA Margin": compute_avg_ratio(ebitda_q, rev_q, q_window),
        "EBIT Margin": compute_avg_ratio(ebit_q, rev_q, q_window),
        "Net Income Margin": compute_avg_ratio(ni_q, rev_q, q_window),
        "FCF Margin": compute_avg_ratio(fcf_q, rev_q, q_window),
    }

    return {
        "ann_growth": ann_growth,
        "ann_margins": ann_margins,
        "q_growth": q_growth,
        "q_margins": q_margins,
    }


def build_peer_comparison_tables(target_ticker: str, peer_tickers: list, ann_window: int = 1, q_window: int = 1):
    target_data = compute_ticker_peer_metrics(target_ticker, ann_window, q_window)
    peers_data = {p: compute_ticker_peer_metrics(p, ann_window, q_window) for p in peer_tickers}

    def assemble_table(section_key: str) -> pd.DataFrame:
        metrics = list(target_data[section_key].keys())
        df_peers_only = pd.DataFrame(
            {p: [peers_data[p][section_key][m] for m in metrics] for p in peer_tickers},
            index=metrics,
            dtype=float,
        )
        target_series = pd.Series(
            [target_data[section_key][m] for m in metrics], index=metrics, name=target_ticker, dtype=float
        )
        mean_series = df_peers_only.mean(axis=1, skipna=True).rename("Moyenne Peers")
        median_series = df_peers_only.median(axis=1, skipna=True).rename("Médiane Peers")
        spread_series = (target_series - median_series).rename("Écart vs Médiane")

        full_df = pd.concat([target_series, mean_series, median_series, spread_series, df_peers_only], axis=1)
        return full_df

    return {
        "ann_growth": assemble_table("ann_growth"),
        "q_growth": assemble_table("q_growth"),
        "ann_margins": assemble_table("ann_margins"),
        "q_margins": assemble_table("q_margins"),
    }


def style_peer_table(df: pd.DataFrame, target_ticker: str):
    formatted = pd.DataFrame(index=df.index, columns=df.columns, dtype=object)
    for r in df.index:
        for c in df.columns:
            val = df.loc[r, c]
            if pd.isna(val):
                formatted.loc[r, c] = "—"
            elif c == "Écart vs Médiane":
                formatted.loc[r, c] = f"{val * 100:+.1f} pts"
            else:
                formatted.loc[r, c] = f"{val * 100:.1f}%"

    def style_cols(col_series):
        col_name = col_series.name
        styles_list = []
        for v in col_series:
            if col_name == target_ticker:
                styles_list.append("font-weight: 700; background-color: rgba(31, 78, 120, 0.14);")
            elif col_name in ("Moyenne Peers", "Médiane Peers"):
                styles_list.append("font-weight: 600; background-color: rgba(148, 163, 184, 0.12);")
            elif col_name == "Écart vs Médiane":
                if isinstance(v, str) and v.startswith("+"):
                    styles_list.append("color: #16a34a; font-weight: 600;")
                elif isinstance(v, str) and v.startswith("-"):
                    styles_list.append("color: #dc2626; font-weight: 600;")
                else:
                    styles_list.append("")
            else:
                styles_list.append("")
        return styles_list

    return formatted.style.apply(style_cols, axis=0)


# ==============================================================================
# TABLEAUX SYNTHÉTIQUES VUE 1
# ==============================================================================
def build_annual_summary_tables(df_10k: pd.DataFrame):
    horizons = [1, 2, 3, 4, 5, 10, 15, 20, 25]
    cols = [f"{h}Y" for h in horizons]

    rev = get_series(df_10k, "Revenue")
    opex = get_series(df_10k, "Operating Expenses")
    ebitda = get_series(df_10k, "EBITDA")
    ebit = get_series(df_10k, "EBIT")
    ni = get_series(df_10k, "Net Income")
    eps = get_series(df_10k, "EPS Diluted")
    if eps.dropna().empty:
        eps = get_series(df_10k, "EPS Basic")
    capex = get_series(df_10k, "Capex").abs()
    fcf = get_series(df_10k, "Free Cash Flow")
    tot_debt = get_series(df_10k, "Total Debt")
    net_debt = get_series(df_10k, "Net Debt")

    growth_map = {
        "Revenue Growth CAGR": rev,
        "OPEX Growth CAGR": opex,
        "EBITDA Growth CAGR": ebitda,
        "EBIT Growth CAGR": ebit,
        "Net Income Growth CAGR": ni,
        "EPS Growth CAGR": eps,
        "CAPEX Growth CAGR": capex,
        "FCF Growth CAGR": fcf,
        "Total Debt Growth CAGR": tot_debt,
        "Net Debt Growth CAGR": net_debt,
    }

    df_growth = pd.DataFrame(index=list(growth_map.keys()), columns=cols, dtype=float)
    for label, s in growth_map.items():
        for h in horizons:
            df_growth.loc[label, f"{h}Y"] = compute_cagr(s, h)

    margin_rows = [
        "EBITDA Margin", "EBIT Margin", "Net Income Margin",
        "FCF Margin", "Total Debt / EBITDA", "Net Debt / FCF"
    ]
    df_margins = pd.DataFrame(index=margin_rows, columns=cols, dtype=float)
    for h in horizons:
        col = f"{h}Y"
        df_margins.loc["EBITDA Margin", col] = compute_avg_ratio(ebitda, rev, h)
        df_margins.loc["EBIT Margin", col] = compute_avg_ratio(ebit, rev, h)
        df_margins.loc["Net Income Margin", col] = compute_avg_ratio(ni, rev, h)
        df_margins.loc["FCF Margin", col] = compute_avg_ratio(fcf, rev, h)
        df_margins.loc["Total Debt / EBITDA", col] = compute_avg_ratio(tot_debt, ebitda, h)
        df_margins.loc["Net Debt / FCF", col] = compute_avg_ratio(net_debt, fcf, h)

    return df_growth, df_margins


def build_quarterly_summary_tables(df_10q: pd.DataFrame):
    q_labels = ["Q", "Q-1", "Q-2", "Q-3", "Q-4", "Q-5", "Q-6", "Q-7", "Q-8"]

    rev = get_series(df_10q, "Revenue")
    opex = get_series(df_10q, "Operating Expenses")
    ebitda = get_series(df_10q, "EBITDA")
    ebit = get_series(df_10q, "EBIT")
    ni = get_series(df_10q, "Net Income")
    eps = get_series(df_10q, "EPS Diluted")
    if eps.dropna().empty:
        eps = get_series(df_10q, "EPS Basic")
    capex = get_series(df_10q, "Capex").abs()
    fcf = get_series(df_10q, "Free Cash Flow")
    tot_debt = get_series(df_10q, "Total Debt")
    net_debt = get_series(df_10q, "Net Debt")

    def yoy_q(s: pd.Series) -> pd.Series:
        res = pd.Series(index=s.index, dtype=float)
        for i in range(4, len(s)):
            curr, prev = s.iloc[i], s.iloc[i - 4]
            if pd.notna(curr) and pd.notna(prev) and prev > 0:
                res.iloc[i] = (curr / prev) - 1.0
        return res

    growth_series = {
        "Revenue Growth (YoY)": yoy_q(rev),
        "OPEX Growth (YoY)": yoy_q(opex),
        "EBITDA Growth (YoY)": yoy_q(ebitda),
        "EBIT Growth (YoY)": yoy_q(ebit),
        "Net Income Growth (YoY)": yoy_q(ni),
        "EPS Growth (YoY)": yoy_q(eps),
        "CAPEX Growth (YoY)": yoy_q(capex),
        "FCF Growth (YoY)": yoy_q(fcf),
        "Total Debt Growth (YoY)": yoy_q(tot_debt),
        "Net Debt Growth (YoY)": yoy_q(net_debt),
    }

    df_q_growth = pd.DataFrame(index=list(growth_series.keys()), columns=q_labels, dtype=float)
    for label, s in growth_series.items():
        for idx_offset, q_col in enumerate(q_labels):
            pos = len(s) - 1 - idx_offset
            if pos >= 0:
                df_q_growth.loc[label, q_col] = s.iloc[pos]

    ebitda_ltm = ebitda.rolling(4).sum()
    fcf_ltm = fcf.rolling(4).sum()

    margin_series = {
        "EBITDA Margin": ebitda / rev.replace(0, np.nan),
        "EBIT Margin": ebit / rev.replace(0, np.nan),
        "Net Income Margin": ni / rev.replace(0, np.nan),
        "FCF Margin": fcf / rev.replace(0, np.nan),
        "Total Debt / EBITDA (LTM)": tot_debt / ebitda_ltm.replace(0, np.nan),
        "Net Debt / FCF (LTM)": net_debt / fcf_ltm.replace(0, np.nan),
    }

    df_q_margins = pd.DataFrame(index=list(margin_series.keys()), columns=q_labels, dtype=float)
    for label, s in margin_series.items():
        for idx_offset, q_col in enumerate(q_labels):
            pos = len(s) - 1 - idx_offset
            if pos >= 0:
                df_q_margins.loc[label, q_col] = s.iloc[pos]

    return df_q_growth, df_q_margins


def style_summary_table(df: pd.DataFrame, is_margin_table: bool = False):
    def fmt_cell(val, row_name):
        if pd.isna(val):
            return "—"
        if is_margin_table and ("/ EBITDA" in row_name or "/ FCF" in row_name):
            return f"{val:.2f}x"
        return f"{val * 100:.1f}%"

    formatted = pd.DataFrame(index=df.index, columns=df.columns, dtype=object)
    for r in df.index:
        for c in df.columns:
            formatted.loc[r, c] = fmt_cell(df.loc[r, c], r)

    def color_cells(val_str):
        if val_str == "—" or "x" in val_str:
            return ""
        try:
            num = float(val_str.replace("%", ""))
            if num > 0:
                return "color: #16a34a; font-weight: 500;"
            elif num < 0:
                return "color: #dc2626; font-weight: 500;"
        except ValueError:
            pass
        return ""

    return formatted.style.map(color_cells)


def format_statement_styler(df_sheet: pd.DataFrame, styles: dict, divisor: float):
    df_disp = df_sheet.copy().astype(object)
    for row_label in df_disp.index:
        clean_metric = row_label.strip().split(" - ")[0]
        for col in df_disp.columns:
            val = df_disp.loc[row_label, col]
            if pd.isna(val):
                df_disp.loc[row_label, col] = ""
            elif clean_metric in PCT_METRICS:
                df_disp.loc[row_label, col] = f"{val * 100:.1f}%"
            elif clean_metric in PER_SHARE_METRICS:
                df_disp.loc[row_label, col] = f"{val:,.2f}"
            else:
                df_disp.loc[row_label, col] = f"{val / divisor:,.1f}" if divisor > 1 else f"{val:,.0f}"

    def highlight_rows(row):
        style_type = styles.get(row.name, "NORMAL")
        if style_type == "BOLD":
            return ["font-weight: 700; background-color: rgba(31, 78, 120, 0.12);"] * len(row)
        elif style_type == "ITALIC":
            return ["font-style: italic; color: #94a3b8;"] * len(row)
        return [""] * len(row)

    return df_disp.style.apply(highlight_rows, axis=1)


def generate_excel_buffer(ticker: str, sheets: dict) -> bytes:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for sheet_name, (df_sheet, styles) in sheets.items():
            if df_sheet.empty:
                continue
            df_sheet.to_excel(writer, sheet_name=sheet_name)
            ws = writer.sheets[sheet_name]
            header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
            header_font = Font(color="FFFFFF", bold=True)
            for cell in ws[1]:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center")

            for r_idx, row_label in enumerate(df_sheet.index, start=2):
                style = styles.get(row_label, "NORMAL")
                ws.cell(row=r_idx, column=1).font = Font(
                    bold=(style == "BOLD"), italic=(style == "ITALIC")
                )
                clean_metric = row_label.strip().split(" - ")[0]
                for c_idx in range(2, len(df_sheet.columns) + 2):
                    cell = ws.cell(row=r_idx, column=c_idx)
                    if clean_metric in PCT_METRICS:
                        cell.number_format = "0.0%"
                    elif clean_metric in PER_SHARE_METRICS:
                        cell.number_format = "#,##0.00"
                    else:
                        cell.number_format = "#,##0"
            ws.column_dimensions["A"].width = 42
            ws.freeze_panes = "B2"
    return buffer.getvalue()


# ==============================================================================
# VUE 1 : ANALYSE FONDAMENTALE & TABLEAUX SYNTHÉTIQUES
# ==============================================================================
if page == "Analyse Fondamentale & Synthèse":
    col_title, col_action = st.columns([3, 1])
    with col_title:
        st.title(f"{selected_ticker} — {company_names.get(selected_ticker, '')}")
    with col_action:
        st.write("")
        if has_permission(USER_ROLE, "can_export"):
            excel_bytes = generate_excel_buffer(
                selected_ticker,
                {"Annual Data 10K": (df_10k, styles_10k), "Quarterly Data 10Q": (df_10q, styles_10q)}
            )
            st.download_button(
                label="📥 Export Excel Complet",
                data=excel_bytes,
                file_name=f"{selected_ticker}_Full_Framework.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True
            )
        else:
            st.caption("🔒 Exports désactivés (Profil Read-Only)")

    if not df_10k.empty:
        latest_col = df_10k.columns[0]
        rev_last = df_10k.loc["Revenue", latest_col] if "Revenue" in df_10k.index else np.nan
        ebit_last = df_10k.loc["EBIT", latest_col] if "EBIT" in df_10k.index else np.nan
        fcf_last = df_10k.loc["Free Cash Flow", latest_col] if "Free Cash Flow" in df_10k.index else np.nan
        nd_last, nd_src = get_latest_metric(df_10q, df_10k, ["Net Debt"])

        k1, k2, k3, k4 = st.columns(4)
        k1.metric(f"Revenue ({latest_col})", f"{rev_last / UNIT_DIVISOR:,.1f}" if pd.notna(rev_last) else "N/A")
        k2.metric(f"EBIT ({latest_col})", f"{ebit_last / UNIT_DIVISOR:,.1f}" if pd.notna(ebit_last) else "N/A")
        k3.metric(f"Free Cash Flow ({latest_col})", f"{fcf_last / UNIT_DIVISOR:,.1f}" if pd.notna(fcf_last) else "N/A")
        k4.metric(f"Net Debt ({nd_src})", f"{nd_last / UNIT_DIVISOR:,.1f}")

    st.divider()

    st.subheader("Synthèse Opérationnelle : Croissance & Marges")
    tab_ann_sum, tab_q_sum = st.tabs(["Synthèse Annuelle (1Y à 25Y)", "Synthèse Trimestrielle (Q à Q-8)"])

    with tab_ann_sum:
        if not df_10k.empty:
            df_g_ann, df_m_ann = build_annual_summary_tables(df_10k)
            st.markdown("**Historical Growth (CAGR)**")
            st.dataframe(style_summary_table(df_g_ann, is_margin_table=False), use_container_width=True)
            st.markdown("**Historical Margins & Leverage (Moyennes sur la période)**")
            st.dataframe(style_summary_table(df_m_ann, is_margin_table=True), use_container_width=True)
        else:
            st.info("Données annuelles 10-K indisponibles pour ce ticker.")

    with tab_q_sum:
        if not df_10q.empty:
            df_g_q, df_m_q = build_quarterly_summary_tables(df_10q)
            st.markdown("**Historical Growth Quarterly Data (YoY vs Q-4)**")
            st.dataframe(style_summary_table(df_g_q, is_margin_table=False), use_container_width=True)
            st.markdown("**Historical Margins Quarterly Data (Leviers sur EBITDA/FCF LTM)**")
            st.dataframe(style_summary_table(df_m_q, is_margin_table=True), use_container_width=True)
        else:
            st.info("Données trimestrielles 10-Q indisponibles pour ce ticker.")

    st.divider()

    st.subheader("États Financiers & Divisions (Filtrables)")
    freq_choice = st.radio("Périodicité des états détaillés", ["Annuel (10-K)", "Trimestriel (10-Q)"], horizontal=True)
    active_df, active_styles = (df_10k, styles_10k) if freq_choice == "Annuel (10-K)" else (df_10q, styles_10q)

    if not active_df.empty:
        with st.expander("Filtres d'affichage (Lignes, Divisions & Périodes)", expanded=True):
            f_col1, f_col2, f_col3 = st.columns([1.2, 1.5, 1.3])
            with f_col1:
                view_preset = st.selectbox(
                    "Préréglage de lignes",
                    [
                        "Toutes les lignes",
                        "Aggregats Clés Uniquement (gras)",
                        "Compte de Résultat & Divisions",
                        "Flux de Trésorerie & Bilan",
                        "Uniquement Divisions / Segments"
                    ]
                )
            with f_col2:
                all_rows = list(active_df.index)
                if view_preset == "Aggregats Clés Uniquement (gras)":
                    default_rows = [r for r in all_rows if active_styles.get(r) == "BOLD"]
                elif view_preset == "Compte de Résultat & Divisions":
                    default_rows = [r for r in all_rows if any(k in r for k in ["Revenue", "Gross Profit", "Operating", "EBIT", "EBITDA", "Net Income", "EPS"])]
                elif view_preset == "Flux de Trésorerie & Bilan":
                    default_rows = [r for r in all_rows if any(k in r for k in ["Cash", "Capex", "Free Cash Flow", "Debt", "Equity", "Assets", "Liabilities"])]
                elif view_preset == "Uniquement Divisions / Segments":
                    default_rows = [r for r in all_rows if active_styles.get(r) == "ITALIC" or r.strip() in ["Revenue", "Operating Income", "EBIT"]]
                else:
                    default_rows = all_rows

                selected_rows = st.multiselect(
                    "Lignes affichées",
                    options=all_rows,
                    default=default_rows
                )
            with f_col3:
                all_cols = list(active_df.columns)
                default_cols = all_cols[:min(8, len(all_cols))]
                selected_cols = st.multiselect(
                    "Périodes affichées (mobile-friendly)",
                    options=all_cols,
                    default=default_cols
                )

        if selected_rows and selected_cols:
            filtered_df = active_df.loc[selected_rows, selected_cols]
            st.dataframe(
                format_statement_styler(filtered_df, active_styles, UNIT_DIVISOR),
                use_container_width=True,
                height=650
            )
        else:
            st.warning("Sélectionne au moins une ligne et une période dans les filtres.")

# ==============================================================================
# VUE 2 : VALORISATION DCF (CONSOLIDÉ & SUM-OF-THE-PARTS PAR DIVISION)
# ==============================================================================
elif page in ("📐 Valorisation DCF (Consolidé & Divisions)", "Valorisation DCF (Consolidé & Divisions)"):
    from quant_scoring_engine import save_dcf_model_db, load_dcf_model_db

    st.title(f"Modèle DCF Multi-Périodes — {selected_ticker}")

    if df_10k.empty:
        st.error("Données 10-K requises pour initialiser la base opérationnelle du DCF.")
        st.stop()

    if "saved_dcf_models" not in st.session_state:
        st.session_state["saved_dcf_models"] = {}

    if selected_ticker not in st.session_state["saved_dcf_models"]:
        db_dcf = load_dcf_model_db(selected_ticker)
        if db_dcf:
            st.session_state["saved_dcf_models"][selected_ticker] = db_dcf

    persisted_dcf = st.session_state["saved_dcf_models"].get(selected_ticker, {})

    latest_fy = df_10k.columns[0]
    base_rev = float(df_10k.loc["Revenue", latest_fy]) if "Revenue" in df_10k.index and pd.notna(df_10k.loc["Revenue", latest_fy]) else 0.0
    base_fcf = float(df_10k.loc["Free Cash Flow", latest_fy]) if "Free Cash Flow" in df_10k.index and pd.notna(df_10k.loc["Free Cash Flow", latest_fy]) else 0.0

    latest_nd, nd_source = get_latest_metric(df_10q, df_10k, ["Net Debt"])
    latest_shares_units, shares_source = get_latest_metric(
        df_10q,
        df_10k,
        [
            "Total Share Outstanding",
            "Diluted Shares",
            "Basic Shares",
            "Shares Outstanding",
            "Weighted Average Shares Diluted",
            "Weighted Average Shares Basic",
            "Common Stock Shares Outstanding"
        ]
    )

    default_fcf_margin = round((base_fcf / base_rev) * 100, 2) if base_rev > 0 else 15.0
    default_mode_idx = 1 if persisted_dcf.get("mode") == "Sum-of-the-Parts (SOTP)" else 0

    top_c1, top_c2 = st.columns([2.6, 1.0])
    with top_c1:
        dcf_mode = st.radio(
            "Architecture de valorisation",
            ["Société Consolidée", "Par Divisions (Sum-of-the-Parts / SOTP)"],
            index=default_mode_idx,
            horizontal=True,
            key=f"dcf_mode_{selected_ticker}",
        )
    with top_c2:
        if persisted_dcf.get("saved_at"):
            st.success(f"💾 DCF sauvegardée ({persisted_dcf['saved_at']})")
        else:
            st.caption("ℹ️ Brouillon non sauvegardé en base")

    st.info(
        f"Base opérationnelle ({latest_fy}) : Revenue **{base_rev / 1e6:,.1f} M$** | "
        f"FCF **{base_fcf / 1e6:,.1f} M$** ({default_fcf_margin:.2f}%)  —  "
        f"Bilan & Actions : Dette Nette **{latest_nd / 1e6:,.1f} M$** *[{nd_source}]* | "
        f"Actions **{int(round(latest_shares_units)):,}** *[{shares_source}]*"
    )

    st.subheader("Pont Valeur d'Entreprise → Valeur Intrinsèque / Action")
    b_col1, b_col2, b_col3, b_col4 = st.columns(4)
    with b_col1:
        remaining_buybacks_m = st.number_input(
            "Enveloppe Share Buybacks (M$)",
            value=float(persisted_dcf.get("remaining_buybacks_m", 0.0)),
            step=1000.0, format="%.2f", key=f"dcf_bb_m_{selected_ticker}"
        )
    with b_col2:
        buyback_years = st.number_input(
            "Horizon Buybacks (Années)",
            value=int(persisted_dcf.get("buyback_years", 10)),
            min_value=1, max_value=30, step=1, format="%d", key=f"dcf_bb_y_{selected_ticker}"
        )
    with b_col3:
        net_debt_input_m = st.number_input(
            f"Dette Nette soustraite (M$) — {nd_source}",
            value=float(persisted_dcf.get("net_debt_m", round(latest_nd / 1e6, 2))),
            step=100.0, format="%.2f", key=f"dcf_nd_{selected_ticker}"
        )
    with b_col4:
        default_sh = int(persisted_dcf.get("shares_units", int(round(latest_shares_units)) if latest_shares_units > 0 else 1))
        shares_input_units = st.number_input(
            f"Nombre d'actions (Unités) — {shares_source}",
            value=max(1, default_sh),
            min_value=1, step=100000, format="%d", key=f"dcf_sh_{selected_ticker}"
        )

    st.divider()

    def discount_buybacks_m(total_buybacks_m: float, years: int, wacc_pct: float) -> float:
        if total_buybacks_m == 0 or years <= 0:
            return 0.0
        wacc = wacc_pct / 100.0
        annual_bb = total_buybacks_m / float(years)
        if wacc == 0:
            return total_buybacks_m
        return sum(annual_bb / ((1.0 + wacc) ** t) for t in range(1, years + 1))

    def run_dcf_from_fcf(fcf_0_m: float, cagrs_pct: list, lt_growth_pct: float, wacc_pct: float):
        wacc = wacc_pct / 100.0
        g_lt = lt_growth_pct / 100.0

        if wacc <= g_lt:
            return None, "Erreur : le WACC doit être strictement supérieur au taux de croissance à long terme (LT Growth Rate)."

        active_cagrs = []
        for idx, c in enumerate(cagrs_pct):
            if c is None or (isinstance(c, float) and np.isnan(c)):
                later_filled = [x for x in cagrs_pct[idx + 1:] if x is not None and not (isinstance(x, float) and np.isnan(x))]
                if later_filled:
                    return None, f"Erreur : la période P{idx + 1} est vide alors qu'une période suivante est renseignée."
                break
            active_cagrs.append(float(c))

        if not active_cagrs:
            return None, "Erreur : renseigne au moins le taux de croissance de la Période 1 (P1)."

        records = []
        curr_fcf = fcf_0_m
        pv_sum = 0.0

        for period_idx, cagr_pct in enumerate(active_cagrs, start=1):
            g = cagr_pct / 100.0
            for yr_in_period in range(1, 6):
                t = (period_idx - 1) * 5 + yr_in_period
                curr_fcf = curr_fcf * (1.0 + g)
                df_factor = (1.0 + wacc) ** t
                pv_fcf = curr_fcf / df_factor
                pv_sum += pv_fcf
                records.append({
                    "Année": f"Y{t}",
                    "Période": f"P{period_idx}",
                    "CAGR": f"{cagr_pct:.2f}%",
                    "FCF (M$)": curr_fcf,
                    "PV FCF (M$)": pv_fcf
                })

        horizon_years = len(records)
        fcf_terminal_base = records[-1]["FCF (M$)"]
        tv_undiscounted = (fcf_terminal_base * (1.0 + g_lt)) / (wacc - g_lt)
        pv_tv = tv_undiscounted / ((1.0 + wacc) ** horizon_years)
        ev_m = pv_sum + pv_tv

        return {
            "schedule": pd.DataFrame(records),
            "horizon_years": horizon_years,
            "pv_fcf_m": pv_sum,
            "tv_undiscounted_m": tv_undiscounted,
            "pv_tv_m": pv_tv,
            "enterprise_value_m": ev_m
        }, None

    if dcf_mode == "Société Consolidée":
        st.subheader("Paramètres DCF Consolidé")
        state_prefix = f"dcf_cons_{selected_ticker}"
        if f"{state_prefix}_rev" not in st.session_state:
            st.session_state[f"{state_prefix}_rev"] = float(persisted_dcf.get("rev_base_m", round(base_rev / 1e6, 2)))
            st.session_state[f"{state_prefix}_margin"] = float(persisted_dcf.get("fcf_margin_pct", float(default_fcf_margin)))
            st.session_state[f"{state_prefix}_fcf"] = float(persisted_dcf.get("fcf_base_m", round(base_fcf / 1e6, 2)))

        def on_rev_or_margin_change():
            r_val = st.session_state[f"{state_prefix}_rev"]
            m_val = st.session_state[f"{state_prefix}_margin"]
            st.session_state[f"{state_prefix}_fcf"] = round(r_val * (m_val / 100.0), 2)

        def on_fcf_manual_change():
            r_val = st.session_state[f"{state_prefix}_rev"]
            f_val = st.session_state[f"{state_prefix}_fcf"]
            if r_val > 0:
                st.session_state[f"{state_prefix}_margin"] = round((f_val / r_val) * 100.0, 2)

        saved_cagrs = persisted_dcf.get("cagrs_pct", [7.27, 5.00, None, None, None, None])
        while len(saved_cagrs) < 6:
            saved_cagrs.append(None)

        r1_c1, r1_c2, r1_c3, r1_c4, r1_c5 = st.columns(5)
        with r1_c1:
            st.number_input("Revenue Base (M$)", key=f"{state_prefix}_rev", step=100.0, format="%.2f", on_change=on_rev_or_margin_change)
        with r1_c2:
            st.number_input("FCF Margin (%)", key=f"{state_prefix}_margin", step=0.5, format="%.2f", on_change=on_rev_or_margin_change)
        with r1_c3:
            fcf_base_m = st.number_input("FCF Base (M$)", key=f"{state_prefix}_fcf", step=50.0, format="%.2f", on_change=on_fcf_manual_change)
        with r1_c4:
            lt_growth_pct = st.number_input("LT Growth Rate (%)", value=float(persisted_dcf.get("lt_growth_pct", 3.0)), step=0.25, format="%.2f", key=f"{state_prefix}_lt")
        with r1_c5:
            wacc_pct = st.number_input("WACC (%)", value=float(persisted_dcf.get("wacc", 8.58)), step=0.10, format="%.2f", key=f"{state_prefix}_wacc")

        r2_c1, r2_c2, r2_c3, r2_c4, r2_c5, r2_c6 = st.columns(6)
        with r2_c1:
            cagr_p1 = st.number_input("CAGR P1 (Y1-5 %)", value=float(saved_cagrs[0]) if saved_cagrs[0] is not None else 7.27, step=0.25, format="%.2f", key=f"{state_prefix}_p1")
        with r2_c2:
            cagr_p2 = st.number_input("CAGR P2 (Y6-10 %)", value=float(saved_cagrs[1]) if saved_cagrs[1] is not None else None, placeholder="Vide = TV en Y5", step=0.25, format="%.2f", key=f"{state_prefix}_p2")
        with r2_c3:
            cagr_p3 = st.number_input("CAGR P3 (Y11-15 %)", value=float(saved_cagrs[2]) if saved_cagrs[2] is not None else None, placeholder="Vide = TV en Y10", step=0.25, format="%.2f", key=f"{state_prefix}_p3")
        with r2_c4:
            cagr_p4 = st.number_input("CAGR P4 (Y16-20 %)", value=float(saved_cagrs[3]) if saved_cagrs[3] is not None else None, placeholder="Vide", step=0.25, format="%.2f", key=f"{state_prefix}_p4")
        with r2_c5:
            cagr_p5 = st.number_input("CAGR P5 (Y21-25 %)", value=float(saved_cagrs[4]) if saved_cagrs[4] is not None else None, placeholder="Vide", step=0.25, format="%.2f", key=f"{state_prefix}_p5")
        with r2_c6:
            cagr_p6 = st.number_input("CAGR P6 (Y26-30 %)", value=float(saved_cagrs[5]) if saved_cagrs[5] is not None else None, placeholder="Vide", step=0.25, format="%.2f", key=f"{state_prefix}_p6")

        res, err = run_dcf_from_fcf(
            fcf_0_m=float(fcf_base_m),
            cagrs_pct=[cagr_p1, cagr_p2, cagr_p3, cagr_p4, cagr_p5, cagr_p6],
            lt_growth_pct=float(lt_growth_pct),
            wacc_pct=float(wacc_pct)
        )

        if err:
            st.error(err)
        else:
            horizon_y = res["horizon_years"]
            ev_m = res["enterprise_value_m"]
            pv_bb_m = discount_buybacks_m(remaining_buybacks_m, int(buyback_years), float(wacc_pct))
            eq_val_m = ev_m + pv_bb_m - net_debt_input_m
            implied_price = (eq_val_m * 1e6) / shares_input_units if shares_input_units > 0 else np.nan

            dcf_payload = {
                "mode": "Société Consolidée",
                "horizon_years": horizon_y,
                "rev_base_m": st.session_state[f"{state_prefix}_rev"],
                "fcf_margin_pct": st.session_state[f"{state_prefix}_margin"],
                "fcf_base_m": float(fcf_base_m),
                "cagrs_pct": [cagr_p1, cagr_p2, cagr_p3, cagr_p4, cagr_p5, cagr_p6],
                "lt_growth_pct": float(lt_growth_pct),
                "wacc": float(wacc_pct),
                "remaining_buybacks_m": float(remaining_buybacks_m),
                "buyback_years": int(buyback_years),
                "pv_fcf_m": round(res["pv_fcf_m"], 2),
                "pv_tv_m": round(res["pv_tv_m"], 2),
                "enterprise_value_m": round(ev_m, 2),
                "pv_buybacks_m": round(pv_bb_m, 2),
                "net_debt_m": float(net_debt_input_m),
                "equity_value_m": round(eq_val_m, 2),
                "shares_units": int(shares_input_units),
                "fair_value": round(float(implied_price), 2) if pd.notna(implied_price) else None,
            }
            if persisted_dcf.get("saved_at"):
                dcf_payload["saved_at"] = persisted_dcf["saved_at"]
            st.session_state["saved_dcf_models"][selected_ticker] = dcf_payload

            st.divider()
            m1, m2, m3, m4, m5, m6 = st.columns(6)
            m1.metric(f"PV des FCF ({horizon_y} ans)", f"{res['pv_fcf_m']:,.0f} M$")
            m2.metric(f"PV TV (relais Y{horizon_y})", f"{res['pv_tv_m']:,.0f} M$", f"{res['pv_tv_m']/ev_m*100:.1f}% EV" if ev_m != 0 else None)
            m3.metric("Enterprise Value (EV)", f"{ev_m:,.0f} M$")
            m4.metric("PV Share Buybacks", f"+{pv_bb_m:,.0f} M$")
            m5.metric("Equity Value", f"{eq_val_m:,.0f} M$")
            m6.metric("Valeur Intrinsèque / Action", f"{implied_price:,.2f} $" if pd.notna(implied_price) else "N/A")

            if st.button("💾 Sauvegarder la DCF (Persistance & Synchronisation Scoring)", type="primary", use_container_width=True, key=f"btn_save_dcf_cons_{selected_ticker}"):
                dcf_payload["saved_at"] = pd.Timestamp.now().strftime("%d/%m/%Y %H:%M")
                save_dcf_model_db(selected_ticker, dcf_payload)
                st.session_state["saved_dcf_models"][selected_ticker] = dcf_payload
                st.success(f"✅ DCF Consolidée sauvegardée pour {selected_ticker} (Valeur intrinsèque : {dcf_payload['fair_value']} $) et synchronisée avec le Scoring Quantitatif.")

            with st.expander(f"Détail des flux actualisés sur {horizon_y} ans"):
                st.dataframe(res["schedule"].style.format({"FCF (M$)": "{:,.1f}", "PV FCF (M$)": "{:,.1f}"}), use_container_width=True)

    else:
        st.subheader("Paramètres DCF par Division (Sum-of-the-Parts)")
        if persisted_dcf.get("mode") == "Sum-of-the-Parts (SOTP)" and persisted_dcf.get("divisions_inputs"):
            init_divs = persisted_dcf["divisions_inputs"]
        else:
            seg_rows = [
                r for r in df_10k.index
                if r.strip().startswith("Revenue - ") and pd.notna(df_10k.loc[r, latest_fy]) and df_10k.loc[r, latest_fy] > 0
            ]
            if not seg_rows:
                init_divs = [{
                    "Division": "Core Business",
                    "Rev (M$)": round(base_rev / 1e6, 1),
                    "FCF %": default_fcf_margin,
                    "FCF (M$)": round(base_fcf / 1e6, 1),
                    "P1 %": 7.27, "P2 %": 5.00, "P3 %": np.nan,
                    "P4 %": np.nan, "P5 %": np.nan, "P6 %": np.nan,
                    "LT %": 3.00, "WACC %": 8.58,
                }]
            else:
                init_divs = []
                for r in seg_rows:
                    seg_name = r.strip().replace("Revenue - ", "")
                    seg_rev_m = round(float(df_10k.loc[r, latest_fy]) / 1e6, 1)
                    init_divs.append({
                        "Division": seg_name,
                        "Rev (M$)": seg_rev_m,
                        "FCF %": default_fcf_margin,
                        "FCF (M$)": round(seg_rev_m * (default_fcf_margin / 100.0), 1),
                        "P1 %": 7.27, "P2 %": 5.00, "P3 %": np.nan,
                        "P4 %": np.nan, "P5 %": np.nan, "P6 %": np.nan,
                        "LT %": 3.00, "WACC %": 8.58,
                    })

        df_divs_input = pd.DataFrame(init_divs)

        compact_col_config = {
            "Division": st.column_config.TextColumn("Division", width="medium"),
            "Rev (M$)": st.column_config.NumberColumn("Rev (M$)", format="%.1f", width="small"),
            "FCF %": st.column_config.NumberColumn("FCF %", format="%.2f", width="small"),
            "FCF (M$)": st.column_config.NumberColumn("FCF (M$)", format="%.1f", width="small"),
            "P1 %": st.column_config.NumberColumn("P1 %", format="%.2f", width="small"),
            "P2 %": st.column_config.NumberColumn("P2 %", format="%.2f", width="small"),
            "P3 %": st.column_config.NumberColumn("P3 %", format="%.2f", width="small"),
            "P4 %": st.column_config.NumberColumn("P4 %", format="%.2f", width="small"),
            "P5 %": st.column_config.NumberColumn("P5 %", format="%.2f", width="small"),
            "P6 %": st.column_config.NumberColumn("P6 %", format="%.2f", width="small"),
            "LT %": st.column_config.NumberColumn("LT %", format="%.2f", width="small"),
            "WACC %": st.column_config.NumberColumn("WACC %", format="%.2f", width="small"),
        }

        edited_divs = st.data_editor(
            df_divs_input, num_rows="dynamic", hide_index=True, column_config=compact_col_config,
            use_container_width=True, key=f"dcf_sotp_editor_{selected_ticker}"
        )

        sotp_results = []
        total_ev_m = 0.0
        weighted_wacc_num = 0.0
        has_error = False

        for idx, drow in edited_divs.iterrows():
            div_name = str(drow["Division"])
            rev_val = float(drow["Rev (M$)"]) if pd.notna(drow["Rev (M$)"]) else 0.0
            margin_val = float(drow["FCF %"]) if pd.notna(drow["FCF %"]) else 0.0
            fcf_val = float(drow["FCF (M$)"]) if pd.notna(drow["FCF (M$)"]) else 0.0

            if idx < len(df_divs_input):
                orig = df_divs_input.iloc[idx]
                if fcf_val == orig["FCF (M$)"] and (rev_val != orig["Rev (M$)"] or margin_val != orig["FCF %"]):
                    effective_fcf_0_m = rev_val * (margin_val / 100.0)
                else:
                    effective_fcf_0_m = fcf_val
            else:
                effective_fcf_0_m = fcf_val if fcf_val != 0 else rev_val * (margin_val / 100.0)

            div_wacc = float(drow["WACC %"]) if pd.notna(drow["WACC %"]) else 9.0
            div_lt = float(drow["LT %"]) if pd.notna(drow["LT %"]) else 2.5

            res, err = run_dcf_from_fcf(
                fcf_0_m=effective_fcf_0_m,
                cagrs_pct=[drow["P1 %"], drow["P2 %"], drow["P3 %"], drow["P4 %"], drow["P5 %"], drow["P6 %"]],
                lt_growth_pct=div_lt,
                wacc_pct=div_wacc
            )
            if err:
                st.error(f"[{div_name}] {err}")
                has_error = True
                break

            ev_div_m = res["enterprise_value_m"]
            total_ev_m += ev_div_m
            weighted_wacc_num += ev_div_m * div_wacc
            sotp_results.append({
                "Division": div_name,
                "Horizon": f"Y{res['horizon_years']}",
                "FCF Base (M$)": effective_fcf_0_m,
                "PV FCF (M$)": res["pv_fcf_m"],
                "PV TV (M$)": res["pv_tv_m"],
                "Enterprise Value (M$)": ev_div_m,
            })

        if not has_error and sotp_results:
            df_sotp = pd.DataFrame(sotp_results)
            df_sotp["Poids EV (%)"] = (df_sotp["Enterprise Value (M$)"] / total_ev_m) * 100 if total_ev_m != 0 else 0.0

            avg_wacc_sotp = (weighted_wacc_num / total_ev_m) if total_ev_m > 0 else 9.0
            pv_bb_sotp_m = discount_buybacks_m(remaining_buybacks_m, int(buyback_years), avg_wacc_sotp)
            eq_val_sotp_m = total_ev_m + pv_bb_sotp_m - net_debt_input_m
            implied_price_sotp = (eq_val_sotp_m * 1e6) / shares_input_units if shares_input_units > 0 else np.nan

            dcf_sotp_payload = {
                "mode": "Sum-of-the-Parts (SOTP)",
                "divisions_table": sotp_results,
                "divisions_inputs": edited_divs.to_dict(orient="records"),
                "wacc": round(avg_wacc_sotp, 2),
                "remaining_buybacks_m": float(remaining_buybacks_m),
                "buyback_years": int(buyback_years),
                "enterprise_value_m": round(total_ev_m, 2),
                "pv_buybacks_m": round(pv_bb_sotp_m, 2),
                "net_debt_m": float(net_debt_input_m),
                "equity_value_m": round(eq_val_sotp_m, 2),
                "shares_units": int(shares_input_units),
                "fair_value": round(float(implied_price_sotp), 2) if pd.notna(implied_price_sotp) else None,
            }
            if persisted_dcf.get("saved_at"):
                dcf_sotp_payload["saved_at"] = persisted_dcf["saved_at"]
            st.session_state["saved_dcf_models"][selected_ticker] = dcf_sotp_payload

            st.subheader("Synthèse Sum-of-the-Parts (SOTP)")
            s1, s2, s3, s4, s5 = st.columns(5)
            s1.metric("Somme des EV Divisions", f"{total_ev_m:,.0f} M$")
            s2.metric("PV Share Buybacks", f"+{pv_bb_sotp_m:,.0f} M$")
            s3.metric("Dette Nette Consolidée", f"-{net_debt_input_m:,.0f} M$")
            s4.metric("Equity Value Totale", f"{eq_val_sotp_m:,.0f} M$")
            s5.metric("Valeur Intrinsèque / Action", f"{implied_price_sotp:,.2f} $" if pd.notna(implied_price_sotp) else "N/A")

            if st.button("💾 Sauvegarder la DCF SOTP (Persistance & Synchronisation Scoring)", type="primary", use_container_width=True, key=f"btn_save_dcf_sotp_{selected_ticker}"):
                dcf_sotp_payload["saved_at"] = pd.Timestamp.now().strftime("%d/%m/%Y %H:%M")
                save_dcf_model_db(selected_ticker, dcf_sotp_payload)
                st.session_state["saved_dcf_models"][selected_ticker] = dcf_sotp_payload
                st.success(f"✅ DCF SOTP sauvegardée pour {selected_ticker} (Valeur intrinsèque : {dcf_sotp_payload['fair_value']} $) et synchronisée avec le Scoring Quantitatif.")

            st.dataframe(df_sotp.style.format({
                "FCF Base (M$)": "{:,.1f}",
                "PV FCF (M$)": "{:,.1f}",
                "PV TV (M$)": "{:,.1f}",
                "Enterprise Value (M$)": "{:,.1f}",
                "Poids EV (%)": "{:.1f}%"
            }), use_container_width=True)

# ==============================================================================
if page == "🎯 Scoring Quantitatif":
    from quant_scoring_ui import render_quant_scoring_page
    render_quant_scoring_page(selected_ticker, company_names, extracted_tickers, ticker_snapshots, load_company_data)
    st.stop()

if page == "⚖️ Peer Group":
    from quant_scoring_ui import render_peer_group_page
    render_peer_group_page(selected_ticker, company_names, extracted_tickers, ticker_snapshots, load_company_data)
    st.stop()

# VUE 3 : FICHE VALEUR & INVESTMENT CASE (PEERS + WYSIWYG + VERROUILLAGE)
# ==============================================================================
elif page in (
    "📊 Synthèse de Valorisation (Matrice Globale)",
    "🏢 Valorisation Multiples Peers",
    "🌐 Valorisation Multiples Forward vs Secteur",
    "⏱️ Valorisation Multiples PE Actualisé",
    "🏦 Valorisation RIM (Price-to-Book)",
    "💵 Valorisation Dividend Discount Model (DDM)",
):
    from valuation_ui import render_valuation_module
    render_valuation_module(
        subview=page,
        selected_ticker=selected_ticker,
        company_names=company_names,
        extracted_tickers=extracted_tickers,
        df_10k=df_10k,
        df_10q=df_10q,
        load_company_data_fn=load_company_data,
    )

elif page == "📝 Fiche Valeur & Investment Case":
    st.title(f"📝 Fiche Valeur — {selected_ticker} ({company_names.get(selected_ticker, '')})")

    can_write = has_permission(USER_ROLE, "can_write_fiche")
    can_delete = has_permission(USER_ROLE, "can_delete_fiche")

    draft_key = f"fiche_draft_html_{selected_ticker}"
    if draft_key not in st.session_state:
        if ticker_snapshots and ticker_snapshots[0]["fiche_html"]:
            st.session_state[draft_key] = ticker_snapshots[0]["fiche_html"]
        else:
            st.session_state[draft_key] = FICHE_TEMPLATE_HTML

    view_choices = []
    if can_write:
        view_choices.append("✏️ Brouillon actif (Rédaction / Mise à jour)")
    for snap in ticker_snapshots:
        dt_str = pd.to_datetime(snap["created_at"]).strftime("%Y-%m-%d %H:%M")
        fv_disp = f" | FV: {snap['dcf'].get('fair_value')} $" if snap["dcf"].get("fair_value") else ""
        view_choices.append(
            f"🔒 [{dt_str}] {snap['version_tag']} — par {snap['author']}{fv_disp} ::{snap['snapshot_id']}"
        )

    if not view_choices:
        st.info("Aucune Fiche Valeur verrouillée n'existe encore pour cet émetteur.")
        st.stop()

    selected_doc_label = st.selectbox(
        "Version de la Fiche Valeur",
        view_choices,
        format_func=lambda x: x.split(" ::")[0]
    )

    # --- CAS A : CONSULTATION D'UNE FICHE VERROUILLÉE & HORODATÉE ---
    if selected_doc_label.startswith("🔒"):
        target_snap_id = selected_doc_label.split("::")[1]
        snap = next(s for s in ticker_snapshots if s["snapshot_id"] == target_snap_id)
        dt_full = pd.to_datetime(snap["created_at"]).strftime("%d/%m/%Y à %H:%M:%S")

        col_banner, col_actions = st.columns([2.8, 1.4])
        with col_banner:
            st.warning(
                f"🔒 **ARCHIVE VERROUILLÉE** — Enregistrée le **{dt_full}** par **{snap['author']}** "
                f"(Version : *{snap['version_tag']}*)."
            )
        with col_actions:
            act_c1, act_c2 = st.columns(2)
            with act_c1:
                if can_write:
                    if st.button("📄 Charger dans brouillon", use_container_width=True):
                        st.session_state[draft_key] = snap["fiche_html"]
                        if snap.get("peers", {}).get("selected_peers"):
                            st.session_state[f"peers_sel_{selected_ticker}"] = snap["peers"]["selected_peers"]
                        log_event(
                            CURRENT_USER["username"],
                            "SNAPSHOT_CLONED_TO_DRAFT",
                            f"Chargement de [{snap['version_tag']}] dans le brouillon actif",
                            ticker=selected_ticker,
                            role=USER_ROLE,
                        )
                        st.success("Copié dans le brouillon actif.")
            with act_c2:
                if can_delete:
                    if st.button("🗑️ Supprimer (Admin)", type="secondary", use_container_width=True):
                        st.session_state[f"confirm_del_{target_snap_id}"] = True

        if can_delete and st.session_state.get(f"confirm_del_{target_snap_id}"):
            st.error(
                f"⚠️ Confirmer la suppression définitive de la fiche **[{snap['version_tag']}]** ? "
                f"Cette suppression sera inscrite de façon permanente dans l'Audit Trail."
            )
            c_yes, c_no, _ = st.columns([1, 1, 3])
            with c_yes:
                if st.button("✅ Confirmer la suppression", type="primary", use_container_width=True):
                    delete_snapshot(target_snap_id, CURRENT_USER)
                    st.session_state.pop(f"confirm_del_{target_snap_id}", None)
                    st.rerun()
            with c_no:
                if st.button("Annuler", use_container_width=True):
                    st.session_state.pop(f"confirm_del_{target_snap_id}", None)
                    st.rerun()

        with st.expander("📊 États Financiers & Valorisation DCF figés à cette date", expanded=False):
            c_fin, c_dcf = st.columns(2)
            with c_fin:
                st.markdown("**Agrégats Comptables (Snapshot 10-K / 10-Q)**")
                ann_data = snap["financials"].get("annual_10k", {})
                if ann_data:
                    df_snap_fin = pd.DataFrame(
                        [{"Indicateur": k, f"Valeur ({snap['financials'].get('as_of_fy', 'FY')})": f"{v / UNIT_DIVISOR:,.1f}"} for k, v in ann_data.items()]
                    )
                    st.dataframe(df_snap_fin, hide_index=True, use_container_width=True)
            with c_dcf:
                st.markdown("**Paramètres & Sorties DCF figés**")
                dcf_data = snap["dcf"]
                if dcf_data and dcf_data.get("fair_value") is not None:
                    m_a, m_b, m_c = st.columns(3)
                    m_a.metric("Valeur Intrinsèque", f"{dcf_data.get('fair_value')} $")
                    m_b.metric("WACC", f"{dcf_data.get('wacc')} %")
                    m_c.metric("Enterprise Value", f"{dcf_data.get('enterprise_value_m'):,.0f} M$")
                    st.json(dcf_data, expanded=False)
                else:
                    st.info("Aucun modèle DCF actif lors de la sauvegarde de cette note.")

        peers_saved = snap.get("peers", {})
        if peers_saved and peers_saved.get("selected_peers"):
            with st.expander(f"⚖️ Comparaison Peer Group figée ({len(peers_saved['selected_peers'])} pairs)", expanded=True):
                st.caption(
                    f"Pairs retenus : {', '.join(peers_saved['selected_peers'])} | "
                    f"Fenêtre Annuelle : {peers_saved.get('ann_window', 1)}Y | Fenêtre Trimestrielle : {peers_saved.get('q_window', 1)}Q"
                )
                p_tab1, p_tab2 = st.tabs(["📈 Croissances (Annuel & Trimestriel)", "💰 Marges (Annuel & Trimestriel)"])
                with p_tab1:
                    if "ann_growth" in peers_saved:
                        st.markdown("**Croissance Annuelle (CAGR)**")
                        df_ag = pd.DataFrame(peers_saved["ann_growth"])
                        st.dataframe(style_peer_table(df_ag, selected_ticker), use_container_width=True)
                    if "q_growth" in peers_saved:
                        st.markdown("**Croissance Trimestrielle (YoY)**")
                        df_qg = pd.DataFrame(peers_saved["q_growth"])
                        st.dataframe(style_peer_table(df_qg, selected_ticker), use_container_width=True)
                with p_tab2:
                    if "ann_margins" in peers_saved:
                        st.markdown("**Marges Annuelles (Moyenne sur fenêtre)**")
                        df_am = pd.DataFrame(peers_saved["ann_margins"])
                        st.dataframe(style_peer_table(df_am, selected_ticker), use_container_width=True)
                    if "q_margins" in peers_saved:
                        st.markdown("**Marges Trimestrielles (Moyenne sur fenêtre)**")
                        df_qm = pd.DataFrame(peers_saved["q_margins"])
                        st.dataframe(style_peer_table(df_qm, selected_ticker), use_container_width=True)

        st.subheader("Contenu de l'Investment Case (Lecture seule)")
        st.markdown(f'<div class="locked-doc-box">{snap["fiche_html"]}</div>', unsafe_allow_html=True)

    # --- CAS B : ÉDITION DU BROUILLON ACTIF (PEERS + TEXTE + VERROUILLAGE) ---
    else:
        dcf_current = st.session_state.get("saved_dcf_models", {}).get(selected_ticker)
        if dcf_current:
            st.success(
                f"✅ Modèle DCF actif prêt à être figé : **{dcf_current['mode']}** | "
                f"Valeur Intrinsèque : **{dcf_current['fair_value']} $** | WACC : **{dcf_current['wacc']} %**"
            )
        else:
            st.info(
                "💡 Astuce : passe par l'onglet **Valorisation DCF** avant de sauvegarder si tu souhaites lier tes hypothèses DCF à cette fiche."
            )

        st.subheader("⚖️ Analyse Comparative vs Peers (Jusqu'à 20 pairs)")

        peers_state_key = f"peers_sel_{selected_ticker}"
        if peers_state_key not in st.session_state:
            prev_peers = ticker_snapshots[0].get("peers", {}).get("selected_peers", []) if ticker_snapshots else []
            st.session_state[peers_state_key] = [p for p in prev_peers if p in extracted_tickers and p != selected_ticker][:20]

        available_peers = [t for t in extracted_tickers if t != selected_ticker]

        p_col1, p_col2, p_col3 = st.columns([2.6, 0.7, 0.7])
        with p_col1:
            selected_peers = st.multiselect(
                "Sélectionner les sociétés comparables (max. 20)",
                options=available_peers,
                key=peers_state_key,
                max_selections=20,
                format_func=lambda t: f"{t} — {company_names.get(t, '')}"
            )
        with p_col2:
            ann_win = st.selectbox("Horizon Annuel", [1, 3, 5, 10], index=0, format_func=lambda x: f"{x}Y")
        with p_col3:
            q_win = st.selectbox("Horizon Trim.", [1, 2, 4], index=0, format_func=lambda x: f"{x}Q" if x > 1 else "Dernier Q")

        from quant_scoring_engine import save_shared_peers
        save_shared_peers(selected_ticker, selected_peers)
        peer_tables_dict = {"selected_peers": selected_peers, "ann_window": ann_win, "q_window": q_win}

        if selected_peers:
            with st.spinner("Calcul des multiples opérationnels, croissances et marges du Peer Group..."):
                comp_tables = build_peer_comparison_tables(selected_ticker, selected_peers, ann_window=ann_win, q_window=q_win)

            peer_tables_dict["ann_growth"] = comp_tables["ann_growth"].to_dict()
            peer_tables_dict["q_growth"] = comp_tables["q_growth"].to_dict()
            peer_tables_dict["ann_margins"] = comp_tables["ann_margins"].to_dict()
            peer_tables_dict["q_margins"] = comp_tables["q_margins"].to_dict()

            tab_pg_growth, tab_pg_margins = st.tabs([
                "📈 Comparaison des Croissances (Annuel & Trimestriel)",
                "💰 Comparaison des Marges (Annuel & Trimestriel)"
            ])

            with tab_pg_growth:
                st.markdown(f"**Croissance Annuelle (CAGR {ann_win}Y) — {selected_ticker} vs Peers**")
                st.dataframe(style_peer_table(comp_tables["ann_growth"], selected_ticker), use_container_width=True)
                st.markdown(f"**Croissance Trimestrielle (YoY sur {q_win}Q) — {selected_ticker} vs Peers**")
                st.dataframe(style_peer_table(comp_tables["q_growth"], selected_ticker), use_container_width=True)

            with tab_pg_margins:
                st.markdown(f"**Marges Opérationnelles & FCF Annuelles (Moyenne {ann_win}Y) — {selected_ticker} vs Peers**")
                st.dataframe(style_peer_table(comp_tables["ann_margins"], selected_ticker), use_container_width=True)
                st.markdown(f"**Marges Opérationnelles & FCF Trimestrielles (Moyenne {q_win}Q) — {selected_ticker} vs Peers**")
                st.dataframe(style_peer_table(comp_tables["q_margins"], selected_ticker), use_container_width=True)
        else:
            st.caption("Sélectionne au moins un pair ci-dessus pour générer automatiquement les tableaux comparatifs (Croissances & Marges, Moyenne, Médiane et Écart).")

        st.divider()

        st.subheader("✍️ Rédaction de l'Investment Case")
        if ticker_snapshots:
            st.caption("ℹ️ Le texte ci-dessous est pré-rempli avec ta dernière fiche archivée afin de faciliter sa mise à jour continue.")

        ctrl_c1, ctrl_c2, ctrl_c3 = st.columns([2.2, 1.1, 1.3])
        with ctrl_c1:
            version_tag_input = st.text_input(
                "Intitulé de la nouvelle mouture à verrouiller",
                placeholder="Ex: MàJ Post-Q3 2026, Révision Peers & Moat..."
            )
        with ctrl_c2:
            st.write("")
            st.write("")
            if st.button("🔄 Réinitialiser trame vierge", use_container_width=True):
                st.session_state[draft_key] = FICHE_TEMPLATE_HTML
                st.rerun()
        with ctrl_c3:
            st.write("")
            st.write("")
            save_clicked = st.button("🔒 Sauvegarder & Verrouiller", type="primary", use_container_width=True)

        quill_toolbar = [
            [{"header": [1, 2, 3, False]}],
            ["bold", "italic", "underline", "strike"],
            [{"color": []}, {"background": []}],
            [{"list": "ordered"}, {"list": "bullet"}],
            [{"align": []}],
            ["blockquote", "code-block"],
            ["clean"],
        ]

        editor_content = st_quill(
            value=st.session_state[draft_key],
            html=True,
            toolbar=quill_toolbar,
            key=f"quill_widget_{selected_ticker}"
        )

        if editor_content is not None:
            st.session_state[draft_key] = editor_content

        if save_clicked:
            fin_snapshot = extract_current_financials_snapshot(df_10k, df_10q)
            dcf_snapshot = dcf_current if dcf_current else {"note": "Aucun modèle DCF actif lors de la sauvegarde"}
            try:
                lock_and_save_snapshot(
                    ticker=selected_ticker,
                    actor_user=CURRENT_USER,
                    version_tag=version_tag_input,
                    financials_dict=fin_snapshot,
                    dcf_dict=dcf_snapshot,
                    peers_dict=peer_tables_dict,
                    fiche_html=st.session_state[draft_key],
                )
                st.success("🔒 Fiche Valeur, Comparaison Peers, États financiers et DCF archivés et verrouillés !")
                st.rerun()
            except PermissionError as pe:
                st.error(str(pe))

# ==============================================================================
# VUE 4 : PORTFOLIO MANAGEMENT (POSITIONS, RISQUE, PERF VS BENCHMARK, FX & GICS)
# ==============================================================================
elif page == "💼 Portfolio Management":
    st.title("💼 Portfolio Management & Risk Monitor")
    init_portfolio_tables()
    can_edit_ptf = has_permission(USER_ROLE, "can_write_fiche")

    portfolios_list = list_portfolios()

    top_c1, top_c2 = st.columns([2.5, 1.5])
    with top_c2:
        if can_edit_ptf:
            with st.expander("➕ Créer un nouveau portefeuille"):
                with st.form("new_ptf_form"):
                    p_name = st.text_input("Nom du portefeuille", placeholder="Ex: Iris Avenir, PEA, Mandat...")
                    p_bench = st.text_input("Indice de référence (Benchmark)", value="MSCI World NR")
                    p_cash = st.number_input("Cash initial (€)", value=100000.0, step=10000.0)
                    if st.form_submit_button("Créer le portefeuille", use_container_width=True):
                        if p_name.strip():
                            create_portfolio(p_name, p_bench, p_cash, CURRENT_USER)
                            st.rerun()

    if not portfolios_list:
        st.info("Aucun portefeuille configuré. Crée ton premier portefeuille via le panneau ci-dessus ou amorce le portefeuille modèle ci-dessous.")
        if can_edit_ptf and st.button("🚀 Initialiser le Portefeuille Modèle (Global Quality Core — US & Europe)", type="primary"):
            with st.spinner("Création du portefeuille modèle et téléchargement de 6 ans d'historiques + €STR BCE..."):
                from market_data_engine import sync_ecb_risk_free_rate, sync_market_history
                new_pid = create_portfolio("Global Quality Core", "MSCI World NR", 50000.0, CURRENT_USER)
                seed_positions = [
                    {"ticker": "NVDA", "name": "NVIDIA Corp", "quantity": 450.0, "average_price": 115.0, "currency": "USD", "country": "United States", "gics_l1": "Information Technology", "gics_l2": "Semiconductors", "gics_l3": "Semiconductors"},
                    {"ticker": "MSFT", "name": "Microsoft Corp", "quantity": 140.0, "average_price": 395.0, "currency": "USD", "country": "United States", "gics_l1": "Information Technology", "gics_l2": "Software & Services", "gics_l3": "Systems Software"},
                    {"ticker": "GOOGL", "name": "Alphabet Inc", "quantity": 300.0, "average_price": 162.0, "currency": "USD", "country": "United States", "gics_l1": "Communication Services", "gics_l2": "Media & Entertainment", "gics_l3": "Interactive Media"},
                    {"ticker": "AMZN", "name": "Amazon.com Inc", "quantity": 260.0, "average_price": 182.0, "currency": "USD", "country": "United States", "gics_l1": "Consumer Discretionary", "gics_l2": "Consumer Discretionary Distribution", "gics_l3": "Broadline Retail"},
                    {"ticker": "MC.PA", "name": "LVMH Moët Hennessy", "quantity": 75.0, "average_price": 640.0, "currency": "EUR", "country": "France", "gics_l1": "Consumer Discretionary", "gics_l2": "Consumer Durables & Apparel", "gics_l3": "Apparel, Accessories & Luxury"},
                    {"ticker": "ASML.AS", "name": "ASML Holding NV", "quantity": 65.0, "average_price": 710.0, "currency": "EUR", "country": "Netherlands", "gics_l1": "Information Technology", "gics_l2": "Semiconductors", "gics_l3": "Semiconductor Materials & Equipment"},
                    {"ticker": "NOVO-B.CO", "name": "Novo Nordisk A/S", "quantity": 400.0, "average_price": 780.0, "currency": "DKK", "country": "Denmark", "gics_l1": "Health Care", "gics_l2": "Pharmaceuticals & Biotech", "gics_l3": "Pharmaceuticals"},
                ]
                df_seed = pd.DataFrame(seed_positions)
                save_portfolio_positions(new_pid, "Global Quality Core", df_seed, CURRENT_USER, source_tag="MODEL_SEED")
                sync_ecb_risk_free_rate("market_risk.duckdb")
                sync_market_history(df_seed["ticker"].tolist(), db_path="market_risk.duckdb", lookback_years=6)
            st.rerun()
        st.stop()

    with top_c1:
        selected_ptf_name = st.selectbox(
            "Sélectionner le portefeuille à suivre",
            [p["name"] for p in portfolios_list],
        )

    active_ptf = next(p for p in portfolios_list if p["name"] == selected_ptf_name)
    pid = active_ptf["portfolio_id"]

    df_raw_pos = get_portfolio_positions(pid)
    tickers_in_ptf = df_raw_pos["ticker"].tolist() if not df_raw_pos.empty else []

    from realtime_stream import get_global_streamer
    from market_data_engine import FX_TICKERS, sync_ecb_risk_free_rate, sync_market_history, get_ttm_dividends_map, load_eur_price_matrix

    @st.cache_data(ttl=3600, show_spinner=False)
    def _cached_ttm_dividends(tkrs_tuple: tuple) -> dict:
        return get_ttm_dividends_map(list(tkrs_tuple), db_path="market_risk.duckdb", auto_fetch_missing=True)

    streamer = get_global_streamer()
    if tickers_in_ptf:
        streamer.start(tickers_in_ptf + list(FX_TICKERS.values()))
        sync_key = f"_auto_synced_{pid}_{pd.Timestamp.now().strftime('%Y-%m-%d')}"
        if not st.session_state.get(sync_key):
            try:
                sync_ecb_risk_free_rate("market_risk.duckdb")
                sync_market_history(tickers_in_ptf, db_path="market_risk.duckdb", lookback_years=6)
                st.session_state[sync_key] = True
            except Exception:
                pass

    rt_bar1, rt_bar2, rt_bar3 = st.columns([1.8, 1.3, 1.3])
    with rt_bar1:
        live_ws_active = st.toggle("⚡ Streaming Temps Réel Fluide (2.5s, sans grisage)", value=True, key=f"ws_live_{pid}")
    with rt_bar2:
        _, last_tick_label = streamer.get_snapshot(tickers_in_ptf)
        st.caption(f"🟢 Dernier tick : **{last_tick_label}** | US Live / EU 15m")
    with rt_bar3:
        if st.button("🗄️ Sync Historiques 6Y & €STR", key=f"sync_hist_{pid}", use_container_width=True):
            with st.spinner("Mise à jour des 6 ans d'historique Total Return (EUR) + €STR BCE..."):
                n_rf = sync_ecb_risk_free_rate("market_risk.duckdb")
                n_px = sync_market_history(tickers_in_ptf, db_path="market_risk.duckdb", lookback_years=6)
            st.success(f"Synchronisé : {n_px} cotations | {n_rf} jours €STR.")
            st.rerun()

    ttm_div_map = _cached_ttm_dividends(tuple(sorted(tickers_in_ptf))) if tickers_in_ptf else {}
    qtd_ref_map = get_qtd_reference_prices(tickers_in_ptf) if tickers_in_ptf else {}


    st.markdown("""
<style>
/* Supprime le grisage et le blocage souris/scroll pendant les rafraîchissements temps réel */
[data-stale="true"], .stElementContainer[data-stale="true"], div[data-testid="stVerticalBlock"] {
    opacity: 1 !important;
    transition: none !important;
    pointer-events: auto !important;
}
[data-testid="stDataFrame"], [data-testid="stDataFrame"] * {
    opacity: 1 !important;
    pointer-events: auto !important;
}
</style>
    """, unsafe_allow_html=True)

    @st.fragment(run_every=2.5 if live_ws_active else None)
    def render_live_monitor_and_pj1():
        df_fx_live = get_fx_rates_df(st.session_state.get(f"custom_fx_{pid}"))
        fx_map_live = dict(zip(df_fx_live["Devise"], df_fx_live["Last_Price"]))
        rt_q = fetch_realtime_market_data(tickers_in_ptf)
        period_refs_eur = get_all_period_ref_prices_eur(
            df_raw_pos["ticker"].tolist(),
            df_raw_pos["currency"].tolist(),
            fx_map_live,
        )

        rows_live = []
        for _, r in df_raw_pos.iterrows():
            tkr = r["ticker"]
            q_rt = rt_q.get(tkr, {})
            p_ref = period_refs_eur.get(tkr, {})
            qty = float(r["quantity"])
            avg_p = float(r["average_price"])
            curr = str(r["currency"])

            if str(tkr).upper().startswith("CASH_"):
                rt_p = 1.0
            else:
                fallback_px = p_ref.get("last_db_local") or r["real_time_price"] or avg_p
                rt_p = float(q_rt.get("real_time_price") or fallback_px)

            amount_local = qty * rt_p
            cost_local = qty * avg_p
            amount_eur = convert_to_eur(amount_local, curr, fx_map_live)
            cost_eur = convert_to_eur(cost_local, curr, fx_map_live)
            cost_to_date_pct = ((rt_p / avg_p) - 1.0) if avg_p > 0 else 0.0

            # Cours unitaire live converti en EUR pour alignement strict avec le Benchmark EUR
            unit_eur_live = convert_to_eur(rt_p, curr, fx_map_live)

            def _calc_eur_perf(ref_key: str, rt_key: str, db_col: str) -> float:
                ref_v = p_ref.get(ref_key)
                if ref_v and ref_v > 0 and unit_eur_live > 0:
                    return (unit_eur_live / ref_v) - 1.0
                return float(q_rt.get(rt_key, r.get(db_col) or 0.0))

            p_1d = float(q_rt["perf_1d"]) if (q_rt.get("perf_1d") is not None and not pd.isna(q_rt.get("perf_1d"))) else _calc_eur_perf("ref_1d_eur", "perf_1d", "perf_1d")
            p_wtd = _calc_eur_perf("ref_wtd_eur", "perf_wtd", "perf_wtd")
            p_mtd = _calc_eur_perf("ref_mtd_eur", "perf_mtd", "perf_mtd")
            p_qtd = _calc_eur_perf("ref_qtd_eur", "perf_qtd", "perf_mtd")
            p_ytd = _calc_eur_perf("ref_ytd_eur", "perf_ytd", "perf_ytd")
            ttm_d = float(ttm_div_map.get(tkr, 0.0))
            if ttm_d > 0 and rt_p > 0:
                div_y = (ttm_d / (rt_p / 100.0)) if curr == "GBp" else (ttm_d / rt_p)
            else:
                div_y = float(q_rt.get("div_yield", r["div_yield"] or 0.0))

            rows_live.append({
                "Ticker": tkr,
                "Name": r["name"] or company_names.get(tkr, ""),
                "Quantity": qty,
                "Average Price": avg_p,
                "Currency": curr,
                "Amount €": amount_eur,
                "Cost €": cost_eur,
                "Real time price": rt_p,
                "1D change %": p_1d,
                "WTD change %": p_wtd,
                "MTD change %": p_mtd,
                "QTD change %": p_qtd,
                "YTD change %": p_ytd,
                "Cost to Date": cost_to_date_pct,
                "Dividend Yield": div_y,
                "GICS L1": r["gics_l1"],
                "GICS L2": r["gics_l2"],
                "GICS L3": r["gics_l3"],
                "Country": r["country"],
                "beta_override": r["beta_override"],
                "max_dd_override": r["max_dd_override"],
                "vol_override": r["vol_override"],
                "var_override": r["var_override"],
            })

        df_c = pd.DataFrame(rows_live)
        cash_e = float(active_ptf["cash_eur"])
        invested_e = float(df_c["Amount €"].sum()) if not df_c.empty else 0.0
        nav_e = invested_e + cash_e
        pct_inv = (invested_e / nav_e) if nav_e > 0 else 0.0

        # Chargement des multiples depuis investable_universe pour les tickers du portefeuille
        df_u_ptf = load_universe_df()
        mult_map = {}
        if not df_u_ptf.empty:
            for _, ur in df_u_ptf.iterrows():
                mult_map[str(ur["yahoo_ticker"]).strip()] = {
                    "P/E": ur["pe_trailing"],
                    "EV/EBITDA": ur["ev_ebitda"],
                    "EV/EBIT": ur["ev_ebit"],
                    "EV/FCF": ur["ev_fcf"],
                    "EV/Revenue": ur["ev_revenue"],
                }

        for m_col in ["P/E", "EV/EBITDA", "EV/EBIT", "EV/FCF", "EV/Revenue"]:
            df_c[m_col] = df_c["Ticker"].map(lambda t: mult_map.get(str(t).strip(), {}).get(m_col, np.nan))

        def _weighted_harmonic_multiple(df_sub: pd.DataFrame, col_m: str) -> float:
            if df_sub.empty or col_m not in df_sub.columns:
                return np.nan
            valid = df_sub[(~df_sub["Ticker"].str.upper().str.startswith("CASH_")) & (df_sub[col_m].notna()) & (df_sub[col_m] > 0) & (df_sub["Weight %"] > 0)]
            if valid.empty:
                return np.nan
            w_sum = float(valid["Weight %"].sum())
            inv_sum = float((valid["Weight %"] / valid[col_m]).sum())
            return (w_sum / inv_sum) if inv_sum > 0 else np.nan

        if not df_c.empty and nav_e > 0:
            df_c["Weight %"] = df_c["Amount €"] / nav_e
            df_c["Daily contribution"] = df_c["Weight %"] * df_c["1D change %"]

            df_risk_auto = compute_position_risk_metrics(
                df_c["Ticker"].tolist(),
                df_c["Weight %"].tolist(),
                active_ptf["benchmark_name"],
                df_c["Currency"].tolist(),
            )
            for col_r, ov_col in [
                ("Beta", "beta_override"),
                ("Max Drawdown", "max_dd_override"),
                ("Volatility", "vol_override"),
                ("VaR", "var_override"),
            ]:
                df_c[col_r] = df_c[ov_col].combine_first(df_c["Ticker"].map(df_risk_auto[col_r]))

            df_c["Volatility Contribution"] = df_c["Ticker"].map(df_risk_auto["Volatility Contribution"])
            df_c["Beta contribution"] = df_c["Weight %"] * df_c["Beta"]

            p_1d_port = float((df_c["Weight %"] * df_c["1D change %"]).sum())
            p_wtd_port = float((df_c["Weight %"] * df_c["WTD change %"]).sum())
            p_mtd_port = float((df_c["Weight %"] * df_c["MTD change %"]).sum())
            p_qtd_port = float((df_c["Weight %"] * df_c["QTD change %"]).sum())
            p_ytd_port = float((df_c["Weight %"] * df_c["YTD change %"]).sum())
        else:
            p_1d_port = p_wtd_port = p_mtd_port = p_qtd_port = p_ytd_port = 0.0

        r_sum = compute_portfolio_risk_summary(df_c, pct_inv, active_ptf["benchmark_name"])
        if not df_c.empty and df_c["Beta"].notna().any():
            r_sum["beta"] = float(df_c["Beta contribution"].sum())

        # KPIs Live
        k1, k2, k3, k4, k5, k6, k7, k8 = st.columns(8)
        k1.metric("NAV Total (€)", f"{nav_e:,.0f} €")
        k2.metric("% Invested", f"{pct_inv * 100:.1f}%", f"Cash: {cash_e:,.0f} €")
        k3.metric("Perf 1D %", f"{p_1d_port * 100:+.2f}%")
        k4.metric("Perf YTD %", f"{p_ytd_port * 100:+.2f}%")
        k5.metric("Beta Portefeuille", f"{r_sum['beta']:.2f}" if pd.notna(r_sum.get("beta")) else "À connecter")
        k6.metric("Max Drawdown", f"{r_sum['max_dd'] * 100:.1f}%" if pd.notna(r_sum.get("max_dd")) else "À connecter")
        k7.metric("Volatility", f"{r_sum['volatility'] * 100:.1f}%" if pd.notna(r_sum.get("volatility")) else "À connecter")
        k8.metric("VaR (95%)", f"{r_sum['var'] * 100:.2f}%" if pd.notna(r_sum.get("var")) else "À connecter")

        # Barre des multiples de valorisation pondérés (Moyenne harmonique pondérée portefeuille)
        pm1, pm2, pm3, pm4, pm5, pm6 = st.columns([1, 1, 1, 1, 1, 1.3])
        ptf_pe = _weighted_harmonic_multiple(df_c, "P/E")
        ptf_ev_ebitda = _weighted_harmonic_multiple(df_c, "EV/EBITDA")
        ptf_ev_ebit = _weighted_harmonic_multiple(df_c, "EV/EBIT")
        ptf_ev_fcf = _weighted_harmonic_multiple(df_c, "EV/FCF")
        ptf_ev_rev = _weighted_harmonic_multiple(df_c, "EV/Revenue")
        pm1.metric("P/E Portefeuille", f"{ptf_pe:.1f}x" if pd.notna(ptf_pe) else "—")
        pm2.metric("EV/EBITDA Ptf", f"{ptf_ev_ebitda:.1f}x" if pd.notna(ptf_ev_ebitda) else "—")
        pm3.metric("EV/EBIT Ptf", f"{ptf_ev_ebit:.1f}x" if pd.notna(ptf_ev_ebit) else "—")
        pm4.metric("EV/FCF Ptf", f"{ptf_ev_fcf:.1f}x" if pd.notna(ptf_ev_fcf) else "—")
        pm5.metric("EV/Rev Ptf", f"{ptf_ev_rev:.2f}x" if pd.notna(ptf_ev_rev) else "—")
        with pm6:
            st.write("")
            if st.button("🔄 Sync Multiples Ptf", key=f"sync_mult_ptf_{pid}", use_container_width=True):
                eq_list = [t for t in tickers_in_ptf if not str(t).upper().startswith("CASH_")]
                with st.spinner("Actualisation des multiples du portefeuille..."):
                    for t_eq in eq_list:
                        add_universe_company(t_eq)
                st.rerun()

        st.subheader("📋 Suivi des Positions & Risque (PJ 1 — Temps Réel)")
        if df_c.empty:
            st.info("Aucune position dans ce portefeuille.")
        else:
            pj1_cols = [
                "Ticker", "Name", "Quantity", "Average Price", "Currency", "Amount €", "Weight %",
                "Real time price", "1D change %", "WTD change %", "MTD change %", "QTD change %", "YTD change %",
                "Cost to Date", "Daily contribution", "Dividend Yield",
                "P/E", "EV/EBITDA", "EV/EBIT", "EV/FCF", "EV/Revenue",
                "Beta", "Beta contribution", "Max Drawdown", "Volatility", "Volatility Contribution", "VaR"
            ]
            df_pj1 = df_c[pj1_cols].copy()

            df_pj1_disp = df_pj1.copy()
            pct_cols = [
                "Weight %", "1D change %", "WTD change %", "MTD change %", "QTD change %", "YTD change %",
                "Cost to Date", "Daily contribution", "Dividend Yield",
                "Max Drawdown", "Volatility", "Volatility Contribution", "VaR"
            ]
            for c in pct_cols:
                df_pj1_disp[c] = df_pj1_disp[c] * 100.0

            def _color_perf_fast(v):
                if pd.isna(v) or v == 0:
                    return ""
                return "color: #16a34a; font-weight: 500;" if v > 0 else "color: #dc2626; font-weight: 500;"

            perf_color_cols = ["1D change %", "WTD change %", "MTD change %", "YTD change %", "Cost to Date", "Daily contribution"]

            st.dataframe(
                df_pj1_disp.style.map(_color_perf_fast, subset=perf_color_cols),
                hide_index=True,
                use_container_width=True,
                height=340,
                column_config={
                    "Quantity": st.column_config.NumberColumn(format="%,.0f"),
                    "Average Price": st.column_config.NumberColumn(format="%.2f"),
                    "Amount €": st.column_config.NumberColumn(format="%,.0f €"),
                    "Weight %": st.column_config.NumberColumn(format="%.2f%%"),
                    "Real time price": st.column_config.NumberColumn(format="%.4f"),
                    "1D change %": st.column_config.NumberColumn(format="%+.2f%%"),
                    "WTD change %": st.column_config.NumberColumn(format="%+.2f%%"),
                    "MTD change %": st.column_config.NumberColumn(format="%+.2f%%"),
                    "YTD change %": st.column_config.NumberColumn(format="%+.2f%%"),
                    "Cost to Date": st.column_config.NumberColumn(format="%+.2f%%"),
                    "Daily contribution": st.column_config.NumberColumn(format="%+.2f%%"),
                    "Dividend Yield": st.column_config.NumberColumn(format="%.2f%%"),
                    "P/E": st.column_config.NumberColumn(format="%.1fx"),
                    "EV/EBITDA": st.column_config.NumberColumn(format="%.1fx"),
                    "EV/EBIT": st.column_config.NumberColumn(format="%.1fx"),
                    "EV/FCF": st.column_config.NumberColumn(format="%.1fx"),
                    "EV/Revenue": st.column_config.NumberColumn(format="%.2fx"),
                    "Beta": st.column_config.NumberColumn(format="%.2f"),
                    "Beta contribution": st.column_config.NumberColumn(format="%.2f"),
                    "Max Drawdown": st.column_config.NumberColumn(format="%.2f%%"),
                    "Volatility": st.column_config.NumberColumn(format="%.2f%%"),
                    "Volatility Contribution": st.column_config.NumberColumn(format="%.2f%%"),
                    "VaR": st.column_config.NumberColumn(format="%.2f%%"),
                },
            )

        return df_c, fx_map_live, nav_e, cash_e, pct_inv, p_1d_port, p_wtd_port, p_mtd_port, p_qtd_port, p_ytd_port

    df_calc, fx_map, nav_eur, cash_eur, pct_invested, port_perf_1d, port_perf_wtd, port_perf_mtd, port_perf_qtd, port_perf_ytd = render_live_monitor_and_pj1()

    st.divider()

    tab_risk_mon, tab_perf_fx, tab_alloc, tab_manage = st.tabs([
        "🛡️ Risk Monitoring",
        "📈 Performance vs Benchmark & Forex (PJ 2 & 3)",
        "🌍 Allocation GICS (L1/L2/L3), Géo & FX (PJ 4)",
        "⚙️ Import Positions, Hook OMS & Benchmark"
    ])

    # --------------------------------------------------------------------------
    # SOUS-ONGLET : RISK MONITORING PORTEFEUILLE (RM_Analytics + Ratios Avancés)
    # --------------------------------------------------------------------------
    with tab_risk_mon:
        if df_calc.empty:
            st.info("Aucune position active pour calculer le Risk Monitoring du portefeuille.")
        else:
            from risk_engine import compute_full_risk_analytics
            from RM_Analytics_beta import compute_portfolio_and_gics_beta
            from RM_Analytics_CVAR import calculate_tail_risk
            from RM_Analytics_Drawdown import calculate_max_drawdown
            from RM_Analytics_Sharpe import compute_sharpe_from_returns
            from RM_Analytics_VaR import calculate_historical_var

            w_map_rm = dict(zip(df_calc["Ticker"], df_calc["Weight %"]))
            ccy_map_rm = dict(zip(df_calc["Ticker"], df_calc["Currency"]))
            px_eur_rm, bmk_eur_rm, rf_d_rm = load_eur_price_matrix(
                ccy_map_rm, active_ptf["benchmark_name"], db_path="market_risk.duckdb"
            )
            _, rm_sum = compute_full_risk_analytics(
                w_map_rm, px_eur_rm, bmk_eur_rm, rf_d_rm, pct_invested=pct_invested
            )

            valid_rm = [t for t in w_map_rm.keys() if not px_eur_rm.empty and t in px_eur_rm.columns]
            if valid_rm:
                end_rm = min(px_eur_rm.index.max(), bmk_eur_rm.index.max()) if not bmk_eur_rm.empty else px_eur_rm.index.max()
                start_rm = end_rm - pd.DateOffset(years=3)
                ret_rm_df = px_eur_rm.loc[start_rm:end_rm, valid_rm].ffill().pct_change().dropna(how="all").fillna(0.0)
                w_rm_arr = np.array([w_map_rm[t] for t in valid_rm], dtype=float)
                rf_rm_s = rf_d_rm.reindex(ret_rm_df.index).fillna(0.0)
                port_ret_series = (ret_rm_df.to_numpy() @ w_rm_arr) + (max(0.0, 1.0 - pct_invested) * rf_rm_s.to_numpy())
            else:
                port_ret_series = np.array([], dtype=float)

            var95_rm = calculate_historical_var(port_ret_series, 0.95)
            tail95_rm = calculate_tail_risk(port_ret_series, 0.95)
            dd_rm = calculate_max_drawdown(port_ret_series)
            try:
                _c_rf = duckdb.connect("market_risk.duckdb")
                _r_rf = _c_rf.execute("SELECT estr_pct FROM risk_free_history ORDER BY date DESC LIMIT 1").fetchone()
                _c_rf.close()
                rf_latest_ann = float(_r_rf[0]) / 100.0 if _r_rf and _r_rf[0] is not None else float(rf_d_rm.iloc[-1] * 260.0)
            except Exception:
                rf_latest_ann = float(rf_d_rm.iloc[-1] * 260.0) if not rf_d_rm.empty else float('nan')
            sharpe_rm = compute_sharpe_from_returns(port_ret_series, annual_rf=rf_latest_ann, periods_per_year=260)

            beta_records = [
                {
                    "ticker": row["Ticker"],
                    "name": row["Name"],
                    "gics": row["GICS L2"] if row["GICS L2"] and row["GICS L2"] != "Non classé" else row["GICS L1"],
                    "weight": row["Weight %"],
                    "beta_3y_w_adj": row["Beta"],
                }
                for _, row in df_calc.iterrows()
            ]
            beta_tot_rm, gics_beta_map = compute_portfolio_and_gics_beta(beta_records)

            st.subheader(f"🛡️ Risk Monitoring Portefeuille — {active_ptf['name']} (vs {active_ptf['benchmark_name']})")

            def _fmt_pct_rm(val, signed=False):
                if val is None or pd.isna(val):
                    return "—"
                return f"{val * 100:+.2f}%" if signed else f"{val * 100:.2f}%"

            def _fmt_num_rm(val, dec=2):
                if val is None or pd.isna(val):
                    return "—"
                return f"{val:.{dec}f}"

            r1, r2, r3, r4, r5, r6 = st.columns(6)
            r1.metric("Beta Portefeuille (3Y W)", _fmt_num_rm(beta_tot_rm if beta_tot_rm else rm_sum.get("beta"), 2))
            r2.metric("Volatility (Ann.)", _fmt_pct_rm(rm_sum.get("volatility", sharpe_rm.get("ann_vol"))))
            r3.metric("Max Drawdown", _fmt_pct_rm(rm_sum.get("max_dd", dd_rm.get("max_drawdown")), signed=True))
            r4.metric("VaR 95% (1M Hist.)", _fmt_pct_rm(rm_sum.get("var", var95_rm), signed=True))
            r5.metric("CVaR / ES 95% (1M)", _fmt_pct_rm(rm_sum.get("cvar_95", tail95_rm.get("cvar")), signed=True))
            r6.metric("Tracking Error (3Y W)", _fmt_pct_rm(rm_sum.get("tracking_error")))

            s1, s2, s3, s4, s5, s6 = st.columns(6)
            s1.metric("Sharpe Ratio", _fmt_num_rm(rm_sum.get("sharpe", sharpe_rm.get("sharpe")), 2))
            s2.metric("Sortino Ratio", _fmt_num_rm(rm_sum.get("sortino"), 2))
            s3.metric("Treynor Ratio", _fmt_pct_rm(rm_sum.get("treynor"), signed=True))
            s4.metric("Information Ratio", _fmt_num_rm(rm_sum.get("information_ratio"), 2))
            s5.metric("Alpha de Jensen (1Y)", _fmt_pct_rm(rm_sum.get("alpha"), signed=True))
            s6.metric("Active Return (1Y)", _fmt_pct_rm(rm_sum.get("active_return"), signed=True))

            st.divider()

            col_rm_left, col_rm_right = st.columns([1.15, 1.0])

            with col_rm_left:
                st.markdown("#### Contribution au Bêta par Secteur GICS (RM_Analytics_beta)")
                if gics_beta_map:
                    df_gics_b = pd.DataFrame([
                        {"Secteur GICS": k, "Contribution Bêta": v}
                        for k, v in gics_beta_map.items()
                    ])
                    st.dataframe(
                        df_gics_b,
                        hide_index=True,
                        width="stretch",
                        column_config={
                            "Contribution Bêta": st.column_config.NumberColumn(format="%.4f")
                        },
                    )
                else:
                    st.info("Aucune donnée de bêta sectoriel disponible.")

            with col_rm_right:
                st.markdown("#### Synthèse Queue de Distribution & Drawdown")
                tail_table = pd.DataFrame([
                    {"Métrique": "VaR Historique 95% (1 Mois - 21J)", "Valeur": _fmt_pct_rm(rm_sum.get("var"), signed=True)},
                    {"Métrique": "CVaR / Expected Shortfall 95% (1 Mois)", "Valeur": _fmt_pct_rm(rm_sum.get("cvar_95"), signed=True)},
                    {"Métrique": "VaR Historique 99% (1 Mois - 21J)", "Valeur": _fmt_pct_rm(rm_sum.get("var_99"), signed=True)},
                    {"Métrique": "CVaR / Expected Shortfall 99% (1 Mois)", "Valeur": _fmt_pct_rm(rm_sum.get("cvar_99"), signed=True)},
                    {"Métrique": "VaR / CVaR 95% (1 An - 252J)", "Valeur": f"{_fmt_pct_rm(rm_sum.get('var_95_1y'), signed=True)} / {_fmt_pct_rm(rm_sum.get('cvar_95_1y'), signed=True)}"},
                    {"Métrique": "Max Drawdown (3Y)", "Valeur": _fmt_pct_rm(rm_sum.get("max_dd", dd_rm.get("max_drawdown")), signed=True)},
                    {"Métrique": "Taux Sans Risque (€STR Réf.)", "Valeur": _fmt_pct_rm(rf_latest_ann)},
                ])
                st.dataframe(tail_table, hide_index=True, width="stretch")

            st.divider()
            st.markdown("#### Décomposition du Risque par Position (Base EUR Total Return)")

            if valid_rm and not ret_rm_df.empty:
                cov_rm = ret_rm_df.cov() * 260.0
                w_vec = np.array([w_map_rm.get(t, 0.0) for t in valid_rm], dtype=float)
                port_var_ann = float(w_vec.T @ cov_rm.to_numpy() @ w_vec)
                port_vol_ann = np.sqrt(port_var_ann) if port_var_ann > 0 else np.nan
                mct_vec = (cov_rm.to_numpy() @ w_vec) / port_vol_ann if (port_vol_ann and port_vol_ann > 0) else np.full(len(valid_rm), np.nan)

                rows_pos_rm = []
                for idx_t, t in enumerate(valid_rm):
                    s_ret = ret_rm_df[t].dropna()
                    vol_t = float(s_ret.std(ddof=1) * np.sqrt(260.0)) if len(s_ret) > 1 else np.nan
                    mdd_t = calculate_max_drawdown(s_ret.tolist())["max_drawdown"] if not s_ret.empty else np.nan
                    w_t = float(w_map_rm.get(t, 0.0))
                    row_match = df_calc[df_calc["Ticker"] == t]
                    beta_t = float(row_match["Beta"].iloc[0]) if (not row_match.empty and pd.notna(row_match["Beta"].iloc[0])) else np.nan
                    contrib_beta_t = (w_t * beta_t) if np.isfinite(beta_t) else np.nan
                    pct_vol_t = ((w_t * mct_vec[idx_t]) / port_vol_ann) if (np.isfinite(mct_vec[idx_t]) and port_vol_ann and port_vol_ann > 0) else np.nan
                    nom_t = str(row_match["Name"].iloc[0]) if not row_match.empty else t

                    rows_pos_rm.append({
                        "Ticker": t,
                        "Valeur": nom_t,
                        "Poids": w_t * 100.0,
                        "Beta (3Y W)": beta_t,
                        "Contrib. Beta": contrib_beta_t,
                        "Volatilité (3Y)": vol_t * 100.0 if np.isfinite(vol_t) else np.nan,
                        "% Contrib. Vol.": pct_vol_t * 100.0 if np.isfinite(pct_vol_t) else np.nan,
                        "Max DD (3Y)": mdd_t * 100.0 if np.isfinite(mdd_t) else np.nan,
                    })

                df_pos_rm = pd.DataFrame(rows_pos_rm).sort_values("Poids", ascending=False)
                st.dataframe(
                    df_pos_rm,
                    hide_index=True,
                    width="stretch",
                    column_config={
                        "Poids": st.column_config.NumberColumn(format="%.2f%%"),
                        "Beta (3Y W)": st.column_config.NumberColumn(format="%.2f"),
                        "Contrib. Beta": st.column_config.NumberColumn(format="%.4f"),
                        "Volatilité (3Y)": st.column_config.NumberColumn(format="%.2f%%"),
                        "% Contrib. Vol.": st.column_config.NumberColumn(format="%.2f%%"),
                        "Max DD (3Y)": st.column_config.NumberColumn(format="%.2f%%"),
                    },
                )


    # --------------------------------------------------------------------------
    # ONGLET 2 : MATRICE PERFORMANCE VS BENCHMARK & MATRICE FOREX
    # --------------------------------------------------------------------------
    with tab_perf_fx:
        col_perf_m, col_fx_m = st.columns([2.3, 1.1])

        with col_perf_m:
            st.subheader(f"Matrice de Suivi de Performance — vs {active_ptf['benchmark_name']}")
            bp = active_ptf["bench_perf"]

            p_rt = float(bp.get("port_rt_price", 100.0 * (1.0 + port_perf_ytd)))
            p_lc = float(bp.get("port_last_close", p_rt / (1.0 + port_perf_1d) if (1.0 + port_perf_1d) != 0 else p_rt))
            p_qtd = float(port_perf_qtd)
            p_inc = float(bp.get("port_perf_inception", port_perf_ytd))

            b_auto = get_benchmark_live_perf_eur(active_ptf["benchmark_name"], fx_map)
            b_rt = float(b_auto.get("real_time_price", bp.get("real_time_price", 100.0)))
            b_lc = float(b_auto.get("last_close_price", bp.get("last_close_price", 100.0)))
            b_1d = float(b_auto.get("perf_1d", bp.get("perf_1d", 0.0)))
            b_wtd = float(b_auto.get("perf_wtd", bp.get("perf_wtd", 0.0)))
            b_mtd = float(b_auto.get("perf_mtd", bp.get("perf_mtd", 0.0)))
            b_qtd = float(b_auto.get("perf_qtd", bp.get("perf_qtd", 0.0)))
            b_ytd = float(b_auto.get("perf_ytd", bp.get("perf_ytd", 0.0)))
            b_inc = float(bp.get("perf_inception", b_ytd))

            perf_matrix = pd.DataFrame(
                [
                    {
                        "Entité": f"Portefeuille ({active_ptf['name']})",
                        "Real time Price": f"{p_rt:,.2f}",
                        "Last Close Price": f"{p_lc:,.2f}",
                        "Perf 1D%": port_perf_1d,
                        "Perf WTD %": port_perf_wtd,
                        "Perf MTD %": port_perf_mtd,
                        "Perf QTD %": p_qtd,
                        "Perf YTD %": port_perf_ytd,
                        "Perf Inception %": p_inc,
                    },
                    {
                        "Entité": f"Benchmark ({active_ptf['benchmark_name']})",
                        "Real time Price": f"{b_rt:,.2f}",
                        "Last Close Price": f"{b_lc:,.2f}",
                        "Perf 1D%": b_1d,
                        "Perf WTD %": b_wtd,
                        "Perf MTD %": b_mtd,
                        "Perf QTD %": b_qtd,
                        "Perf YTD %": b_ytd,
                        "Perf Inception %": b_inc,
                    },
                    {
                        "Entité": "Spread",
                        "Real time Price": "—",
                        "Last Close Price": "—",
                        "Perf 1D%": port_perf_1d - b_1d,
                        "Perf WTD %": port_perf_wtd - b_wtd,
                        "Perf MTD %": port_perf_mtd - b_mtd,
                        "Perf QTD %": p_qtd - b_qtd,
                        "Perf YTD %": port_perf_ytd - b_ytd,
                        "Perf Inception %": p_inc - b_inc,
                    },
                ]
            ).set_index("Entité")

            perf_cols = ["Perf 1D%", "Perf WTD %", "Perf MTD %", "Perf QTD %", "Perf YTD %", "Perf Inception %"]
            disp_pm = perf_matrix.copy().astype(object)
            for c in perf_cols:
                disp_pm[c] = disp_pm[c].apply(lambda x: f"{x * 100:+.2f}%" if isinstance(x, (int, float)) else x)

            def style_spread_row(row):
                if row.name == "Spread":
                    return ["font-weight: 700; background-color: rgba(31, 78, 120, 0.12);"] * len(row)
                return [""] * len(row)

            st.dataframe(disp_pm.style.apply(style_spread_row, axis=1), use_container_width=True)

        with col_fx_m:
            st.subheader("Matrice Forex (Base EUR)")
            if "df_fx" not in locals() or not isinstance(df_fx, pd.DataFrame):
                import duckdb as _duckdb_fx
                _rows_fx = []
                _src_fx = fx_map if isinstance(locals().get("fx_map"), dict) else (globals().get("fx_map") if isinstance(globals().get("fx_map"), dict) else {})
                _db_fx_map = {}
                try:
                    _c_fx = _duckdb_fx.connect("market_risk.duckdb", read_only=True)
                    _q_fx = _c_fx.execute("""
                        SELECT ticker, adj_close
                        FROM market_prices_history
                        WHERE ticker LIKE '%=X'
                        QUALIFY ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY date DESC) = 1
                    """).fetchall()
                    _c_fx.close()
                    for _t, _px in _q_fx:
                        _db_fx_map[str(_t)] = float(_px) if _px is not None else float("nan")
                except Exception:
                    pass

                for _k, _v in _src_fx.items():
                    _ccy = str(_k).upper()
                    _fx_tkr = f"EUR{_ccy}=X" if len(_ccy) == 3 and _ccy != "EUR" else str(_k)
                    _val = float(_v) if _v is not None and pd.notna(_v) else _db_fx_map.get(_fx_tkr, float("nan"))
                    _rows_fx.append({"Devise": _ccy, "Ticker": _fx_tkr, "Last_Price": _val})

                if not _rows_fx and _db_fx_map:
                    for _fx_tkr, _val in sorted(_db_fx_map.items()):
                        _ccy = _fx_tkr.replace("EUR", "").replace("=X", "") or _fx_tkr
                        _rows_fx.append({"Devise": _ccy, "Ticker": _fx_tkr, "Last_Price": _val})

                df_fx = pd.DataFrame(_rows_fx, columns=["Devise", "Ticker", "Last_Price"])

            edited_fx = st.data_editor(
                df_fx[["Devise", "Ticker", "Last_Price"]],
                hide_index=True,
                use_container_width=True,
                height=520,
                disabled=(not can_edit_ptf),
                key=f"fx_editor_{pid}",
            )
            if can_edit_ptf:
                st.session_state[f"custom_fx_{pid}"] = edited_fx

    # --------------------------------------------------------------------------
    # ONGLET 3 : ALLOCATION GICS (L1, L2, L3), GÉOGRAPHIE & EXPOSITION DEVISE
    # --------------------------------------------------------------------------
    with tab_alloc:
        st.subheader(f"Allocation & Active Weight vs {active_ptf['benchmark_name']}")

        def build_allocation_df(col_group: str, bench_weights_dict: dict, include_cash_in_eur: bool = False) -> pd.DataFrame:
            ptf_weights = {}
            if not df_calc.empty and col_group in df_calc.columns:
                df_tmp = df_calc.copy()
                if col_group == "FX_Exposure":
                    df_tmp["FX_Exposure"] = df_tmp["Currency"].replace({"GBp": "GBP"})
                grp = df_tmp.groupby(col_group)["Weight %"].sum()
                ptf_weights = grp.to_dict()

            _tot_nav = float(locals().get("total_nav_eur") or globals().get("total_nav_eur") or 0.0)
            _cash_eur = float(locals().get("cash_eur") or globals().get("cash_eur") or 0.0)
            if include_cash_in_eur and _tot_nav > 0 and _cash_eur > 0:
                cash_w = _cash_eur / _tot_nav
                ptf_weights["EUR"] = ptf_weights.get("EUR", 0.0) + cash_w

            all_buckets = sorted(set(list(ptf_weights.keys()) + list(bench_weights_dict.keys())))
            rows_a = []
            for b in all_buckets:
                w_p = float(ptf_weights.get(b, 0.0))
                w_b = float(bench_weights_dict.get(b, 0.0))
                rows_a.append({
                    "Classification": b,
                    "Weight Portefeuille": w_p,
                    "Weight Index": w_b,
                    "Spread": w_p - w_b,
                })
            df_out = pd.DataFrame(rows_a)
            if not df_out.empty:
                df_out = df_out.sort_values(by="Weight Portefeuille", ascending=False)
            return df_out

        def style_alloc_table(df_a: pd.DataFrame):
            if df_a.empty:
                return df_a
            disp_a = df_a.copy().astype(object)
            for c in ["Weight Portefeuille", "Weight Index", "Spread"]:
                disp_a[c] = disp_a[c].apply(lambda x: f"{x * 100:.2f}%" if c != "Spread" else f"{x * 100:+.2f}%")

            def color_spread(val):
                if isinstance(val, str) and val.startswith("+") and val != "+0.00%":
                    return "color: #16a34a; font-weight: 600;"
                elif isinstance(val, str) and val.startswith("-"):
                    return "color: #dc2626; font-weight: 600;"
                return ""

            return disp_a.style.map(color_spread, subset=["Spread"])

        col_g3, col_g2, col_g1_geo, col_fx_exp = st.columns([1.15, 1.15, 1.1, 1.0])

        with col_g3:
            st.markdown("**GICS Level 3 (Industries)**")
            df_l3 = build_allocation_df("GICS L3", active_ptf["bench_gics_l3"])
            st.dataframe(style_alloc_table(df_l3), hide_index=True, use_container_width=True, height=620)

        with col_g2:
            st.markdown("**GICS Level 2 (Industry Groups)**")
            df_l2 = build_allocation_df("GICS L2", active_ptf["bench_gics_l2"])
            st.dataframe(style_alloc_table(df_l2), hide_index=True, use_container_width=True, height=620)

        with col_g1_geo:
            st.markdown("**GICS Level 1 (Secteurs)**")
            df_l1 = build_allocation_df("GICS L1", active_ptf["bench_gics_l1"])
            st.dataframe(style_alloc_table(df_l1), hide_index=True, use_container_width=True, height=340)

            st.markdown("**Allocation Géographique (Pays)**")
            df_geo = build_allocation_df("Country", active_ptf["bench_geo"])
            st.dataframe(style_alloc_table(df_geo), hide_index=True, use_container_width=True, height=240)

        with col_fx_exp:
            st.markdown("**Exposition Devise (FX vs Index)**")
            st.caption("Inclut le cash EUR et regroupe GBP / GBp.")
            df_fx_exp = build_allocation_df("FX_Exposure", active_ptf["bench_fx"], include_cash_in_eur=True)
            st.dataframe(style_alloc_table(df_fx_exp), hide_index=True, use_container_width=True, height=580)

    # --------------------------------------------------------------------------
    # ONGLET 4 : IMPORT DE POSITIONS, HOOK OMS & PARAMÈTRES BENCHMARK
    # --------------------------------------------------------------------------
    with tab_manage:
        if not can_edit_ptf:
            st.warning("🔒 Votre profil (Niveau 3 - Read-Only) ne permet pas de modifier la composition ou les paramètres du portefeuille.")
        else:
            st.subheader("1. Alimentation des Positions (Import Fichier ou Hook OMS)")
            st.info(
                "🔌 **Architecture prête pour l'automatisation** : l'interface ci-dessous accepte dès maintenant "
                "l'import direct de fichiers **CSV / Excel** (ex: export Bloomberg / IBKR / dépositaire) et expose le hook "
                "`apply_order_execution_hook()` pour brancher ton futur **module de passage d'ordres (OMS)** en temps réel."
            )

            imp_c1, imp_c2 = st.columns([2, 1])
            with imp_c1:
                uploaded_pos_file = st.file_uploader(
                    "Importer un portefeuille (CSV ou XLSX avec colonnes : ticker, quantity, average_price, currency, gics_l1, gics_l2, gics_l3, country)",
                    type=["csv", "xlsx"],
                    key=f"uploader_{pid}"
                )
            with imp_c2:
                st.write("")
                st.write("")
                if uploaded_pos_file is not None:
                    if st.button("📥 Charger & Écraser les positions", type="primary", use_container_width=True):
                        from broker_csv_parser import normalize_portfolio_import_df, read_flexible_table
                        df_raw_imp = read_flexible_table(uploaded_pos_file)
                        with st.spinner("Normalisation du fichier courtier & résolution ISIN -> Ticker..."):
                            df_imp, _cash_imp = normalize_portfolio_import_df(df_raw_imp)
                        save_portfolio_positions(pid, active_ptf["name"], df_imp, CURRENT_USER, source_tag="FILE_IMPORT")

                        _tkrs_imp = [str(t).strip() for t in df_imp["ticker"].dropna().unique() if str(t).strip()] if "ticker" in df_imp.columns else []
                        if _tkrs_imp:
                            with st.spinner(f"Synchronisation marché & risque (6Y) pour {len(_tkrs_imp)} titres dans market_risk.duckdb..."):
                                sync_market_history(_tkrs_imp, db_path="market_risk.duckdb", lookback_years=6)
                        st.success(f"{len(df_imp)} lignes importées et synchronisées depuis {uploaded_pos_file.name}.")
                        st.rerun()

            with st.expander("📋 Grille d'édition / inspection des positions actuelles", expanded=df_raw_pos.empty):
                editable_cols = [
                    "ticker", "name", "quantity", "average_price", "currency", "real_time_price",
                    "perf_1d", "perf_wtd", "perf_mtd", "perf_ytd", "div_yield",
                    "gics_l1", "gics_l2", "gics_l3", "country",
                    "beta_override", "max_dd_override", "vol_override", "var_override"
                ]
                df_editor_init = pd.DataFrame(columns=editable_cols) if df_raw_pos.empty else df_raw_pos[editable_cols].copy()

                edited_positions = st.data_editor(
                    df_editor_init,
                    num_rows="dynamic",
                    hide_index=True,
                    use_container_width=True,
                    key=f"pos_editor_{pid}",
                )
                if st.button("💾 Enregistrer les modifications de la grille"):
                    save_portfolio_positions(pid, active_ptf["name"], edited_positions, CURRENT_USER, source_tag="MANUAL_GRID")
                    _tkrs_grid = [str(t).strip() for t in edited_positions["ticker"].dropna().unique() if str(t).strip()] if "ticker" in edited_positions.columns else []
                    if _tkrs_grid:
                        with st.spinner(f"Synchronisation marché & risque (6Y) pour {len(_tkrs_grid)} titres dans market_risk.duckdb..."):
                            sync_market_history(_tkrs_grid, db_path="market_risk.duckdb", lookback_years=6)
                    st.success("Positions enregistrées et synchronisées dans market_risk.duckdb.")
                    st.rerun()

            with st.expander("🗑️ Zone de danger — Supprimer ce portefeuille", expanded=False):
                st.warning(f"La suppression de **{active_ptf['name']}** effacera définitivement toutes ses positions.")
                confirm_del = st.checkbox(f"Je confirme vouloir supprimer '{active_ptf['name']}'", key=f"confirm_del_{pid}")
                if st.button("🗑️ Supprimer définitivement ce portefeuille", type="secondary", disabled=not confirm_del, key=f"btn_del_{pid}"):
                    delete_portfolio(pid, CURRENT_USER)
                    st.success(f"Portefeuille '{active_ptf['name']}' supprimé.")
                    st.rerun()

            st.divider()
            st.subheader("2. Cash, Performances Benchmark & Poids de Référence (GICS / Géo / Devises)")
            with st.form(f"ptf_settings_form_{pid}"):
                s_c1, s_c2 = st.columns(2)
                with s_c1:
                    new_cash = st.number_input("Cash disponible (€)", value=float(active_ptf["cash_eur"]), step=5000.0)
                with s_c2:
                    new_bench_name = st.text_input("Nom du Benchmark", value=active_ptf["benchmark_name"])

                bp = active_ptf["bench_perf"]
                st.markdown("**Performances du Benchmark (en décimal, ex: 0.125 = 12.5%)**")
                bp_c1, bp_c2, bp_c3, bp_c4, bp_c5, bp_c6 = st.columns(6)
                b_1d_in = bp_c1.number_input("Bench 1D", value=float(bp.get("perf_1d", 0.0)), format="%.4f")
                b_wtd_in = bp_c2.number_input("Bench WTD", value=float(bp.get("perf_wtd", 0.0)), format="%.4f")
                b_mtd_in = bp_c3.number_input("Bench MTD", value=float(bp.get("perf_mtd", 0.0)), format="%.4f")
                b_qtd_in = bp_c4.number_input("Bench QTD", value=float(bp.get("perf_qtd", 0.0)), format="%.4f")
                b_ytd_in = bp_c5.number_input("Bench YTD", value=float(bp.get("perf_ytd", 0.0)), format="%.4f")
                b_inc_in = bp_c6.number_input("Bench Inception", value=float(bp.get("perf_inception", 0.0)), format="%.4f")

                st.markdown("**Poids Benchmark GICS, Géographie & Devises (JSON : `{\"USD\": 0.71, \"EUR\": 0.09, ...}`)**")
                j_c1, j_c2, j_c3 = st.columns(3)
                with j_c1:
                    g1_txt = st.text_area("Benchmark GICS Level 1", value=json.dumps(active_ptf["bench_gics_l1"], indent=2), height=130)
                    g2_txt = st.text_area("Benchmark GICS Level 2", value=json.dumps(active_ptf["bench_gics_l2"], indent=2), height=130)
                with j_c2:
                    g3_txt = st.text_area("Benchmark GICS Level 3", value=json.dumps(active_ptf["bench_gics_l3"], indent=2), height=130)
                    geo_txt = st.text_area("Benchmark Géographie", value=json.dumps(active_ptf["bench_geo"], indent=2), height=130)
                with j_c3:
                    fx_txt = st.text_area("Benchmark Exposition Devise (FX)", value=json.dumps(active_ptf["bench_fx"], indent=2), height=285)

                if st.form_submit_button("💾 Sauvegarder les paramètres & Benchmark"):
                    try:
                        updated_bp = dict(bp)
                        updated_bp.update({
                            "perf_1d": b_1d_in, "perf_wtd": b_wtd_in, "perf_mtd": b_mtd_in,
                            "perf_qtd": b_qtd_in, "perf_ytd": b_ytd_in, "perf_inception": b_inc_in,
                        })
                        update_portfolio_settings(
                            pid,
                            new_cash,
                            new_bench_name,
                            updated_bp,
                            json.loads(g1_txt or "{}"),
                            json.loads(g2_txt or "{}"),
                            json.loads(g3_txt or "{}"),
                            json.loads(geo_txt or "{}"),
                            json.loads(fx_txt or "{}"),
                            CURRENT_USER,
                        )
                        st.success("Paramètres et poids Benchmark (GICS, Géo & Devises) mis à jour.")
                        st.rerun()
                    except json.JSONDecodeError as je:
                        st.error(f"Format JSON invalide dans les poids Benchmark : {je}")

# ==============================================================================
# VUE 5 : AUDIT TRAIL & ADMINISTRATION DES ACCÈS
# ==============================================================================
elif page == "🛡️ Audit Trail & Administration":
    st.title("🛡️ Audit Trail & Gouvernance des Accès")

    tab_logs, tab_universe, tab_users = st.tabs([
        "📜 Journal d'Audit (Audit Trail)",
        "🌐 Univers d'Investissement & Cours",
        "👥 Gestion des Utilisateurs & Rôles"
    ])

    with tab_logs:
        st.caption("Historique intégral et infalsifiable des opérations (sans limite d'enregistrement).")
        df_logs = pd.DataFrame(get_audit_logs(CURRENT_USER))

        if df_logs.empty:
            st.info("Aucun événement enregistré dans le journal d'audit.")
        else:
            df_logs["timestamp"] = pd.to_datetime(df_logs["timestamp"])

            # --- BARRE DE FILTRES MULTI-CRITÈRES ---
            f_c1, f_c2, f_c3, f_c4 = st.columns([1.3, 1.1, 1.1, 1.3])

            with f_c1:
                min_dt = df_logs["timestamp"].min().date()
                max_dt = df_logs["timestamp"].max().date()
                date_range = st.date_input(
                    "📅 Période (Du / Au)",
                    value=(min_dt, max_dt),
                    min_value=min_dt,
                    max_value=max_dt,
                    key="audit_date_filter"
                )

            with f_c2:
                available_tickers = sorted([t for t in df_logs["ticker"].dropna().unique().tolist() if str(t).strip()])
                selected_tickers_log = st.multiselect(
                    "🏢 Société / Ticker",
                    options=available_tickers,
                    format_func=lambda t: f"{t} — {company_names.get(t, '')}" if t in company_names else str(t),
                    key="audit_ticker_filter"
                )

            with f_c3:
                available_users = sorted([u for u in df_logs["username"].dropna().unique().tolist() if str(u).strip()])
                selected_users_log = st.multiselect(
                    "👤 Utilisateur",
                    options=available_users,
                    key="audit_user_filter"
                )

            with f_c4:
                available_actions = sorted([a for a in df_logs["action_type"].dropna().unique().tolist() if str(a).strip()])
                selected_actions_log = st.multiselect(
                    "⚡ Type d'opération",
                    options=available_actions,
                    key="audit_action_filter"
                )

            # --- BARRE DE RECHERCHE PLEIN TEXTE & TRI ---
            s_c1, s_c2, s_c3 = st.columns([2.2, 1.1, 0.9])
            with s_c1:
                search_kw = st.text_input(
                    "🔍 Recherche dans les détails (ex: montant, version, ordre, fichier...)",
                    value="",
                    key="audit_kw_filter"
                ).strip().lower()
            with s_c2:
                sort_col = st.selectbox(
                    "Trier par colonne",
                    options=["timestamp", "ticker", "username", "action_type"],
                    index=0,
                    key="audit_sort_col"
                )
            with s_c3:
                sort_order = st.selectbox(
                    "Ordre",
                    options=["Décroissant (Récent → Ancien)", "Croissant (Ancien → Récent)"],
                    index=0,
                    key="audit_sort_order"
                )

            # --- APPLICATION DES FILTRES ---
            df_filtered_logs = df_logs.copy()

            if isinstance(date_range, tuple) and len(date_range) == 2:
                start_d, end_d = date_range
                df_filtered_logs = df_filtered_logs[
                    (df_filtered_logs["timestamp"].dt.date >= start_d) &
                    (df_filtered_logs["timestamp"].dt.date <= end_d)
                ]
            elif isinstance(date_range, tuple) and len(date_range) == 1:
                df_filtered_logs = df_filtered_logs[df_filtered_logs["timestamp"].dt.date == date_range[0]]

            if selected_tickers_log:
                df_filtered_logs = df_filtered_logs[df_filtered_logs["ticker"].isin(selected_tickers_log)]

            if selected_users_log:
                df_filtered_logs = df_filtered_logs[df_filtered_logs["username"].isin(selected_users_log)]

            if selected_actions_log:
                df_filtered_logs = df_filtered_logs[df_filtered_logs["action_type"].isin(selected_actions_log)]

            if search_kw:
                df_filtered_logs = df_filtered_logs[
                    df_filtered_logs["details"].astype(str).str.lower().str.contains(search_kw, na=False)
                ]

            ascending_flag = sort_order.startswith("Croissant")
            df_filtered_logs = df_filtered_logs.sort_values(by=sort_col, ascending=ascending_flag)

            st.caption(f"**{len(df_filtered_logs):,}** opération(s) affichée(s) sur **{len(df_logs):,}** enregistrées au total.")
            st.dataframe(df_filtered_logs, hide_index=True, use_container_width=True, height=620)

    with tab_universe:
        from universe_manager import (
            init_universe_extensions,
            add_company_to_universe,
            get_active_market_universe,
        )
        from market_data_engine import sync_market_history, sync_ecb_risk_free_rate

        init_universe_extensions()
        st.subheader("➕ Ajouter une société à l'Univers d'Investissement")
        st.caption(
            "Enregistre une nouvelle valeur (US ou Internationale : ex. NVDA, MC.PA, ASML.AS, NOVO-B.CO) "
            "dans le référentiel et télécharge immédiatement 6 ans d'historique de cours (Total Return)."
        )

        if not has_permission(USER_ROLE, "can_write_fiche"):
            st.warning("🔒 Votre profil (Read-Only) ne permet pas d'ajouter de nouvelles sociétés.")
        else:
            with st.form("add_company_universe_form", clear_on_submit=True):
                u_c1, u_c2, u_c3, u_c4 = st.columns([1.1, 1.8, 0.9, 1.2])
                with u_c1:
                    new_tkr = st.text_input("Ticker (format marché) *", placeholder="Ex: MC.PA, NVDA, NESN.SW")
                with u_c2:
                    new_co_name = st.text_input("Nom de la société *", placeholder="Ex: LVMH Moët Hennessy")
                with u_c3:
                    new_ccy = st.selectbox("Devise", ["USD", "EUR", "GBP", "GBp", "CHF", "SEK", "NOK", "DKK", "JPY", "CAD", "AUD"])
                with u_c4:
                    new_country = st.text_input("Pays", value="United States", placeholder="France, Switzerland...")

                g_c1, g_c2, g_c3 = st.columns(3)
                with g_c1:
                    new_gics1 = st.text_input("GICS Level 1 (Secteur)", placeholder="Ex: Information Technology")
                with g_c2:
                    new_gics2 = st.text_input("GICS Level 2 (Groupe)", placeholder="Ex: Semiconductors")
                with g_c3:
                    new_gics3 = st.text_input("GICS Level 3 (Industrie)", placeholder="Ex: Semiconductors")

                opt_c1, opt_c2, opt_c3 = st.columns([1.3, 1.3, 1.4])
                with opt_c1:
                    is_sec = st.checkbox("Émetteur SEC US (10-K / 10-Q)", value=True)
                with opt_c2:
                    dl_prices = st.checkbox("Télécharger 6 ans de cours immédiatement", value=True)
                with opt_c3:
                    submitted_co = st.form_submit_button("💾 Ajouter à l'Univers", type="primary", use_container_width=True)

                if submitted_co:
                    try:
                        with st.spinner(f"Enregistrement de {new_tkr.upper()} et récupération des historiques..."):
                            res_add = add_company_to_universe(
                                ticker=new_tkr,
                                company_name=new_co_name,
                                currency=new_ccy,
                                country=new_country,
                                gics_l1=new_gics1,
                                gics_l2=new_gics2,
                                gics_l3=new_gics3,
                                is_sec_filer=is_sec,
                                actor_user=CURRENT_USER,
                                fetch_prices_now=dl_prices,
                            )
                        load_universe.clear()
                        st.success(
                            f"✅ **{res_add['ticker']} — {res_add['company_name']}** ajouté avec succès "
                            f"({res_add['px_inserted']} cotations historiques enregistrées)."
                        )
                        if res_add["scraper_active"] and is_sec:
                            st.info(
                                "ℹ️ `Dataextractor.py` tourne en arrière-plan : la société est immédiatement active "
                                "dans l'application et sera synchronisée vers `fundamental_universe.duckdb` à la fin du batch."
                            )
                    except Exception as ex:
                        st.error(f"Erreur lors de l'ajout : {ex}")

        st.divider()

        hdr_u1, hdr_u2 = st.columns([2.5, 1.3])
        with hdr_u1:
            st.subheader("📋 Univers Marché & Risque Actif (Portefeuilles + Fiches + Ajouts Manuels)")
        with hdr_u2:
            if st.button("🔄 Synchroniser tous les historiques (6 ans) + €STR", use_container_width=True):
                df_uni_sync = get_active_market_universe()
                tkrs_to_sync = df_uni_sync["ticker"].tolist() if not df_uni_sync.empty else []
                with st.spinner(f"Mise à jour de {len(tkrs_to_sync)} titres + devises + benchmarks + €STR..."):
                    n_rf = sync_ecb_risk_free_rate("market_risk.duckdb")
                    n_px = sync_market_history(tkrs_to_sync, db_path="market_risk.duckdb", lookback_years=6)
                st.success(f"Synchronisation terminée : {n_px} cotations | {n_rf} points €STR.")

        df_active_uni = get_active_market_universe()
        if df_active_uni.empty:
            st.info("Aucune valeur dans l'univers marché actif. Ajoute un titre ci-dessus ou initialise un portefeuille.")
        else:
            st.dataframe(df_active_uni, hide_index=True, use_container_width=True, height=450)

    with tab_users:
        if not has_permission(USER_ROLE, "can_manage_users"):
            st.warning("🔒 Seul un profil **ADMIN (Niveau 1)** peut créer ou désactiver des comptes utilisateurs.")
        else:
            st.subheader("Utilisateurs enregistrés")
            con_u = get_vault_conn()
            df_users = con_u.execute(
                "SELECT username, full_name, role, is_active, created_at FROM users ORDER BY created_at"
            ).df()
            con_u.close()
            st.dataframe(df_users, hide_index=True, use_container_width=True)

            st.divider()
            c_new, c_toggle = st.columns(2)

            with c_new:
                st.subheader("➕ Créer un compte")
                with st.form("create_user_form"):
                    new_u = st.text_input("Identifiant (login)")
                    new_fn = st.text_input("Nom complet")
                    new_role = st.selectbox("Niveau d'accès (RBAC)", list(ROLE_PERMISSIONS.keys()))
                    new_pw = st.text_input("Mot de passe initial", type="password")
                    if st.form_submit_button("Créer l'utilisateur", use_container_width=True):
                        if new_u.strip() and new_pw:
                            try:
                                create_user(new_u, new_pw, new_role, new_fn or new_u, CURRENT_USER)
                                st.success(f"Utilisateur '{new_u}' créé avec le rôle {new_role}.")
                                st.rerun()
                            except Exception as ex:
                                st.error(f"Erreur : {ex}")
                        else:
                            st.error("Identifiant et mot de passe obligatoires.")

            with c_toggle:
                st.subheader("🔄 Activer / Désactiver un compte")
                other_users = [u for u in df_users["username"].tolist() if u != CURRENT_USER["username"]]
                if other_users:
                    target_u = st.selectbox("Utilisateur cible", other_users)
                    curr_status = bool(df_users.loc[df_users["username"] == target_u, "is_active"].iloc[0])
                    st.write(f"Statut actuel : **{'Actif' if curr_status else 'Désactivé'}**")
                    if st.button(
                        "Désactiver le compte" if curr_status else "Réactiver le compte",
                        type="primary",
                        use_container_width=True
                    ):
                        set_user_status(target_u, not curr_status, CURRENT_USER)
                        st.success("Statut mis à jour.")
                        st.rerun()
                else:
                    st.info("Aucun autre compte administrable.")




# ==============================================================================
# NOUVELLE SOUS-PAGE : CONSTRUCTION DE PORTEFEUILLE AJUSTÉ AU RISQUE
# ==============================================================================
elif page == "⚖️ Construction de Portefeuille Ajusté au Risque":
    from risk_builder_ui import render_risk_portfolio_builder
    render_risk_portfolio_builder()

elif page == "🗄️ Base Univers & Gestion (CRUD / Sync)":
    from universe_manager import render_add_security_panel
    render_add_security_panel()
    st.markdown("---")
    st.subheader("🗄️ Base Univers Investissable — Administration, Import & Multiples")
    df_univ = load_universe_df()

    n_total_u = len(df_univ)
    n_synced_u = int(df_univ["updated_at"].notna().sum()) if not df_univ.empty else 0

    u_m1, u_m2, u_m3, u_m4, u_m5 = st.columns(5)
    u_m1.metric("Sociétés en base", f"{n_total_u:,}")
    u_m2.metric("Multiples synchronisés", f"{n_synced_u:,} / {n_total_u:,}")
    med_pe = df_univ["pe_trailing"].dropna().median() if not df_univ.empty and df_univ["pe_trailing"].notna().any() else None
    med_ev_ebitda = df_univ["ev_ebitda"].dropna().median() if not df_univ.empty and df_univ["ev_ebitda"].notna().any() else None
    med_ev_fcf = df_univ["ev_fcf"].dropna().median() if not df_univ.empty and df_univ["ev_fcf"].notna().any() else None
    u_m3.metric("P/E Médian Univers", f"{med_pe:.1f}x" if med_pe else "—")
    u_m4.metric("EV/EBITDA Médian", f"{med_ev_ebitda:.1f}x" if med_ev_ebitda else "—")
    u_m5.metric("EV/FCF Médian", f"{med_ev_fcf:.1f}x" if med_ev_fcf else "—")

    # Panneau de préchargement complet en temps réel (actualisation automatique toutes les 5s)
    @st.fragment(run_every=5)
    def _render_preload_monitor():
        with st.expander("🚀 Préchargement Complet de l'Univers en Arrière-Plan (Cours IPO + GICS + Multiples)", expanded=True):
            con_st = duckdb.connect("market_risk.duckdb", read_only=True)
            n_px_ready = con_st.execute("SELECT COUNT(DISTINCT ticker) FROM market_prices_history").fetchone()[0]
            n_meta_ready = con_st.execute("SELECT COUNT(*) FROM investable_universe WHERE updated_at IS NOT NULL").fetchone()[0]
            n_tot_live = con_st.execute("SELECT COUNT(*) FROM investable_universe").fetchone()[0]
            con_st.close()

            ps_out = subprocess.getoutput("ps aux | grep '[p]reload_universe_worker.py'")
            is_worker_running = bool(ps_out.strip())

            pw1, pw2, pw3, pw4, pw5 = st.columns([1.1, 1.1, 1.0, 1.0, 1.0])
            pw1.metric("Historiques Cours IPO", f"{n_px_ready:,} / {n_tot_live:,}")
            pw2.metric("Multiples & GICS", f"{n_meta_ready:,} / {n_tot_live:,}")
            pw3.metric("Statut Worker Fond", "🟢 En cours..." if is_worker_running else "⚪ Arrêté / Terminé")
            with pw4:
                st.write("")
                if st.button("🚀 Lancer / Reprendre", type="primary", disabled=is_worker_running, use_container_width=True, key="btn_start_preload"):
                    subprocess.Popen(
                        ["nohup", "python3", "-u", "preload_universe_worker.py"],
                        stdout=open("preload_universe.log", "a"),
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
                    time.sleep(1.0)
                    st.rerun()
            with pw5:
                st.write("")
                if st.button("⏹️ Stopper Worker", disabled=not is_worker_running, use_container_width=True, key="btn_stop_preload"):
                    subprocess.run(["pkill", "-9", "-f", "preload_universe_worker.py"])
                    time.sleep(0.5)
                    st.rerun()

            if os.path.exists("preload_universe.log"):
                with open("preload_universe.log", "r", encoding="utf-8", errors="ignore") as f_log:
                    clean_lines = [
                        l.strip() for l in f_log.readlines()[-12:]
                        if l.strip() and "DeprecationWarning" not in l and "now_ts =" not in l
                    ][-3:]
                if clean_lines:
                    st.caption("Journal live : `" + " | ".join(clean_lines) + "`")

    _render_preload_monitor()

    act_c1, act_c2, act_c3 = st.columns([1.0, 1.3, 1.7])
    with act_c1:
        batch_sz = st.number_input("Lot de sync (sociétés)", min_value=10, max_value=250, value=50, step=10, key="sd_batch_sz")
    with act_c2:
        st.write("")
        st.write("")
        if st.button("🔄 Sync Multiples & GICS (Lot suivant)", use_container_width=True, key="sd_btn_sync"):
            with st.spinner(f"Téléchargement PE, EV/EBITDA, EV/EBIT, EV/FCF, EV/Revenue sur {int(batch_sz)} sociétés..."):
                n_up = sync_universe_valuations(batch_limit=int(batch_sz))
            st.success(f"{n_up} sociétés mises à jour.")
            st.rerun()
    with act_c3:
        up_univ_xlsx = st.file_uploader("📥 Importer / Compléter la base via Excel (.xlsx)", type=["xlsx", "xls"], key="sd_up_xlsx")
        if up_univ_xlsx is not None:
            tmp_u_path = f"/tmp/{up_univ_xlsx.name}"
            with open(tmp_u_path, "wb") as f_out:
                f_out.write(up_univ_xlsx.getbuffer())
            n_new_u = import_excel_universe(tmp_u_path)
            st.success(f"{n_new_u} nouvelles sociétés ajoutées depuis {up_univ_xlsx.name}.")
            st.rerun()

    col_add, col_del = st.columns(2)
    with col_add:
        with st.expander("➕ Ajouter une société à la base", expanded=False):
            with st.form("sd_form_add_company", clear_on_submit=True):
                new_tkr_input = st.text_input("Ticker Bloomberg ou Yahoo (ex: ASML NA Equity, NVDA, MC.PA)")
                new_name_input = st.text_input("Nom de la société (optionnel)")
                if st.form_submit_button("✅ Ajouter & Récupérer les Multiples") and new_tkr_input.strip():
                    try:
                        res_add = add_universe_company(new_tkr_input.strip(), new_name_input.strip())
                        st.success(f"Société '{res_add['yahoo_ticker']}' ajoutée à la base.")
                        st.rerun()
                    except Exception as e_add:
                        st.error(f"Erreur d'ajout : {e_add}")

    with col_del:
        with st.expander("🗑️ Supprimer des sociétés de la base", expanded=False):
            if not df_univ.empty:
                options_del = [f"{r['yahoo_ticker']} — {r['name']} ({r['bbg_ticker'] or ''})" for _, r in df_univ.iterrows()]
                map_del = {opt: r["yahoo_ticker"] for opt, (_, r) in zip(options_del, df_univ.iterrows())}
                selected_del = st.multiselect("Sociétés à supprimer", options=options_del, key="sd_ms_del")
                if st.button("🗑️ Supprimer la sélection", disabled=len(selected_del) == 0, key="sd_btn_del"):
                    delete_universe_companies([map_del[o] for o in selected_del])
                    st.success(f"{len(selected_del)} société(s) supprimée(s).")
                    st.rerun()

    st.divider()

    if df_univ.empty:
        st.info("Base vide. Importez 'Base univers investissable.xlsx' ou ajoutez une société ci-dessus.")
    else:
        f1, f2, f3, f4 = st.columns([1.6, 1.2, 1.0, 1.0])
        with f1:
            search_u = st.text_input("🔍 Rechercher (Ticker Yahoo, Bloomberg, Nom)", key="sd_search")
        with f2:
            sectors_avail = ["Tous"] + sorted([s for s in df_univ["gics_l1"].dropna().unique().tolist() if s])
            sel_sec_u = st.selectbox("Secteur GICS L1", options=sectors_avail, key="sd_sec")
        with f3:
            ex_avail = ["Toutes"] + sorted([e for e in df_univ["exchange_bbg"].dropna().unique().tolist() if e])
            sel_ex_u = st.selectbox("Place boursière", options=ex_avail, key="sd_ex")
        with f4:
            only_synced = st.checkbox("Uniquement synchronisées", value=False, key="sd_only_sync")

        df_u_filt = df_univ.copy()
        if search_u.strip():
            q_low = search_u.strip().lower()
            df_u_filt = df_u_filt[
                df_u_filt["yahoo_ticker"].str.lower().str.contains(q_low, na=False)
                | df_u_filt["bbg_ticker"].str.lower().str.contains(q_low, na=False)
                | df_u_filt["name"].str.lower().str.contains(q_low, na=False)
            ]
        if sel_sec_u != "Tous":
            df_u_filt = df_u_filt[df_u_filt["gics_l1"] == sel_sec_u]
        if sel_ex_u != "Toutes":
            df_u_filt = df_u_filt[df_u_filt["exchange_bbg"] == sel_ex_u]
        if only_synced:
            df_u_filt = df_u_filt[df_u_filt["updated_at"].notna()]

        df_u_disp = df_u_filt[[
            "yahoo_ticker", "bbg_ticker", "name", "exchange_bbg", "currency",
            "gics_l1", "gics_l2", "gics_l3", "last_price", "market_cap",
            "pe_trailing", "pe_forward", "ev_ebitda", "ev_ebit", "ev_fcf", "ev_revenue"
        ]].copy()
        df_u_disp["market_cap"] = df_u_disp["market_cap"] / 1e9

        st.dataframe(
            df_u_disp,
            use_container_width=True,
            hide_index=True,
            column_config={
                "yahoo_ticker": "Ticker Yahoo",
                "bbg_ticker": "Ticker BBG",
                "name": "Société",
                "exchange_bbg": "Place",
                "currency": "Devise",
                "gics_l1": "GICS L1",
                "gics_l2": "GICS L2",
                "gics_l3": "GICS L3",
                "last_price": st.column_config.NumberColumn("Prix", format="%.2f"),
                "market_cap": st.column_config.NumberColumn("MCap (Md)", format="%.2f"),
                "pe_trailing": st.column_config.NumberColumn("P/E (TTM)", format="%.1fx"),
                "pe_forward": st.column_config.NumberColumn("P/E (Fwd)", format="%.1fx"),
                "ev_ebitda": st.column_config.NumberColumn("EV/EBITDA", format="%.1fx"),
                "ev_ebit": st.column_config.NumberColumn("EV/EBIT", format="%.1fx"),
                "ev_fcf": st.column_config.NumberColumn("EV/FCF", format="%.1fx"),
                "ev_revenue": st.column_config.NumberColumn("EV/Rev", format="%.2fx"),
            },
        )

# ==============================================================================
# NOUVELLE SOUS-PAGE 2 DE STOCK DATA : HISTORIQUES COURS & MULTIPLES TRIMESTRIELS
# ==============================================================================
elif page == "📉 Historiques Cours (Daily/Weekly) & Multiples (Quarterly)":
    st.subheader("📉 Analyse Technique, Comparaison Base 100 & Multiples Trimestriels")

    def _cached_load_universe_for_hist():
        df_u = load_universe_df()
        if len(df_u) < 500 and os.path.exists("Base univers investissable.xlsx"):
            import_excel_universe("Base univers investissable.xlsx")
            df_u = load_universe_df()
        return df_u

    @st.cache_data(ttl=3600, show_spinner=False)
    def _cached_price_series(tkr: str) -> pd.DataFrame:
        df_h = get_company_history_and_implied_multiples(tkr, auto_sync=False)
        if df_h.empty or len(df_h) < 1600:
            sync_full_ipo_price_history(tkr, db_path="market_risk.duckdb")
            df_h = get_company_history_and_implied_multiples(tkr, auto_sync=False)
        return df_h

    @st.cache_data(ttl=3600, show_spinner=False)
    def _cached_quarterly_multiples(tkr: str) -> pd.DataFrame:
        return get_deep_quarterly_multiples(tkr)

    df_univ = _cached_load_universe_for_hist()
    if df_univ.empty:
        st.info("Base vide. Ajoute ou importe des sociétés dans l'onglet '🗄️ Base Univers & Gestion (CRUD / Sync)'.")
    else:
        df_univ_sorted = df_univ.sort_values("yahoo_ticker", ascending=True)
        ticker_options = df_univ_sorted["yahoo_ticker"].tolist()
        label_by_tkr = {
            r["yahoo_ticker"]: f"{r['yahoo_ticker']} — {r['name']} ({r['bbg_ticker'] or ''})"
            for _, r in df_univ_sorted.iterrows()
        }

        if "sd_selected_yahoo_ticker" not in st.session_state or st.session_state["sd_selected_yahoo_ticker"] not in label_by_tkr:
            st.session_state["sd_selected_yahoo_ticker"] = ticker_options[0]

        # Ligne 1 : Sélection de l'action principale (indexée sur yahoo_ticker stable) + Comparaison Base 100 + Actualisation
        sel_c1, sel_c2, sel_c3 = st.columns([1.8, 1.8, 1.0])
        with sel_c1:
            sel_yf_tkr = st.selectbox(
                f"Société principale ({len(ticker_options)} titres)",
                options=ticker_options,
                format_func=lambda t: label_by_tkr.get(t, t),
                key="sd_selected_yahoo_ticker",
            )

        with sel_c2:
            peer_tkr_options = [t for t in ticker_options if t != sel_yf_tkr]
            peer_tickers = st.multiselect(
                "⚖️ Comparer en Base 100 avec d'autres actions",
                options=peer_tkr_options,
                format_func=lambda t: label_by_tkr.get(t, t),
                default=[],
                key="sd_peer_compare_ms",
            )

        with sel_c3:
            st.write("")
            st.write("")
            if st.button("📥 Actualiser IPO", key="sd_hist_refresh_btn", use_container_width=True):
                with st.spinner(f"Mise à jour complète depuis l'IPO pour {sel_yf_tkr}..."):
                    sync_universe_valuations(tickers=[sel_yf_tkr] + peer_tickers, batch_limit=10)
                    for t_sync in [sel_yf_tkr] + peer_tickers:
                        sync_full_ipo_price_history(t_sync, db_path="market_risk.duckdb")
                st.cache_data.clear()
                st.rerun()

        row_meta = df_univ[df_univ["yahoo_ticker"] == sel_yf_tkr].iloc[0]
        mc1, mc2, mc3, mc4, mc5, mc6 = st.columns(6)
        mc1.metric("Secteur GICS L1", str(row_meta["gics_l1"] or "—"))
        mc2.metric("P/E (TTM)", f"{row_meta['pe_trailing']:.1f}x" if pd.notna(row_meta["pe_trailing"]) else "—")
        mc3.metric("EV / EBITDA", f"{row_meta['ev_ebitda']:.1f}x" if pd.notna(row_meta["ev_ebitda"]) else "—")
        mc4.metric("EV / EBIT", f"{row_meta['ev_ebit']:.1f}x" if pd.notna(row_meta["ev_ebit"]) else "—")
        mc5.metric("EV / FCF", f"{row_meta['ev_fcf']:.1f}x" if pd.notna(row_meta["ev_fcf"]) else "—")
        mc6.metric("EV / Revenue", f"{row_meta['ev_revenue']:.2f}x" if pd.notna(row_meta["ev_revenue"]) else "—")

        st.divider()

        # Ligne 2 : Plage temporelle (5Y par défaut), Périodicité, MM, RSI & Outils d'Analyse Technique
        ctrl1, ctrl2, ctrl3, ctrl4 = st.columns([1.2, 1.2, 1.6, 0.8])
        timeframe_opts = ["5D", "2W", "1M", "3M", "6M", "YTD", "1Y", "2Y", "3Y", "5Y", "10Y", "Historical"]
        with ctrl1:
            sel_tf = st.selectbox(
                "Plage d'affichage",
                options=timeframe_opts,
                index=timeframe_opts.index("5Y"),
                key="sd_tf_select",
            )
        with ctrl2:
            freq_px = st.selectbox(
                "Périodicité",
                options=["Daily", "Weekly", "Monthly", "Quarterly"],
                index=0,
                key="sd_freq_select",
            )
        with ctrl3:
            sel_mas = st.multiselect(
                "Moyennes Mobiles",
                options=["MM20", "MM50", "MM100", "MM200"],
                default=["MM20", "MM50", "MM200"] if not peer_tickers else [],
                key="sd_ma_select",
            )
        with ctrl4:
            rsi_period = st.number_input("RSI", min_value=5, max_value=50, value=14, step=1, key="sd_rsi_period")

        # Ligne 3 : Boîte à outils d'Analyse Technique & Scénarios Sauvegardés
        ta_col1, ta_col2, ta_col3, ta_col4 = st.columns([1.3, 1.3, 1.4, 1.2])
        with ta_col1:
            draw_mode_lbl = st.selectbox(
                "✏️ Outil de dessin souris",
                options=[
                    "Zoom / Déplacement (Pan)",
                    "Tracer Ligne de Tendance / Canal",
                    "Tracer Zone / Rectangle",
                    "Tracé Libre (Main levée)",
                ],
                key="sd_draw_tool_mode",
            )
        with ta_col2:
            draw_color = st.selectbox(
                "Couleur des tracés",
                options=["#f59e0b (Or)", "#ef4444 (Rouge)", "#10b981 (Vert)", "#38bdf8 (Cyan)", "#e879f9 (Violet)"],
                key="sd_draw_color",
            ).split(" ")[0]
        with ta_col3:
            auto_overlays = st.multiselect(
                "📐 Figures Techniques Automatiques",
                options=[
                    "Retracements Fibonacci (Plage)",
                    "Canal de Régression Linéaire (±2σ)",
                    "Support & Résistance (Min/Max Plage)",
                ],
                default=[],
                key="sd_auto_ta_overlays",
            )
        with ta_col4:
            fib_direction = st.selectbox(
                "Sens Fibonacci",
                options=["Creux -> Sommet (Haussier)", "Sommet -> Creux (Baissier)"],
                disabled="Retracements Fibonacci (Plage)" not in auto_overlays,
                key="sd_fib_dir",
            )

        # Gestion des tracés personnalisés (Lignes de tendance, Canaux parallèles, Niveaux horizontaux) sauvegardés en base
        state_shapes_key = f"ta_custom_shapes_{sel_yf_tkr}"
        if state_shapes_key not in st.session_state:
            st.session_state[state_shapes_key] = []

        df_scenarios = list_technical_scenarios(sel_yf_tkr)
        with st.expander("💾 Scénarios Techniques Sauvegardés & Tracés Paramétriques (Lignes, Canaux, Supports)", expanded=False):
            sc_c1, sc_c2, sc_c3 = st.columns([1.6, 1.2, 1.2])
            with sc_c1:
                scen_options = ["— Nouveau scénario vierge —"] + [
                    f"{r['scenario_name']} ({r['timeframe']} | {r['periodicity']} | {pd.to_datetime(r['updated_at']).strftime('%d/%m/%Y')})"
                    for _, r in df_scenarios.iterrows()
                ]
                sel_scen_lbl = st.selectbox("Charger un scénario enregistré", options=scen_options, key=f"sel_scen_{sel_yf_tkr}")
                if sel_scen_lbl != "— Nouveau scénario vierge —":
                    scen_name_loaded = sel_scen_lbl.split(" (")[0]
                    if st.button("📂 Appliquer ce scénario au graphique", key=f"btn_load_scen_{sel_yf_tkr}"):
                        row_s = df_scenarios[df_scenarios["scenario_name"] == scen_name_loaded].iloc[0]
                        st.session_state[state_shapes_key] = json.loads(row_s["shapes_json"] or "[]")
                        st.success(f"Scénario '{scen_name_loaded}' chargé ({len(st.session_state[state_shapes_key])} figure(s)).")
                        st.rerun()
            with sc_c2:
                scen_save_name = st.text_input("Nom du scénario à sauvegarder", value=f"Scénario {sel_yf_tkr} ({sel_tf})", key=f"inp_scen_name_{sel_yf_tkr}")
                scen_notes = st.text_input("Thèse / Notes techniques", placeholder="Ex: Canal haussier LT, cible Fibo 161.8%", key=f"inp_scen_notes_{sel_yf_tkr}")
            with sc_c3:
                st.write("")
                st.write("")
                if st.button("💾 Sauvegarder le scénario", type="primary", use_container_width=True, key=f"btn_save_scen_{sel_yf_tkr}"):
                    payload = {
                        "custom_shapes": st.session_state[state_shapes_key],
                        "auto_overlays": auto_overlays,
                        "fib_direction": fib_direction,
                    }
                    save_technical_scenario(
                        ticker=sel_yf_tkr,
                        scenario_name=scen_save_name,
                        timeframe=sel_tf,
                        periodicity=freq_px,
                        shapes_json=json.dumps(payload),
                        notes=scen_notes,
                    )
                    st.success(f"Scénario '{scen_save_name}' sauvegardé en base DuckDB.")
                    st.rerun()
                if sel_scen_lbl != "— Nouveau scénario vierge —":
                    if st.button("🗑️ Supprimer ce scénario", use_container_width=True, key=f"btn_del_scen_{sel_yf_tkr}"):
                        delete_technical_scenario(sel_yf_tkr, sel_scen_lbl.split(" (")[0])
                        st.rerun()

            st.markdown("---")
            st.markdown("**Ajouter une figure technique exacte (persistante dans le scénario) :**")
            f_add1, f_add2, f_add3, f_add4, f_add5, f_add6 = st.columns([1.2, 1.1, 0.9, 1.1, 0.9, 0.9])
            with f_add1:
                fig_type = st.selectbox("Type de figure", ["Ligne de Tendance", "Canal Parallèle", "Niveau Horizontal (S/R)"], key=f"ft_{sel_yf_tkr}")
            with f_add2:
                d1_str = st.text_input("Date 1 (YYYY-MM-DD)", value="2022-01-03", key=f"d1_{sel_yf_tkr}")
            with f_add3:
                p1_val = st.number_input("Prix 1", min_value=0.0, value=250.0, step=1.0, key=f"p1_{sel_yf_tkr}")
            with f_add4:
                d2_str = st.text_input("Date 2 (YYYY-MM-DD)", value="2026-11-01", key=f"d2_{sel_yf_tkr}")
            with f_add5:
                p2_val = st.number_input("Prix 2", min_value=0.0, value=450.0, step=1.0, key=f"p2_{sel_yf_tkr}")
            with f_add6:
                canal_offset = st.number_input("Largeur Canal (±)", min_value=0.0, value=30.0, step=1.0, key=f"off_{sel_yf_tkr}")

            b_fig1, b_fig2 = st.columns([1.5, 1.5])
            with b_fig1:
                if st.button("➕ Ajouter cette figure au graphique", key=f"add_fig_btn_{sel_yf_tkr}"):
                    curr = st.session_state[state_shapes_key]
                    if isinstance(curr, dict):
                        curr = curr.get("custom_shapes", [])
                    curr.append({
                        "type": fig_type,
                        "d1": d1_str.strip(),
                        "p1": float(p1_val),
                        "d2": d2_str.strip(),
                        "p2": float(p2_val),
                        "offset": float(canal_offset),
                        "color": draw_color,
                    })
                    st.session_state[state_shapes_key] = curr
                    st.rerun()
            with b_fig2:
                if st.button("🧹 Effacer toutes les figures personnalisées", key=f"clr_fig_btn_{sel_yf_tkr}"):
                    st.session_state[state_shapes_key] = []
                    st.rerun()

        def _filter_by_timeframe(df_indexed: pd.DataFrame, tf_code: str) -> pd.DataFrame:
            if df_indexed.empty or tf_code == "Historical":
                return df_indexed
            end_dt = df_indexed.index.max()
            if tf_code == "YTD":
                start_dt = pd.Timestamp(year=end_dt.year, month=1, day=1)
            elif tf_code == "5D":
                return df_indexed.tail(5)
            elif tf_code == "2W":
                start_dt = end_dt - pd.Timedelta(weeks=2)
            elif tf_code == "1M":
                start_dt = end_dt - pd.DateOffset(months=1)
            elif tf_code == "3M":
                start_dt = end_dt - pd.DateOffset(months=3)
            elif tf_code == "6M":
                start_dt = end_dt - pd.DateOffset(months=6)
            elif tf_code == "1Y":
                start_dt = end_dt - pd.DateOffset(years=1)
            elif tf_code == "2Y":
                start_dt = end_dt - pd.DateOffset(years=2)
            elif tf_code == "3Y":
                start_dt = end_dt - pd.DateOffset(years=3)
            elif tf_code == "5Y":
                start_dt = end_dt - pd.DateOffset(years=5)
            elif tf_code == "10Y":
                start_dt = end_dt - pd.DateOffset(years=10)
            else:
                return df_indexed
            sub = df_indexed[df_indexed.index >= start_dt]
            return sub if len(sub) >= 2 else df_indexed.tail(max(2, min(len(df_indexed), 10)))

        # ======================================================================
        # BLOC 1 : GRAPHIQUE INTERACTIF COURS / BASE 100 / ANALYSE TECHNIQUE / RSI
        # ======================================================================
        df_hist_px = _cached_price_series(sel_yf_tkr)
        if df_hist_px.empty:
            st.warning("Aucun historique de cours disponible.")
        else:
            df_full = df_hist_px.set_index("date").sort_index()
            resample_map = {"Weekly": "W-FRI", "Monthly": "ME", "Quarterly": "QE"}
            if freq_px in resample_map:
                agg_d = {"close_raw": "last", "adj_close": "last"}
                if "currency" in df_full.columns:
                    agg_d["currency"] = "last"
                df_full = df_full.resample(resample_map[freq_px]).agg(agg_d).dropna(subset=["adj_close"])

            # Recalcul des Moyennes Mobiles et du RSI sur la série complète à la périodicité choisie
            price_series = df_full["adj_close"].astype(float)
            for ma_lbl, win in [("MM20", 20), ("MM50", 50), ("MM100", 100), ("MM200", 200)]:
                df_full[ma_lbl] = price_series.rolling(window=win, min_periods=1).mean()

            delta = price_series.diff()
            gain = delta.clip(lower=0.0)
            loss = -delta.clip(upper=0.0)
            avg_gain = gain.ewm(alpha=1.0 / float(rsi_period), min_periods=int(rsi_period), adjust=False).mean()
            avg_loss = loss.ewm(alpha=1.0 / float(rsi_period), min_periods=int(rsi_period), adjust=False).mean()
            rs = avg_gain / avg_loss.replace(0.0, np.nan)
            df_full["RSI"] = (100.0 - (100.0 / (1.0 + rs))).fillna(50.0)

            df_plot = _filter_by_timeframe(df_full, sel_tf).copy()
            is_rebased_mode = len(peer_tickers) > 0

            # Normalisation Base 100 si comparaison avec d'autres actions
            if is_rebased_mode:
                base_p0 = float(df_plot["adj_close"].iloc[0])
                df_plot["plot_val"] = (df_plot["adj_close"] / base_p0) * 100.0
                for ma_lbl in sel_mas:
                    df_plot[ma_lbl] = (df_plot[ma_lbl] / base_p0) * 100.0
                y_title_main = "Performance Normalisée (Base 100)"
                chart_title = f"Comparaison Base 100 — {sel_yf_tkr} vs {', '.join(peer_tickers)} ({freq_px} | {sel_tf})"
            else:
                df_plot["plot_val"] = df_plot["adj_close"]
                y_title_main = f"Cours Ajusté ({row_meta['currency'] or 'Local'})"
                chart_title = f"{sel_yf_tkr} — Analyse Technique & RSI ({freq_px} | {sel_tf})"

            fig_px = make_subplots(
                rows=2,
                cols=1,
                shared_xaxes=True,
                vertical_spacing=0.06,
                row_heights=[0.73, 0.27],
                subplot_titles=(chart_title, f"RSI ({int(rsi_period)}) — {sel_yf_tkr} ({freq_px})"),
            )

            fig_px.add_trace(
                go.Scatter(
                    x=df_plot.index,
                    y=df_plot["plot_val"],
                    name=f"{sel_yf_tkr} (Base 100)" if is_rebased_mode else f"{sel_yf_tkr} (Adj Close)",
                    mode="lines",
                    line=dict(color="#38bdf8", width=2.4),
                ),
                row=1,
                col=1,
            )

            # Ajouter les actions comparées en Base 100 + calculer les statistiques comparées sur la période
            comp_stats_rows = []
            n_years_span = max((df_plot.index.max() - df_plot.index.min()).days / 365.25, 1.0 / 252.0)
            ann_factor = {"Daily": 252.0, "Weekly": 52.0, "Monthly": 12.0, "Quarterly": 4.0}[freq_px]

            def _calc_perf_metrics(t_label: str, s_prices: pd.Series):
                s_clean = s_prices.dropna()
                if len(s_clean) < 2:
                    return None
                tot_ret = (float(s_clean.iloc[-1]) / float(s_clean.iloc[0])) - 1.0
                cagr = ((1.0 + tot_ret) ** (1.0 / n_years_span) - 1.0) if n_years_span >= 0.25 else np.nan
                rets_s = s_clean.pct_change().dropna()
                vol = float(rets_s.std() * np.sqrt(ann_factor)) if len(rets_s) > 1 else np.nan
                dd = float((s_clean / s_clean.cummax() - 1.0).min())
                return {
                    "Ticker": t_label,
                    "Base Début": 100.0,
                    "Base Fin": 100.0 * (1.0 + tot_ret),
                    "Perf. Période (%)": tot_ret * 100.0,
                    "Perf. Ann. CAGR (%)": (cagr * 100.0) if pd.notna(cagr) else np.nan,
                    "Volatilité Ann. (%)": (vol * 100.0) if pd.notna(vol) else np.nan,
                    "Max Drawdown (%)": dd * 100.0,
                }

            base_stats = _calc_perf_metrics(sel_yf_tkr, df_plot["adj_close"])
            if base_stats:
                comp_stats_rows.append(base_stats)

            peer_palette = ["#f59e0b", "#10b981", "#e879f9", "#f43f5e", "#a3e635", "#fb923c"]
            for p_idx, p_tkr in enumerate(peer_tickers):
                df_peer_h = _cached_price_series(p_tkr)
                if df_peer_h.empty:
                    continue
                df_p_full = df_peer_h.set_index("date").sort_index()
                if freq_px in resample_map:
                    df_p_full = df_p_full.resample(resample_map[freq_px]).agg({"adj_close": "last"}).dropna()
                # Aligner sur la plage exacte de df_plot
                df_p_sub = df_p_full[(df_p_full.index >= df_plot.index.min()) & (df_p_full.index <= df_plot.index.max())]
                if len(df_p_sub) >= 2:
                    p0_peer = float(df_p_sub["adj_close"].iloc[0])
                    s_rebased = (df_p_sub["adj_close"] / p0_peer) * 100.0
                    fig_px.add_trace(
                        go.Scatter(
                            x=s_rebased.index,
                            y=s_rebased.values,
                            name=f"{p_tkr} (Base 100)",
                            mode="lines",
                            line=dict(color=peer_palette[p_idx % len(peer_palette)], width=2.1),
                        ),
                        row=1,
                        col=1,
                    )
                    p_st = _calc_perf_metrics(p_tkr, df_p_sub["adj_close"])
                    if p_st:
                        comp_stats_rows.append(p_st)

            # Moyennes Mobiles
            ma_colors = {"MM20": "#facc15", "MM50": "#fb923c", "MM100": "#a855f7", "MM200": "#f43f5e"}
            for ma_lbl in sel_mas:
                if ma_lbl in df_plot.columns:
                    fig_px.add_trace(
                        go.Scatter(
                            x=df_plot.index,
                            y=df_plot[ma_lbl],
                            name=ma_lbl,
                            mode="lines",
                            line=dict(color=ma_colors[ma_lbl], width=1.4),
                        ),
                        row=1,
                        col=1,
                    )

            # Figures Techniques Automatiques (Fibonacci, Canal de régression linéaire, Support/Résistance)
            y_series_plot = df_plot["plot_val"]
            y_min_p = float(y_series_plot.min())
            y_max_p = float(y_series_plot.max())
            x_min_p = df_plot.index.min()
            x_max_p = df_plot.index.max()

            if "Support & Résistance (Min/Max Plage)" in auto_overlays:
                fig_px.add_hline(y=y_max_p, line_dash="dot", line_color="#ef4444", annotation_text=f"Résistance {y_max_p:.2f}", row=1, col=1)
                fig_px.add_hline(y=y_min_p, line_dash="dot", line_color="#22c55e", annotation_text=f"Support {y_min_p:.2f}", row=1, col=1)

            if "Retracements Fibonacci (Plage)" in auto_overlays and y_max_p > y_min_p:
                fib_ratios = [0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0, 1.618]
                fib_colors = ["#94a3b8", "#38bdf8", "#22c55e", "#facc15", "#f97316", "#ec4899", "#ef4444", "#a855f7"]
                span_y = y_max_p - y_min_p
                for r_idx, fib_r in enumerate(fib_ratios):
                    if fib_direction.startswith("Creux"):
                        lvl_y = y_max_p - fib_r * span_y if fib_r <= 1.0 else y_min_p + fib_r * span_y
                    else:
                        lvl_y = y_min_p + fib_r * span_y
                    fig_px.add_hline(
                        y=lvl_y,
                        line_dash="dash",
                        line_color=fib_colors[r_idx % len(fib_colors)],
                        line_width=1.0,
                        annotation_text=f"Fibo {fib_r*100:.1f}% ({lvl_y:.2f})",
                        annotation_position="right",
                        row=1,
                        col=1,
                    )

            if "Canal de Régression Linéaire (±2σ)" in auto_overlays and len(y_series_plot) >= 5:
                x_num = np.arange(len(y_series_plot), dtype=float)
                y_vals = y_series_plot.values.astype(float)
                slope, intercept = np.polyfit(x_num, y_vals, 1)
                reg_line = intercept + slope * x_num
                resid_std = float(np.std(y_vals - reg_line))
                for mult_s, lbl_s, dash_s in [(0.0, "Régression", "dash"), (2.0, "Canal +2σ", "dot"), (-2.0, "Canal -2σ", "dot")]:
                    fig_px.add_trace(
                        go.Scatter(
                            x=df_plot.index,
                            y=reg_line + mult_s * resid_std,
                            name=lbl_s,
                            mode="lines",
                            line=dict(color="#e2e8f0" if mult_s == 0 else "#94a3b8", width=1.2, dash=dash_s),
                        ),
                        row=1,
                        col=1,
                    )

            # Appliquer les figures personnalisées enregistrées dans le scénario
            saved_figs = st.session_state[state_shapes_key]
            if isinstance(saved_figs, dict):
                saved_figs = saved_figs.get("custom_shapes", [])
            for fig_item in saved_figs:
                f_t = fig_item.get("type")
                c_col = fig_item.get("color", "#f59e0b")
                if f_t == "Niveau Horizontal (S/R)":
                    fig_px.add_hline(
                        y=float(fig_item["p1"]),
                        line_dash="solid",
                        line_color=c_col,
                        line_width=1.8,
                        annotation_text=f"Niveau {fig_item['p1']:.2f}",
                        row=1,
                        col=1,
                    )
                elif f_t == "Ligne de Tendance":
                    fig_px.add_shape(
                        type="line",
                        x0=fig_item["d1"],
                        y0=float(fig_item["p1"]),
                        x1=fig_item["d2"],
                        y1=float(fig_item["p2"]),
                        line=dict(color=c_col, width=2.2),
                        row=1,
                        col=1,
                    )
                elif f_t == "Canal Parallèle":
                    off_v = float(fig_item.get("offset", 0.0))
                    for sgn in (1.0, -1.0):
                        fig_px.add_shape(
                            type="line",
                            x0=fig_item["d1"],
                            y0=float(fig_item["p1"]) + sgn * off_v,
                            x1=fig_item["d2"],
                            y1=float(fig_item["p2"]) + sgn * off_v,
                            line=dict(color=c_col, width=1.8, dash="dash" if sgn < 0 else "solid"),
                            row=1,
                            col=1,
                        )

            # Sous-panneau RSI
            fig_px.add_trace(
                go.Scatter(
                    x=df_plot.index,
                    y=df_plot["RSI"],
                    name=f"RSI ({int(rsi_period)})",
                    mode="lines",
                    line=dict(color="#34d399", width=1.8),
                ),
                row=2,
                col=1,
            )
            fig_px.add_hline(y=70, line_dash="dash", line_color="#ef4444", line_width=1, row=2, col=1)
            fig_px.add_hline(y=30, line_dash="dash", line_color="#22c55e", line_width=1, row=2, col=1)
            fig_px.update_yaxes(range=[0, 100], row=2, col=1)
            fig_px.update_yaxes(title_text=y_title_main, row=1, col=1)

            drag_map = {
                "Zoom / Déplacement (Pan)": "zoom",
                "Tracer Ligne de Tendance / Canal": "drawline",
                "Tracer Zone / Rectangle": "drawrect",
                "Tracé Libre (Main levée)": "drawopenpath",
            }
            fig_px.update_layout(
                height=620,
                template="plotly_dark",
                hovermode="x unified",
                dragmode=drag_map[draw_mode_lbl],
                newshape=dict(line=dict(color=draw_color, width=2)),
                margin=dict(l=10, r=10, t=42, b=10),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
                xaxis2=dict(rangeslider=dict(visible=True, thickness=0.05), type="date"),
            )

            plotly_cfg = {
                "displaylogo": False,
                "modeBarButtonsToAdd": [
                    "drawline",
                    "drawopenpath",
                    "drawrect",
                    "drawcircle",
                    "eraseshape",
                ],
            }
            st.plotly_chart(fig_px, use_container_width=True, config=plotly_cfg)

            # Tableau récapitulatif de performance Base 100 si comparaison activée
            if is_rebased_mode and len(comp_stats_rows) >= 2:
                st.markdown(f"#### 🏆 Performance Comparée sur la Période ({sel_tf} | {df_plot.index.min().strftime('%d/%m/%Y')} -> {df_plot.index.max().strftime('%d/%m/%Y')})")
                df_comp_tbl = pd.DataFrame(comp_stats_rows)
                base_perf_val = df_comp_tbl.iloc[0]["Perf. Période (%)"]
                df_comp_tbl["Écart vs Principal (%)"] = df_comp_tbl["Perf. Période (%)"] - base_perf_val
                st.dataframe(
                    df_comp_tbl,
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "Base Début": st.column_config.NumberColumn(format="%.1f"),
                        "Base Fin": st.column_config.NumberColumn(format="%.1f"),
                        "Perf. Période (%)": st.column_config.NumberColumn(format="%+.2f%%"),
                        "Écart vs Principal (%)": st.column_config.NumberColumn(format="%+.2f%%"),
                        "Perf. Ann. CAGR (%)": st.column_config.NumberColumn(format="%+.2f%%"),
                        "Volatilité Ann. (%)": st.column_config.NumberColumn(format="%.2f%%"),
                        "Max Drawdown (%)": st.column_config.NumberColumn(format="%.2f%%"),
                    },
                )

            with st.expander(f"📋 Tableau des cours, MM & RSI ({freq_px} | {len(df_plot)} périodes)", expanded=False):
                cols_tbl = ["adj_close", "close_raw"] + sel_mas + ["RSI"]
                st.dataframe(
                    df_plot[cols_tbl].reset_index().sort_values("date", ascending=False),
                    use_container_width=True,
                    hide_index=True,
                    height=320,
                    column_config={
                        "adj_close": st.column_config.NumberColumn("Adj Close", format="%.2f"),
                        "close_raw": st.column_config.NumberColumn("Close Brut", format="%.2f"),
                        "MM20": st.column_config.NumberColumn(format="%.2f"),
                        "MM50": st.column_config.NumberColumn(format="%.2f"),
                        "MM100": st.column_config.NumberColumn(format="%.2f"),
                        "MM200": st.column_config.NumberColumn(format="%.2f"),
                        "RSI": st.column_config.NumberColumn("RSI", format="%.1f"),
                    },
                )

        st.divider()

        # ======================================================================
        # BLOC 2 : GRAPHIQUE & TABLEAU MULTIPLES TRIMESTRIELS (QUARTERLY)
        # ======================================================================
        st.markdown("#### 📊 Évolution Trimestrielle des Multiples de Valorisation (Quarterly)")
        df_q_mult = _cached_quarterly_multiples(sel_yf_tkr)
        if df_q_mult.empty:
            st.info("Données trimestrielles insuffisantes pour reconstituer l'historique des multiples.")
        else:
            df_q_idx = df_q_mult.copy()
            df_q_idx["dt"] = pd.to_datetime(df_q_idx["Trimestre"])
            df_q_idx = df_q_idx.set_index("dt").sort_index()
            df_q_plot = _filter_by_timeframe(df_q_idx, sel_tf if sel_tf not in ("5D", "2W", "1M", "3M") else "1Y")

            mult_options = [c for c in ["P/E", "EV / EBITDA", "EV / EBIT", "EV / FCF", "EV / Revenue"] if c in df_q_plot.columns and df_q_plot[c].notna().any()]
            if mult_options:
                sel_q_mults = st.multiselect(
                    "Multiples à afficher (Quarterly)",
                    options=mult_options,
                    default=[m for m in ["P/E", "EV / EBITDA", "EV / FCF"] if m in mult_options] or mult_options[:2],
                    key="sd_hist_sel_q_mults",
                )
                if sel_q_mults:
                    fig_m = go.Figure()
                    m_palette = ["#38bdf8", "#f59e0b", "#10b981", "#a855f7", "#f43f5e"]
                    for idx_m, m_name in enumerate(sel_q_mults):
                        fig_m.add_trace(
                            go.Scatter(
                                x=df_q_plot.index,
                                y=df_q_plot[m_name],
                                name=m_name,
                                mode="lines+markers",
                                line=dict(color=m_palette[idx_m % len(m_palette)], width=2.2),
                                marker=dict(size=6),
                            )
                        )
                    fig_m.update_layout(
                        height=400,
                        template="plotly_dark",
                        hovermode="x unified",
                        margin=dict(l=10, r=10, t=30, b=10),
                        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
                        xaxis=dict(rangeslider=dict(visible=True, thickness=0.06), type="date"),
                        yaxis_title="Multiple (x)",
                    )
                    st.plotly_chart(fig_m, use_container_width=True)

            st.dataframe(
                df_q_plot.reset_index(drop=True).sort_values("Trimestre", ascending=False),
                use_container_width=True,
                hide_index=True,
                height=340,
                column_config={
                    "Prix Clôture": st.column_config.NumberColumn(format="%.2f"),
                    "Market Cap (Md)": st.column_config.NumberColumn(format="%.2f"),
                    "Enterprise Value (Md)": st.column_config.NumberColumn(format="%.2f"),
                    "P/E": st.column_config.NumberColumn(format="%.1fx"),
                    "EV / EBITDA": st.column_config.NumberColumn(format="%.1fx"),
                    "EV / EBIT": st.column_config.NumberColumn(format="%.1fx"),
                    "EV / FCF": st.column_config.NumberColumn(format="%.1fx"),
                    "EV / Revenue": st.column_config.NumberColumn(format="%.2fx"),
                },
            )
