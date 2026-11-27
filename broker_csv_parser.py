import csv
import io
import json
import re
import urllib.parse
import urllib.request
import duckdb
import numpy as np
import pandas as pd
import yfinance as yf


ISIN_OVERRIDES = {}

COLUMN_SYNONYMS = {
    "ticker": ["ticker/isin", "ticker", "symbol", "isin", "code", "symbole", "valeur", "security", "id"],
    "name": ["produit", "name", "nom", "libellé", "libelle", "description", "titre", "instrument"],
    "quantity": ["quantité", "quantite", "quantity", "qty", "shares", "position", "nb", "nombre", "solde"],
    "average_price": ["pru", "average_price", "avg_price", "cost_basis", "prix_revient", "prix moyen", "cours_achat"],
    "real_time_price": ["clôture", "cloture", "real_time_price", "price", "last", "cours", "prix", "close", "mark"],
    "currency": ["devise", "currency", "ccy", "monnaie", "dev"],
    "local_amount": ["montant", "amount", "local_amount", "solde_devise"],
    "eur_amount": ["montant en eur", "valeur eur", "value_eur", "market_value_eur", "valorisation eur"],
}

SUFFIX_BY_CCY = {
    "EUR": [".DE", ".PA", ".AS", ".MI", ".MC", ".BR", ".VI", ".HE", ".IR", ".LS"],
    "GBP": [".L"],
    "CHF": [".SW"],
    "SEK": [".ST"],
    "DKK": [".CO"],
    "NOK": [".OL"],
    "HKD": [".HK"],
    "CAD": [".TO", ".V"],
    "AUD": [".AX"],
    "JPY": [".T"],
}


def _parse_num(val) -> float:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return np.nan
    s = str(val).strip().replace("\xa0", "").replace(" ", "").replace("€", "").replace("$", "")
    if not s or s.lower() in ("nan", "none", "-", "n/a"):
        return np.nan
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return np.nan


def read_flexible_table(uploaded_file) -> pd.DataFrame:
    name = getattr(uploaded_file, "name", "").lower()
    if name.endswith((".xlsx", ".xls")):
        return pd.read_excel(uploaded_file)

    raw_bytes = uploaded_file.read()
    if hasattr(uploaded_file, "seek"):
        uploaded_file.seek(0)

    text = None
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw_bytes.decode("utf-8", errors="replace")

    sample = "\n".join(text.splitlines()[:15])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        sep = dialect.delimiter
    except Exception:
        sep = ";" if sample.count(";") > sample.count(",") else ","

    return pd.read_csv(io.StringIO(text), sep=sep)


def _map_columns(columns: list[str]) -> dict[str, str]:
    mapped = {}
    norm_cols = {str(c).strip().lower(): c for c in columns}
    for canonical, aliases in COLUMN_SYNONYMS.items():
        for alias in aliases:
            if alias in norm_cols:
                mapped[canonical] = norm_cols[alias]
                break
    return mapped


def _yahoo_search_symbols(query: str, count: int = 15) -> list[str]:
    if not query or not query.strip():
        return []
    try:
        url = f"https://query2.finance.yahoo.com/v1/finance/search?q={urllib.parse.quote(query.strip())}&quotesCount={count}&newsCount=0"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return [
            q["symbol"]
            for q in data.get("quotes", [])
            if q.get("quoteType") in ("EQUITY", "ETF") and q.get("symbol")
        ]
    except Exception:
        return []


def _clean_company_name(name: str) -> str:
    s = re.sub(r"\b(GDR ON|ADR ON|ADR|GDR|ORDINARY SHARES|CLASS [A-Z]|INC\.?|CORP\.?|CORPORATION|LTD\.?|LIMITED|HOLDINGS|COMPANY|CO\.?|PLC|NV|SA|SE|AG)\b", "", name.upper())
    s = re.sub(r"[^A-Z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _check_symbol_fit(sym: str, target_ccy: str, ref_price: float) -> tuple[bool, float]:
    """
    Vérifie via yfinance fast_info si la devise de cotation et le cours de marché
    sont cohérents avec la ligne du CSV. Retourne (is_valid, rel_price_diff).
    """
    try:
        fi = yf.Ticker(sym).fast_info
        y_ccy = str(fi.get("currency") or "").strip().upper()
        y_px = fi.get("lastPrice") or fi.get("previousClose")
        if not y_ccy:
            return False, 999.0

        # Normalisation GBp (pence) vs GBP
        if y_ccy == "GBP" and fi.get("currency") == "GBp" and y_px:
            y_px = float(y_px) / 100.0

        if target_ccy and y_ccy != target_ccy.upper():
            return False, 999.0

        if np.isfinite(ref_price) and ref_price > 0 and y_px and np.isfinite(float(y_px)) and float(y_px) > 0:
            rel_diff = abs(float(y_px) - ref_price) / ref_price
            return (rel_diff <= 0.25), rel_diff

        return True, 0.5
    except Exception:
        return False, 999.0


def resolve_security_to_yahoo_ticker(
    isin_or_tkr: str,
    product_name: str = "",
    currency: str = "USD",
    ref_price: float = np.nan,
) -> str:
    raw = str(isin_or_tkr).strip().upper()
    if not raw:
        return ""
    if raw in ISIN_OVERRIDES:
        return ISIN_OVERRIDES[raw][0]
    if not re.match(r"^[A-Z]{2}[A-Z0-9]{10}$", raw):
        return raw

    ccy = str(currency or "").strip().upper()

    # 1. Collecte des candidats via ISIN puis via Nom de société nettoyé
    candidates = _yahoo_search_symbols(raw, count=15)
    if product_name:
        cleaned_name = _clean_company_name(product_name)
        for s in _yahoo_search_symbols(cleaned_name, count=15):
            if s not in candidates:
                candidates.append(s)

    if not candidates:
        return raw

    # 2. Ordonner les candidats selon la devise cible
    if ccy == "USD":
        ordered = [s for s in candidates if "." not in s] + [s for s in candidates if "." in s]
    else:
        pref_sufs = tuple(SUFFIX_BY_CCY.get(ccy, []))
        ordered = [s for s in candidates if s.endswith(pref_sufs)] + [s for s in candidates if not s.endswith(pref_sufs)]

    # 3. Validation stricte devise + cohérence de prix sur les meilleurs candidats
    best_sym = None
    best_diff = 999.0
    for sym in ordered[:10]:
        ok, diff = _check_symbol_fit(sym, ccy, ref_price)
        if ok and diff < best_diff:
            best_sym = sym
            best_diff = diff
            if diff < 0.05:
                break

    if best_sym:
        return best_sym

    # Fallback uniquement sur les symboles respectant le suffixe de devise
    if ccy == "USD":
        us_only = [s for s in ordered if "." not in s]
        if us_only:
            return us_only[0]
    else:
        pref_sufs = tuple(SUFFIX_BY_CCY.get(ccy, []))
        eu_only = [s for s in ordered if s.endswith(pref_sufs)]
        if eu_only:
            return eu_only[0]

    return ordered[0]


def normalize_portfolio_import_df(df_raw: pd.DataFrame) -> tuple[pd.DataFrame, float]:
    df = df_raw.copy()
    col_map = _map_columns(list(df.columns))

    if "ticker" not in col_map or "quantity" not in col_map:
        raise ValueError(
            f"Colonnes obligatoires introuvables (Ticker/ISIN et Quantité). Colonnes détectées : {list(df.columns)}"
        )

    cash_extracted_eur = 0.0
    rows_out = []

    for _, r in df.iterrows():
        c_name = col_map.get("name")
        c_tkr = col_map.get("ticker")
        c_qty = col_map.get("quantity")
        c_avg = col_map.get("average_price")
        c_px = col_map.get("real_time_price")
        c_ccy = col_map.get("currency")
        c_eur = col_map.get("eur_amount")

        prod_name = str(r.get(c_name, "")).strip() if c_name and pd.notna(r.get(c_name)) else ""
        raw_id = str(r.get(c_tkr, "")).strip() if c_tkr and pd.notna(r.get(c_tkr)) else ""
        ccy = str(r.get(c_ccy, "EUR")).strip() if c_ccy and pd.notna(r.get(c_ccy)) else "EUR"

        low_label = f"{prod_name} {raw_id}".lower()
        if any(k in low_label for k in ("cash", "liquidit", "solde espèces")):
            c_loc = col_map.get("local_amount")
            val_local = np.nan
            for cand_col in [c_loc, "Unnamed: 5", c_qty, c_eur]:
                if cand_col and cand_col in df.columns and pd.notna(r.get(cand_col)):
                    v_try = _parse_num(r.get(cand_col))
                    if np.isfinite(v_try):
                        val_local = v_try
                        break
            if np.isfinite(val_local) and abs(val_local) > 0:
                ccy_clean = (ccy or "EUR").upper()
                rows_out.append({
                    "ticker": f"CASH_{ccy_clean}",
                    "name": prod_name or f"Cash ({ccy_clean})",
                    "quantity": float(val_local),
                    "average_price": 1.0,
                    "real_time_price": 1.0,
                    "currency": ccy_clean,
                    "gics_l1": "Cash & Liquidity",
                    "gics_l2": "Cash",
                    "gics_l3": "Cash",
                })
            continue
        if low_label.strip().startswith("total"):
            continue

        qty = _parse_num(r.get(c_qty))
        px_rt = _parse_num(r.get(c_px)) if c_px else np.nan
        px_avg = _parse_num(r.get(c_avg)) if c_avg else px_rt

        if not raw_id or not np.isfinite(qty) or qty == 0:
            continue

        resolved_tkr = resolve_security_to_yahoo_ticker(
            raw_id,
            product_name=prod_name,
            currency=ccy,
            ref_price=px_rt if np.isfinite(px_rt) else px_avg,
        )

        rows_out.append({
            "ticker": resolved_tkr,
            "name": prod_name or resolved_tkr,
            "quantity": qty,
            "average_price": px_avg if np.isfinite(px_avg) else 0.0,
            "real_time_price": px_rt if np.isfinite(px_rt) else np.nan,
            "currency": ccy,
        })

    return pd.DataFrame(rows_out), cash_extracted_eur
