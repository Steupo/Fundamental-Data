import io
import os
import re
import time
import shutil
import zipfile
import logging
import requests
import duckdb
import pandas as pd
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("Dataextractor_EU")

CSV_UNIVERSE_PATH = "/workspaces/Fundamental-Data/European Stocks database.csv"
DB_PATH = "/workspaces/Fundamental-Data/fundamental_universe.duckdb"
READ_DB_PATH = "/workspaces/Fundamental-Data/app_read.duckdb"

HEADERS = {
    "User-Agent": "FundamentalDataEngine/1.0 (post.antoine@gmail.com)",
    "Accept": "application/json, application/xhtml+xml, text/html, */*",
}

# ==============================================================================
# 1. CONVERSION CODES BOURSES BLOOMBERG -> SUFFIXES STANDARDS & PAYS ISO-2
# ==============================================================================
BBG_EXCH_TO_SUFFIX = {
    "FP": (".PA", "FR"),
    "LN": (".L",  "GB"),
    "GY": (".DE", "DE"),
    "IM": (".MI", "IT"),
    "NA": (".AS", "NL"),
    "SS": (".ST", "SE"),
    "DC": (".CO", "DK"),
    "SE": (".SW", "CH"),
    "BB": (".BR", "BE"),
    "SQ": (".MC", "ES"),
    "FH": (".HE", "FI"),
    "NO": (".OL", "NO"),
    "AV": (".VI", "AT"),
    "PL": (".LS", "PT"),
    "ID": (".IR", "IE"),
    "GA": (".AT", "GR"),
    "PW": (".WA", "PL"),
}

# ==============================================================================
# 2. MAPPING TAXONOMIE IFRS (ESEF / UKSEF) -> SCHÉMA UNIFIÉ FUNDAMENTAL-DATA
# ==============================================================================
IFRS_TAG_MAP = {
    # Compte de résultat (Income Statement)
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

    # Bilan (Balance Sheet)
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

    # Flux de trésorerie (Cash Flow Statement)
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
    """Convertit 'BA/ LN' ou 'MC FP' en ticker standard ('BA.L', 'MC.PA') + métadonnées pays."""
    parts = str(bbg_code).strip().split()
    raw_sym = parts[0]
    exch_code = parts[1].upper() if len(parts) > 1 else ""

    suffix, exch_country = BBG_EXCH_TO_SUFFIX.get(exch_code, (f".{exch_code}" if exch_code else "", ""))
    # Nettoyage des tickers UK avec '/' (ex: 'BA/' -> 'BA', 'BT/A' -> 'BT-A')
    if raw_sym.endswith("/"):
        clean_sym = raw_sym[:-1]
    else:
        clean_sym = raw_sym.replace("/", "-")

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


# ==============================================================================
# 3. RÉSOLUTION IDENTITÉ (ISIN / NOM -> LEI & JURIDICTION VIA GLEIF API)
# ==============================================================================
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
            "",
            company_name,
            flags=re.IGNORECASE,
        ).strip()
        q_url = f"https://api.gleif.org/api/v1/lei-records?filter[entity.legalName]={requests.utils.quote(clean_name)}&page[size]=5"
        if fallback_country:
            q_url += f"&filter[entity.legalAddress.country]={fallback_country}"
        queries.append(q_url)

    for url in queries:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            records = resp.json().get("data", [])
            if records:
                rec = records[0]
                attrs = rec.get("attributes", {})
                entity = attrs.get("entity", {})
                jurisdiction = (
                    entity.get("jurisdiction")
                    or entity.get("legalAddress", {}).get("country")
                    or fallback_country
                )
                return {
                    "lei": rec.get("id"),
                    "legal_name": entity.get("legalName", {}).get("name", company_name),
                    "country": jurisdiction,
                }
        except Exception as exc:
            logger.debug(f"GLEIF warning pour {meta['ticker']}: {exc}")

    return {"lei": None, "legal_name": company_name, "country": fallback_country}


# ==============================================================================
# 4. NIVEAU 1 : BASE GÉNÉRALE EUROPÉENNE (FILINGS.XBRL.ORG)
# ==============================================================================
def query_general_esef_db(lei: str, max_years: int = 6) -> list[dict]:
    if not lei:
        return []
    url = f"https://filings.xbrl.org/api/filings?filter[entity.identifier]={lei}&sort=-period_end&page[size]={max_years}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code != 200:
            return []
        items = resp.json().get("data", [])
        filings = []
        for it in items:
            attrs = it.get("attributes", {})
            rep_url = attrs.get("report_url")
            pkg_url = attrs.get("package_url")
            if rep_url and not rep_url.startswith("http"):
                rep_url = f"https://filings.xbrl.org{rep_url}"
            if pkg_url and not pkg_url.startswith("http"):
                pkg_url = f"https://filings.xbrl.org{pkg_url}"
            filings.append({
                "source": "XBRL_ORG_CENTRAL",
                "filing_id": it.get("id"),
                "period_end": attrs.get("period_end"),
                "country": attrs.get("country"),
                "report_url": rep_url,
                "package_url": pkg_url,
            })
        return filings
    except Exception as exc:
        logger.warning(f"Erreur filings.xbrl.org pour LEI {lei}: {exc}")
        return []


# ==============================================================================
# 5. NIVEAU 2 : FALLBACK RÉGULATEURS NATIONAUX (OAMs PAR PAYS)
# ==============================================================================
def query_national_oam_fallback(countries: list[str], lei: str | None, legal_name: str, max_years: int = 6) -> list[dict]:
    """Interroge les régulateurs nationaux (AMF BDIF, Companies House, OAMs) si absent de la base générale."""
    tried = set()
    for c_raw in countries:
        country = (c_raw or "").upper()
        if not country or country in tried:
            continue
        tried.add(country)
        logger.info(f"↪ Fallback régulateur national [{country}] pour {legal_name} (LEI={lei})")

        # FRANCE : AMF BDIF
        if country == "FR":
            try:
                search_term = lei if lei else legal_name
                bdif_url = (
                    f"https://bdif.amf-france.org/back/api/v1/informations"
                    f"?texte={requests.utils.quote(search_term)}&typesInformation=DD,RA&size={max_years * 2}"
                )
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
                                    "filing_id": f"AMF_{doc_id}",
                                    "period_end": date_pub,
                                    "country": "FR",
                                    "report_url": dl_url if fname.lower().endswith((".xhtml", ".html")) else None,
                                    "package_url": dl_url if fname.lower().endswith(".zip") else None,
                                })
                    if out:
                        return out[:max_years]
            except Exception as exc:
                logger.debug(f"AMF BDIF warning ({legal_name}): {exc}")

        # ROYAUME-UNI : Companies House / UKSEF
        if country == "GB":
            ch_key = os.environ.get("COMPANIES_HOUSE_API_KEY", "")
            if ch_key:
                try:
                    q_ch = f"https://api.company-information.service.gov.uk/search/companies?q={requests.utils.quote(legal_name)}"
                    r_ch = requests.get(q_ch, auth=(ch_key, ""), timeout=15)
                    if r_ch.status_code == 200 and r_ch.json().get("items"):
                        comp_num = r_ch.json()["items"][0]["company_number"]
                        hist_url = f"https://api.company-information.service.gov.uk/company/{comp_num}/filing-history?category=accounts&items_per_page={max_years}"
                        r_h = requests.get(hist_url, auth=(ch_key, ""), timeout=15)
                        out = []
                        for item in r_h.json().get("items", []):
                            doc_meta_url = item.get("links", {}).get("document_metadata")
                            if doc_meta_url:
                                out.append({
                                    "source": "COMPANIES_HOUSE_UK",
                                    "filing_id": item.get("transaction_id"),
                                    "period_end": item.get("action_date") or item.get("date"),
                                    "country": "GB",
                                    "report_url": f"{doc_meta_url}/content",
                                    "package_url": None,
                                    "auth": (ch_key, ""),
                                })
                        if out:
                            return out
                except Exception as exc:
                    logger.debug(f"Companies House warning ({legal_name}): {exc}")

        # RECHERCHE PAR NOM D'ENTITÉ + PAYS SUR L'INDEX OAM EUROPÉEN
        try:
            clean_q = re.sub(
                r"\b(SA/NV|SA|SE|NV|AG|PLC|SPA|AB|ASA|OYJ)\b",
                "",
                legal_name,
                flags=re.IGNORECASE,
            ).strip()
            alt_url = (
                f"https://filings.xbrl.org/api/filings"
                f"?filter[country]={country}&filter[entity.name]={requests.utils.quote(clean_q)}&sort=-period_end&page[size]={max_years}"
            )
            r_alt = requests.get(alt_url, headers=HEADERS, timeout=20)
            if r_alt.status_code == 200:
                items = r_alt.json().get("data", [])
                out = []
                for it in items:
                    attrs = it.get("attributes", {})
                    rep_url = attrs.get("report_url")
                    pkg_url = attrs.get("package_url")
                    if rep_url and not rep_url.startswith("http"):
                        rep_url = f"https://filings.xbrl.org{rep_url}"
                    if pkg_url and not pkg_url.startswith("http"):
                        pkg_url = f"https://filings.xbrl.org{pkg_url}"
                    out.append({
                        "source": f"OAM_REGIONAL_{country}",
                        "filing_id": it.get("id"),
                        "period_end": attrs.get("period_end"),
                        "country": country,
                        "report_url": rep_url,
                        "package_url": pkg_url,
                    })
                if out:
                    return out
        except Exception as exc:
            logger.debug(f"OAM regional warning ({country} / {legal_name}): {exc}")

    return []


# ==============================================================================
# 6. TÉLÉCHARGEMENT & PARSING INLINE XBRL (iXBRL / ESEF ZIP)
# ==============================================================================
def download_ixbrl_payload(filing: dict) -> bytes | None:
    auth = filing.get("auth")
    req_headers = dict(HEADERS)
    if auth:
        req_headers["Accept"] = "application/xhtml+xml,text/html,application/xml"

    if filing.get("report_url"):
        try:
            r = requests.get(filing["report_url"], headers=req_headers, auth=auth, timeout=45)
            if r.status_code == 200 and len(r.content) > 2000:
                return r.content
        except Exception:
            pass

    if filing.get("package_url"):
        try:
            r = requests.get(filing["package_url"], headers=HEADERS, auth=auth, timeout=60)
            if r.status_code == 200:
                with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
                    xhtml_candidates = [
                        n for n in zf.namelist()
                        if n.lower().endswith((".xhtml", ".htm", ".html")) and "__macosx" not in n.lower()
                    ]
                    if xhtml_candidates:
                        main_file = max(xhtml_candidates, key=lambda n: zf.getinfo(n).file_size)
                        return zf.read(main_file)
        except Exception:
            pass

    return None


def parse_ixbrl_to_normalized_rows(xhtml_bytes: bytes, ticker: str, source_tag: str) -> pd.DataFrame:
    try:
        root = ET.fromstring(xhtml_bytes)
    except ET.ParseError:
        try:
            from lxml import etree
            parser = etree.XMLParser(recover=True, huge_tree=True)
            root = etree.fromstring(xhtml_bytes, parser=parser)
        except Exception as exc:
            logger.error(f"Impossible de parser le flux iXBRL pour {ticker}: {exc}")
            return pd.DataFrame()

    contexts = {}
    for elem in root.iter():
        if elem.tag.endswith("context"):
            cid = elem.attrib.get("id")
            has_dim = any(child.tag.endswith("explicitMember") or child.tag.endswith("typedMember") for child in elem.iter())
            if has_dim:
                continue
            period_end = None
            for child in elem.iter():
                if child.tag.endswith("instant") or child.tag.endswith("endDate"):
                    if child.text:
                        period_end = child.text.strip()[:10]
            if cid and period_end:
                contexts[cid] = period_end

    extracted = {}
    detected_unit = "EUR"
    for elem in root.iter():
        if elem.tag.endswith("nonFraction"):
            name_attr = elem.attrib.get("name", "")
            ctx_ref = elem.attrib.get("contextRef")
            if not ctx_ref or ctx_ref not in contexts:
                continue
            tag_short = name_attr.split(":")[-1]
            std_metric = IFRS_TAG_MAP.get(tag_short)
            if not std_metric:
                continue

            u_ref = str(elem.attrib.get("unitRef", "")).upper()
            for cur in ("EUR", "GBP", "CHF", "SEK", "DKK", "NOK", "PLN", "USD"):
                if cur in u_ref:
                    detected_unit = cur
                    break

            raw_text = "".join(elem.itertext()).strip()
            raw_text = raw_text.replace("\xa0", "").replace(" ", "").replace("\u202f", "")
            if "," in raw_text and "." not in raw_text:
                raw_text = raw_text.replace(",", ".")
            else:
                raw_text = raw_text.replace(",", "")
            raw_text = re.sub(r"[^\d.\-]", "", raw_text)
            if not raw_text or raw_text in ("-", "."):
                continue

            try:
                val = float(raw_text)
                scale = int(elem.attrib.get("scale", "0"))
                val = val * (10 ** scale)
                if elem.attrib.get("sign") == "-":
                    val = -abs(val)

                fy_date = contexts[ctx_ref]
                fy_label = fy_date[:4]
                key = (fy_label, fy_date, std_metric)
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
            da = abs(m_dict.get("Depreciation & Amortization", 0.0))
            m_dict["EBITDA"] = m_dict["EBIT"] + da

        if "Free Cash Flow" not in m_dict and "Cash flow from operations" in m_dict:
            capex = abs(m_dict.get("CapEx", 0.0))
            m_dict["Free Cash Flow"] = m_dict["Cash flow from operations"] - capex

        if "Net Debt" not in m_dict and ("Long-Term Debt" in m_dict or "Short-Term Debt" in m_dict):
            tot_debt = abs(m_dict.get("Long-Term Debt", 0.0)) + abs(m_dict.get("Short-Term Debt", 0.0)) + abs(m_dict.get("Lease Liabilities", 0.0))
            cash = abs(m_dict.get("Cash & Equivalents", 0.0))
            m_dict["Net Debt"] = tot_debt - cash

        if "EPS" not in m_dict:
            if "EPS Diluted" in m_dict:
                m_dict["EPS"] = m_dict["EPS Diluted"]
            elif "EPS Basic" in m_dict:
                m_dict["EPS"] = m_dict["EPS Basic"]

        for metric_name, val in m_dict.items():
            rows.append({
                "ticker": ticker,
                "form": "10-K",
                "fiscal_year": fy_lbl,
                "period_end": fy_dt,
                "metric": metric_name,
                "value": float(val),
                "unit": detected_unit,
                "source": source_tag,
            })

    return pd.DataFrame(rows)


# ==============================================================================
# 7. EXTRACTION UNITAIRE & PERSISTANCE DUCKDB PAR LOTS
# ==============================================================================
def extract_european_ticker(meta: dict, max_years: int = 5) -> pd.DataFrame:
    ticker = meta["ticker"]
    info = resolve_entity_gleif(meta)
    lei = info["lei"]
    legal_name = info["legal_name"]
    candidate_countries = [info["country"], meta.get("isin_country"), meta.get("exch_country")]

    logger.info(f"[{ticker}] ({meta['bbg_ticker']}) -> {legal_name} | ISIN={meta['isin']} | LEI={lei}")

    # 1. Base centrale ESEF
    filings = query_general_esef_db(lei, max_years=max_years)
    if filings:
        logger.info(f"[{ticker}] {len(filings)} rapport(s) trouvé(s) sur la base centrale ESEF.")
    else:
        # 2. Fallback régulateur national
        filings = query_national_oam_fallback(candidate_countries, lei, legal_name, max_years=max_years)

    if not filings:
        logger.warning(f"[{ticker}] Aucun rapport iXBRL trouvé (base générale + fallback national).")
        return pd.DataFrame()

    all_dfs = []
    seen_years = set()
    for f_meta in filings:
        yr_key = str(f_meta.get("period_end", ""))[:4]
        if yr_key and yr_key in seen_years:
            continue
        payload = download_ixbrl_payload(f_meta)
        if not payload:
            continue
        df_parsed = parse_ixbrl_to_normalized_rows(payload, ticker=ticker, source_tag=f_meta["source"])
        if not df_parsed.empty:
            all_dfs.append(df_parsed)
            if yr_key:
                seen_years.add(yr_key)
            logger.info(f"[{ticker}] Exercice {yr_key} extrait via {f_meta['source']} ({len(df_parsed)} métriques).")
        time.sleep(0.25)

    if not all_dfs:
        return pd.DataFrame()
    return pd.concat(all_dfs, ignore_index=True).drop_duplicates(subset=["ticker", "fiscal_year", "metric"], keep="first")


def persist_batch_to_duckdb(df_batch: pd.DataFrame, metadata_batch: list[dict]):
    con = duckdb.connect(DB_PATH)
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
                insert_df[c] = df_batch["unit"] if "unit" in df_batch.columns else "EUR"
            elif c == "updated_at":
                insert_df[c] = datetime.now(timezone.utc)
            else:
                insert_df[c] = None

        tickers_updated = df_batch["ticker"].unique().tolist()
        con.execute(
            f"DELETE FROM raw_fundamentals WHERE ticker IN ({','.join(['?']*len(tickers_updated))}) AND form = '10-K'",
            tickers_updated,
        )
        con.register("tmp_eu_df", insert_df)
        con.execute("INSERT INTO raw_fundamentals SELECT * FROM tmp_eu_df")

    for m in metadata_batch:
        con.execute("""
            INSERT INTO universe_metadata (ticker, company_name, exchange, entity_type, active, sec_status, last_checked_at)
            VALUES (?, ?, ?, 'EU_ESEF', 1, ?, ?)
            ON CONFLICT (ticker) DO UPDATE SET
                company_name = COALESCE(excluded.company_name, universe_metadata.company_name),
                exchange = COALESCE(excluded.exchange, universe_metadata.exchange),
                sec_status = excluded.sec_status,
                last_checked_at = excluded.last_checked_at
        """, [m["ticker"], m["name"], m["exch_code"], m["status"], datetime.now(timezone.utc)])

    con.close()
    tmp_copy = f"{READ_DB_PATH}.tmp"
    shutil.copy2(DB_PATH, tmp_copy)
    os.replace(tmp_copy, READ_DB_PATH)
    logger.info(f"💾 Checkpoint DuckDB synchronisé ({len(metadata_batch)} titres traités dans ce lot).")


def run_eu_pipeline_from_csv(csv_path: str = CSV_UNIVERSE_PATH, skip_existing: bool = True, batch_size: int = 20):
    df_csv = pd.read_csv(csv_path, sep=";", encoding="utf-8-sig")
    universe = [
        normalize_bbg_row(r["TICKER_AND_EXCH_CODE"], r["NAME"], r["ID_ISIN"])
        for _, r in df_csv.iterrows()
    ]
    logger.info(f"📋 {len(universe)} sociétés européennes chargées depuis {csv_path}.")

    already_done = set()
    if skip_existing and os.path.exists(DB_PATH):
        con = duckdb.connect(DB_PATH, read_only=True)
        try:
            rows_done = con.execute(
                "SELECT DISTINCT ticker FROM universe_metadata WHERE sec_status IN ('ESEF_OK', 'ESEF_NOT_FOUND')"
            ).fetchall()
            already_done = {r[0] for r in rows_done}
        except Exception:
            pass
        finally:
            con.close()

    todo = [u for u in universe if u["ticker"] not in already_done]
    logger.info(f"🚀 {len(todo)} titres à extraire ({len(already_done)} déjà traités ignorés).")

    batch_frames = []
    batch_meta = []
    for idx, meta in enumerate(todo, start=1):
        logger.info(f"--- [{idx}/{len(todo)}] Traitement {meta['ticker']} ---")
        df_tk = extract_european_ticker(meta)
        status = "ESEF_OK" if not df_tk.empty else "ESEF_NOT_FOUND"
        if not df_tk.empty:
            batch_frames.append(df_tk)
        batch_meta.append({**meta, "status": status})

        if len(batch_meta) >= batch_size or idx == len(todo):
            df_cat = pd.concat(batch_frames, ignore_index=True) if batch_frames else pd.DataFrame()
            persist_batch_to_duckdb(df_cat, batch_meta)
            batch_frames = []
            batch_meta = []


if __name__ == "__main__":
    run_eu_pipeline_from_csv(skip_existing=True, batch_size=20)
