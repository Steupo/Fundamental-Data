import os
import sys
import time
from datetime import datetime
import duckdb
import pandas as pd
import yfinance as yf
from universe_manager import load_universe_df, sync_universe_valuations


def preload_all_universe(
    db_path: str = "market_risk.duckdb",
    batch_size_px: int = 25,
    sleep_px_batch: float = 2.5,
    sleep_meta_sec: float = 1.1,
):
    print(f"[{datetime.utcnow().strftime('%H:%M:%S')}] 🚀 Démarrage du préchargement complet de l'univers...", flush=True)
    df_u = load_universe_df(db_path)
    all_tickers = sorted(df_u["yahoo_ticker"].dropna().unique().tolist())
    print(f"📊 Univers total détecté : {len(all_tickers)} sociétés.", flush=True)

    # --------------------------------------------------------------------------
    # PHASE 1 : PRIX HISTORIQUES DEPUIS L'IPO (BATCHING ANTI-BAN)
    # --------------------------------------------------------------------------
    con = duckdb.connect(db_path)
    px_counts = dict(
        con.execute("SELECT ticker, COUNT(*) FROM market_prices_history GROUP BY ticker").fetchall()
    )
    con.close()

    # On cible les tickers absents ou avec historique incomplet (< 1500 points)
    missing_px_tickers = [t for t in all_tickers if px_counts.get(t, 0) < 1500]
    print(f"📉 Phase 1 (Cours IPO) : {len(all_tickers) - len(missing_px_tickers)} déjà complets | {len(missing_px_tickers)} à télécharger par lots de {batch_size_px}.", flush=True)

    for i in range(0, len(missing_px_tickers), batch_size_px):
        chunk = missing_px_tickers[i : i + batch_size_px]
        try:
            raw_dl = yf.download(
                tickers=chunk,
                period="max",
                group_by="ticker",
                auto_adjust=False,
                threads=False,
                progress=False,
            )
        except Exception as e:
            print(f"  ⚠️ Erreur lot prix {i//batch_size_px + 1}: {e} — pause 10s...", flush=True)
            time.sleep(10.0)
            continue

        if raw_dl is None or raw_dl.empty:
            time.sleep(sleep_px_batch)
            continue

        now_ts = datetime.utcnow()
        frames_to_insert = []
        is_multi = isinstance(raw_dl.columns, pd.MultiIndex)

        for tkr in chunk:
            try:
                if is_multi:
                    if tkr not in raw_dl.columns.get_level_values(0):
                        continue
                    sub = raw_dl[tkr].copy()
                else:
                    if len(chunk) != 1:
                        continue
                    sub = raw_dl.copy()

                if sub.empty or "Close" not in sub.columns:
                    continue
                sub = sub.reset_index()
                dt_col = "Date" if "Date" in sub.columns else sub.columns[0]
                sub["date"] = pd.to_datetime(sub[dt_col]).dt.tz_localize(None).dt.date
                sub["close_raw"] = pd.to_numeric(sub["Close"], errors="coerce")
                sub["adj_close"] = pd.to_numeric(sub["Adj Close"] if "Adj Close" in sub.columns else sub["Close"], errors="coerce")
                sub = sub.dropna(subset=["date", "close_raw"])
                sub = sub[sub["close_raw"] > 0].drop_duplicates(subset=["date"], keep="last")
                if sub.empty:
                    continue

                frames_to_insert.append(
                    pd.DataFrame({
                        "date": sub["date"],
                        "ticker": tkr,
                        "close_raw": sub["close_raw"].astype(float),
                        "adj_close": sub["adj_close"].fillna(sub["close_raw"]).astype(float),
                        "currency": "USD",
                        "updated_at": now_ts,
                    })
                )
            except Exception:
                continue

        if frames_to_insert:
            df_batch = pd.concat(frames_to_insert, ignore_index=True)
            tkrs_ok = df_batch["ticker"].unique().tolist()
            ph = ",".join(["?"] * len(tkrs_ok))
            con_w = duckdb.connect(db_path)
            con_w.execute(f"DELETE FROM market_prices_history WHERE ticker IN ({ph})", tkrs_ok)
            con_w.register("tmp_batch_px", df_batch)
            con_w.execute(
                """
                INSERT INTO market_prices_history (date, ticker, close_raw, adj_close, currency, updated_at)
                SELECT date, ticker, close_raw, adj_close, currency, updated_at FROM tmp_batch_px
                """
            )
            con_w.unregister("tmp_batch_px")
            con_w.close()

        done_px = min(i + batch_size_px, len(missing_px_tickers))
        print(f"  ✅ Cours IPO : {done_px}/{len(missing_px_tickers)} traités", flush=True)
        time.sleep(sleep_px_batch)

    # --------------------------------------------------------------------------
    # PHASE 2 : MÉTADONNÉES GICS L1/L2/L3 & MULTIPLES (CADENCÉ ANTI-BAN)
    # --------------------------------------------------------------------------
    con = duckdb.connect(db_path)
    missing_meta = [
        r[0] for r in con.execute(
            "SELECT yahoo_ticker FROM investable_universe WHERE updated_at IS NULL ORDER BY yahoo_ticker ASC"
        ).fetchall()
    ]
    con.close()
    print(f"🧮 Phase 2 (GICS & Multiples) : {len(missing_meta)} sociétés restantes à synchroniser (cadence {sleep_meta_sec}s)...", flush=True)

    for idx_m, tkr in enumerate(missing_meta, 1):
        try:
            sync_universe_valuations(tickers=[tkr], batch_limit=1, db_path=db_path, sleep_sec=0.0)
        except Exception as e_m:
            print(f"  ⚠️ {tkr}: {e_m}", flush=True)
            time.sleep(5.0)
        if idx_m % 20 == 0 or idx_m == len(missing_meta):
            print(f"  ✅ Multiples & GICS : {idx_m}/{len(missing_meta)} synchronisés", flush=True)
        time.sleep(sleep_meta_sec)

    print(f"[{datetime.utcnow().strftime('%H:%M:%S')}] 🎉 Préchargement complet de l'univers terminé !", flush=True)


if __name__ == "__main__":
    preload_all_universe()
