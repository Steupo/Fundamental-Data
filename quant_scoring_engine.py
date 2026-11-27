import io
import json
import uuid
from datetime import datetime
import numpy as np
import pandas as pd
import duckdb
import openpyxl
from openpyxl.styles import Font, PatternFill

QUANT_DB_PATH = "/workspaces/Fundamental-Data/quant_scoring.duckdb"

QUALITY_CRITERIA = [
    ("EBITDA Margin Last Y", "ebitda_margin_1y", 2.0, "higher"),
    ("EBITDA Margin 3Y", "ebitda_margin_3y", 3.0, "higher"),
    ("EBITDA Margin 5Y", "ebitda_margin_5y", 4.0, "higher"),
    ("EBIT Margin Last Y", "ebit_margin_1y", 2.0, "higher"),
    ("EBIT Margin 3Y", "ebit_margin_3y", 3.0, "higher"),
    ("EBIT Margin 5Y", "ebit_margin_5y", 4.0, "higher"),
    ("Net Income Margin Last Y", "net_margin_1y", 2.0, "higher"),
    ("Net Income Margin 3Y", "net_margin_3y", 3.0, "higher"),
    ("Net Income Margin 5Y", "net_margin_5y", 4.0, "higher"),
    ("FCF Margin Last Y", "fcf_margin_1y", 2.0, "higher"),
    ("FCF Margin 3Y", "fcf_margin_3y", 3.0, "higher"),
    ("FCF Margin 5Y", "fcf_margin_5y", 4.0, "higher"),
    ("Total Debt / EBITDA", "total_debt_ebitda", 4.0, "lower"),
    ("Net Debt / FCF", "net_debt_fcf", 4.0, "lower"),
    ("Dividend Growth 5Y", "div_growth_5y", 2.0, "higher"),
    ("Dividend Growth 3Y", "div_growth_3y", 2.0, "higher"),
    ("Dividend Growth 1Y", "div_growth_1y", 1.0, "higher"),
    ("ROE 5Y", "roe_5y", 4.0, "higher"),
    ("Moy ROA 5Y", "roa_5y", 4.0, "higher"),
    ("ROA 3Y", "roa_3y", 4.0, "higher"),
    ("ROE 3Y", "roe_3y", 4.0, "higher"),
    ("ROIC 5Y", "roic_5y", 4.0, "higher"),
    ("Is Profitable", "is_profitable", 2.0, "binary_pos"),
    ("Dividend Yield", "dividend_yield", 2.0, "higher"),
]

MOAT_CRITERIA = [
    ("Estimated +1FY sales growth", "est_sales_g_1y"),
    ("Estimated +3FY sales growth", "est_sales_g_3y"),
    ("Estimated +5FY sales growth", "est_sales_g_5y"),
    ("Estimated +5FY revenue growth CAGR", "est_rev_cagr_5y"),
    ("Estimated EPS growth +1FY", "est_eps_g_1y"),
    ("Estimated EPS growth +3FY", "est_eps_g_3y"),
    ("Estimated EPS growth +5FY", "est_eps_g_5y"),
    ("EPS +5FY growth CAGR", "est_eps_cagr_5y"),
    ("Revenue Growth 5Y", "rev_g_5y"),
    ("Revenue Growth 3Y", "rev_g_3y"),
    ("Revenue Growth T12M", "rev_g_1y"),
    ("Gross Margin Growth 5Y", "gm_g_5y"),
    ("FCF Growth 5Y", "fcf_g_5y"),
    ("FCF Growth 3Y", "fcf_g_3y"),
    ("FCF Growth 1Y", "fcf_g_1y"),
    ("Earnings Growth 5Y", "ni_g_5y"),
    ("Earnings Growth 3Y", "ni_g_3y"),
    ("Earnings Growth T12M", "ni_g_1y"),
    ("R&D / Sales", "rd_sales"),
    ("R&D Nominal Amount", "rd_nominal"),
    ("Book to Bill", "book_to_bill"),
    ("Sales / Employee", "sales_per_employee"),
]

PROVIDER_AND_OVERRIDE_FIELDS = [
    ("est_sales_g_1y", "Estimated +1FY sales growth (décimal, ex: 0.12)"),
    ("est_sales_g_3y", "Estimated +3FY sales growth (décimal)"),
    ("est_sales_g_5y", "Estimated +5FY sales growth (décimal)"),
    ("est_rev_cagr_5y", "Estimated +5FY revenue growth CAGR (décimal)"),
    ("est_eps_g_1y", "Estimated EPS growth +1FY (décimal)"),
    ("est_eps_g_3y", "Estimated EPS growth +3FY (décimal)"),
    ("est_eps_g_5y", "Estimated EPS growth +5FY (décimal)"),
    ("est_eps_cagr_5y", "EPS +5FY growth CAGR (décimal)"),
    ("consensus_target_price", "Consensus 12M Target Price"),
    ("dcf_target_price", "Override DCF Target (si différent du module DCF)"),
    ("multiples_target_price", "Multiples Valuation Target (auto-connecté cet après-midi)"),
    ("graham_fair_value", "Override Graham Fair Value (auto-calculé par défaut)"),
    ("esg_score_10", "Note ESG Globale (/10 - Pondération cible 20%)"),
    ("esg_y1_rating", "ESG Y-1 Rating"),
    ("esg_y2_rating", "ESG Y-2 Rating"),
    ("book_to_bill", "Book to Bill (ratio)"),
    ("sales_per_employee", "Override Sales / Employee (auto 10-K par défaut)"),
]

def init_quant_scoring_db():
    con = duckdb.connect(QUANT_DB_PATH)
    con.execute("""
        CREATE TABLE IF NOT EXISTS shared_peer_groups (
            ticker VARCHAR PRIMARY KEY,
            peers_json VARCHAR,
            updated_at TIMESTAMP
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS quant_provider_data (
            ticker VARCHAR PRIMARY KEY,
            provider_json VARCHAR,
            source_name VARCHAR,
            updated_at TIMESTAMP
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS quant_manual_inputs (
            ticker VARCHAR PRIMARY KEY,
            payload_json VARCHAR,
            updated_at TIMESTAMP
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS quant_scoring_archives (
            archive_id VARCHAR PRIMARY KEY,
            ticker VARCHAR,
            company_name VARCHAR,
            version_tag VARCHAR,
            quality_score DOUBLE,
            moat_score DOUBLE,
            esg_score DOUBLE,
            global_score DOUBLE,
            recommendation VARCHAR,
            peers_json VARCHAR,
            result_json VARCHAR,
            created_at TIMESTAMP
        )
    """)
    con.execute('''
        CREATE TABLE IF NOT EXISTS dcf_saved_models (
            ticker VARCHAR PRIMARY KEY,
            dcf_json VARCHAR,
            fair_value DOUBLE,
            updated_at TIMESTAMP
        )
    ''')
    con.close()

def save_dcf_model_db(ticker: str, dcf_payload: dict):
    init_quant_scoring_db()
    fv = dcf_payload.get("fair_value")
    fv_clean = float(fv) if (fv is not None and not pd.isna(fv)) else None
    con = duckdb.connect(QUANT_DB_PATH)
    con.execute('''
        INSERT INTO dcf_saved_models (ticker, dcf_json, fair_value, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (ticker) DO UPDATE SET
            dcf_json = excluded.dcf_json,
            fair_value = excluded.fair_value,
            updated_at = excluded.updated_at
    ''', [ticker, json.dumps(dcf_payload, default=str), fv_clean, datetime.utcnow()])
    con.close()

def load_dcf_model_db(ticker: str) -> dict:
    init_quant_scoring_db()
    con = duckdb.connect(QUANT_DB_PATH, read_only=True)
    row = con.execute("SELECT dcf_json FROM dcf_saved_models WHERE ticker = ?", [ticker]).fetchone()
    con.close()
    if row and row[0]:
        try:
            return json.loads(row[0])
        except Exception:
            return {}
    return {}

def get_shared_peers(ticker: str) -> list:
    init_quant_scoring_db()
    con = duckdb.connect(QUANT_DB_PATH, read_only=True)
    row = con.execute("SELECT peers_json FROM shared_peer_groups WHERE ticker = ?", [ticker]).fetchone()
    con.close()
    if row and row[0]:
        try:
            return json.loads(row[0])
        except Exception:
            return []
    return []

def save_shared_peers(ticker: str, peers_list: list):
    init_quant_scoring_db()
    clean_peers = [str(p).strip() for p in peers_list if str(p).strip() and str(p).strip() != ticker]
    con = duckdb.connect(QUANT_DB_PATH)
    con.execute("""
        INSERT INTO shared_peer_groups (ticker, peers_json, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT (ticker) DO UPDATE SET peers_json = excluded.peers_json, updated_at = excluded.updated_at
    """, [ticker, json.dumps(clean_peers), datetime.utcnow()])
    con.close()

def get_provider_data(ticker: str) -> dict:
    init_quant_scoring_db()
    con = duckdb.connect(QUANT_DB_PATH, read_only=True)
    row = con.execute("SELECT provider_json FROM quant_provider_data WHERE ticker = ?", [ticker]).fetchone()
    con.close()
    if row and row[0]:
        try:
            return json.loads(row[0])
        except Exception:
            return {}
    return {}

def upsert_provider_bulk(df_upload: pd.DataFrame, source_name: str = "DataProviderUpload") -> int:
    """Permet d'ingérer en masse un DataFrame (colonne 'ticker' + colonnes du modèle) issu d'un data provider."""
    init_quant_scoring_db()
    if df_upload is None or df_upload.empty or "ticker" not in df_upload.columns:
        return 0
    con = duckdb.connect(QUANT_DB_PATH)
    count = 0
    for _, r in df_upload.iterrows():
        tk = str(r["ticker"]).strip().upper()
        if not tk:
            continue
        existing = con.execute("SELECT provider_json FROM quant_provider_data WHERE ticker = ?", [tk]).fetchone()
        payload = json.loads(existing[0]) if (existing and existing[0]) else {}
        for col in df_upload.columns:
            if col == "ticker":
                continue
            val = r[col]
            if pd.notna(val) and str(val).strip() != "":
                try:
                    payload[col] = float(val)
                except Exception:
                    payload[col] = str(val).strip()
        con.execute("""
            INSERT INTO quant_provider_data (ticker, provider_json, source_name, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (ticker) DO UPDATE SET provider_json = excluded.provider_json, source_name = excluded.source_name, updated_at = excluded.updated_at
        """, [tk, json.dumps(payload), source_name, datetime.utcnow()])
        count += 1
    con.close()
    return count

def get_manual_inputs(ticker: str) -> dict:
    init_quant_scoring_db()
    con = duckdb.connect(QUANT_DB_PATH, read_only=True)
    row = con.execute("SELECT payload_json FROM quant_manual_inputs WHERE ticker = ?", [ticker]).fetchone()
    con.close()
    if row and row[0]:
        try:
            return json.loads(row[0])
        except Exception:
            return {}
    return {}

def save_manual_inputs(ticker: str, payload: dict):
    init_quant_scoring_db()
    con = duckdb.connect(QUANT_DB_PATH)
    con.execute("""
        INSERT INTO quant_manual_inputs (ticker, payload_json, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT (ticker) DO UPDATE SET payload_json = excluded.payload_json, updated_at = excluded.updated_at
    """, [ticker, json.dumps(payload), datetime.utcnow()])
    con.close()

def save_scoring_archive(ticker: str, company_name: str, version_tag: str, score_bundle: dict):
    init_quant_scoring_db()
    aid = str(uuid.uuid4())
    con = duckdb.connect(QUANT_DB_PATH)
    con.execute("""
        INSERT INTO quant_scoring_archives (
            archive_id, ticker, company_name, version_tag,
            quality_score, moat_score, esg_score, global_score,
            recommendation, peers_json, result_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, [
        aid, ticker, company_name, version_tag,
        score_bundle.get("quality_score"),
        score_bundle.get("moat_score"),
        score_bundle.get("esg_score"),
        score_bundle.get("global_score"),
        score_bundle.get("recommendation", "Neutral"),
        json.dumps(score_bundle.get("peers", [])),
        json.dumps(score_bundle, default=str),
        datetime.utcnow(),
    ])
    con.close()
    return aid

def list_scoring_archives(ticker: str) -> list:
    init_quant_scoring_db()
    con = duckdb.connect(QUANT_DB_PATH, read_only=True)
    rows = con.execute("""
        SELECT archive_id, ticker, company_name, version_tag,
               quality_score, moat_score, esg_score, global_score,
               recommendation, peers_json, result_json, created_at
        FROM quant_scoring_archives
        WHERE ticker = ?
        ORDER BY created_at DESC
    """, [ticker]).fetchall()
    con.close()
    out = []
    for r in rows:
        out.append({
            "archive_id": r[0], "ticker": r[1], "company_name": r[2], "version_tag": r[3],
            "quality_score": r[4], "moat_score": r[5], "esg_score": r[6], "global_score": r[7],
            "recommendation": r[8],
            "peers": json.loads(r[9]) if r[9] else [],
            "bundle": json.loads(r[10]) if r[10] else {},
            "created_at": r[11],
        })
    return out

def delete_scoring_archive(archive_id: str):
    init_quant_scoring_db()
    con = duckdb.connect(QUANT_DB_PATH)
    con.execute("DELETE FROM quant_scoring_archives WHERE archive_id = ?", [archive_id])
    con.close()

def _safe_series(df: pd.DataFrame, candidates: list) -> pd.Series:
    if df is None or df.empty:
        return pd.Series(dtype=float)
    for name in candidates:
        if name in df.index:
            s = pd.to_numeric(df.loc[name], errors="coerce").dropna()
            if not s.empty:
                return s.sort_index()
    return pd.Series(dtype=float)

def _cagr(s: pd.Series, years: int) -> float:
    if s is None or len(s) <= years:
        return np.nan
    end_v, start_v = float(s.iloc[-1]), float(s.iloc[-(years + 1)])
    if np.isnan(end_v) or np.isnan(start_v) or start_v <= 0 or end_v <= 0:
        return np.nan
    return (end_v / start_v) ** (1.0 / years) - 1.0

def _avg_series(s: pd.Series, win: int) -> float:
    if s is None or s.empty:
        return np.nan
    sub = s.iloc[-win:].dropna()
    return float(sub.mean()) if not sub.empty else np.nan

def _avg_ratio(num_s: pd.Series, den_s: pd.Series, win: int) -> float:
    aligned = pd.concat([num_s, den_s], axis=1).dropna()
    if aligned.empty:
        return np.nan
    sub = aligned.iloc[-win:]
    r = sub.iloc[:, 0] / sub.iloc[:, 1].replace(0, np.nan)
    return float(r.mean()) if not r.dropna().empty else np.nan

def _extract_dcf_target_from_vault(ticker: str):
    # 1. Priorité au modèle DCF sauvegardé directement depuis l'onglet Valorisation DCF
    saved_dcf = load_dcf_model_db(ticker)
    if saved_dcf:
        fv = saved_dcf.get("fair_value")
        if fv is not None and not pd.isna(fv) and float(fv) > 0:
            return float(fv)
    # 2. Sinon lecture du dernier snapshot verrouillé dans Vault_manager
    try:
        from Vault_manager import get_ticker_snapshots
        snaps = get_ticker_snapshots(ticker)
        if not snaps:
            return np.nan
        dcf_obj = snaps[0].get("dcf") or {}
        if isinstance(dcf_obj, str):
            dcf_obj = json.loads(dcf_obj)
        for k in ["fair_value", "implied_share_price", "target_price", "fair_value_per_share", "dcf_price", "intrinsic_value"]:
            v = dcf_obj.get(k)
            if v is not None and not pd.isna(v) and float(v) > 0:
                return float(v)
    except Exception:
        pass
    return np.nan

def _resolve_field(key: str, auto_val, provider_dict: dict, manual_dict: dict):
    """Priorité : Override Manuel (si saisi) > Data Provider (si importé) > Calcul Automatique 10-K / DCF."""
    m_v = manual_dict.get(key)
    if m_v is not None and str(m_v).strip() != "" and not pd.isna(m_v):
        return float(m_v), "Override Manuel"
    p_v = provider_dict.get(key)
    if p_v is not None and str(p_v).strip() != "" and not pd.isna(p_v):
        return float(p_v), "Data Provider"
    if auto_val is not None and not pd.isna(auto_val):
        return float(auto_val), "Auto (Base / DCF)"
    return np.nan, "NC"

def extract_company_raw_metrics(ticker: str, df_10k: pd.DataFrame, df_10q: pd.DataFrame, univ_row: dict, ttm_div: float = 0.0) -> dict:
    provider_d = get_provider_data(ticker)
    manual_d = get_manual_inputs(ticker)
    m = {}
    sources_map = {}

    # Séries exactes issues de Screener.py (app_read.duckdb)
    rev = _safe_series(df_10k, ["Revenue", "Total Revenue"])
    gp = _safe_series(df_10k, ["Gross Profit"])
    gm_pct = _safe_series(df_10k, ["Gross Margin"])
    ebitda = _safe_series(df_10k, ["EBITDA"])
    ebitda_m_s = _safe_series(df_10k, ["EBITDA Margin"])
    ebit = _safe_series(df_10k, ["EBIT", "Operating Income"])
    ebit_m_s = _safe_series(df_10k, ["EBIT Margin"])
    ni = _safe_series(df_10k, ["Net Income"])
    net_m_s = _safe_series(df_10k, ["Net Margin"])
    fcf = _safe_series(df_10k, ["Free Cash Flow"])
    eps = _safe_series(df_10k, ["EPS", "EPS Diluted", "EPS Basic"])
    shares = _safe_series(df_10k, ["Total Share Outstanding", "Diluted Shares"])
    div_paid = _safe_series(df_10k, ["Dividends Paid"])
    tot_debt = _safe_series(df_10k, ["Total Debt"])
    net_debt = _safe_series(df_10k, ["Net Debt"])
    equity = _safe_series(df_10k, ["Shareholders Equity", "Total Shareholders Equity"])
    assets = _safe_series(df_10k, ["Total Assets"])
    rd = _safe_series(df_10k, ["R&D", "R&D Expenses"])
    rd_sales_s = _safe_series(df_10k, ["R&D / Sales"])
    opex = _safe_series(df_10k, ["Opex", "Operating Expenses"])
    capex = _safe_series(df_10k, ["CAPEX", "Capex"])
    rev_per_emp_s = _safe_series(df_10k, ["Revenue per employee"])
    roe_s = _safe_series(df_10k, ["Return on Equity"])
    roa_s = _safe_series(df_10k, ["Return on Assets"])
    roic_s = _safe_series(df_10k, ["Return on Invested Capital"])

    # Marges 1Y, 3Y, 5Y (utilise directement les séries de marge 10-K si disponibles, sinon ratio)
    m["ebitda_margin_1y"] = _avg_series(ebitda_m_s, 1) if not ebitda_m_s.empty else _avg_ratio(ebitda, rev, 1)
    m["ebitda_margin_3y"] = _avg_series(ebitda_m_s, 3) if not ebitda_m_s.empty else _avg_ratio(ebitda, rev, 3)
    m["ebitda_margin_5y"] = _avg_series(ebitda_m_s, 5) if not ebitda_m_s.empty else _avg_ratio(ebitda, rev, 5)

    m["ebit_margin_1y"] = _avg_series(ebit_m_s, 1) if not ebit_m_s.empty else _avg_ratio(ebit, rev, 1)
    m["ebit_margin_3y"] = _avg_series(ebit_m_s, 3) if not ebit_m_s.empty else _avg_ratio(ebit, rev, 3)
    m["ebit_margin_5y"] = _avg_series(ebit_m_s, 5) if not ebit_m_s.empty else _avg_ratio(ebit, rev, 5)

    m["net_margin_1y"] = _avg_series(net_m_s, 1) if not net_m_s.empty else _avg_ratio(ni, rev, 1)
    m["net_margin_3y"] = _avg_series(net_m_s, 3) if not net_m_s.empty else _avg_ratio(ni, rev, 3)
    m["net_margin_5y"] = _avg_series(net_m_s, 5) if not net_m_s.empty else _avg_ratio(ni, rev, 5)

    m["fcf_margin_1y"] = _avg_ratio(fcf, rev, 1)
    m["fcf_margin_3y"] = _avg_ratio(fcf, rev, 3)
    m["fcf_margin_5y"] = _avg_ratio(fcf, rev, 5)

    # Levier
    m["total_debt_ebitda"] = float(tot_debt.iloc[-1] / ebitda.iloc[-1]) if (not tot_debt.empty and not ebitda.empty and ebitda.iloc[-1] > 0) else np.nan
    m["net_debt_fcf"] = float(net_debt.iloc[-1] / fcf.iloc[-1]) if (not net_debt.empty and not fcf.empty and fcf.iloc[-1] > 0) else np.nan

    # Dividendes (calculés automatiquement depuis 'Dividends Paid' / 'Total Share Outstanding' du 10-K)
    dps_series = pd.Series(dtype=float)
    if not div_paid.empty and not shares.empty:
        al_div = pd.concat([div_paid.abs(), shares], axis=1).dropna()
        if not al_div.empty:
            dps_series = (al_div.iloc[:, 0] / al_div.iloc[:, 1].replace(0, np.nan)).dropna()

    m["div_growth_1y"] = _cagr(dps_series, 1)
    m["div_growth_3y"] = _cagr(dps_series, 3)
    m["div_growth_5y"] = _cagr(dps_series, 5)

    last_px = float(univ_row.get("last_price") or np.nan)
    if ttm_div and float(ttm_div) > 0 and last_px > 0:
        m["dividend_yield"] = float(ttm_div) / last_px
    elif not dps_series.empty and dps_series.iloc[-1] > 0 and last_px > 0:
        m["dividend_yield"] = float(dps_series.iloc[-1]) / last_px
    else:
        m["dividend_yield"] = np.nan

    # Rentabilité du capital (ROE, ROA, ROIC)
    m["roe_3y"] = _avg_series(roe_s, 3) if not roe_s.empty else _avg_ratio(ni, equity, 3)
    m["roe_5y"] = _avg_series(roe_s, 5) if not roe_s.empty else _avg_ratio(ni, equity, 5)
    m["roa_3y"] = _avg_series(roa_s, 3) if not roa_s.empty else _avg_ratio(ni, assets, 3)
    m["roa_5y"] = _avg_series(roa_s, 5) if not roa_s.empty else _avg_ratio(ni, assets, 5)
    if not roic_s.empty:
        m["roic_5y"] = _avg_series(roic_s, 5)
    elif not ebit.empty and not tot_debt.empty and not equity.empty:
        m["roic_5y"] = _avg_ratio(ebit * 0.75, tot_debt + equity, 5)
    else:
        m["roic_5y"] = np.nan

    # Profitabilité
    m["is_profitable"] = 1.0 if (not ni.empty and float(ni.iloc[-1]) > 0) else (0.0 if not ni.empty else np.nan)

    # Croissances historiques Moat
    m["rev_g_1y"] = _cagr(rev, 1)
    m["rev_g_3y"] = _cagr(rev, 3)
    m["rev_g_5y"] = _cagr(rev, 5)
    gm_for_cagr = gm_pct if not gm_pct.empty else ((gp / rev.replace(0, np.nan)).dropna() if (not gp.empty and not rev.empty) else pd.Series(dtype=float))
    m["gm_g_5y"] = _cagr(gm_for_cagr, 5)
    m["fcf_g_1y"] = _cagr(fcf, 1)
    m["fcf_g_3y"] = _cagr(fcf, 3)
    m["fcf_g_5y"] = _cagr(fcf, 5)
    m["ni_g_1y"] = _cagr(ni, 1)
    m["ni_g_3y"] = _cagr(ni, 3)
    m["ni_g_5y"] = _cagr(ni, 5)

    # R&D & Sales / Employee (100% automatiques depuis le 10-K)
    if not rd_sales_s.empty:
        m["rd_sales"] = float(rd_sales_s.iloc[-1])
    elif not rd.empty and not rev.empty and rev.iloc[-1] > 0:
        m["rd_sales"] = float(abs(rd.iloc[-1]) / rev.iloc[-1])
    else:
        m["rd_sales"] = np.nan
    m["rd_nominal"] = float(abs(rd.iloc[-1])) if not rd.empty else np.nan

    auto_spe = float(rev_per_emp_s.iloc[-1]) if not rev_per_emp_s.empty else np.nan
    m["sales_per_employee"], sources_map["sales_per_employee"] = _resolve_field("sales_per_employee", auto_spe, provider_d, manual_d)

    # Champs Forward & Opérationnels (Data Provider > Override Manuel)
    for k in ["est_sales_g_1y", "est_sales_g_3y", "est_sales_g_5y", "est_rev_cagr_5y",
              "est_eps_g_1y", "est_eps_g_3y", "est_eps_g_5y", "est_eps_cagr_5y", "book_to_bill"]:
        m[k], sources_map[k] = _resolve_field(k, np.nan, provider_d, manual_d)

    # Graham Fair Value = sqrt(22.5 * EPS * BVPS) calculé automatiquement depuis 10-K
    graham_auto = np.nan
    if not eps.empty and not equity.empty and not shares.empty and shares.iloc[-1] > 0:
        eps_last = float(eps.iloc[-1])
        bvps_last = float(equity.iloc[-1]) / float(shares.iloc[-1])
        if eps_last > 0 and bvps_last > 0:
            graham_auto = float(np.sqrt(22.5 * eps_last * bvps_last))
    graham_val, sources_map["graham_fair_value"] = _resolve_field("graham_fair_value", graham_auto, provider_d, manual_d)

    # DCF Target lu automatiquement depuis le module DCF (Vault_manager)
    dcf_auto = _extract_dcf_target_from_vault(ticker)
    dcf_val, sources_map["dcf_target_price"] = _resolve_field("dcf_target_price", dcf_auto, provider_d, manual_d)

    # Consensus 12M, Multiples Target & ESG (Data Provider > Override Manuel)
    cons_val, sources_map["consensus_target_price"] = _resolve_field("consensus_target_price", np.nan, provider_d, manual_d)
    from valuation_models import load_valuation_state_db
    val_saved_obj = load_valuation_state_db(ticker)
    mult_auto = float(val_saved_obj["synthese_multiples_target"]) if (val_saved_obj and val_saved_obj.get("synthese_multiples_target")) else np.nan
    mult_val, sources_map["multiples_target_price"] = _resolve_field("multiples_target_price", mult_auto, provider_d, manual_d)
    esg_val, sources_map["esg_score_10"] = _resolve_field("esg_score_10", np.nan, provider_d, manual_d)
    esg_y1, _ = _resolve_field("esg_y1_rating", np.nan, provider_d, manual_d)
    esg_y2, _ = _resolve_field("esg_y2_rating", np.nan, provider_d, manual_d)

    # Tableaux Historiques Multi-Horizons (1Y à 25Y)
    horizons_y = [1, 2, 3, 4, 5, 10, 15, 20, 25]
    cagr_table = {}
    for label, ser in [("Revenue", rev), ("OPEX", opex), ("EBITDA", ebitda), ("EBIT", ebit),
                       ("Net Income", ni), ("EPS", eps), ("CAPEX", capex.abs()), ("FCF", fcf),
                       ("Total Debt", tot_debt), ("Net Debt", net_debt)]:
        cagr_table[label] = {f"{h}Y": _cagr(ser, h) for h in horizons_y}

    margins_table = {}
    for label, ser_m, num_s in [
        ("EBITDA Margin", ebitda_m_s, ebitda),
        ("EBIT Margin", ebit_m_s, ebit),
        ("Net Income Margin", net_m_s, ni),
        ("FCF Margin", pd.Series(dtype=float), fcf),
    ]:
        margins_table[label] = {
            f"{h}Y": (_avg_series(ser_m, h) if not ser_m.empty else _avg_ratio(num_s, rev, h))
            for h in horizons_y
        }
    margins_table["Total Debt / EBITDA"] = {f"{h}Y": _avg_ratio(tot_debt, ebitda, h) for h in horizons_y}
    margins_table["Net Debt / FCF"] = {f"{h}Y": _avg_ratio(net_debt, fcf, h) for h in horizons_y}

    pe_tr = float(univ_row.get("pe_trailing") or np.nan)
    pe_fw = float(univ_row.get("pe_forward") or np.nan)
    g_1y = m["est_eps_g_1y"] if not np.isnan(m["est_eps_g_1y"]) else _cagr(eps, 3)
    peg_spot = (pe_tr / (g_1y * 100.0)) if (not np.isnan(pe_tr) and not np.isnan(g_1y) and g_1y > 0.005) else np.nan
    peg_n1 = (pe_fw / (g_1y * 100.0)) if (not np.isnan(pe_fw) and not np.isnan(g_1y) and g_1y > 0.005) else np.nan

    header_info = {
        "ticker": ticker,
        "name": univ_row.get("name") or ticker,
        "gics_l1": univ_row.get("gics_l1") or "NC",
        "gics_l2": univ_row.get("gics_l2") or "NC",
        "gics_l3": univ_row.get("gics_l3") or "NC",
        "mcap": univ_row.get("market_cap"),
        "last_price": last_px,
        "recommendation": manual_d.get("recommendation") or "Neutral",
        "consensus_target": cons_val,
        "dcf_target": dcf_val,
        "multiples_target": mult_val,
        "graham_fair_value": graham_val,
        "dividend_yield": m["dividend_yield"],
        "esg_score_10": esg_val,
        "esg_y1_rating": esg_y1,
        "esg_y2_rating": esg_y2,
        "peg_ratio": peg_spot,
        "peg_n1": peg_n1,
        "pe_trailing": pe_tr,
        "pe_forward": pe_fw,
        "ev_ebitda": univ_row.get("ev_ebitda"),
        "ev_ebit": univ_row.get("ev_ebit"),
        "ev_fcf": univ_row.get("ev_fcf"),
        "ev_revenue": univ_row.get("ev_revenue"),
        "sources_map": sources_map,
    }

    return {
        "metrics": m,
        "header": header_info,
        "cagr_table": cagr_table,
        "margins_table": margins_table,
    }

def compute_quant_scores_for_company(target_ticker: str, peer_tickers: list, all_extracted: dict) -> dict:
    t_obj = all_extracted[target_ticker]
    t_m = t_obj["metrics"]
    peers_valid = [p for p in peer_tickers if p in all_extracted and p != target_ticker]

    def _peer_stats(key: str):
        vals = [all_extracted[p]["metrics"].get(key, np.nan) for p in peers_valid]
        vals = [float(v) for v in vals if v is not None and not np.isnan(v)]
        if not vals:
            return np.nan, np.nan, np.nan, np.nan, np.nan
        mean_v = float(np.mean(vals))
        med_v = float(np.median(vals))
        max_v = float(np.max(vals))
        min_v = float(np.min(vals))
        return mean_v, med_v, max(mean_v, med_v), max_v, min_v

    # 1. NOTATION QUALITY (/10 à 2 décimales)
    q_rows, q_pts_earned, q_pts_obtainable = [], 0.0, 0.0
    for label, key, weight, mode in QUALITY_CRITERIA:
        val = t_m.get(key, np.nan)
        mean_v, med_v, _, max_v, min_v = _peer_stats(key)
        is_nc = (val is None or np.isnan(val)) or (mode != "binary_pos" and np.isnan(mean_v))
        if is_nc:
            pts, rule_txt = np.nan, "NC (Exclu du dénominateur)"
        else:
            q_pts_obtainable += weight
            if mode == "binary_pos":
                pts = weight if val > 0 else 0.0
                rule_txt = "Profitable (>0)" if pts > 0 else "Déficitaire (<=0)"
            elif mode == "higher":
                if val >= max_v or val >= mean_v * 1.25:
                    pts, rule_txt = weight, "Max Peers ou >= 1.25x Moy."
                elif val > mean_v:
                    pts, rule_txt = weight * 0.5, "> Moyenne Peers"
                else:
                    pts, rule_txt = 0.0, "<= Moyenne Peers"
            else:
                if val <= min_v or val <= mean_v * 0.75:
                    pts, rule_txt = weight, "Min Peers ou <= 0.75x Moy."
                elif val < mean_v:
                    pts, rule_txt = weight * 0.5, "< Moyenne Peers"
                else:
                    pts, rule_txt = 0.0, ">= Moyenne Peers"
            q_pts_earned += pts

        q_rows.append({
            "Critère Quality": label, "Pondération Max": weight, "Société": val,
            "Moyenne Peers": mean_v, "Médiane Peers": med_v,
            "Max Peers": max_v if mode != "lower" else min_v,
            "Points Obtenus": pts, "Qualification": rule_txt,
        })

    quality_score_10 = round((q_pts_earned / q_pts_obtainable) * 10.0, 2) if q_pts_obtainable > 0 else np.nan

    # 2. NOTATION ECONOMIC MOAT (/10 à 2 décimales)
    m_rows, m_pts_earned, m_pts_obtainable = [], 0.0, 0.0
    for label, key in MOAT_CRITERIA:
        val = t_m.get(key, np.nan)
        mean_v, med_v, ref_high, max_v, _ = _peer_stats(key)
        all_group_vals = [v for v in ([val] + [all_extracted[p]["metrics"].get(key, np.nan) for p in peers_valid]) if v is not None and not np.isnan(v)]
        group_max = float(np.max(all_group_vals)) if all_group_vals else np.nan

        if val is None or np.isnan(val) or np.isnan(ref_high):
            pts, moat_cat = np.nan, "NC"
        else:
            m_pts_obtainable += 4.0
            if not np.isnan(group_max) and np.isclose(val, group_max, rtol=1e-5) and val > ref_high * 1.25:
                pts, moat_cat = 4.0, "Formidable Moat"
            elif val > ref_high * 1.25:
                pts, moat_cat = 3.0, "Vigorous Moat"
            elif val > ref_high * 1.15:
                pts, moat_cat = 2.0, "Robust Moat"
            elif val >= ref_high:
                pts, moat_cat = 1.0, "Meager Moat"
            else:
                pts, moat_cat = 0.0, "Deficient Moat"
            m_pts_earned += pts

        m_rows.append({
            "Critère Opérationnel Moat": label, "Société": val,
            "Max(Médiane, Moyenne) Peers": ref_high, "Maximum Peers": max_v,
            "Qualification Moat": moat_cat, "Points (/4)": pts,
        })

    moat_score_10 = round((m_pts_earned / m_pts_obtainable) * 10.0, 2) if m_pts_obtainable > 0 else np.nan

    # 3. NOTE GLOBALE (/10) : 40% Moat + 40% Quality + 20% ESG (renormalisé 50/50 si ESG NC)
    esg_val = t_obj["header"].get("esg_score_10")
    has_esg = (esg_val is not None and not pd.isna(esg_val))
    esg_score_10 = round(float(esg_val), 2) if has_esg else np.nan
    components = []
    if not np.isnan(moat_score_10):
        components.append((0.40, moat_score_10))
    if not np.isnan(quality_score_10):
        components.append((0.40, quality_score_10))
    if has_esg:
        components.append((0.20, esg_score_10))
    global_score_10 = round(sum((w / sum(x[0] for x in components)) * s for w, s in components), 2) if components else np.nan

    # 4. Synthèse Page 1 (38 métriques)
    page1_keys = [
        ("Estimated +1FY sales growth", "est_sales_g_1y", "pct"),
        ("Estimated +3FY sales growth", "est_sales_g_3y", "pct"),
        ("Estimated +5FY sales growth", "est_sales_g_5y", "pct"),
        ("Estimated +5FY revenue growth CAGR", "est_rev_cagr_5y", "pct"),
        ("Estimated EPS growth +1FY", "est_eps_g_1y", "pct"),
        ("Estimated EPS growth +3FY", "est_eps_g_3y", "pct"),
        ("Estimated EPS growth +5FY", "est_eps_g_5y", "pct"),
        ("EPS +5FY growth CAGR", "est_eps_cagr_5y", "pct"),
        ("Revenue Growth 5Y", "rev_g_5y", "pct"),
        ("Revenue Growth 3Y", "rev_g_3y", "pct"),
        ("Revenue Growth T12M", "rev_g_1y", "pct"),
        ("Gross Margin Growth 5Y", "gm_g_5y", "pct"),
        ("FCF Growth 5Y", "fcf_g_5y", "pct"),
        ("FCF Growth 3Y", "fcf_g_3y", "pct"),
        ("FCF Growth 1Y", "fcf_g_1y", "pct"),
        ("Earnings Growth 5Y", "ni_g_5y", "pct"),
        ("Earnings Growth 3Y", "ni_g_3y", "pct"),
        ("Earnings Growth T12M", "ni_g_1y", "pct"),
        ("EBITDA Margin Last Y", "ebitda_margin_1y", "pct"),
        ("EBITDA Margin 3Y", "ebitda_margin_3y", "pct"),
        ("EBITDA Margin 5Y", "ebitda_margin_5y", "pct"),
        ("EBIT Margin Last Y", "ebit_margin_1y", "pct"),
        ("EBIT Margin 3Y", "ebit_margin_3y", "pct"),
        ("EBIT Margin 5Y", "ebit_margin_5y", "pct"),
        ("Net Income Margin Last Y", "net_margin_1y", "pct"),
        ("Net Income Margin 3Y", "net_margin_3y", "pct"),
        ("Net Income Margin 5Y", "net_margin_5y", "pct"),
        ("FCF Margin Last Y", "fcf_margin_1y", "pct"),
        ("FCF Margin 3Y", "fcf_margin_3y", "pct"),
        ("FCF Margin 5Y", "fcf_margin_5y", "pct"),
        ("Total Debt / EBITDA", "total_debt_ebitda", "mult"),
        ("Net Debt / FCF", "net_debt_fcf", "mult"),
        ("Dividend Growth 5Y", "div_growth_5y", "pct"),
        ("Dividend Growth 3Y", "div_growth_3y", "pct"),
        ("Dividend Growth 1Y", "div_growth_1y", "pct"),
        ("R&D / Sales", "rd_sales", "pct"),
        ("R&D Nominal", "rd_nominal", "num"),
        ("Book to Bill", "book_to_bill", "mult"),
    ]
    moat_qual_map = {r["Critère Opérationnel Moat"]: r["Qualification Moat"] for r in m_rows}
    p1_rows = []
    for lbl, k, fmt in page1_keys:
        v_s = t_m.get(k, np.nan)
        _, _, ref_h, max_v, _ = _peer_stats(k)
        p1_rows.append({
            "Indicateur": lbl, "Format": fmt, "Société": v_s,
            "Max(Médiane, Moyenne) Peers": ref_h, "Maximum Peers": max_v,
            "Qualification Moat": moat_qual_map.get(lbl, "—"),
        })

    horizons_cols = ["1Y", "2Y", "3Y", "4Y", "5Y", "10Y", "15Y", "20Y", "25Y"]
    peer_cagr_mean, peer_margins_mean = {}, {}
    for metric_lbl in t_obj["cagr_table"].keys():
        peer_cagr_mean[metric_lbl] = {
            h_col: (float(np.mean([all_extracted[p]["cagr_table"][metric_lbl][h_col] for p in peers_valid if not pd.isna(all_extracted[p]["cagr_table"][metric_lbl][h_col])]))
                    if any(not pd.isna(all_extracted[p]["cagr_table"][metric_lbl][h_col]) for p in peers_valid) else np.nan)
            for h_col in horizons_cols
        }
    for metric_lbl in t_obj["margins_table"].keys():
        peer_margins_mean[metric_lbl] = {
            h_col: (float(np.mean([all_extracted[p]["margins_table"][metric_lbl][h_col] for p in peers_valid if not pd.isna(all_extracted[p]["margins_table"][metric_lbl][h_col])]))
                    if any(not pd.isna(all_extracted[p]["margins_table"][metric_lbl][h_col]) for p in peers_valid) else np.nan)
            for h_col in horizons_cols
        }

    return {
        "ticker": target_ticker, "header": t_obj["header"], "peers": peers_valid,
        "quality_score": quality_score_10, "quality_pts_earned": q_pts_earned, "quality_pts_obtainable": q_pts_obtainable,
        "moat_score": moat_score_10, "moat_pts_earned": m_pts_earned, "moat_pts_obtainable": m_pts_obtainable,
        "esg_score": esg_score_10, "global_score": global_score_10,
        "weighting_label": "40% Moat / 40% Quality / 20% ESG" if has_esg else "50% Moat / 50% Quality (ESG NC - Cible 40/40/20)",
        "recommendation": t_obj["header"]["recommendation"],
        "quality_df": pd.DataFrame(q_rows), "moat_df": pd.DataFrame(m_rows), "page1_df": pd.DataFrame(p1_rows),
        "cagr_table": t_obj["cagr_table"], "peer_cagr_table": peer_cagr_mean,
        "margins_table": t_obj["margins_table"], "peer_margins_table": peer_margins_mean,
    }

def _fmt_pdf_val(v, kind: str = "pct") -> str:
    if v is None or pd.isna(v):
        return "NC"
    val = float(v)
    if kind == "pct":
        return f"{val * 100:.2f}%"
    if kind == "mult":
        return f"{val:.2f}x"
    if kind == "bin":
        return "Oui (>0)" if val > 0 else "Non (<=0)"
    if abs(val) >= 1e9:
        return f"{val / 1e9:,.2f} B"
    if abs(val) >= 1e6:
        return f"{val / 1e6:,.1f} M"
    return f"{val:,.2f}"

def export_scoring_to_excel(score_bundle: dict, peer_bundles: dict = None, global_dossier: dict = None) -> bytes:
    wb = openpyxl.Workbook()
    hdr_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    sub_fill = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    hdr_font = Font(color="FFFFFF", bold=True, size=10)
    bold_font = Font(bold=True)

    ws1 = wb.active
    ws1.title = "Synthèse & Page 1"
    h = score_bundle["header"]
    ws1.append(["FICHE SCORING QUANTITATIF", h["ticker"], h["name"], "GICS L1", h["gics_l1"], "GICS L2", h["gics_l2"], "GICS L3", h["gics_l3"]])
    for c in ws1[1]:
        c.fill = hdr_fill; c.font = hdr_font

    ws1.append(["Recommandation", "Note Globale (/10)", "Quality (/10)", "Points Quality", "Economic Moat (/10)", "Points Moat", "Note ESG (/10)", "Pondération"])
    ws1.append([
        score_bundle["recommendation"], score_bundle["global_score"], score_bundle["quality_score"],
        f"{score_bundle['quality_pts_earned']:.1f}/{score_bundle['quality_pts_obtainable']:.0f}",
        score_bundle["moat_score"], f"{score_bundle['moat_pts_earned']:.0f}/{score_bundle['moat_pts_obtainable']:.0f}",
        score_bundle["esg_score"] if pd.notna(score_bundle["esg_score"]) else "NC", score_bundle["weighting_label"],
    ])
    ws1.append(["Cours Actuel", "Consensus 12M", "DCF Target", "Multiples Target", "Graham Fair Value", "Dividend Yield", "PEG Ratio", "PEG N+1"])
    ws1.append([
        h.get("last_price"), h.get("consensus_target"), h.get("dcf_target"), h.get("multiples_target"),
        h.get("graham_fair_value"), h.get("dividend_yield"), h.get("peg_ratio"), h.get("peg_n1"),
    ])
    for r_idx in (2, 4):
        for c in ws1[r_idx]:
            c.fill = sub_fill; c.font = bold_font
    ws1.append([])

    ws1.append(["Indicateur (38 Critères)", "Société", "Max(Médiane, Moyenne) Peers", "Maximum Peers", "Qualification Moat"])
    for c in ws1[7]:
        c.fill = hdr_fill; c.font = hdr_font
    for _, r in score_bundle["page1_df"].iterrows():
        ws1.append([
            r["Indicateur"],
            None if pd.isna(r["Société"]) else float(r["Société"]),
            None if pd.isna(r["Max(Médiane, Moyenne) Peers"]) else float(r["Max(Médiane, Moyenne) Peers"]),
            None if pd.isna(r["Maximum Peers"]) else float(r["Maximum Peers"]),
            r["Qualification Moat"],
        ])

    ws_q = wb.create_sheet("Notation Quality")
    ws_q.append(["Critère Quality", "Pondération Max", "Société", "Moyenne Peers", "Médiane Peers", "Benchmark Max/Min Peers", "Points Obtenus", "Qualification"])
    for c in ws_q[1]:
        c.fill = hdr_fill; c.font = hdr_font
    for _, r in score_bundle["quality_df"].iterrows():
        ws_q.append([
            r["Critère Quality"], r["Pondération Max"],
            None if pd.isna(r["Société"]) else float(r["Société"]),
            None if pd.isna(r["Moyenne Peers"]) else float(r["Moyenne Peers"]),
            None if pd.isna(r["Médiane Peers"]) else float(r["Médiane Peers"]),
            None if pd.isna(r["Max Peers"]) else float(r["Max Peers"]),
            None if pd.isna(r["Points Obtenus"]) else float(r["Points Obtenus"]),
            r["Qualification"],
        ])

    ws_m = wb.create_sheet("Notation Economic Moat")
    ws_m.append(["Critère Opérationnel Moat", "Société", "Max(Médiane, Moyenne) Peers", "Maximum Peers", "Qualification Moat", "Points (/4)"])
    for c in ws_m[1]:
        c.fill = hdr_fill; c.font = hdr_font
    for _, r in score_bundle["moat_df"].iterrows():
        ws_m.append([
            r["Critère Opérationnel Moat"],
            None if pd.isna(r["Société"]) else float(r["Société"]),
            None if pd.isna(r["Max(Médiane, Moyenne) Peers"]) else float(r["Max(Médiane, Moyenne) Peers"]),
            None if pd.isna(r["Maximum Peers"]) else float(r["Maximum Peers"]),
            r["Qualification Moat"],
            None if pd.isna(r["Points (/4)"]) else float(r["Points (/4)"]),
        ])

    ws_h = wb.create_sheet("Historiques vs Peers")
    horizons = ["1Y", "2Y", "3Y", "4Y", "5Y", "10Y", "15Y", "20Y", "25Y"]
    ws_h.append(["Indicateur & Entité"] + horizons)
    for c in ws_h[1]:
        c.fill = hdr_fill; c.font = hdr_font
    for m_lbl, s_vals in score_bundle.get("cagr_table", {}).items():
        p_vals = score_bundle.get("peer_cagr_table", {}).get(m_lbl, {})
        ws_h.append([f"{m_lbl} CAGR — {h['ticker']}"] + [None if pd.isna(s_vals.get(x)) else float(s_vals[x]) for x in horizons])
        ws_h.append([f"{m_lbl} CAGR — Moyenne Peers"] + [None if pd.isna(p_vals.get(x)) else float(p_vals[x]) for x in horizons])
    for m_lbl, s_vals in score_bundle.get("margins_table", {}).items():
        p_vals = score_bundle.get("peer_margins_table", {}).get(m_lbl, {})
        ws_h.append([f"{m_lbl} — {h['ticker']}"] + [None if pd.isna(s_vals.get(x)) else float(s_vals[x]) for x in horizons])
        ws_h.append([f"{m_lbl} — Moyenne Peers"] + [None if pd.isna(p_vals.get(x)) else float(p_vals[x]) for x in horizons])

    if peer_bundles:
        ws_pg = wb.create_sheet("Peer Group Scoring")
        ws_pg.append(["Ticker", "Société", "Note Globale (/10)", "Quality (/10)", "Economic Moat (/10)", "ESG (/10)", "Recommandation", "P/E", "EV/EBITDA", "EV/FCF"])
        for c in ws_pg[1]:
            c.fill = hdr_fill; c.font = hdr_font
        for tk, b in peer_bundles.items():
            bh = b["header"]
            ws_pg.append([
                tk, bh["name"], b["global_score"], b["quality_score"], b["moat_score"],
                b["esg_score"] if pd.notna(b["esg_score"]) else "NC", b["recommendation"],
                bh.get("pe_trailing"), bh.get("ev_ebitda"), bh.get("ev_fcf"),
            ])

    if global_dossier:
        ws_ic = wb.create_sheet("Investment Case & DCF")
        ws_ic.append(["DOSSIER GLOBAL D'INVESTISSEMENT", h["ticker"], h["name"]])
        for c in ws_ic[1]:
            c.fill = hdr_fill; c.font = hdr_font
        ws_ic.append(["Version Fiche Valeur", global_dossier.get("version_tag", "Brouillon Actif")])
        ws_ic.append(["Cible DCF", global_dossier.get("dcf_target", h.get("dcf_target"))])
        ws_ic.append(["Cible Consensus 12M", global_dossier.get("consensus_target", h.get("consensus_target"))])
        ws_ic.append(["Thèse d'Investissement"])
        ws_ic.append([global_dossier.get("thesis_text", "")])

    for sheet in wb.worksheets:
        for col in sheet.columns:
            max_len = max((len(str(cell.value or "")) for cell in col), default=12)
            sheet.column_dimensions[col[0].column_letter].width = min(max_len + 4, 46)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

def export_scoring_to_pdf(score_bundle: dict, peer_bundles: dict = None, global_dossier: dict = None) -> bytes:
    """Rapport PDF exhaustif reproduisant l'intégralité des indicateurs et tableaux visibles à l'écran."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
    from reportlab.lib.styles import getSampleStyleSheet
    import re

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24)
    styles = getSampleStyleSheet()
    story = []
    h = score_bundle["header"]

    story.append(Paragraph(f"<b>FICHE SCORING QUANTITATIF — {h['ticker']} ({h['name']})</b>", styles["Title"]))
    story.append(Paragraph(f"Secteur : {h['gics_l1']} &gt; {h['gics_l2']} &gt; {h['gics_l3']} | Date : {datetime.now().strftime('%d/%m/%Y')}", styles["Normal"]))
    story.append(Spacer(1, 8))

    # Bloc 1 : Synthèse des Notes & Cibles de Valorisation (identique bandeau écran)
    kpi_rows = [
        ["Recommandation", "Note Globale (/10)", "Quality (/10)", "Economic Moat (/10)", "Note ESG (/10)", "Cours Actuel"],
        [
            str(score_bundle["recommendation"]),
            f"{score_bundle['global_score']:.2f}" if pd.notna(score_bundle["global_score"]) else "NC",
            f"{score_bundle['quality_score']:.2f} ({score_bundle['quality_pts_earned']:.1f}/{score_bundle['quality_pts_obtainable']:.0f})",
            f"{score_bundle['moat_score']:.2f} ({score_bundle['moat_pts_earned']:.0f}/{score_bundle['moat_pts_obtainable']:.0f})",
            f"{score_bundle['esg_score']:.2f}" if pd.notna(score_bundle["esg_score"]) else "NC",
            f"{h['last_price']:.2f}" if pd.notna(h.get("last_price")) else "N/A",
        ],
        ["Consensus 12M", "DCF Target", "Multiples Target", "Graham Fair Value", "PEG / PEG N+1", "Dividend Yield"],
        [
            f"{h['consensus_target']:.2f}" if pd.notna(h.get("consensus_target")) else "NC",
            f"{h['dcf_target']:.2f}" if pd.notna(h.get("dcf_target")) else "NC",
            f"{h['multiples_target']:.2f}" if pd.notna(h.get("multiples_target")) else "NC",
            f"{h['graham_fair_value']:.2f}" if pd.notna(h.get("graham_fair_value")) else "NC",
            f"{h['peg_ratio']:.2f}x / {h['peg_n1']:.2f}x" if (pd.notna(h.get("peg_ratio")) and pd.notna(h.get("peg_n1"))) else (f"{h['peg_ratio']:.2f}x" if pd.notna(h.get("peg_ratio")) else "NC"),
            f"{h['dividend_yield']*100:.2f}%" if pd.notna(h.get("dividend_yield")) else "NC",
        ],
    ]
    t_kpi = Table(kpi_rows, colWidths=[88, 88, 95, 95, 88, 88])
    t_kpi.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("BACKGROUND", (0, 2), (-1, 2), colors.HexColor("#2F5597")),
        ("TEXTCOLOR", (0, 2), (-1, 2), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (0, 2), (-1, 2), "Helvetica-Bold"),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("FONTSIZE", (0, 0), (-1, -1), 7.8),
    ]))
    story.append(t_kpi)
    story.append(Paragraph(f"<i>Pondération Note Globale : {score_bundle['weighting_label']} | Peers retenus : {', '.join(score_bundle.get('peers', []))}</i>", styles["Normal"]))
    story.append(Spacer(1, 10))

    # Bloc 2 : Synthèse Page 1 (38 critères formatés en % / x)
    story.append(Paragraph("<b>1. Synthèse Comparative Page 1 (38 Indicateurs vs Peers)</b>", styles["Heading2"]))
    p1_tbl = [["Indicateur", "Société", "Max(Med,Moy) Peers", "Max Peers", "Qualification Moat"]]
    for _, r in score_bundle["page1_df"].iterrows():
        fmt = r.get("Format", "pct")
        p1_tbl.append([
            r["Indicateur"],
            _fmt_pdf_val(r["Société"], fmt),
            _fmt_pdf_val(r["Max(Médiane, Moyenne) Peers"], fmt),
            _fmt_pdf_val(r["Maximum Peers"], fmt),
            r["Qualification Moat"],
        ])
    tp1 = Table(p1_tbl, colWidths=[175, 78, 95, 78, 116])
    tp1.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 7.0),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
    ]))
    story.append(tp1)
    story.append(PageBreak())

    # Bloc 3 : Détail Notation Quality (formaté en % / x)
    story.append(Paragraph(f"<b>2. Détail Notation Quality ({score_bundle['quality_score']:.2f} / 10 — {score_bundle['quality_pts_earned']:.1f}/{score_bundle['quality_pts_obtainable']:.0f} pts)</b>", styles["Heading2"]))
    q_tbl = [["Critère Quality", "Poids", "Société", "Moy. Peers", "Pts", "Qualification"]]
    for _, r in score_bundle["quality_df"].iterrows():
        c_name = r["Critère Quality"]
        kind = "mult" if c_name in ("Total Debt / EBITDA", "Net Debt / FCF") else ("bin" if c_name == "Is Profitable" else "pct")
        q_tbl.append([
            c_name, f"{r['Pondération Max']:.0f}",
            _fmt_pdf_val(r["Société"], kind),
            _fmt_pdf_val(r["Moyenne Peers"], kind),
            f"{r['Points Obtenus']:.2f}" if pd.notna(r["Points Obtenus"]) else "NC",
            r["Qualification"],
        ])
    tq = Table(q_tbl, colWidths=[140, 35, 68, 68, 42, 189])
    tq.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 7.2),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
    ]))
    story.append(tq)
    story.append(Spacer(1, 10))

    # Bloc 4 : Détail Notation Economic Moat (formaté en % / x)
    story.append(Paragraph(f"<b>3. Détail Notation Economic Moat ({score_bundle['moat_score']:.2f} / 10 — {score_bundle['moat_pts_earned']:.0f}/{score_bundle['moat_pts_obtainable']:.0f} pts)</b>", styles["Heading2"]))
    m_tbl = [["Critère Opérationnel Moat", "Société", "Max(Med,Moy) Peers", "Max Peers", "Qualification", "Pts (/4)"]]
    for _, r in score_bundle["moat_df"].iterrows():
        c_name = r["Critère Opérationnel Moat"]
        kind = "mult" if c_name == "Book to Bill" else ("num" if c_name in ("R&D Nominal Amount", "Sales / Employee") else "pct")
        m_tbl.append([
            c_name,
            _fmt_pdf_val(r["Société"], kind),
            _fmt_pdf_val(r["Max(Médiane, Moyenne) Peers"], kind),
            _fmt_pdf_val(r["Maximum Peers"], kind),
            r["Qualification Moat"],
            f"{r['Points (/4)']:.0f}" if pd.notna(r["Points (/4)"]) else "NC",
        ])
    tm = Table(m_tbl, colWidths=[155, 68, 88, 68, 113, 50])
    tm.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 7.2),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
    ]))
    story.append(tm)
    story.append(PageBreak())

    # Bloc 5 : Historiques CAGR & Marges vs Moyenne Peer Group (lignes dédoublées)
    story.append(Paragraph("<b>4. Historiques CAGR &amp; Marges — Société vs Moyenne Peer Group</b>", styles["Heading2"]))
    h_cols = ["1Y", "2Y", "3Y", "5Y", "10Y", "15Y"]
    hist_tbl = [["Indicateur & Entité"] + h_cols]
    for m_lbl, s_vals in score_bundle.get("cagr_table", {}).items():
        p_vals = score_bundle.get("peer_cagr_table", {}).get(m_lbl, {})
        hist_tbl.append([f"{m_lbl} CAGR — {h['ticker']}"] + [_fmt_pdf_val(s_vals.get(x), "pct") for x in h_cols])
        hist_tbl.append([f"{m_lbl} CAGR — Moy. Peers"] + [_fmt_pdf_val(p_vals.get(x), "pct") for x in h_cols])
    for m_lbl, s_vals in score_bundle.get("margins_table", {}).items():
        p_vals = score_bundle.get("peer_margins_table", {}).get(m_lbl, {})
        k_fmt = "mult" if m_lbl in ("Total Debt / EBITDA", "Net Debt / FCF") else "pct"
        hist_tbl.append([f"{m_lbl} — {h['ticker']}"] + [_fmt_pdf_val(s_vals.get(x), k_fmt) for x in h_cols])
        hist_tbl.append([f"{m_lbl} — Moy. Peers"] + [_fmt_pdf_val(p_vals.get(x), k_fmt) for x in h_cols])
    thist = Table(hist_tbl, colWidths=[182] + [60] * len(h_cols))
    thist.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 6.8),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
    ]))
    story.append(thist)

    # Bloc 6 : Synthèse Comparative du Peer Group
    if peer_bundles:
        story.append(Spacer(1, 12))
        story.append(Paragraph("<b>5. Synthèse Comparative du Peer Group</b>", styles["Heading2"]))
        pg_tbl = [["Ticker", "Société", "Global (/10)", "Quality (/10)", "Moat (/10)", "Reco", "P/E", "EV/EBITDA"]]
        for tk, b in peer_bundles.items():
            bh = b["header"]
            pg_tbl.append([
                tk, bh["name"][:22],
                f"{b['global_score']:.2f}" if pd.notna(b["global_score"]) else "NC",
                f"{b['quality_score']:.2f}" if pd.notna(b["quality_score"]) else "NC",
                f"{b['moat_score']:.2f}" if pd.notna(b["moat_score"]) else "NC",
                str(b["recommendation"]),
                f"{bh['pe_trailing']:.1f}x" if pd.notna(bh.get("pe_trailing")) else "NC",
                f"{bh['ev_ebitda']:.1f}x" if pd.notna(bh.get("ev_ebitda")) else "NC",
            ])
        tpg = Table(pg_tbl, colWidths=[52, 138, 60, 62, 58, 62, 52, 58])
        tpg.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 7.5),
            ("GRID", (0, 0), (-1, -1), 0.3, colors.lightgrey),
        ]))
        story.append(tpg)

    if global_dossier:
        story.append(PageBreak())
        story.append(Paragraph(f"<b>6. Fiche Valeur, Investment Case &amp; Valorisation DCF — {h['ticker']}</b>", styles["Heading2"]))
        story.append(Paragraph(f"Version : {global_dossier.get('version_tag', 'Brouillon')} | Cible DCF : {global_dossier.get('dcf_target', 'N/A')}", styles["Normal"]))
        story.append(Spacer(1, 8))
        raw_html = str(global_dossier.get("thesis_text", ""))
        clean_txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw_html)).strip()
        if clean_txt:
            story.append(Paragraph(clean_txt[:8000], styles["Normal"]))

    doc.build(story)
    return buf.getvalue()
