import argparse
import time
import duckdb
from market_data_engine import sync_market_history, sync_ecb_risk_free_rate


def get_portfolio_tickers(app_db_path: str = "app_read.duckdb") -> list[str]:
    try:
        con = duckdb.connect(app_db_path, read_only=True)
        tables = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
        if "portfolio_positions" not in tables:
            con.close()
            return []
        rows = con.execute("SELECT DISTINCT ticker FROM portfolio_positions WHERE ticker IS NOT NULL").fetchall()
        con.close()
        return sorted({str(r[0]).strip() for r in rows if r[0] and str(r[0]).strip()})
    except Exception as e:
        print(f"[Portfolios] Lecture impossible : {e}")
        return []


def main():
    parser = argparse.ArgumentParser(description="Ingestion historique marché & risque vers market_risk.duckdb")
    parser.add_argument("--batch-size", type=int, default=25, help="Taille des lots yfinance (défaut: 25)")
    parser.add_argument("--sleep", type=float, default=1.0, help="Pause en secondes entre chaque macro-lot (défaut: 1.0)")
    parser.add_argument("--lookback-years", type=int, default=6, help="Profondeur historique en années (défaut: 6)")
    args = parser.parse_args()

    print("=== 1. Synchronisation du taux sans risque €STR (BCE) ===")
    n_estr = sync_ecb_risk_free_rate(db_path="market_risk.duckdb")
    print(f"-> {n_estr} points €STR synchronisés dans market_risk.duckdb.\n")

    # Verrouillé strictement sur les tickers détenus en portefeuille
    target_tickers = get_portfolio_tickers()

    print(f"=== 2. Synchronisation de {len(target_tickers)} tickers de portefeuille (lookback={args.lookback_years}Y) ===")
    if not target_tickers:
        print("Aucun ticker trouvé dans portfolio_positions.")
        return

    macro_size = args.batch_size * 2
    total_rows = 0
    for start_idx in range(0, len(target_tickers), macro_size):
        sub_list = target_tickers[start_idx : start_idx + macro_size]
        print(f"[{start_idx + 1}..{min(start_idx + len(sub_list), len(target_tickers))} / {len(target_tickers)}] Téléchargement...")
        inserted = sync_market_history(
            tickers=sub_list,
            db_path="market_risk.duckdb",
            lookback_years=args.lookback_years,
            batch_size=args.batch_size,
        )
        total_rows += inserted
        time.sleep(args.sleep)

    con = duckdb.connect("market_risk.duckdb", read_only=True)
    covered = {
        r[0]
        for r in con.execute("SELECT DISTINCT ticker FROM market_prices_history WHERE ticker NOT LIKE '%=X'").fetchall()
    }
    con.close()

    missing = sorted(set(target_tickers) - covered)
    print("\n=== 3. BILAN D'INGESTION ===")
    print(f"Lignes insérées/mises à jour : {total_rows}")
    print(f"Tickers couverts en base     : {len(covered & set(target_tickers))} / {len(target_tickers)}")
    if missing:
        print(f"Tickers sans historique ({len(missing)}) : {missing}")


if __name__ == "__main__":
    main()
