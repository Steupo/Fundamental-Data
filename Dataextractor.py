import os
import re
import gzip
import json
import time
import shutil
import argparse
import logging
import requests
import duckdb
import pandas as pd
from pathlib import Path
from datetime import datetime, timezone
from datalake_config import (
    US_FACTS_DIR,
    DB_BACKUP_DIR,
    DB_PATH,
    READ_DB_PATH,
    XLSX_UNIVERSE_PATH,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("Dataextractor_US")

SEC_HEADERS = {
    "User-Agent": "FundamentalDataEngine/1.0 (post.antoine@gmail.com)",
    "Accept-Encoding": "gzip, deflate",
}

# Mapping US-GAAP -> Schéma unifié Fundamental-Data (facile à enrichir dans le temps)
US_GAAP_TAG_MAP = {
    # Compte de résultat
    "Revenues": "Revenue",
    "RevenueFromContractWithCustomerExcludingAssessedTax": "Revenue",
    "RevenueFromContractWithCustomerIncludingAssessedTax": "Revenue",
    "SalesRevenueNet": "Revenue",
    "InterestAndDividendIncomeOperating": "Revenue",
    "GrossProfit": "Gross Profit",
    "OperatingIncomeLoss": "EBIT",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": "Pretax Income",
    "IncomeTaxExpenseBenefit": "Income Tax Expense",
    "NetIncomeLoss": "Net Income",
    "EarningsPerShareBasic": "EPS Basic",
    "EarningsPerShareDiluted": "EPS Diluted",
    "WeightedAverageNumberOfSharesOutstandingBasic": "Basic Shares",
    "WeightedAverageNumberOfDilutedSharesOutstanding": "Diluted Shares",
    "CommonStockSharesOutstanding": "Total Share Outstanding",
    "ResearchAndDevelopmentExpense": "R&D Expense",
    "ShareBasedCompensation": "Stock-Based Compensation",

    # Bilan
    "Assets": "Total Assets",
    "AssetsCurrent": "Current Assets",
    "AssetsNoncurrent": "Non-Current Assets",
    "CashAndCashEquivalentsAtCarryingValue": "Cash & Equivalents",
    "MarketableSecuritiesCurrent": "Short-Term Investments",
    "InventoryNet": "Inventory",
    "AccountsReceivableNetCurrent": "Accounts Receivable",
    "PropertyPlantAndEquipmentNet": "Property Plant & Equipment",
    "Goodwill": "Goodwill",
    "IntangibleAssetsNetExcludingGoodwill": "Intangible Assets",
    "Liabilities": "Total Liabilities",
    "LiabilitiesCurrent": "Current Liabilities",
    "LiabilitiesNoncurrent": "Non-Current Liabilities",
    "AccountsPayableCurrent": "Accounts Payable",
    "LongTermDebtNoncurrent": "Long-Term Debt",
    "LongTermDebt": "Long-Term Debt",
    "LongTermDebtCurrent": "Short-Term Debt",
    "ShortTermBorrowings": "Short-Term Debt",
    "OperatingLeaseLiabilityNoncurrent": "Lease Liabilities",
    "StockholdersEquity": "Shareholders Equity",
    "RetainedEarningsAccumulatedDeficit": "Retained Earnings",

    # Flux de trésorerie
    "NetCashProvidedByUsedInOperatingActivities": "Cash flow from operations",
    "DepreciationDepletionAndAmortization": "Depreciation & Amortization",
    "DepreciationAndAmortization": "Depreciation & Amortization",
    "PaymentsToAcquirePropertyPlantAndEquipment": "CapEx",
    "NetCashProvidedByUsedInInvestingActivities": "Cash flow from investing",
    "NetCashProvidedByUsedInFinancingActivities": "Cash flow from financing",
    "PaymentsOfDividends": "Dividends Paid",
    "PaymentsOfDividendsCommonStock": "Dividends Paid",
    "PaymentsForRepurchaseOfCommonStock": "Share Buybacks",
}


def load_us_tickers_from_excel(xlsx_path: str = XLSX_UNIVERSE_PATH) -> list[dict]:
    if not os.path.exists(xlsx_path):
        logger.warning(f"Fichier {xlsx_path} introuvable.")
        return []
    xls = pd.ExcelFile(xlsx_path)
    df = pd.read_excel(xlsx_path, sheet_name=xls.sheet_names[0])
    tk_col = next((c for c in df.columns if any(k in str(c).lower() for k in ("ticker", "symbol", "code"))), df.columns[0])
    nm_col = next((c for c in df.columns if any(k in str(c).lower() for k in ("name", "nom", "company", "soci"))), None)
    sec_col = next((c for c in df.columns if any(k in str(c).lower() for k in ("sector", "secteur", "gics"))), None)

    out = []
    seen = set()
    for _, row in df.iterrows():
        raw = str(row.get(tk_col, "")).strip().upper()
        if not raw or raw == "NAN":
            continue
        # Nettoyage éventuel 'AAPL US' -> 'AAPL'
        tk = raw.split()[0].replace("/", "-")
        if tk in seen:
            continue
        seen.add(tk)
        out.append({
            "ticker": tk,
            "name": str(row.get(nm_col, "")).strip() if nm_col and pd.notna(row.get(nm_col)) else tk,
            "sector": str(row.get(sec_col, "")).strip() if sec_col and pd.notna(row.get(sec_col)) else "",
        })
    return out


def fetch_sec_ticker_to_cik_map() -> dict[str, str]:
    url = "https://www.sec.gov/files/company_tickers.json"
    r = requests.get(url, headers=SEC_HEADERS, timeout=30)
    r.raise_for_status()
    data = r.json()
    mapping = {}
    for entry in data.values():
        tk = str(entry.get("ticker", "")).strip().upper()
        cik_str = str(entry.get("cik_str", "")).zfill(10)
        if tk and cik_str != "0000000000":
            mapping[tk] = cik_str
            mapping[tk.replace("-", ".")] = cik_str
    return mapping


# ==============================================================================
# ÉTAPE 1 : COLLECTEUR DATA LAKE (TÉLÉCHARGEMENT SEC COMPANYFACTS -> .json.gz)
# ==============================================================================
def collect_us_datalake(refresh_days: int = 30):
    universe = load_us_tickers_from_excel()
    logger.info(f"📋 {len(universe)} tickers US chargés. Répertoire Data Lake : {US_FACTS_DIR}")
    cik_map = fetch_sec_ticker_to_cik_map()

    now_ts = time.time()
    max_age_sec = refresh_days * 86400
    downloaded, skipped, missing = 0, 0, 0

    for idx, item in enumerate(universe, start=1):
        tk = item["ticker"]
        cik = cik_map.get(tk) or cik_map.get(tk.replace(".", "-"))
        if not cik:
            missing += 1
            continue

        gz_path = US_FACTS_DIR / f"{tk}.json.gz"
        if gz_path.exists() and (now_ts - gz_path.stat().st_mtime) < max_age_sec:
            skipped += 1
            continue

        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
        try:
            resp = requests.get(url, headers=SEC_HEADERS, timeout=30)
            if resp.status_code == 200:
                tmp_gz = gz_path.with_suffix(".json.gz.tmp")
                with gzip.open(tmp_gz, "wb", compresslevel=6) as f_out:
                    f_out.write(resp.content)
                os.replace(tmp_gz, gz_path)
                downloaded += 1
                if downloaded % 50 == 0:
                    logger.info(f"[{idx}/{len(universe)}] {downloaded} archivés sur Drive ({skipped} déjà à jour)...")
            elif resp.status_code == 404:
                missing += 1
            time.sleep(0.14)  # Respect strict limite SEC (< 10 req/s)
        except Exception as exc:
            logger.warning(f"Erreur collecte SEC pour {tk} (CIK {cik}): {exc}")
            time.sleep(0.5)

    logger.info(f"✅ Collecte US terminée : {downloaded} téléchargés, {skipped} déjà à jour, {missing} non trouvés.")


# ==============================================================================
# ÉTAPE 2 : PARSEUR LOCAL HORS-LIGNE (LECTURE .json.gz DRIVE -> DUCKDB)
# ==============================================================================
def parse_companyfacts_gz(gz_path: Path, ticker: str) -> pd.DataFrame:
    try:
        with gzip.open(gz_path, "rb") as f_in:
            payload = json.loads(f_in.read().decode("utf-8"))
    except Exception as exc:
        logger.warning(f"Lecture impossible de {gz_path.name}: {exc}")
        return pd.DataFrame()

    us_gaap = payload.get("facts", {}).get("us-gaap", {})
    dei = payload.get("facts", {}).get("dei", {})
    all_facts = {**dei, **us_gaap}

    # Sélection des faits les plus récents par (form, fy, fp, metric)
    best_records = {}
    for raw_tag, std_metric in US_GAAP_TAG_MAP.items():
        tag_obj = all_facts.get(raw_tag)
        if not tag_obj:
            continue
        units_dict = tag_obj.get("units", {})
        for unit_name, entries in units_dict.items():
            for ent in entries:
                form = ent.get("form", "")
                if form not in ("10-K", "10-Q", "20-F", "40-F"):
                    continue
                fy = ent.get("fy")
                fp = ent.get("fp", "")
                end_dt = str(ent.get("end", ""))[:10]
                filed_dt = str(ent.get("filed", ""))[:10]
                val = ent.get("val")
                if fy is None or val is None or not end_dt:
                    continue
                # Normalisation form 20-F/40-F -> 10-K pour cohérence schéma
                norm_form = "10-K" if form in ("10-K", "20-F", "40-F") else "10-Q"
                norm_fp = "FY" if norm_form == "10-K" else (fp or "Q")
                key = (norm_form, str(fy), norm_fp, std_metric)

                # Conserve la révision déposée la plus récente (filed_dt) et date de clôture la plus récente
                prev = best_records.get(key)
                if prev is None or (end_dt, filed_dt) >= (prev["period_end"], prev["filed_date"]):
                    best_records[key] = {
                        "ticker": ticker,
                        "form": norm_form,
                        "fiscal_year": str(fy),
                        "fp": norm_fp,
                        "period_end": end_dt,
                        "filed_date": filed_dt,
                        "metric": std_metric,
                        "value": float(val),
                        "unit": unit_name,
                        "source": "SEC_DATALAKE_GZ",
                    }

    if not best_records:
        return pd.DataFrame()

    df = pd.DataFrame(list(best_records.values()))

    # Calcul des métriques dérivées (EBITDA, Free Cash Flow, Net Debt) par période
    derived_rows = []
    for (form, fy, fp, end_dt), grp in df.groupby(["form", "fiscal_year", "fp", "period_end"]):
        m_map = dict(zip(grp["metric"], grp["value"]))
        unit_def = grp["unit"].iloc[0]
        filed_def = grp["filed_date"].max()

        if "EBITDA" not in m_map and "EBIT" in m_map:
            ebitda = m_map["EBIT"] + abs(m_map.get("Depreciation & Amortization", 0.0))
            derived_rows.append({
                "ticker": ticker, "form": form, "fiscal_year": fy, "fp": fp,
                "period_end": end_dt, "filed_date": filed_def,
                "metric": "EBITDA", "value": float(ebitda), "unit": unit_def, "source": "SEC_DATALAKE_GZ",
            })

        if "Free Cash Flow" not in m_map and "Cash flow from operations" in m_map:
            fcf = m_map["Cash flow from operations"] - abs(m_map.get("CapEx", 0.0))
            derived_rows.append({
                "ticker": ticker, "form": form, "fiscal_year": fy, "fp": fp,
                "period_end": end_dt, "filed_date": filed_def,
                "metric": "Free Cash Flow", "value": float(fcf), "unit": unit_def, "source": "SEC_DATALAKE_GZ",
            })

        if "Net Debt" not in m_map and ("Long-Term Debt" in m_map or "Short-Term Debt" in m_map):
            tot_debt = abs(m_map.get("Long-Term Debt", 0.0)) + abs(m_map.get("Short-Term Debt", 0.0)) + abs(m_map.get("Lease Liabilities", 0.0))
            net_debt = tot_debt - abs(m_map.get("Cash & Equivalents", 0.0))
            derived_rows.append({
                "ticker": ticker, "form": form, "fiscal_year": fy, "fp": fp,
                "period_end": end_dt, "filed_date": filed_def,
                "metric": "Net Debt", "value": float(net_debt), "unit": unit_def, "source": "SEC_DATALAKE_GZ",
            })

    if derived_rows:
        df = pd.concat([df, pd.DataFrame(derived_rows)], ignore_index=True)
    return df


def parse_us_datalake_to_duckdb(batch_size: int = 100):
    gz_files = sorted(US_FACTS_DIR.glob("*.json.gz"))
    logger.info(f"🔄 Parsing hors-ligne de {len(gz_files)} fichiers US depuis {US_FACTS_DIR}...")
    if not gz_files:
        return

    meta_lookup = {u["ticker"]: u for u in load_us_tickers_from_excel()}
    batch_dfs = []
    batch_tickers = []

    for idx, gz_file in enumerate(gz_files, start=1):
        tk = gz_file.name.replace(".json.gz", "").upper()
        df_tk = parse_companyfacts_gz(gz_file, tk)
        if not df_tk.empty:
            batch_dfs.append(df_tk)
            batch_tickers.append(tk)

        if len(batch_dfs) >= batch_size or idx == len(gz_files):
            if batch_dfs:
                _flush_us_batch_to_duckdb(pd.concat(batch_dfs, ignore_index=True), batch_tickers, meta_lookup)
                logger.info(f"💾 [{idx}/{len(gz_files)}] Lot US persisté dans DuckDB ({len(batch_tickers)} sociétés).")
                batch_dfs = []
                batch_tickers = []

    # Synchronisation de sauvegarde des bases DuckDB vers le dossier Drive/DB
    shutil.copy2(DB_PATH, READ_DB_PATH)
    shutil.copy2(DB_PATH, DB_BACKUP_DIR / "fundamental_universe.duckdb")
    shutil.copy2(READ_DB_PATH, DB_BACKUP_DIR / "app_read.duckdb")
    logger.info(f"✅ Base DuckDB US complète et sauvegardée dans {DB_BACKUP_DIR}.")


def _flush_us_batch_to_duckdb(df_batch: pd.DataFrame, tickers: list[str], meta_lookup: dict):
    con = duckdb.connect(DB_PATH)
    try:
        cols_raw = [r[0] for r in con.execute("DESCRIBE raw_fundamentals").fetchall()]
        ins_df = pd.DataFrame()
        now_ts = datetime.now(timezone.utc)
        for c in cols_raw:
            if c in df_batch.columns:
                ins_df[c] = df_batch[c]
            elif c in ("end_date", "period_end"):
                ins_df[c] = df_batch["period_end"]
            elif c == "filed_date":
                ins_df[c] = df_batch["filed_date"]
            elif c in ("fy", "fiscal_year"):
                ins_df[c] = df_batch["fiscal_year"]
            elif c == "updated_at":
                ins_df[c] = now_ts
            else:
                ins_df[c] = None

        con.execute(
            f"DELETE FROM raw_fundamentals WHERE UPPER(ticker) IN ({','.join(['?']*len(tickers))})",
            tickers,
        )
        con.register("tmp_us_batch", ins_df)
        con.execute("INSERT INTO raw_fundamentals SELECT * FROM tmp_us_batch")

        for tk in tickers:
            info = meta_lookup.get(tk, {"name": tk, "sector": ""})
            con.execute("""
                INSERT INTO universe_metadata (ticker, company_name, exchange, entity_type, active, sec_status, updated_at)
                VALUES (?, ?, 'US', 'US_SEC', 1, 'SEC_OK', ?)
                ON CONFLICT (ticker) DO UPDATE SET
                    company_name = COALESCE(NULLIF(excluded.company_name, ''), universe_metadata.company_name),
                    sec_status = 'SEC_OK',
                    updated_at = excluded.updated_at
            """, [tk, info.get("name", tk), now_ts])
    finally:
        con.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pipeline Data Lake US (Collecte Drive + Parsing local DuckDB)")
    parser.add_argument("--mode", choices=["collect", "parse", "all"], default="all")
    parser.add_argument("--refresh-days", type=int, default=30)
    args = parser.parse_args()

    if args.mode in ("collect", "all"):
        collect_us_datalake(refresh_days=args.refresh_days)
    if args.mode in ("parse", "all"):
        parse_us_datalake_to_duckdb()
