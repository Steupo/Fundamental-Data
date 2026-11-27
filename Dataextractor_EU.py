import io
import os
import re
import gzip
import time
import shutil
import zipfile
import argparse
import logging
import requests
import duckdb
import pandas as pd
import xml.etree.ElementTree as ET
from pathlib import Path
from datetime import datetime, timezone
from datalake_config import (
    EU_XHTML_DIR,
    DB_BACKUP_DIR,
    DB_PATH,
    READ_DB_PATH,
    EU_CSV_UNIVERSE_PATH,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("Dataextractor_EU")

HEADERS = {
    "User-Agent": "FundamentalDataEngine/1.0 (post.antoine@gmail.com)",
    "Accept": "application/json, application/xhtml+xml, text/html, */*",
}

BBG_EXCH_TO_SUFFIX = {
    "FP": (".PA", "FR"), "LN": (".L",  "GB"), "GY": (".DE", "DE"),
    "IM": (".MI", "IT"), "NA": (".AS", "NL"), "SS": (".ST", "SE"),
    "DC": (".CO", "DK"), "SE": (".SW", "CH"), "BB": (".BR", "BE"),
    "SQ": (".MC", "ES"), "FH": (".HE", "FI"), "NO": (".OL", "NO"),
    "AV": (".VI", "AT"), "PL": (".LS", "PT"), "ID": (".IR", "IE"),
    "GA": (".AT", "GR"), "PW": (".WA", "PL"),
}

IFRS_TAG_MAP = {
    "Revenue": "Revenue",
    "RevenueFromContractsWithCustomers": "Revenue",
    "InterestRevenueExpense": "Revenue",
    "NetInterestIncome": "Revenue",
    "GrossProfit": "Gross Profit",
    "ProfitLossFromOperatingActivities": "EBIT",
    "ProfitLossBeforeTax": "Pretax Income",
    "IncomeTaxExpenseContinuingOperations": "Income Tax Expense",
    "ProfitLoss": "Net Income",
    "ProfitLossAttributableToOwnersOfParent": "Net Income",
    "BasicEarningsLossPerShare": "EPS Basic",
    "DilutedEarningsLossPerShare": "EPS Diluted",
    "WeightedAverageShares": "Basic Shares",
    "AdjustedWeightedAverageShares": "Diluted Shares",
    "NumberOfSharesIssued": "Total Share Outstanding",
    "Assets": "Total Assets",
    "CurrentAssets": "Current Assets",
    "NoncurrentAssets": "Non-Current Assets",
    "CashAndCashEquivalents": "Cash & Equivalents",
    "Inventories": "Inventory",
    "TradeAndOtherCurrentReceivables": "Accounts Receivable",
    "PropertyPlantAndEquipment": "Property Plant & Equipment",
    "Goodwill": "Goodwill",
    "IntangibleAssetsOtherThanGoodwill": "Intangible Assets",
    "Liabilities": "Total Liabilities",
    "CurrentLiabilities": "Current Liabilities",
    "NoncurrentLiabilities": "Non-Current Liabilities",
    "TradeAndOtherCurrentPayables": "Accounts Payable",
    "LongtermBorrowings": "Long-Term Debt",
    "ShorttermBorrowings": "Short-Term Debt",
    "CurrentPortionOfLongtermBorrowings": "Short-Term Debt",
    "LeaseLiabilities": "Lease Liabilities",
    "Equity": "Shareholders Equity",
    "EquityAttributableToOwnersOfParent": "Shareholders Equity",
    "RetainedEarnings": "Retained Earnings",
    "CashFlowsFromUsedInOperatingActivities": "Cash flow from operations",
    "DepreciationAndAmortisationExpense": "Depreciation & Amortization",
    "DepreciationExpense": "Depreciation & Amortization",
    "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities": "CapEx",
    "PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities": "CapEx Intangibles",
    "CashFlowsFromUsedInInvestingActivities": "Cash flow from investing",
    "CashFlowsFromUsedInFinancingActivities": "Cash flow from financing",
    "DividendsPaidClassifiedAsFinancingActivities": "Dividends Paid",
    "DividendsPaid": "Dividends Paid",
}


def normalize_bbg_row(bbg_code: str, name: str, isin: str) -> dict:
    parts = str(bbg_code).strip().split()
    raw_sym = parts[0]
    exch_code = parts[1].upper() if len(parts) > 1 else ""
    suffix, exch_country = BBG_EXCH_TO_SUFFIX.get(exch_code, (f".{exch_code}" if exch_code else "", ""))
    clean_sym = raw_sym[:-1] if raw_sym.endswith("/") else raw_sym.replace("/", "-")
    std_ticker = f"{clean_sym}{suffix}"
    isin_clean = str(isin).strip().upper()
    isin_country = isin_clean[:2] if len(isin_clean) >= 2 else exch_country
    return {
        "ticker": std_ticker,
        "bbg_ticker": bbg_code.strip(),
        "name": str(name).strip(),
        "isin": isin_clean,
        "exch_code": exch_code,
        "exch_country": exch_country,
        "isin_country": isin_country,
    }


def resolve_entity_gleif(meta: dict) -> dict:
    isin = meta.get("isin")
    company_name = meta.get("name")
    fallback_country = meta.get("isin_country") or meta.get("exch_country")
    queries = []
    if isin:
        queries.append(f"https://api.gleif.org/api/v1/lei-records?filter[isin]={isin}")
    if company_name:
        clean_name = re.sub(
            r"\b(SA/NV|SA|SE|NV|AG|PLC|SPA|AB|ASA|OYJ|LTD|INC|CORP)\b",
            "", company_name, flags=re.IGNORECASE,
        ).strip()
        q_url = f"https://api.gleif.org/api/v1/lei-records?filter[entity.legalName]={requests.utils.quote(clean_name)}&page[size]=5"
        if fallback_country:
            q_url += f"&filter[entity.legalAddress.country]={fallback_country}"
        queries.append(q_url)

    for url in queries:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code == 200 and resp.json().get("data"):
                rec = resp.json()["data"][0]
                entity = rec.get("attributes", {}).get("entity", {})
                jurisdiction = entity.get("jurisdiction") or entity.get("legalAddress", {}).get("country") or fallback_country
                return {
                    "lei": rec.get("id"),
                    "legal_name": entity.get("legalName", {}).get("name", company_name),
                    "country": jurisdiction,
                }
        except Exception:
            pass
    return {"lei": None, "legal_name": company_name, "country": fallback_country}


def query_general_esef_db(lei: str, max_years: int = 10) -> list[dict]:
    if not lei:
        return []
    url = f"https://filings.xbrl.org/api/filings?filter[entity.identifier]={lei}&sort=-period_end&page[size]={max_years}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code != 200:
            return []
        filings = []
        for it in resp.json().get("data", []):
            attrs = it.get("attributes", {})
            rep_url = attrs.get("report_url")
            pkg_url = attrs.get("package_url")
            if rep_url and not rep_url.startswith("http"):
                rep_url = f"https://filings.xbrl.org{rep_url}"
            if pkg_url and not pkg_url.startswith("http"):
                pkg_url = f"https://filings.xbrl.org{pkg_url}"
            filings.append({
                "source": "XBRL_ORG_CENTRAL",
                "period_end": attrs.get("period_end"),
                "report_url": rep_url,
                "package_url": pkg_url,
            })
        return filings
    except Exception:
        return []


def query_national_oam_fallback(countries: list[str], lei: str | None, legal_name: str, max_years: int = 10) -> list[dict]:
    tried = set()
    for c_raw in countries:
        country = (c_raw or "").upper()
        if not country or country in tried:
            continue
        tried.add(country)

        if country == "FR":
            try:
                search_term = lei if lei else legal_name
                bdif_url = f"https://bdif.amf-france.org/back/api/v1/informations?texte={requests.utils.quote(search_term)}&typesInformation=DD,RA&size={max_years * 2}"
                r = requests.get(bdif_url, headers=HEADERS, timeout=20)
                if r.status_code == 200:
                    docs = r.json().get("result", []) or r.json().get("content", [])
                    out = []
                    for d in docs:
                        doc_id = d.get("numeroConcat") or d.get("id")
                        date_pub = (d.get("dateInformation") or d.get("dateDepot") or "")[:10]
                        for f_obj in d.get("documents", []):
                            fname = str(f_obj.get("nomFichier") or f_obj.get("path") or "")
                            if fname.lower().endswith((".zip", ".xhtml", ".html")):
                                dl_url = f"https://bdif.amf-france.org/back/api/v1/documents/{doc_id}/{fname}"
                                out.append({
                                    "source": "AMF_BDIF_FR",
                                    "period_end": date_pub,
                                    "report_url": dl_url if fname.lower().endswith((".xhtml", ".html")) else None,
                                    "package_url": dl_url if fname.lower().endswith(".zip") else None,
                                })
                    if out:
                        return out[:max_years]
            except Exception:
                pass

        try:
            clean_q = re.sub(r"\b(SA/NV|SA|SE|NV|AG|PLC|SPA|AB|ASA|OYJ)\b", "", legal_name, flags=re.IGNORECASE).strip()
            alt_url = f"https://filings.xbrl.org/api/filings?filter[country]={country}&filter[entity.name]={requests.utils.quote(clean_q)}&sort=-period_end&page[size]={max_years}"
            r_alt = requests.get(alt_url, headers=HEADERS, timeout=20)
            if r_alt.status_code == 200:
                out = []
                for it in r_alt.json().get("data", []):
                    attrs = it.get("attributes", {})
                    rep_url = attrs.get("report_url")
                    pkg_url = attrs.get("package_url")
                    if rep_url and not rep_url.startswith("http"):
                        rep_url = f"https://filings.xbrl.org{rep_url}"
                    if pkg_url and not pkg_url.startswith("http"):
                        pkg_url = f"https://filings.xbrl.org{pkg_url}"
                    out.append({
                        "source": f"OAM_REGIONAL_{country}",
                        "period_end": attrs.get("period_end"),
                        "report_url": rep_url,
                        "package_url": pkg_url,
                    })
                if out:
                    return out
        except Exception:
            pass
    return []


def download_ixbrl_payload(filing: dict) -> bytes | None:
    if filing.get("report_url"):
        try:
            r = requests.get(filing["report_url"], headers=HEADERS, timeout=45)
            if r.status_code == 200 and len(r.content) > 2000:
                return r.content
        except Exception:
            pass

    if filing.get("package_url"):
        try:
            r = requests.get(filing["package_url"], headers=HEADERS, timeout=60)
            if r.status_code == 200:
                with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
                    candidates = [
                        n for n in zf.namelist()
                        if n.lower().endswith((".xhtml", ".htm", ".html")) and "__macosx" not in n.lower()
                    ]
                    if candidates:
                        main_file = max(candidates, key=lambda n: zf.getinfo(n).file_size)
                        return zf.read(main_file)
        except Exception:
            pass
    return None


# ==============================================================================
# ÉTAPE 1 : COLLECTEUR DATA LAKE EU (ARCHIVAGE .xhtml.gz SUR GOOGLE DRIVE)
# ==============================================================================
def collect_eu_datalake(csv_path: str = EU_CSV_UNIVERSE_PATH, max_years: int = 10):
    df_csv = pd.read_csv(csv_path, sep=";", encoding="utf-8-sig")
    universe = [normalize_bbg_row(r["TICKER_AND_EXCH_CODE"], r["NAME"], r["ID_ISIN"]) for _, r in df_csv.iterrows()]
    logger.info(f"📋 {len(universe)} sociétés EU chargées. Répertoire Data Lake : {EU_XHTML_DIR}")

    saved_files, skipped_files = 0, 0
    for idx, meta in enumerate(universe, start=1):
        tk = meta["ticker"]
        tk_dir = EU_XHTML_DIR / tk
        tk_dir.mkdir(parents=True, exist_ok=True)

        info = resolve_entity_gleif(meta)
        lei = info["lei"]
        legal_name = info["legal_name"]
        countries = [info["country"], meta.get("isin_country"), meta.get("exch_country")]

        filings = query_general_esef_db(lei, max_years=max_years)
        if not filings:
            filings = query_national_oam_fallback(countries, lei, legal_name, max_years=max_years)

        if not filings:
            logger.info(f"[{idx}/{len(universe)}] {tk} : aucun rapport iXBRL disponible.")
            continue

        seen_periods = set()
        for f_meta in filings:
            p_end = str(f_meta.get("period_end") or "").strip()[:10]
            if not p_end or p_end in seen_periods:
                continue
            seen_periods.add(p_end)
            yr = p_end[:4]
            src_tag = f_meta["source"]
            target_gz = tk_dir / f"{yr}_{p_end}__{src_tag}.xhtml.gz"

            if target_gz.exists():
                skipped_files += 1
                continue

            payload = download_ixbrl_payload(f_meta)
            if payload:
                tmp_gz = target_gz.with_suffix(".xhtml.gz.tmp")
                with gzip.open(tmp_gz, "wb", compresslevel=6) as f_out:
                    f_out.write(payload)
                os.replace(tmp_gz, target_gz)
                saved_files += 1
                logger.info(f"[{idx}/{len(universe)}] {tk} ({p_end}) archivé -> {target_gz.name}")
            time.sleep(0.2)

    logger.info(f"✅ Collecte EU terminée : {saved_files} rapports .xhtml.gz archivés, {skipped_files} déjà présents.")


# ==============================================================================
# ÉTAPE 2 : PARSEUR LOCAL HORS-LIGNE (LECTURE .xhtml.gz DRIVE -> DUCKDB)
# ==============================================================================
def parse_ixbrl_to_normalized_rows(xhtml_bytes: bytes, ticker: str, source_tag: str) -> pd.DataFrame:
    try:
        root = ET.fromstring(xhtml_bytes)
    except ET.ParseError:
        try:
            from lxml import etree
            parser = etree.XMLParser(recover=True, huge_tree=True)
            root = etree.fromstring(xhtml_bytes, parser=parser)
        except Exception:
            return pd.DataFrame()

    contexts = {}
    for elem in root.iter():
        if elem.tag.endswith("context"):
            cid = elem.attrib.get("id")
            if any(c.tag.endswith("explicitMember") or c.tag.endswith("typedMember") for c in elem.iter()):
                continue
            p_end = None
            for child in elem.iter():
                if child.tag.endswith("instant") or child.tag.endswith("endDate"):
                    if child.text:
                        p_end = child.text.strip()[:10]
            if cid and p_end:
                contexts[cid] = p_end

    extracted = {}
    detected_unit = "EUR"
    for elem in root.iter():
        if elem.tag.endswith("nonFraction"):
            name_attr = elem.attrib.get("name", "")
            ctx_ref = elem.attrib.get("contextRef")
            if not ctx_ref or ctx_ref not in contexts:
                continue
            std_metric = IFRS_TAG_MAP.get(name_attr.split(":")[-1])
            if not std_metric:
                continue

            u_ref = str(elem.attrib.get("unitRef", "")).upper()
            for cur in ("EUR", "GBP", "CHF", "SEK", "DKK", "NOK", "PLN", "USD"):
                if cur in u_ref:
                    detected_unit = cur
                    break

            raw_text = "".join(elem.itertext()).strip().replace("\xa0", "").replace(" ", "").replace("\u202f", "")
            if "," in raw_text and "." not in raw_text:
                raw_text = raw_text.replace(",", ".")
            else:
                raw_text = raw_text.replace(",", "")
            raw_text = re.sub(r"[^\d.\-]", "", raw_text)
            if not raw_text or raw_text in ("-", "."):
                continue

            try:
                val = float(raw_text) * (10 ** int(elem.attrib.get("scale", "0")))
                if elem.attrib.get("sign") == "-":
                    val = -abs(val)
                fy_date = contexts[ctx_ref]
                key = (fy_date[:4], fy_date, std_metric)
                if key not in extracted or abs(val) > abs(extracted[key]):
                    extracted[key] = val
            except ValueError:
                continue

    if not extracted:
        return pd.DataFrame()

    by_fy = {}
    for (fy_lbl, fy_dt, metric), val in extracted.items():
        by_fy.setdefault((fy_lbl, fy_dt), {})[metric] = val

    rows = []
    for (fy_lbl, fy_dt), m_dict in by_fy.items():
        if "EBITDA" not in m_dict and "EBIT" in m_dict:
            m_dict["EBITDA"] = m_dict["EBIT"] + abs(m_dict.get("Depreciation & Amortization", 0.0))
        if "Free Cash Flow" not in m_dict and "Cash flow from operations" in m_dict:
            m_dict["Free Cash Flow"] = m_dict["Cash flow from operations"] - abs(m_dict.get("CapEx", 0.0))
        if "Net Debt" not in m_dict and ("Long-Term Debt" in m_dict or "Short-Term Debt" in m_dict):
            tot_debt = abs(m_dict.get("Long-Term Debt", 0.0)) + abs(m_dict.get("Short-Term Debt", 0.0)) + abs(m_dict.get("Lease Liabilities", 0.0))
            m_dict["Net Debt"] = tot_debt - abs(m_dict.get("Cash & Equivalents", 0.0))

        for metric_name, val in m_dict.items():
            rows.append({
                "ticker": ticker, "form": "10-K", "fiscal_year": fy_lbl,
                "period_end": fy_dt, "metric": metric_name, "value": float(val),
                "unit": detected_unit, "source": source_tag,
            })
    return pd.DataFrame(rows)


def parse_eu_datalake_to_duckdb(batch_size: int = 25):
    ticker_dirs = sorted([d for d in EU_XHTML_DIR.iterdir() if d.is_dir()])
    logger.info(f"🔄 Parsing hors-ligne de {len(ticker_dirs)} dossiers EU depuis {EU_XHTML_DIR}...")
    if not ticker_dirs:
        return

    meta_lookup = {}
    if os.path.exists(EU_CSV_UNIVERSE_PATH):
        df_csv = pd.read_csv(EU_CSV_UNIVERSE_PATH, sep=";", encoding="utf-8-sig")
        for _, r in df_csv.iterrows():
            m = normalize_bbg_row(r["TICKER_AND_EXCH_CODE"], r["NAME"], r["ID_ISIN"])
            meta_lookup[m["ticker"]] = m

    batch_dfs, batch_meta = [], []
    for idx, tk_dir in enumerate(ticker_dirs, start=1):
        tk = tk_dir.name.upper()
        gz_files = sorted(tk_dir.glob("*.xhtml.gz"), reverse=True)
        if not gz_files:
            continue

        tk_frames = []
        for gz_f in gz_files:
            src_tag = gz_f.stem.split("__")[-1].replace(".xhtml", "") if "__" in gz_f.stem else "EU_DATALAKE_GZ"
            with gzip.open(gz_f, "rb") as f_in:
                raw_bytes = f_in.read()
            df_p = parse_ixbrl_to_normalized_rows(raw_bytes, ticker=tk, source_tag=src_tag)
            if not df_p.empty:
                tk_frames.append(df_p)

        if tk_frames:
            df_combined = pd.concat(tk_frames, ignore_index=True).drop_duplicates(subset=["ticker", "fiscal_year", "metric"], keep="first")
            batch_dfs.append(df_combined)
            info = meta_lookup.get(tk, {"name": tk, "exch_code": tk.split(".")[-1] if "." in tk else "EU"})
            batch_meta.append({"ticker": tk, "name": info["name"], "exch_code": info["exch_code"], "status": "ESEF_OK"})

        if len(batch_dfs) >= batch_size or idx == len(ticker_dirs):
            if batch_dfs:
                persist_batch_to_duckdb(pd.concat(batch_dfs, ignore_index=True), batch_meta)
                batch_dfs, batch_meta = [], []

    shutil.copy2(DB_PATH, DB_BACKUP_DIR / "fundamental_universe.duckdb")
    shutil.copy2(READ_DB_PATH, DB_BACKUP_DIR / "app_read.duckdb")
    logger.info(f"✅ Base DuckDB EU complète et sauvegardée dans {DB_BACKUP_DIR}.")


def persist_batch_to_duckdb(df_batch: pd.DataFrame, metadata_batch: list[dict]):
    con = duckdb.connect(DB_PATH)
    now_ts = datetime.now(timezone.utc)
    if not df_batch.empty:
        cols_raw = [r[0] for r in con.execute("DESCRIBE raw_fundamentals").fetchall()]
        insert_df = pd.DataFrame()
        for c in cols_raw:
            if c in df_batch.columns:
                insert_df[c] = df_batch[c]
            elif c in ("filed_date", "end_date", "period_end"):
                insert_df[c] = df_batch["period_end"]
            elif c in ("fy", "fiscal_year"):
                insert_df[c] = df_batch["fiscal_year"]
            elif c == "fp":
                insert_df[c] = "FY"
            elif c == "form":
                insert_df[c] = "10-K"
            elif c == "unit":
                insert_df[c] = df_batch["unit"]
            elif c == "updated_at":
                insert_df[c] = now_ts
            else:
                insert_df[c] = None

        tks = df_batch["ticker"].unique().tolist()
        con.execute(f"DELETE FROM raw_fundamentals WHERE UPPER(ticker) IN ({','.join(['?']*len(tks))}) AND form = '10-K'", tks)
        con.register("tmp_eu_df", insert_df)
        con.execute("INSERT INTO raw_fundamentals SELECT * FROM tmp_eu_df")

    for m in metadata_batch:
        con.execute("""
            INSERT INTO universe_metadata (ticker, company_name, exchange, entity_type, active, sec_status, updated_at)
            VALUES (?, ?, ?, 'EU_ESEF', 1, ?, ?)
            ON CONFLICT (ticker) DO UPDATE SET
                company_name = COALESCE(NULLIF(excluded.company_name, ''), universe_metadata.company_name),
                exchange = COALESCE(NULLIF(excluded.exchange, ''), universe_metadata.exchange),
                sec_status = excluded.sec_status,
                updated_at = excluded.updated_at
        """, [m["ticker"], m["name"], m["exch_code"], m["status"], now_ts])
    con.close()
    tmp_copy = f"{READ_DB_PATH}.tmp"
    shutil.copy2(DB_PATH, tmp_copy)
    os.replace(tmp_copy, READ_DB_PATH)


def extract_european_ticker(meta: dict, max_years: int = 10) -> pd.DataFrame:
    """Compatibilité avec l'ajout unitaire à chaud depuis universe_manager.py (archive .xhtml.gz + parse)."""
    tk = meta["ticker"]
    tk_dir = EU_XHTML_DIR / tk
    tk_dir.mkdir(parents=True, exist_ok=True)
    info = resolve_entity_gleif(meta)
    filings = query_general_esef_db(info["lei"], max_years=max_years) or query_national_oam_fallback(
        [info["country"], meta.get("isin_country"), meta.get("exch_country")], info["lei"], info["legal_name"], max_years=max_years
    )
    frames = []
    for f_meta in filings:
        p_end = str(f_meta.get("period_end") or "")[:10]
        if not p_end:
            continue
        payload = download_ixbrl_payload(f_meta)
        if payload:
            gz_file = tk_dir / f"{p_end[:4]}_{p_end}__{f_meta['source']}.xhtml.gz"
            with gzip.open(gz_file, "wb", compresslevel=6) as f_out:
                f_out.write(payload)
            df_p = parse_ixbrl_to_normalized_rows(payload, ticker=tk, source_tag=f_meta["source"])
            if not df_p.empty:
                frames.append(df_p)
    return pd.concat(frames, ignore_index=True).drop_duplicates(subset=["ticker", "fiscal_year", "metric"]) if frames else pd.DataFrame()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pipeline Data Lake EU (Collecte Drive + Parsing local DuckDB)")
    parser.add_argument("--mode", choices=["collect", "parse", "all"], default="all")
    args = parser.parse_args()

    if args.mode in ("collect", "all"):
        collect_eu_datalake()
    if args.mode in ("parse", "all"):
        parse_eu_datalake_to_duckdb()
