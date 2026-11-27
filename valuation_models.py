import json
from datetime import datetime
import numpy as np
import pandas as pd
import duckdb

QUANT_DB_PATH = "/workspaces/Fundamental-Data/quant_scoring.duckdb"
FUND_DB_PATH = "/workspaces/Fundamental-Data/app_read.duckdb"

def init_valuation_db():
    con = duckdb.connect(QUANT_DB_PATH)
    con.execute("""
        CREATE TABLE IF NOT EXISTS valuation_saved_models (
            ticker VARCHAR PRIMARY KEY,
            val_json VARCHAR,
            multiples_target DOUBLE,
            updated_at TIMESTAMP
        )
    """)
    con.close()

def save_valuation_state_db(ticker: str, payload: dict):
    init_valuation_db()
    mt = payload.get("synthese_multiples_target")
    mt_clean = float(mt) if (mt is not None and not pd.isna(mt) and float(mt) > 0) else None
    con = duckdb.connect(QUANT_DB_PATH)
    con.execute("""
        INSERT INTO valuation_saved_models (ticker, val_json, multiples_target, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (ticker) DO UPDATE SET
            val_json = excluded.val_json,
            multiples_target = excluded.multiples_target,
            updated_at = excluded.updated_at
    """, [ticker, json.dumps(payload, default=str), mt_clean, datetime.utcnow()])
    con.close()

def load_valuation_state_db(ticker: str) -> dict:
    init_valuation_db()
    con = duckdb.connect(QUANT_DB_PATH, read_only=True)
    row = con.execute("SELECT val_json FROM valuation_saved_models WHERE ticker = ?", [ticker]).fetchone()
    con.close()
    if row and row[0]:
        try:
            return json.loads(row[0])
        except Exception:
            return {}
    return {}

def _get_latest_price_and_series(con_f, ticker: str):
    df_p = con_f.execute("""
        SELECT date, COALESCE(adj_close, close_raw) AS px
        FROM market_prices_history
        WHERE ticker = ?
        ORDER BY date ASC
    """, [ticker]).df()
    if df_p.empty:
        return np.nan, pd.DataFrame()
    df_p["date"] = pd.to_datetime(df_p["date"])
    return float(df_p["px"].iloc[-1]), df_p

def extract_valuation_inputs_for_ticker(ticker: str, df_10k: pd.DataFrame, df_10q: pd.DataFrame) -> dict:
    """Extrait les agrégats TTM/FY, multiples spot et multiples historiques moyens du titre."""
    from quant_scoring_engine import get_provider_data, get_manual_inputs, _safe_series, _cagr

    con_f = duckdb.connect(FUND_DB_PATH, read_only=True)
    last_px, df_px = _get_latest_price_and_series(con_f, ticker)
    div_row = con_f.execute("SELECT ttm_div FROM market_dividends_ttm WHERE ticker = ?", [ticker]).fetchone()
    ttm_div = float(div_row[0]) if (div_row and div_row[0] is not None) else np.nan
    con_f.close()

    prov = get_provider_data(ticker)
    man = get_manual_inputs(ticker)

    rev_s = _safe_series(df_10k, ["Revenue", "Total Revenue"])
    ebitda_s = _safe_series(df_10k, ["EBITDA"])
    ebit_s = _safe_series(df_10k, ["EBIT", "Operating Income"])
    ni_s = _safe_series(df_10k, ["Net Income"])
    eps_s = _safe_series(df_10k, ["EPS", "EPS Diluted", "EPS Basic"])
    cfo_s = _safe_series(df_10k, ["Cash flow from operations"])
    fcf_s = _safe_series(df_10k, ["Free Cash Flow"])
    shares_s = _safe_series(df_10k, ["Total Share Outstanding", "Diluted Shares"])
    nd_s = _safe_series(df_10k, ["Net Debt"])
    tbvps_s = _safe_series(df_10k, ["Tangible Book Value per Share"])
    eq_s = _safe_series(df_10k, ["Shareholders Equity"])
    gw_s = _safe_series(df_10k, ["Goodwill"])
    intang_s = _safe_series(df_10k, ["Intangible Assets"])
    da_s = _safe_series(df_10k, ["Depreciation & Amortization"])
    div_paid_s = _safe_series(df_10k, ["Dividends Paid"])

    rev_0 = float(rev_s.iloc[-1]) if not rev_s.empty else np.nan
    ebitda_0 = float(ebitda_s.iloc[-1]) if not ebitda_s.empty else np.nan
    ebit_0 = float(ebit_s.iloc[-1]) if not ebit_s.empty else np.nan
    ni_0 = float(ni_s.iloc[-1]) if not ni_s.empty else np.nan
    eps_0 = float(eps_s.iloc[-1]) if not eps_s.empty else np.nan
    cfo_0 = float(cfo_s.iloc[-1]) if not cfo_s.empty else np.nan
    fcf_0 = float(fcf_s.iloc[-1]) if not fcf_s.empty else np.nan
    shares_0 = float(shares_s.iloc[-1]) if not shares_s.empty else np.nan
    nd_0 = float(nd_s.iloc[-1]) if not nd_s.empty else 0.0

    # TBVPS auto (directement depuis 10-K ou (Equity - Goodwill - Intangibles) / Shares)
    if not tbvps_s.empty and tbvps_s.iloc[-1] > 0:
        tbvps_0 = float(tbvps_s.iloc[-1])
    elif not eq_s.empty and shares_0 > 0:
        gw_v = float(gw_s.iloc[-1]) if not gw_s.empty else 0.0
        in_v = float(intang_s.iloc[-1]) if not intang_s.empty else 0.0
        tbvps_0 = max(0.0, (float(eq_s.iloc[-1]) - gw_v - in_v) / shares_0)
    else:
        tbvps_0 = 0.0

    amort_total_0 = float(abs(da_s.iloc[-1])) if not da_s.empty else 0.0
    amort_ps_0 = (amort_total_0 / shares_0) if (shares_0 and shares_0 > 0) else 0.0

    # DPS & Payout ratio auto
    if (np.isnan(ttm_div) or ttm_div <= 0) and not div_paid_s.empty and shares_0 > 0:
        ttm_div = float(abs(div_paid_s.iloc[-1])) / shares_0
    payout_auto = (ttm_div / eps_0 * 100.0) if (not np.isnan(ttm_div) and eps_0 > 0) else 30.0
    payout_auto = float(np.clip(payout_auto, 0.0, 100.0))

    mcap_0 = last_px * shares_0 if (not np.isnan(last_px) and not np.isnan(shares_0) and shares_0 > 0) else np.nan
    ev_0 = mcap_0 + nd_0 if not np.isnan(mcap_0) else np.nan

    # Multiples Spot (Current)
    pe_spot = (last_px / eps_0) if (not np.isnan(last_px) and eps_0 > 0) else np.nan
    ps_spot = (mcap_0 / rev_0) if (not np.isnan(mcap_0) and rev_0 > 0) else np.nan
    ev_sales_spot = (ev_0 / rev_0) if (not np.isnan(ev_0) and rev_0 > 0) else np.nan
    ev_cf_spot = (ev_0 / cfo_0) if (not np.isnan(ev_0) and cfo_0 > 0) else np.nan
    ev_ebitda_spot = (ev_0 / ebitda_0) if (not np.isnan(ev_0) and ebitda_0 > 0) else np.nan
    ev_ebit_spot = (ev_0 / ebit_0) if (not np.isnan(ev_0) and ebit_0 > 0) else np.nan
    ev_fcf_spot = (ev_0 / fcf_0) if (not np.isnan(ev_0) and fcf_0 > 0) else np.nan

    # Croissances Forward (Provider > Manuel > CAGR historique 3Y/5Y)
    g_rev_1y = float(man.get("est_sales_g_1y") or prov.get("est_sales_g_1y") or _cagr(rev_s, 3) or 0.07)
    g_rev_3y = float(man.get("est_sales_g_3y") or prov.get("est_sales_g_3y") or _cagr(rev_s, 5) or g_rev_1y)
    g_eps_1y = float(man.get("est_eps_g_1y") or prov.get("est_eps_g_1y") or _cagr(eps_s, 3) or 0.08)
    g_eps_3y = float(man.get("est_eps_g_3y") or prov.get("est_eps_g_3y") or _cagr(eps_s, 5) or g_eps_1y)
    g_ebitda_1y = _cagr(ebitda_s, 3) if not np.isnan(_cagr(ebitda_s, 3)) else g_rev_1y
    g_ebit_1y = _cagr(ebit_s, 3) if not np.isnan(_cagr(ebit_s, 3)) else g_rev_1y
    g_fcf_1y = _cagr(fcf_s, 3) if not np.isnan(_cagr(fcf_s, 3)) else g_rev_1y

    # Multiples N+1 et N+2 implicites
    pe_n1 = (last_px / (eps_0 * (1.0 + g_eps_1y))) if (not np.isnan(last_px) and eps_0 > 0 and (1.0 + g_eps_1y) > 0) else np.nan
    ps_n1 = (mcap_0 / (rev_0 * (1.0 + g_rev_1y))) if (not np.isnan(mcap_0) and rev_0 > 0 and (1.0 + g_rev_1y) > 0) else np.nan
    ev_ebitda_n1 = (ev_0 / (ebitda_0 * (1.0 + g_ebitda_1y))) if (not np.isnan(ev_0) and ebitda_0 > 0 and (1.0 + g_ebitda_1y) > 0) else np.nan
    ev_ebitda_n2 = (ev_0 / (ebitda_0 * ((1.0 + g_ebitda_1y) ** 2))) if (not np.isnan(ev_0) and ebitda_0 > 0 and (1.0 + g_ebitda_1y) > 0) else np.nan

    # Multiples Historiques Moyens du titre sur les 5 dernières années fiscales disponibles
    hist_pe, hist_ps, hist_ev_ebitda, hist_ev_ebit, hist_ev_fcf = [], [], [], [], []
    if not df_px.empty and not df_10k.empty:
        for fy_col in list(df_10k.columns)[:5]:
            try:
                yr = int(str(fy_col)[:4])
                px_yr_df = df_px[df_px["date"].dt.year == yr]
                if px_yr_df.empty:
                    continue
                px_yr = float(px_yr_df["px"].mean())
                sh_y = float(shares_s.get(fy_col, shares_0))
                nd_y = float(nd_s.get(fy_col, nd_0))
                mc_y = px_yr * sh_y
                ev_y = mc_y + nd_y
                if fy_col in eps_s.index and eps_s[fy_col] > 0:
                    hist_pe.append(px_yr / float(eps_s[fy_col]))
                if fy_col in rev_s.index and rev_s[fy_col] > 0:
                    hist_ps.append(mc_y / float(rev_s[fy_col]))
                if fy_col in ebitda_s.index and ebitda_s[fy_col] > 0:
                    hist_ev_ebitda.append(ev_y / float(ebitda_s[fy_col]))
                if fy_col in ebit_s.index and ebit_s[fy_col] > 0:
                    hist_ev_ebit.append(ev_y / float(ebit_s[fy_col]))
                if fy_col in fcf_s.index and fcf_s[fy_col] > 0:
                    hist_ev_fcf.append(ev_y / float(fcf_s[fy_col]))
            except Exception:
                continue

    return {
        "ticker": ticker,
        "last_price": last_px,
        "shares": shares_0,
        "net_debt": nd_0,
        "mcap": mcap_0,
        "ev": ev_0,
        "rev_0": rev_0,
        "ebitda_0": ebitda_0,
        "ebit_0": ebit_0,
        "ni_0": ni_0,
        "eps_0": eps_0,
        "cfo_0": cfo_0,
        "fcf_0": fcf_0,
        "tbvps_0": tbvps_0,
        "amort_total_0": amort_total_0,
        "amort_ps_0": amort_ps_0,
        "ttm_div": ttm_div if not np.isnan(ttm_div) else 0.0,
        "payout_auto": payout_auto,
        "g_rev_1y": g_rev_1y,
        "g_rev_3y": g_rev_3y,
        "g_eps_1y": g_eps_1y,
        "g_eps_3y": g_eps_3y,
        "g_ebitda_1y": g_ebitda_1y,
        "g_ebit_1y": g_ebit_1y,
        "g_fcf_1y": g_fcf_1y,
        "multiples": {
            "PER": pe_spot,
            "PER N+1": pe_n1,
            "PSR": ps_spot,
            "PSR N+1": ps_n1,
            "EV/CF": ev_cf_spot,
            "EV/EBITDA": ev_ebitda_spot,
            "EV/EBITDA N+1": ev_ebitda_n1,
            "EV/EBITDA N+2": ev_ebitda_n2,
            "EV/EBIT": ev_ebit_spot,
            "EV/FCF": ev_fcf_spot,
            "EV/Sales": ev_sales_spot,
        },
        "hist_multiples": {
            "PER": float(np.mean(hist_pe)) if hist_pe else pe_spot,
            "PSR": float(np.mean(hist_ps)) if hist_ps else ps_spot,
            "EV/EBITDA": float(np.mean(hist_ev_ebitda)) if hist_ev_ebitda else ev_ebitda_spot,
            "EV/EBIT": float(np.mean(hist_ev_ebit)) if hist_ev_ebit else ev_ebit_spot,
            "EV/FCF": float(np.mean(hist_ev_fcf)) if hist_ev_fcf else ev_fcf_spot,
        },
    }

def compute_peer_multiples_sensitivity_grid(target_data: dict, peers_data_list: list, custom_multiplier: float = 1.0) -> dict:
    """
    Reproduit exactement la grille de sensibilité Multiples Peers (Capture 1) :
    Colonnes : PER | PER N+1 | PSR | PSR N+1 | EV/CF | EV/EBITDA | EV/EBITDA N+1 | EV/EBITDA N+2
    Lignes : Moyenne * 0.50 jusqu'à Moyenne * 2.00 par pas de 0.125.
    """
    cols = ["PER", "PER N+1", "PSR", "PSR N+1", "EV/CF", "EV/EBITDA", "EV/EBITDA N+1", "EV/EBITDA N+2"]
    factors = [0.50, 0.625, 0.75, 0.875, 1.00, 1.125, 1.25, 1.375, 1.50, 1.625, 1.75, 1.875, 2.00]

    # Moyenne des multiples du Peer Group
    peer_avg_mult = {}
    for c in cols:
        vals = [p["multiples"].get(c, np.nan) for p in peers_data_list]
        vals = [float(v) for v in vals if v is not None and not np.isnan(v) and 0 < float(v) < 250]
        peer_avg_mult[c] = float(np.mean(vals)) if vals else target_data["multiples"].get(c, np.nan)

    shares = target_data["shares"]
    nd = target_data["net_debt"]
    eps_0 = target_data["eps_0"]
    eps_1 = eps_0 * (1.0 + target_data["g_eps_1y"]) if not np.isnan(eps_0) else np.nan
    rev_0 = target_data["rev_0"]
    rev_1 = rev_0 * (1.0 + target_data["g_rev_1y"]) if not np.isnan(rev_0) else np.nan
    cfo_0 = target_data["cfo_0"]
    ebitda_0 = target_data["ebitda_0"]
    ebitda_1 = ebitda_0 * (1.0 + target_data["g_ebitda_1y"]) if not np.isnan(ebitda_0) else np.nan
    ebitda_2 = ebitda_0 * ((1.0 + target_data["g_ebitda_1y"]) ** 2) if not np.isnan(ebitda_0) else np.nan

    def _implied_px_for_factor(mult_dict: dict, f: float) -> dict:
        out = {}
        if shares <= 0 or np.isnan(shares):
            return {c: np.nan for c in cols}
        out["PER"] = (mult_dict["PER"] * f * eps_0) if (not np.isnan(mult_dict["PER"]) and eps_0 > 0) else np.nan
        out["PER N+1"] = (mult_dict["PER N+1"] * f * eps_1) if (not np.isnan(mult_dict["PER N+1"]) and eps_1 > 0) else np.nan
        out["PSR"] = ((mult_dict["PSR"] * f * rev_0) / shares) if (not np.isnan(mult_dict["PSR"]) and rev_0 > 0) else np.nan
        out["PSR N+1"] = ((mult_dict["PSR N+1"] * f * rev_1) / shares) if (not np.isnan(mult_dict["PSR N+1"]) and rev_1 > 0) else np.nan
        out["EV/CF"] = (((mult_dict["EV/CF"] * f * cfo_0) - nd) / shares) if (not np.isnan(mult_dict["EV/CF"]) and cfo_0 > 0) else np.nan
        out["EV/EBITDA"] = (((mult_dict["EV/EBITDA"] * f * ebitda_0) - nd) / shares) if (not np.isnan(mult_dict["EV/EBITDA"]) and ebitda_0 > 0) else np.nan
        out["EV/EBITDA N+1"] = (((mult_dict["EV/EBITDA N+1"] * f * ebitda_1) - nd) / shares) if (not np.isnan(mult_dict["EV/EBITDA N+1"]) and ebitda_1 > 0) else np.nan
        out["EV/EBITDA N+2"] = (((mult_dict["EV/EBITDA N+2"] * f * ebitda_2) - nd) / shares) if (not np.isnan(mult_dict["EV/EBITDA N+2"]) and ebitda_2 > 0) else np.nan
        return out

    rows = []
    # Ligne 1 : Multiples actuels de la société cible
    rows.append({"Scénario / Multiple": f"{target_data['ticker']} (Multiple Actuel)", **{c: target_data["multiples"].get(c, np.nan) for c in cols}})
    # Ligne 2 : Moyenne des multiples Peers
    rows.append({"Scénario / Multiple": "Multiple Moyen Peers (1.00x)", **{c: peer_avg_mult.get(c, np.nan) for c in cols}})

    for f in factors:
        lbl = "Moyenne (1.00x)" if np.isclose(f, 1.0) else f"Moyenne × {f:g}"
        px_map = _implied_px_for_factor(peer_avg_mult, f)
        rows.append({"Scénario / Multiple": lbl, **px_map})

    # Ligne exacte correspondant au Proxy Scoring / Multiplicateur retenu
    selected_px_map = _implied_px_for_factor(peer_avg_mult, custom_multiplier)
    valid_selected_prices = [v for v in selected_px_map.values() if v is not None and not np.isnan(v) and v > 0]
    moyenne_valo_peers = float(np.mean(valid_selected_prices)) if valid_selected_prices else np.nan

    return {
        "grid_df": pd.DataFrame(rows),
        "peer_avg_multiples": peer_avg_mult,
        "selected_prices_by_multiple": selected_px_map,
        "moyenne_valo_peers": moyenne_valo_peers,
    }

def compute_rim_and_ddm(
    eps_0: float,
    tbvps_0: float,
    amort_ps_0: float,
    cost_of_equity_pct: float,
    lt_growth_pct: float,
    eps_cagr_5y_pct: float,
    eps_cagr_5_10y_pct: float,
    payout_ratio_pct: float,
    rev_0: float = 0.0,
    rev_cagr_5_10y_pct: float = 2.0,
) -> dict:
    """
    Calcule le Residual Income Model (RIM / Price-to-Book) et le Dividend Discount Model (DDM)
    sur 10 ans + Valeur Terminale (Capture 3).
    """
    ke = cost_of_equity_pct / 100.0
    g_lt = lt_growth_pct / 100.0
    g1 = eps_cagr_5y_pct / 100.0
    g2 = eps_cagr_5_10y_pct / 100.0
    payout = payout_ratio_pct / 100.0
    g_rev2 = rev_cagr_5_10y_pct / 100.0

    if ke <= g_lt or eps_0 <= 0:
        return {"error": "Vérifiez que Cost of Equity > Long-Term Growth Rate et EPS > 0."}

    rim_rows = []
    ddm_rows = []

    curr_eps = float(eps_0)
    curr_tbvps = float(tbvps_0)
    curr_amort_ps = float(amort_ps_0)
    curr_rev = float(rev_0)

    sum_disc_ri = 0.0
    sum_disc_div = 0.0
    last_ri = 0.0
    last_div = 0.0

    for t in range(1, 11):
        g_t = g1 if t <= 5 else g2
        curr_eps = curr_eps * (1.0 + g_t)
        curr_amort_ps = curr_amort_ps * (1.0 + (g1 if t <= 5 else g_rev2))
        curr_rev = curr_rev * (1.0 + (g1 if t <= 5 else g_rev2))

        tangible_eps = curr_eps + curr_amort_ps
        div_t = curr_eps * payout
        retained_eps = max(0.0, tangible_eps - div_t)

        # Residual Income = Tangible EPS - Ke * TBVPS_{t-1}
        cost_charge = ke * curr_tbvps
        ri_t = tangible_eps - cost_charge
        disc_ri_t = ri_t / ((1.0 + ke) ** t)
        sum_disc_ri += disc_ri_t

        # Mise à jour TBVPS fin d'année
        curr_tbvps = curr_tbvps + retained_eps
        last_ri = ri_t

        # DDM
        disc_div_t = div_t / ((1.0 + ke) ** t)
        sum_disc_div += disc_div_t
        last_div = div_t

        rim_rows.append({
            "Année": f"N+{t}",
            "EPS": curr_eps,
            "Amort./Share": curr_amort_ps,
            "Tangible EPS": tangible_eps,
            "TBVPS (Fin)": curr_tbvps,
            "Ke × TBVPS": cost_charge,
            "Residual Income": ri_t,
            "Discounted RI": disc_ri_t,
        })

        ddm_rows.append({
            "Année": f"N+{t}",
            "EPS": curr_eps,
            "Growth (%)": g_t * 100.0,
            "Payout (%)": payout * 100.0,
            "Dividende / Action": div_t,
            "Dividende Actualisé": disc_div_t,
        })

    # Valeur Terminale RIM
    tv_ri_undisc = (last_ri * (1.0 + g_lt)) / (ke - g_lt)
    pv_tv_ri = tv_ri_undisc / ((1.0 + ke) ** 10)
    rim_share_value = float(tbvps_0) + sum_disc_ri + pv_tv_ri

    # Valeur Terminale DDM
    tv_div_undisc = (last_div * (1.0 + g_lt)) / (ke - g_lt)
    pv_tv_div = tv_div_undisc / ((1.0 + ke) ** 10)
    ddm_share_value = sum_disc_div + pv_tv_div

    return {
        "rim_df": pd.DataFrame(rim_rows),
        "tbvps_0": float(tbvps_0),
        "sum_disc_ri": sum_disc_ri,
        "pv_tv_ri": pv_tv_ri,
        "rim_share_value": rim_share_value,
        "ddm_df": pd.DataFrame(ddm_rows),
        "sum_disc_div": sum_disc_div,
        "pv_tv_div": pv_tv_div,
        "ddm_share_value": ddm_share_value,
    }
