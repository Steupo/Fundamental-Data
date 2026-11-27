import os
import time
from datetime import datetime, timedelta
import duckdb
import pandas as pd
import requests
import yfinance as yf

DEFAULT_FINNHUB_KEY = os.environ.get("FINNHUB_API_KEY") or "dbvhe81r01qgh2a5l080dbvhe81r01qgh2a5l08g"

# Table de correspondance déterministe vers la taxonomie GICS L1 / L2 / L3
GICS_MAPPING = {
    # --- Information Technology ---
    "semiconductors": ("Information Technology", "Semiconductors & Semiconductor Equipment", "Semiconductors & Semiconductor Equipment"),
    "semiconductor equipment": ("Information Technology", "Semiconductors & Semiconductor Equipment", "Semiconductors & Semiconductor Equipment"),
    "software": ("Information Technology", "Software & Services", "Software"),
    "application software": ("Information Technology", "Software & Services", "Software"),
    "infrastructure software": ("Information Technology", "Software & Services", "Software"),
    "it services": ("Information Technology", "Software & Services", "IT Services"),
    "technology": ("Information Technology", "Technology Hardware & Equipment", "Technology Hardware, Storage & Peripherals"),
    "technology hardware": ("Information Technology", "Technology Hardware & Equipment", "Technology Hardware, Storage & Peripherals"),
    "consumer electronics": ("Information Technology", "Technology Hardware & Equipment", "Technology Hardware, Storage & Peripherals"),
    "electronic equipment": ("Information Technology", "Technology Hardware & Equipment", "Electronic Equipment, Instruments & Components"),
    "communications equipment": ("Information Technology", "Technology Hardware & Equipment", "Communications Equipment"),

    # --- Health Care ---
    "biotechnology": ("Health Care", "Pharmaceuticals, Biotechnology & Life Sciences", "Biotechnology"),
    "pharmaceuticals": ("Health Care", "Pharmaceuticals, Biotechnology & Life Sciences", "Pharmaceuticals"),
    "drug manufacturers": ("Health Care", "Pharmaceuticals, Biotechnology & Life Sciences", "Pharmaceuticals"),
    "life sciences tools & services": ("Health Care", "Pharmaceuticals, Biotechnology & Life Sciences", "Life Sciences Tools & Services"),
    "diagnostics & research": ("Health Care", "Pharmaceuticals, Biotechnology & Life Sciences", "Life Sciences Tools & Services"),
    "health care": ("Health Care", "Health Care Equipment & Services", "Health Care Equipment & Supplies"),
    "medical devices": ("Health Care", "Health Care Equipment & Services", "Health Care Equipment & Supplies"),
    "medical instruments & supplies": ("Health Care", "Health Care Equipment & Services", "Health Care Equipment & Supplies"),
    "health care providers": ("Health Care", "Health Care Equipment & Services", "Health Care Providers & Services"),
    "healthcare plans": ("Health Care", "Health Care Equipment & Services", "Health Care Providers & Services"),

    # --- Financials ---
    "banking": ("Financials", "Banks", "Banks"),
    "banks": ("Financials", "Banks", "Banks"),
    "financial services": ("Financials", "Financial Services", "Financial Services"),
    "capital markets": ("Financials", "Financial Services", "Capital Markets"),
    "asset management": ("Financials", "Financial Services", "Capital Markets"),
    "credit services": ("Financials", "Financial Services", "Consumer Finance"),
    "insurance": ("Financials", "Insurance", "Insurance"),

    # --- Industrials ---
    "aerospace & defense": ("Industrials", "Capital Goods", "Aerospace & Defense"),
    "building": ("Industrials", "Capital Goods", "Building Products"),
    "building products & equipment": ("Industrials", "Capital Goods", "Building Products"),
    "construction": ("Industrials", "Capital Goods", "Construction & Engineering"),
    "engineering & construction": ("Industrials", "Capital Goods", "Construction & Engineering"),
    "electrical equipment": ("Industrials", "Capital Goods", "Electrical Equipment"),
    "industrial conglomerates": ("Industrials", "Capital Goods", "Industrial Conglomerates"),
    "machinery": ("Industrials", "Capital Goods", "Machinery"),
    "specialty industrial machinery": ("Industrials", "Capital Goods", "Machinery"),
    "trading companies & distributors": ("Industrials", "Capital Goods", "Trading Companies & Distributors"),
    "commercial services & supplies": ("Industrials", "Commercial & Professional Services", "Commercial Services & Supplies"),
    "professional services": ("Industrials", "Commercial & Professional Services", "Professional Services"),
    "airlines": ("Industrials", "Transportation", "Passenger Airlines"),
    "air freight & logistics": ("Industrials", "Transportation", "Air Freight & Logistics"),
    "railroads": ("Industrials", "Transportation", "Ground Transportation"),
    "transportation": ("Industrials", "Transportation", "Ground Transportation"),
    "marine": ("Industrials", "Transportation", "Marine Transportation"),

    # --- Consumer Discretionary ---
    "automobiles": ("Consumer Discretionary", "Automobiles & Components", "Automobiles"),
    "auto manufacturers": ("Consumer Discretionary", "Automobiles & Components", "Automobiles"),
    "auto components": ("Consumer Discretionary", "Automobiles & Components", "Auto Components"),
    "auto parts": ("Consumer Discretionary", "Automobiles & Components", "Auto Components"),
    "consumer products": ("Consumer Discretionary", "Consumer Durables & Apparel", "Household Durables"),
    "textiles, apparel & luxury goods": ("Consumer Discretionary", "Consumer Durables & Apparel", "Textiles, Apparel & Luxury Goods"),
    "luxury goods": ("Consumer Discretionary", "Consumer Durables & Apparel", "Textiles, Apparel & Luxury Goods"),
    "apparel retail": ("Consumer Discretionary", "Consumer Discretionary Distribution & Retail", "Specialty Retail"),
    "hotels, restaurants & leisure": ("Consumer Discretionary", "Consumer Services", "Hotels, Restaurants & Leisure"),
    "restaurants": ("Consumer Discretionary", "Consumer Services", "Hotels, Restaurants & Leisure"),
    "leisure": ("Consumer Discretionary", "Consumer Services", "Leisure Products"),
    "retail": ("Consumer Discretionary", "Consumer Discretionary Distribution & Retail", "Broadline Retail"),
    "internet retail": ("Consumer Discretionary", "Consumer Discretionary Distribution & Retail", "Broadline Retail"),
    "specialty retail": ("Consumer Discretionary", "Consumer Discretionary Distribution & Retail", "Specialty Retail"),
    "home improvement retail": ("Consumer Discretionary", "Consumer Discretionary Distribution & Retail", "Specialty Retail"),

    # --- Consumer Staples ---
    "beverages": ("Consumer Staples", "Food, Beverage & Tobacco", "Beverages"),
    "food products": ("Consumer Staples", "Food, Beverage & Tobacco", "Food Products"),
    "packaged foods": ("Consumer Staples", "Food, Beverage & Tobacco", "Food Products"),
    "tobacco": ("Consumer Staples", "Food, Beverage & Tobacco", "Tobacco"),
    "household products": ("Consumer Staples", "Household & Personal Products", "Household Products"),
    "personal care products": ("Consumer Staples", "Household & Personal Products", "Personal Care Products"),
    "consumer staples distribution": ("Consumer Staples", "Consumer Staples Distribution & Retail", "Consumer Staples Distribution & Retail"),
    "discount stores": ("Consumer Staples", "Consumer Staples Distribution & Retail", "Consumer Staples Distribution & Retail"),

    # --- Energy ---
    "energy": ("Energy", "Energy", "Oil, Gas & Consumable Fuels"),
    "oil & gas": ("Energy", "Energy", "Oil, Gas & Consumable Fuels"),
    "oil & gas integrated": ("Energy", "Energy", "Oil, Gas & Consumable Fuels"),
    "oil & gas e&p": ("Energy", "Energy", "Oil, Gas & Consumable Fuels"),
    "oil & gas equipment & services": ("Energy", "Energy", "Energy Equipment & Services"),

    # --- Materials ---
    "chemicals": ("Materials", "Materials", "Chemicals"),
    "specialty chemicals": ("Materials", "Materials", "Chemicals"),
    "construction materials": ("Materials", "Materials", "Construction Materials"),
    "containers & packaging": ("Materials", "Materials", "Containers & Packaging"),
    "metals & mining": ("Materials", "Materials", "Metals & Mining"),
    "gold": ("Materials", "Materials", "Metals & Mining"),
    "steel": ("Materials", "Materials", "Metals & Mining"),
    "paper & forest products": ("Materials", "Materials", "Paper & Forest Products"),

    # --- Communication Services ---
    "telecommunication": ("Communication Services", "Telecommunication Services", "Diversified Telecommunication Services"),
    "telecom services": ("Communication Services", "Telecommunication Services", "Diversified Telecommunication Services"),
    "wireless telecommunication": ("Communication Services", "Telecommunication Services", "Wireless Telecommunication Services"),
    "media": ("Communication Services", "Media & Entertainment", "Media"),
    "entertainment": ("Communication Services", "Media & Entertainment", "Entertainment"),
    "interactive media & services": ("Communication Services", "Media & Entertainment", "Interactive Media & Services"),
    "internet content & information": ("Communication Services", "Media & Entertainment", "Interactive Media & Services"),

    # --- Utilities ---
    "utilities": ("Utilities", "Utilities", "Electric Utilities"),
    "utilities - regulated electric": ("Utilities", "Utilities", "Electric Utilities"),
    "utilities - renewable": ("Utilities", "Utilities", "Independent Power and Renewable Electricity Producers"),
    "utilities - regulated gas": ("Utilities", "Utilities", "Gas Utilities"),
    "utilities - regulated water": ("Utilities", "Utilities", "Water Utilities"),

    # --- Real Estate ---
    "real estate": ("Real Estate", "Real Estate Management & Development", "Real Estate Management & Development"),
    "reit": ("Real Estate", "Equity Real Estate Investment Trusts (REITs)", "Specialized REITs"),
}

YF_SECTOR_TO_GICS_L1 = {
    "Technology": "Information Technology",
    "Healthcare": "Health Care",
    "Financial Services": "Financials",
    "Industrials": "Industrials",
    "Consumer Cyclical": "Consumer Discretionary",
    "Consumer Defensive": "Consumer Staples",
    "Energy": "Energy",
    "Basic Materials": "Materials",
    "Communication Services": "Communication Services",
    "Utilities": "Utilities",
    "Real Estate": "Real Estate",
}


def map_to_gics(raw_industry: str, raw_sector: str = "") -> tuple[str, str, str]:
    ind_clean = (raw_industry or "").strip().lower()
    sec_clean = (raw_sector or "").strip()

    if ind_clean in GICS_MAPPING:
        return GICS_MAPPING[ind_clean]

    for key, val in GICS_MAPPING.items():
        if key in ind_clean or (ind_clean and ind_clean in key):
            return val

    gics_l1 = YF_SECTOR_TO_GICS_L1.get(sec_clean, sec_clean or "Unclassified")
    gics_l2 = raw_industry.strip() if raw_industry else gics_l1
    gics_l3 = raw_industry.strip() if raw_industry else gics_l2
    return gics_l1, gics_l2, gics_l3


def init_universe_metadata_table(db_path: str = "fundamental_universe.duckdb"):
    con = duckdb.connect(db_path)
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS universe_metadata (
            ticker VARCHAR PRIMARY KEY,
            name VARCHAR,
            country VARCHAR,
            currency VARCHAR,
            exchange VARCHAR,
            raw_sector VARCHAR,
            raw_industry VARCHAR,
            gics_l1 VARCHAR,
            gics_l2 VARCHAR,
            gics_l3 VARCHAR,
            shares_outstanding DOUBLE,
            market_cap_local DOUBLE,
            source VARCHAR,
            updated_at TIMESTAMP
        )
        """
    )
    con.close()


def _is_us_ticker(ticker: str) -> bool:
    t = ticker.strip().upper()
    if t.startswith("^") or "=" in t or t.startswith("CASH_"):
        return False
    # Les tickers non-US sur Yahoo portent un suffixe après un point (.PA, .DE, .AS, .L, .SW, etc.)
    # Exception : classes d'actions US comme BRK.B ou BF.B
    if "." in t:
        suffix = t.split(".")[-1]
        if suffix in {"A", "B", "C"} and len(t.split(".")[0]) <= 4:
            return True
        return False
    return True


def _fetch_finnhub_profile(ticker: str, api_key: str) -> dict | None:
    try:
        r = requests.get(
            "https://finnhub.io/api/v1/stock/profile2",
            params={"symbol": ticker, "token": api_key},
            timeout=8,
        )
        if r.status_code != 200:
            return None
        data = r.json()
        if not data or not data.get("name"):
            return None
        raw_ind = str(data.get("finnhubIndustry") or "")
        g1, g2, g3 = map_to_gics(raw_ind, "")
        shares_m = float(data.get("shareOutstanding") or 0.0)
        mcap_m = float(data.get("marketCapitalization") or 0.0)
        return {
            "ticker": ticker,
            "name": str(data.get("name") or ticker),
            "country": str(data.get("country") or "US"),
            "currency": str(data.get("currency") or "USD"),
            "exchange": str(data.get("exchange") or ""),
            "raw_sector": raw_ind,
            "raw_industry": raw_ind,
            "gics_l1": g1,
            "gics_l2": g2,
            "gics_l3": g3,
            "shares_outstanding": shares_m * 1_000_000.0 if shares_m > 0 else None,
            "market_cap_local": mcap_m * 1_000_000.0 if mcap_m > 0 else None,
            "source": "finnhub",
        }
    except Exception:
        return None


def _fetch_yfinance_profile(ticker: str) -> dict | None:
    try:
        info = yf.Ticker(ticker).info or {}
        name = info.get("longName") or info.get("shortName")
        if not name and not info.get("sector") and not info.get("marketCap"):
            return None
        raw_sec = str(info.get("sector") or "")
        raw_ind = str(info.get("industry") or raw_sec)
        g1, g2, g3 = map_to_gics(raw_ind, raw_sec)
        shares = info.get("sharesOutstanding") or info.get("impliedSharesOutstanding")
        mcap = info.get("marketCap")
        return {
            "ticker": ticker,
            "name": str(name or ticker),
            "country": str(info.get("country") or ""),
            "currency": str(info.get("currency") or "USD"),
            "exchange": str(info.get("exchange") or ""),
            "raw_sector": raw_sec,
            "raw_industry": raw_ind,
            "gics_l1": g1,
            "gics_l2": g2,
            "gics_l3": g3,
            "shares_outstanding": float(shares) if shares else None,
            "market_cap_local": float(mcap) if mcap else None,
            "source": "yfinance",
        }
    except Exception:
        return None


def sync_universe_metadata(
    tickers: list,
    db_path: str = "fundamental_universe.duckdb",
    max_age_days: int = 90,
    finnhub_api_key: str = DEFAULT_FINNHUB_KEY,
    verbose: bool = True,
) -> pd.DataFrame:
    """
    Synchronise de manière incrémentale (cache 90 jours) les secteurs GICS L1/L2/L3,
    pays, devise et shares_outstanding pour une liste de 200-300 tickers US + Europe.
    """
    init_universe_metadata_table(db_path)
    clean_tkrs = sorted({str(t).strip() for t in tickers if t and str(t).strip() and not str(t).upper().startswith("CASH_")})
    if not clean_tkrs:
        return pd.DataFrame()

    con = duckdb.connect(db_path)
    cutoff = datetime.utcnow() - timedelta(days=max_age_days)
    existing = dict(
        con.execute(
            "SELECT ticker, updated_at FROM universe_metadata WHERE updated_at >= ?",
            [cutoff],
        ).fetchall()
    )

    to_fetch = [t for t in clean_tkrs if t not in existing]
    if verbose:
        print(f"📊 Univers: {len(clean_tkrs)} titres | En cache (<{max_age_days}j): {len(clean_tkrs) - len(to_fetch)} | À récupérer: {len(to_fetch)}")

    now_ts = datetime.utcnow()
    for idx, tkr in enumerate(to_fetch, 1):
        rec = None
        if _is_us_ticker(tkr) and finnhub_api_key:
            rec = _fetch_finnhub_profile(tkr, finnhub_api_key)
            time.sleep(0.35)  # Plafond Finnhub: 60 req/min -> cadence ~2.8 req/s

        if rec is None:
            rec = _fetch_yfinance_profile(tkr)
            time.sleep(0.85)  # Protection anti-rate-limit Yahoo Finance

        if rec:
            con.execute(
                """
                INSERT OR REPLACE INTO universe_metadata (
                    ticker, name, country, currency, exchange,
                    raw_sector, raw_industry, gics_l1, gics_l2, gics_l3,
                    shares_outstanding, market_cap_local, source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    rec["ticker"], rec["name"], rec["country"], rec["currency"], rec["exchange"],
                    rec["raw_sector"], rec["raw_industry"], rec["gics_l1"], rec["gics_l2"], rec["gics_l3"],
                    rec["shares_outstanding"], rec["market_cap_local"], rec["source"], now_ts,
                ],
            )
            if verbose:
                mcap_b = (rec["market_cap_local"] / 1e9) if rec["market_cap_local"] else 0.0
                print(f"  [{idx}/{len(to_fetch)}] {tkr:<10} -> {rec['gics_l1']} > {rec['gics_l3']} | MCap: {mcap_b:,.1f}B ({rec['source']})")
        else:
            if verbose:
                print(f"  [{idx}/{len(to_fetch)}] {tkr:<10} -> ⚠️ Profil indisponible")

    placeholders = ",".join(["?"] * len(clean_tkrs))
    df_res = con.execute(
        f"SELECT * FROM universe_metadata WHERE ticker IN ({placeholders}) ORDER BY ticker",
        clean_tkrs,
    ).df()
    con.close()
    return df_res


def get_historical_market_cap(
    tickers: list,
    meta_db_path: str = "fundamental_universe.duckdb",
    prices_db_path: str = "market_risk.duckdb",
) -> pd.DataFrame:
    """
    Calcule la série temporelle quotidienne de Market Cap (Prix clôture * shares_outstanding)
    sans aucun appel API supplémentaire.
    """
    clean_tkrs = sorted({str(t).strip() for t in tickers if t and str(t).strip()})
    if not clean_tkrs:
        return pd.DataFrame()

    con_m = duckdb.connect(meta_db_path, read_only=True)
    placeholders = ",".join(["?"] * len(clean_tkrs))
    shares_map = dict(
        con_m.execute(
            f"SELECT ticker, shares_outstanding FROM universe_metadata WHERE ticker IN ({placeholders}) AND shares_outstanding > 0",
            clean_tkrs,
        ).fetchall()
    )
    con_m.close()

    if not shares_map:
        return pd.DataFrame()

    valid_tkrs = list(shares_map.keys())
    ph_v = ",".join(["?"] * len(valid_tkrs))
    con_p = duckdb.connect(prices_db_path, read_only=True)
    df_px = con_p.execute(
        f"SELECT date, ticker, close_raw FROM market_prices_history WHERE ticker IN ({ph_v}) AND close_raw > 0 ORDER BY date",
        valid_tkrs,
    ).df()
    con_p.close()

    if df_px.empty:
        return pd.DataFrame()

    piv_px = df_px.pivot_table(index="date", columns="ticker", values="close_raw", aggfunc="last")
    for tkr, sh in shares_map.items():
        if tkr in piv_px.columns:
            piv_px[tkr] = piv_px[tkr] * float(sh)
    return piv_px


if __name__ == "__main__":
    # Test de validation sur un échantillon mixte US + Europe
    sample = ["AAPL", "MSFT", "NVDA", "MC.PA", "ASML.AS", "SAP.DE"]
    df_out = sync_universe_metadata(sample, verbose=True)
    print("\nAperçu table universe_metadata :")
    print(df_out[["ticker", "name", "currency", "gics_l1", "gics_l2", "gics_l3", "market_cap_local", "source"]].to_string(index=False))
