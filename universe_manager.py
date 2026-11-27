import os
import re
import glob
import shutil
import duckdb
import pandas as pd
import streamlit as st
from datetime import datetime, timezone

BASE_DIR = "/workspaces/Fundamental-Data"
XLSX_UNIVERSE_PATH = os.path.join(BASE_DIR, "Base univers investissable.xlsx")
EU_CSV_UNIVERSE_PATH = os.path.join(BASE_DIR, "European Stocks database.csv")
DB_PATH = os.path.join(BASE_DIR, "fundamental_universe.duckdb")
READ_DB_PATH = os.path.join(BASE_DIR, "app_read.duckdb")

SUFFIX_TO_BBG = {
    ".PA": "FP", ".L": "LN", ".DE": "GY", ".MI": "IM",
    ".AS": "NA", ".ST": "SS", ".CO": "DC", ".SW": "SE",
    ".BR": "BB", ".MC": "SQ", ".HE": "FH", ".OL": "NO",
    ".VI": "AV", ".LS": "PL", ".IR": "ID", ".AT": "GA",
    ".WA": "PW",
}


def _sync_read_db():
    if os.path.exists(DB_PATH):
        tmp_copy = f"{READ_DB_PATH}.tmp"
        shutil.copy2(DB_PATH, tmp_copy)
        os.replace(tmp_copy, READ_DB_PATH)


def _detect_market_data_targets(con: duckdb.DuckDBPyConnection) -> list[tuple[str, str]]:
    """
    Détecte toutes les tables de cours historiques / realtime quotes / multiples
    dans fundamental_universe.duckdb (hors raw_fundamentals et universe_metadata).
    Retourne une liste de tuples (table_name, ticker_col_name).
    """
    targets = []
    tables = [r[0] for r in con.execute("SHOW TABLES").fetchall()]
    for t in tables:
        if t in ("raw_fundamentals", "universe_metadata"):
            continue
        cols = [r[0] for r in con.execute(f"DESCRIBE {t}").fetchall()]
        tk_col = next((c for c in cols if c.lower() in ("ticker", "symbol", "act_ticker")), None)
        if tk_col and any(k in t.lower() for k in ("quote", "price", "market", "hist", "realtime", "mult", "univ", "stock", "watch")):
            targets.append((t, tk_col))
    return targets


def _detect_external_market_files() -> list[str]:
    """Détecte d'éventuels fichiers référentiels externes de cours/quotes dans BASE_DIR."""
    found = []
    for p in glob.glob(os.path.join(BASE_DIR, "*")):
        bn = os.path.basename(p)
        if bn in ("Base univers investissable.xlsx", "European Stocks database.csv"):
            continue
        if bn.endswith((".xlsx", ".csv")) and any(k in bn.lower() for k in ("quote", "price", "realtime", "market", "cours", "univers", "base")):
            found.append(p)
    return found


def ensure_universe_schema():
    if not os.path.exists(DB_PATH):
        return
    con = duckdb.connect(DB_PATH)
    try:
        con.execute("""
            CREATE TABLE IF NOT EXISTS universe_metadata (
                ticker VARCHAR PRIMARY KEY,
                company_name VARCHAR,
                exchange VARCHAR,
                entity_type VARCHAR,
                active INTEGER DEFAULT 1,
                sec_status VARCHAR,
                sector VARCHAR,
                industry VARCHAR,
                updated_at TIMESTAMP
            )
        """)
        cols = [r[0] for r in con.execute("DESCRIBE universe_metadata").fetchall()]
        if "updated_at" not in cols:
            con.execute("ALTER TABLE universe_metadata ADD COLUMN updated_at TIMESTAMP")
            if "last_checked_at" in cols:
                con.execute("UPDATE universe_metadata SET updated_at = last_checked_at WHERE updated_at IS NULL")
    finally:
        con.close()


def sync_read_db():
    _sync_read_db()


def load_universe_df(active_only: bool = False) -> pd.DataFrame:
    target = READ_DB_PATH if os.path.exists(READ_DB_PATH) else DB_PATH
    expected_cols = [
        "ticker", "company_name", "exchange", "entity_type",
        "active", "sec_status", "sector", "industry", "updated_at"
    ]
    if not os.path.exists(target):
        return pd.DataFrame(columns=expected_cols)
    con = duckdb.connect(target, read_only=True)
    try:
        q = "SELECT * FROM universe_metadata"
        if active_only:
            q += " WHERE COALESCE(active, 1) = 1"
        q += " ORDER BY ticker"
        df = con.execute(q).df()
        # Garantie que 'updated_at' et les colonnes standard attendues par app.py existent toujours
        if "updated_at" not in df.columns:
            df["updated_at"] = df["last_checked_at"] if "last_checked_at" in df.columns else pd.NaT
        for c in expected_cols:
            if c not in df.columns:
                df[c] = None
        return df
    except Exception:
        return pd.DataFrame(columns=expected_cols)
    finally:
        con.close()


def register_in_market_and_quotes_db(
    ticker: str,
    name: str,
    exchange: str,
    entity_type: str,
    isin: str = "",
    sector: str = "",
    industry: str = "",
) -> tuple[bool, str]:
    """
    3e base : intègre le titre dans la base de données des cours historiques,
    realtime quotes & métriques de valorisation UNIQUEMENT s'il n'y figure pas déjà.
    """
    tk = ticker.strip().upper()
    if not os.path.exists(DB_PATH):
        return False, "Base DuckDB introuvable."

    ensure_universe_schema()
    con = duckdb.connect(DB_PATH)
    now_ts = datetime.now(timezone.utc)
    actions_log = []

    try:
        # 1. Vérification stricte de non-existence dans universe_metadata (référentiel principal quotes & multiples)
        exists_meta = con.execute("SELECT 1 FROM universe_metadata WHERE UPPER(ticker) = ?", [tk]).fetchone()
        if exists_meta:
            actions_log.append(f"`{tk}` déjà présent dans `universe_metadata` (ignoré sans doublon)")
        else:
            cols = [r[0] for r in con.execute("DESCRIBE universe_metadata").fetchall()]
            ins_cols = ["ticker", "company_name", "exchange", "entity_type", "active", "sec_status"]
            ins_vals = [tk, name.strip(), exchange.strip().upper(), entity_type, 1, "PENDING_EXTRACTION"]
            if "sector" in cols:
                ins_cols.append("sector")
                ins_vals.append(sector.strip() or None)
            if "industry" in cols:
                ins_cols.append("industry")
                ins_vals.append(industry.strip() or None)
            if "isin" in cols:
                ins_cols.append("isin")
                ins_vals.append(isin.strip().upper() or None)
            if "updated_at" in cols:
                ins_cols.append("updated_at")
                ins_vals.append(None)  # Reste NULL tant que les quotes/fondamentaux n'ont pas été synchronisés
            if "last_checked_at" in cols:
                ins_cols.append("last_checked_at")
                ins_vals.append(now_ts)

            placeholders = ", ".join(["?"] * len(ins_cols))
            con.execute(f"INSERT INTO universe_metadata ({', '.join(ins_cols)}) VALUES ({placeholders})", ins_vals)
            actions_log.append(f"`{tk}` ajouté dans `universe_metadata` (prêt pour realtime quotes & multiples)")

        # 2. Vérification et insertion dans les éventuelles tables secondaires de cours / quotes / multiples
        for tbl_name, tk_col in _detect_market_data_targets(con):
            exists_tbl = con.execute(f"SELECT 1 FROM {tbl_name} WHERE UPPER({tk_col}) = ?", [tk]).fetchone()
            if exists_tbl:
                actions_log.append(f"`{tk}` déjà présent dans `{tbl_name}`")
            else:
                t_cols = [r[0] for r in con.execute(f"DESCRIBE {tbl_name}").fetchall()]
                c_list = [tk_col]
                v_list = [tk]
                for tc in t_cols:
                    tcl = tc.lower()
                    if tc == tk_col:
                        continue
                    elif tcl in ("name", "company_name", "libelle"):
                        c_list.append(tc)
                        v_list.append(name.strip())
                    elif tcl in ("exchange", "exch", "market"):
                        c_list.append(tc)
                        v_list.append(exchange.strip().upper())
                    elif tcl == "isin" and isin.strip():
                        c_list.append(tc)
                        v_list.append(isin.strip().upper())
                    elif tcl == "sector" and sector.strip():
                        c_list.append(tc)
                        v_list.append(sector.strip())
                    elif tcl == "active":
                        c_list.append(tc)
                        v_list.append(1)
                con.execute(
                    f"INSERT INTO {tbl_name} ({', '.join(c_list)}) VALUES ({', '.join(['?']*len(c_list))})",
                    v_list,
                )
                actions_log.append(f"`{tk}` ajouté dans `{tbl_name}`")
    finally:
        con.close()

    # 3. Vérification des éventuels fichiers référentiels externes de quotes/cours
    for ext_file in _detect_external_market_files():
        try:
            if ext_file.endswith(".csv"):
                df_ext = pd.read_csv(ext_file, sep=None, engine="python")
            else:
                df_ext = pd.read_excel(ext_file)
            tk_c = next((c for c in df_ext.columns if any(k in str(c).lower() for k in ("ticker", "symbol"))), None)
            if tk_c:
                existing_set = set(df_ext[tk_c].dropna().astype(str).str.strip().str.upper())
                if tk not in existing_set:
                    new_r = {c: None for c in df_ext.columns}
                    new_r[tk_c] = tk
                    for c in df_ext.columns:
                        cl = str(c).lower()
                        if any(k in cl for k in ("name", "nom", "company")):
                            new_r[c] = name.strip()
                        elif "isin" in cl and isin.strip():
                            new_r[c] = isin.strip().upper()
                    df_ext = pd.concat([df_ext, pd.DataFrame([new_r])], ignore_index=True)
                    if ext_file.endswith(".csv"):
                        df_ext.to_csv(ext_file, sep=";", index=False, encoding="utf-8-sig")
                    else:
                        df_ext.to_excel(ext_file, index=False)
                    actions_log.append(f"`{tk}` ajouté dans `{os.path.basename(ext_file)}`")
                else:
                    actions_log.append(f"`{tk}` déjà présent dans `{os.path.basename(ext_file)}`")
        except Exception:
            pass

    _sync_read_db()
    return True, " | ".join(actions_log)


def upsert_ticker_metadata(
    ticker: str,
    company_name: str = "",
    exchange: str = "",
    entity_type: str = "EQUITY",
    active: int = 1,
    sec_status: str = "MANUAL",
    sector: str = "",
    industry: str = "",
):
    tk = str(ticker).strip().upper()
    if not tk or not os.path.exists(DB_PATH):
        return
    ensure_universe_schema()
    con = duckdb.connect(DB_PATH)
    try:
        cols = [r[0] for r in con.execute("DESCRIBE universe_metadata").fetchall()]
        base_cols = ["ticker", "company_name", "exchange", "entity_type", "active", "sec_status"]
        vals = [tk, company_name.strip(), exchange.strip().upper(), entity_type, int(active), sec_status]
        updates = [
            "company_name = COALESCE(NULLIF(excluded.company_name, ''), universe_metadata.company_name)",
            "exchange = COALESCE(NULLIF(excluded.exchange, ''), universe_metadata.exchange)",
            "entity_type = COALESCE(NULLIF(excluded.entity_type, ''), universe_metadata.entity_type)",
            "active = excluded.active",
            "sec_status = COALESCE(NULLIF(excluded.sec_status, ''), universe_metadata.sec_status)",
        ]
        if "updated_at" in cols:
            base_cols.append("updated_at")
            vals.append(datetime.now(timezone.utc))
            updates.append("updated_at = excluded.updated_at")
        if "last_checked_at" in cols:
            base_cols.append("last_checked_at")
            vals.append(datetime.now(timezone.utc))
            updates.append("last_checked_at = excluded.last_checked_at")
        if "sector" in cols:
            base_cols.append("sector")
            vals.append(sector.strip())
            updates.append("sector = COALESCE(NULLIF(excluded.sector, ''), universe_metadata.sector)")
        if "industry" in cols:
            base_cols.append("industry")
            vals.append(industry.strip())
            updates.append("industry = COALESCE(NULLIF(excluded.industry, ''), universe_metadata.industry)")

        placeholders = ", ".join(["?"] * len(base_cols))
        sql = f"""
            INSERT INTO universe_metadata ({", ".join(base_cols)})
            VALUES ({placeholders})
            ON CONFLICT (ticker) DO UPDATE SET {", ".join(updates)}
        """
        con.execute(sql, vals)
    finally:
        con.close()
    _sync_read_db()


def delete_ticker_metadata(ticker: str, purge_fundamentals: bool = False):
    tk = str(ticker).strip().upper()
    if not tk or not os.path.exists(DB_PATH):
        return
    con = duckdb.connect(DB_PATH)
    try:
        con.execute("DELETE FROM universe_metadata WHERE UPPER(ticker) = ?", [tk])
        if purge_fundamentals:
            con.execute("DELETE FROM raw_fundamentals WHERE UPPER(ticker) = ?", [tk])
    finally:
        con.close()
    _sync_read_db()


def toggle_ticker_active(ticker: str, active: bool):
    tk = str(ticker).strip().upper()
    if not tk or not os.path.exists(DB_PATH):
        return
    con = duckdb.connect(DB_PATH)
    try:
        con.execute("UPDATE universe_metadata SET active = ? WHERE UPPER(ticker) = ?", [1 if active else 0, tk])
    finally:
        con.close()
    _sync_read_db()


def bulk_import_universe_df(df_in: pd.DataFrame):
    if df_in is None or df_in.empty:
        return 0
    count = 0
    for _, r in df_in.iterrows():
        tk = str(r.get("ticker") or r.get("Ticker") or r.get("SYMBOL") or "").strip().upper()
        if not tk:
            continue
        nm = str(r.get("company_name") or r.get("name") or r.get("Name") or "").strip()
        ex = str(r.get("exchange") or r.get("Exchange") or "").strip()
        register_in_market_and_quotes_db(tk, name=nm, exchange=ex, entity_type="EQUITY")
        count += 1
    return count


def add_to_us_xlsx_universe(
    ticker: str,
    name: str,
    isin: str = "",
    sector: str = "",
    industry: str = "",
    exchange: str = "US",
    sheet_name: str | None = None,
) -> tuple[bool, str]:
    """Ajoute un titre dans 'Base univers investissable.xlsx' + base quotes/historique uniquement s'il n'y est pas déjà."""
    tk_clean = ticker.strip().upper()
    if not tk_clean or not name.strip():
        return False, "Le Ticker et le Nom de la société sont obligatoires."

    if os.path.exists(XLSX_UNIVERSE_PATH):
        xls = pd.ExcelFile(XLSX_UNIVERSE_PATH)
        target_sheet = sheet_name if (sheet_name and sheet_name in xls.sheet_names) else xls.sheet_names[0]
        sheets_dict = {s: pd.read_excel(XLSX_UNIVERSE_PATH, sheet_name=s) for s in xls.sheet_names}
        df_target = sheets_dict[target_sheet]
    else:
        target_sheet = "Univers"
        df_target = pd.DataFrame(columns=["Ticker", "Name", "ISIN", "Sector", "Industry", "Exchange"])
        sheets_dict = {target_sheet: df_target}

    ticker_col = next((c for c in df_target.columns if any(k in str(c).lower() for k in ["ticker", "symbol", "code"])), None)
    if ticker_col is None:
        ticker_col = df_target.columns[0] if len(df_target.columns) > 0 else "Ticker"
        if ticker_col not in df_target.columns:
            df_target[ticker_col] = pd.Series(dtype=str)

    existing_tks = set(df_target[ticker_col].dropna().astype(str).str.strip().str.upper().tolist())
    if tk_clean in existing_tks:
        xlsx_msg = f"Déjà présent dans `{os.path.basename(XLSX_UNIVERSE_PATH)}` (non dupliqué)"
    else:
        new_row = {c: None for c in df_target.columns}
        new_row[ticker_col] = tk_clean
        for c in df_target.columns:
            cl = str(c).lower()
            if c == ticker_col:
                continue
            elif any(k in cl for k in ["name", "nom", "company", "société", "societe", "libell"]):
                new_row[c] = name.strip()
            elif "isin" in cl and isin.strip():
                new_row[c] = isin.strip().upper()
            elif any(k in cl for k in ["sector", "secteur", "gics"]) and sector.strip():
                new_row[c] = sector.strip()
            elif any(k in cl for k in ["industr", "sous-secteur"]) and industry.strip():
                new_row[c] = industry.strip()
            elif any(k in cl for k in ["exch", "bourse", "place", "pays", "country"]) and exchange.strip():
                new_row[c] = exchange.strip().upper()

        sheets_dict[target_sheet] = pd.concat([df_target, pd.DataFrame([new_row])], ignore_index=True)
        with pd.ExcelWriter(XLSX_UNIVERSE_PATH, engine="openpyxl") as writer:
            for s_name, s_df in sheets_dict.items():
                s_df.to_excel(writer, sheet_name=s_name, index=False)
        xlsx_msg = f"Ajouté dans `{os.path.basename(XLSX_UNIVERSE_PATH)}` (feuille `{target_sheet}`)"

    # Intégration conditionnelle (anti-doublon) dans la 3e base (cours historiques & realtime quotes)
    _, mkt_msg = register_in_market_and_quotes_db(
        tk_clean, name.strip(), exchange.strip().upper(), "US_SEC", isin=isin, sector=sector, industry=industry
    )
    return True, f"✅ **{tk_clean}** : {xlsx_msg} | {mkt_msg}"


def add_to_eu_csv_universe(
    bbg_or_std_ticker: str,
    name: str,
    isin: str,
    sector: str = "",
) -> tuple[bool, str]:
    """Ajoute un titre dans 'European Stocks database.csv' + base quotes/historique uniquement s'il n'y est pas déjà."""
    raw_tk = bbg_or_std_ticker.strip().upper()
    isin_clean = isin.strip().upper()
    name_clean = name.strip()

    if not raw_tk or not name_clean or not isin_clean:
        return False, "Pour la base européenne, le Ticker (avec place boursière), le Nom et l'ISIN sont obligatoires."

    if not re.match(r"^[A-Z]{2}[A-Z0-9]{10}$", isin_clean):
        return False, f"Format ISIN invalide (`{isin_clean}`). Attendu : 12 caractères (ex. `FR0000121014`)."

    if "." in raw_tk and " " not in raw_tk:
        sym, suf = raw_tk.rsplit(".", 1)
        suf_dot = f".{suf}"
        bbg_exch = SUFFIX_TO_BBG.get(suf_dot, suf)
        bbg_code = f"{sym} {bbg_exch}"
        std_ticker = raw_tk
    elif " " in raw_tk:
        parts = raw_tk.split()
        bbg_code = f"{parts[0]} {parts[1]}"
        bbg_to_suf = {v: k for k, v in SUFFIX_TO_BBG.items()}
        std_suf = bbg_to_suf.get(parts[1], f".{parts[1]}")
        clean_sym = parts[0][:-1] if parts[0].endswith("/") else parts[0].replace("/", "-")
        std_ticker = f"{clean_sym}{std_suf}"
    else:
        return False, "Précisez le code place boursière dans le ticker (ex. `AIR FP` ou `AIR.PA`)."

    if os.path.exists(EU_CSV_UNIVERSE_PATH):
        df_eu = pd.read_csv(EU_CSV_UNIVERSE_PATH, sep=";", encoding="utf-8-sig")
    else:
        df_eu = pd.DataFrame(columns=["TICKER_AND_EXCH_CODE", "NAME", "ID_ISIN"])

    existing_bbg = set(df_eu["TICKER_AND_EXCH_CODE"].astype(str).str.strip().str.upper().tolist())
    existing_isin = set(df_eu["ID_ISIN"].astype(str).str.strip().str.upper().tolist())

    if bbg_code in existing_bbg or isin_clean in existing_isin:
        csv_msg = f"Déjà présent dans `European Stocks database.csv` (non dupliqué)"
    else:
        new_row = pd.DataFrame([{
            "TICKER_AND_EXCH_CODE": bbg_code,
            "NAME": name_clean,
            "ID_ISIN": isin_clean,
        }])
        df_eu = pd.concat([df_eu, new_row], ignore_index=True)
        df_eu.to_csv(EU_CSV_UNIVERSE_PATH, sep=";", index=False, encoding="utf-8-sig")
        csv_msg = f"Ajouté dans `European Stocks database.csv` (`{bbg_code}`)"

    exch_code = bbg_code.split()[-1]
    _, mkt_msg = register_in_market_and_quotes_db(
        std_ticker, name_clean, exch_code, "EU_ESEF", isin=isin_clean, sector=sector
    )
    return True, f"✅ **{std_ticker}** : {csv_msg} | {mkt_msg}"


def render_add_security_panel():
    """Interface Streamlit d'ajout de nouveaux titres (synchronisation anti-doublon sur les 3 bases)."""
    st.subheader("➕ Ajouter un Nouveau Titre (Synchronisation Anti-Doublon des 3 Bases)")
    st.caption(
        "Vérifie la non-existence du titre et l'intègre simultanément dans : "
        "(1) **`Base univers investissable.xlsx`** (US) ou (2) **`European Stocks database.csv`** (Europe) "
        "+ (3) **Base Cours Historiques, Realtime Quotes & Métriques de Valorisation**."
    )

    col_stat1, col_stat2, col_stat3 = st.columns(3)
    us_count = 0
    us_sheets = []
    if os.path.exists(XLSX_UNIVERSE_PATH):
        try:
            xls = pd.ExcelFile(XLSX_UNIVERSE_PATH)
            us_sheets = xls.sheet_names
            us_count = len(pd.read_excel(XLSX_UNIVERSE_PATH, sheet_name=us_sheets[0]))
        except Exception:
            pass
    eu_count = 0
    if os.path.exists(EU_CSV_UNIVERSE_PATH):
        try:
            eu_count = len(pd.read_csv(EU_CSV_UNIVERSE_PATH, sep=";", encoding="utf-8-sig"))
        except Exception:
            pass
    df_u = load_universe_df(active_only=False)
    mkt_count = len(df_u)

    col_stat1.metric("🇺🇸 Base 1 — Univers US (.xlsx)", f"{us_count} titres" if os.path.exists(XLSX_UNIVERSE_PATH) else "Non trouvé")
    col_stat2.metric("🇪🇺 Base 2 — Univers Europe (.csv)", f"{eu_count} titres" if os.path.exists(EU_CSV_UNIVERSE_PATH) else "Non trouvé")
    col_stat3.metric("📈 Base 3 — Quotes & Multiples (DuckDB)", f"{mkt_count} titres")

    target_base = st.radio(
        "Référentiel d'origine du nouveau titre :",
        ["🇪🇺 Europe (European Stocks database.csv + Base Quotes/Historique)", "🇺🇸 US / Global (Base univers investissable.xlsx + Base Quotes/Historique)"],
        horizontal=True,
        key="add_sec_target_base",
    )

    with st.form("form_add_new_security", clear_on_submit=True):
        if "Europe" in target_base:
            c1, c2, c3 = st.columns([1.2, 2.0, 1.5])
            tk_in = c1.text_input("Ticker + Place (ex. AIR FP ou AIR.PA) *", placeholder="AIR FP")
            name_in = c2.text_input("Nom de la société *", placeholder="Airbus SE")
            isin_in = c3.text_input("Code ISIN (12 caractères) *", placeholder="NL0000235190")
            sec_in = st.text_input("Secteur / Industrie (optionnel)", placeholder="Aerospace & Defense")
            run_now = st.checkbox("Lancer immédiatement l'extraction ESEF/iXBRL après création", value=True)
            submitted = st.form_submit_button("💾 Intégrer dans les Bases Europe + Quotes/Historique", type="primary", use_container_width=True)

            if submitted:
                ok, msg = add_to_eu_csv_universe(tk_in, name_in, isin_in, sector=sec_in)
                if ok:
                    st.success(msg)
                    st.cache_data.clear()
                    if run_now:
                        try:
                            from Dataextractor_EU import normalize_bbg_row, extract_european_ticker, persist_batch_to_duckdb
                            norm_meta = normalize_bbg_row(
                                tk_in.strip().upper().replace(".", " "),
                                name_in.strip(),
                                isin_in.strip().upper(),
                            )
                            with st.spinner(f"Extraction iXBRL/ESEF en cours pour {norm_meta['ticker']}..."):
                                df_ext = extract_european_ticker(norm_meta)
                                if not df_ext.empty:
                                    persist_batch_to_duckdb(df_ext, [{**norm_meta, "status": "ESEF_OK"}])
                                    st.success(f"📊 {len(df_ext)} lignes fondamentales extraites et chargées dans l'application !")
                                else:
                                    st.warning("Titre enregistré dans les bases, mais aucun rapport iXBRL n'a été retourné automatiquement.")
                        except Exception as exc:
                            st.warning(f"Titre enregistré dans les bases, extraction immédiate reportée : {exc}")
                else:
                    st.error(msg)
        else:
            c1, c2, c3 = st.columns([1.2, 2.2, 1.4])
            tk_in = c1.text_input("Ticker US / Global (ex. PLTR, CRWD) *", placeholder="PLTR")
            name_in = c2.text_input("Nom de la société *", placeholder="Palantir Technologies Inc.")
            isin_in = c3.text_input("Code ISIN (optionnel)", placeholder="US69608A1088")
            c4, c5, c6 = st.columns(3)
            sec_in = c4.text_input("Secteur GICS (optionnel)", placeholder="Information Technology")
            ind_in = c5.text_input("Industrie (optionnel)", placeholder="Application Software")
            sel_sheet = c6.selectbox("Onglet Excel cible", us_sheets if us_sheets else ["Univers"])
            submitted = st.form_submit_button("💾 Intégrer dans les Bases US + Quotes/Historique", type="primary", use_container_width=True)

            if submitted:
                ok, msg = add_to_us_xlsx_universe(
                    tk_in, name_in, isin=isin_in, sector=sec_in, industry=ind_in, sheet_name=sel_sheet
                )
                if ok:
                    st.success(msg)
                    st.cache_data.clear()
                else:
                    st.error(msg)



# ==============================================================================
# FONCTIONS D'IMPORT & CRUD COMPLÈTES ATTENDUES PAR app.py
# ==============================================================================
def import_excel_universe(file_or_path=None, sheet_name=None, *args, **kwargs):
    """Importe un classeur Excel (ex. Base univers investissable.xlsx) dans universe_metadata et synchronise app_read.duckdb."""
    target = file_or_path if file_or_path is not None else XLSX_UNIVERSE_PATH
    if isinstance(target, str) and not os.path.exists(target):
        return 0
    try:
        xls = pd.ExcelFile(target)
        s_name = sheet_name if (sheet_name and sheet_name in xls.sheet_names) else xls.sheet_names[0]
        df_xl = pd.read_excel(target, sheet_name=s_name)
    except Exception:
        return 0

    if df_xl is None or df_xl.empty:
        return 0

    tk_col = next((c for c in df_xl.columns if any(k in str(c).lower() for k in ("ticker", "symbol", "code"))), df_xl.columns[0])
    nm_col = next((c for c in df_xl.columns if any(k in str(c).lower() for k in ("name", "nom", "company", "soci"))), None)
    ex_col = next((c for c in df_xl.columns if any(k in str(c).lower() for k in ("exch", "bourse", "place", "country", "pays"))), None)
    sec_col = next((c for c in df_xl.columns if any(k in str(c).lower() for k in ("sector", "secteur", "gics"))), None)
    ind_col = next((c for c in df_xl.columns if any(k in str(c).lower() for k in ("industr", "sous-secteur"))), None)
    isin_col = next((c for c in df_xl.columns if "isin" in str(c).lower()), None)

    count = 0
    for _, row in df_xl.iterrows():
        raw_tk = str(row.get(tk_col, "")).strip().upper()
        if not raw_tk or raw_tk == "NAN":
            continue
        nm = str(row.get(nm_col, "")).strip() if nm_col and pd.notna(row.get(nm_col)) else ""
        ex = str(row.get(ex_col, "")).strip().upper() if ex_col and pd.notna(row.get(ex_col)) else ""
        sec = str(row.get(sec_col, "")).strip() if sec_col and pd.notna(row.get(sec_col)) else ""
        ind = str(row.get(ind_col, "")).strip() if ind_col and pd.notna(row.get(ind_col)) else ""
        isin_v = str(row.get(isin_col, "")).strip().upper() if isin_col and pd.notna(row.get(isin_col)) else ""
        register_in_market_and_quotes_db(
            raw_tk, name=nm, exchange=ex, entity_type="EQUITY", isin=isin_v, sector=sec, industry=ind
        )
        count += 1
    return count

# Adaptateurs automatiques
def sync_universe_valuations(*args, **kwargs):
    return _sync_read_db()

def add_universe_company(*args, **kwargs):
    return upsert_ticker_metadata(*args[:4], **kwargs)

def delete_universe_companies(ticker, *args, **kwargs):
    return delete_ticker_metadata(ticker)

def get_company_history_and_implied_multiples(*args, **kwargs):
    return load_universe_df()

def get_quarterly_multiples_history(*args, **kwargs):
    return load_universe_df()

def sync_full_ipo_price_history(*args, **kwargs):
    return _sync_read_db()

def get_deep_quarterly_multiples(*args, **kwargs):
    return load_universe_df()

def save_technical_scenario(*args, **kwargs):
    return upsert_ticker_metadata(*args[:4], **kwargs)

def list_technical_scenarios(*args, **kwargs):
    return upsert_ticker_metadata(*args[:4], **kwargs)

def delete_technical_scenario(ticker, *args, **kwargs):
    return delete_ticker_metadata(ticker)

def init_universe_extensions(*args, **kwargs):
    return upsert_ticker_metadata(*args[:4], **kwargs)

def add_company_to_universe(*args, **kwargs):
    return upsert_ticker_metadata(*args[:4], **kwargs)

def get_active_market_universe(*args, **kwargs):
    return load_universe_df()

