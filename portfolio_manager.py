import json
import uuid
from datetime import datetime
import duckdb
import pandas as pd
from Vault_manager import VAULT_DB_PATH, log_event, has_permission


def _get_conn():
    return duckdb.connect(VAULT_DB_PATH)


def init_portfolio_tables():
    con = _get_conn()
    con.execute("""
        CREATE TABLE IF NOT EXISTS portfolios (
            portfolio_id VARCHAR PRIMARY KEY,
            name VARCHAR UNIQUE NOT NULL,
            base_currency VARCHAR DEFAULT 'EUR',
            cash_eur DOUBLE DEFAULT 0.0,
            benchmark_name VARCHAR DEFAULT 'MSCI World NR',
            inception_nav DOUBLE DEFAULT 100.0,
            current_nav_price DOUBLE DEFAULT 100.0,
            last_close_nav_price DOUBLE DEFAULT 100.0,
            bench_perf_json JSON,
            bench_gics_l1_json JSON,
            bench_gics_l2_json JSON,
            bench_gics_l3_json JSON,
            bench_geo_json JSON,
            bench_fx_json JSON,
            created_at TIMESTAMP
        )
    """)
    # Migration douce si la table existait déjà sans bench_fx_json
    cols = [r[1] for r in con.execute("PRAGMA table_info('portfolios')").fetchall()]
    if "bench_fx_json" not in cols:
        con.execute("ALTER TABLE portfolios ADD COLUMN bench_fx_json JSON DEFAULT '{}'")

    con.execute("""
        CREATE TABLE IF NOT EXISTS portfolio_positions (
            pos_id VARCHAR PRIMARY KEY,
            portfolio_id VARCHAR NOT NULL,
            ticker VARCHAR NOT NULL,
            name VARCHAR,
            quantity DOUBLE DEFAULT 0.0,
            average_price DOUBLE DEFAULT 0.0,
            currency VARCHAR DEFAULT 'EUR',
            real_time_price DOUBLE,
            perf_1d DOUBLE DEFAULT 0.0,
            perf_wtd DOUBLE DEFAULT 0.0,
            perf_mtd DOUBLE DEFAULT 0.0,
            perf_ytd DOUBLE DEFAULT 0.0,
            div_yield DOUBLE DEFAULT 0.0,
            gics_l1 VARCHAR DEFAULT 'Non classé',
            gics_l2 VARCHAR DEFAULT 'Non classé',
            gics_l3 VARCHAR DEFAULT 'Non classé',
            country VARCHAR DEFAULT 'Non classé',
            beta_override DOUBLE,
            max_dd_override DOUBLE,
            vol_override DOUBLE,
            var_override DOUBLE,
            updated_at TIMESTAMP
        )
    """)
    con.close()


def create_portfolio(
    name: str,
    benchmark_name: str,
    cash_eur: float,
    actor_user: dict,
    base_currency: str = "EUR",
):
    if not has_permission(actor_user["role"], "can_write_fiche"):
        raise PermissionError("Votre profil (Read-Only) ne permet pas de créer un portefeuille.")
    init_portfolio_tables()
    pid = str(uuid.uuid4())
    now = datetime.now()
    default_bench_perf = {
        "real_time_price": 100.0,
        "last_close_price": 100.0,
        "perf_1d": 0.0,
        "perf_wtd": 0.0,
        "perf_mtd": 0.0,
        "perf_qtd": 0.0,
        "perf_ytd": 0.0,
        "perf_inception": 0.0,
        "port_perf_qtd": 0.0,
        "port_perf_inception": 0.0,
    }
    con = _get_conn()
    exists = con.execute("SELECT 1 FROM portfolios WHERE LOWER(TRIM(name)) = LOWER(TRIM(?))", [name]).fetchone()
    if exists:
        con.close()
        raise ValueError(f"Un portefeuille nommé '{name.strip()}' existe déjà. Supprimez-le ou choisissez un autre nom.")
    con.execute(
        """
        INSERT INTO portfolios
        (portfolio_id, name, base_currency, cash_eur, benchmark_name, inception_nav, current_nav_price, last_close_nav_price,
         bench_perf_json, bench_gics_l1_json, bench_gics_l2_json, bench_gics_l3_json, bench_geo_json, bench_fx_json, created_at)
        VALUES (?, ?, ?, ?, ?, 100.0, 100.0, 100.0, ?, '{}', '{}', '{}', '{}', '{}', ?)
        """,
        [pid, name.strip(), base_currency, float(cash_eur), benchmark_name.strip(), json.dumps(default_bench_perf), now],
    )
    con.close()
    log_event(
        actor_user["username"],
        "PORTFOLIO_CREATED",
        f"Création du portefeuille '{name}' (Benchmark: {benchmark_name}, Cash: {cash_eur:,.0f} €)",
        role=actor_user["role"],
    )
    return pid


def list_portfolios() -> list:
    init_portfolio_tables()
    con = _get_conn()
    rows = con.execute(
        """
        SELECT portfolio_id, name, base_currency, cash_eur, benchmark_name,
               bench_perf_json, bench_gics_l1_json, bench_gics_l2_json, bench_gics_l3_json, bench_geo_json, bench_fx_json
        FROM portfolios ORDER BY name
        """
    ).fetchall()
    con.close()
    return [
        {
            "portfolio_id": r[0],
            "name": r[1],
            "base_currency": r[2],
            "cash_eur": float(r[3] or 0.0),
            "benchmark_name": r[4] or "Benchmark",
            "bench_perf": json.loads(r[5]) if r[5] else {},
            "bench_gics_l1": json.loads(r[6]) if r[6] else {},
            "bench_gics_l2": json.loads(r[7]) if r[7] else {},
            "bench_gics_l3": json.loads(r[8]) if r[8] else {},
            "bench_geo": json.loads(r[9]) if r[9] else {},
            "bench_fx": json.loads(r[10]) if r[10] else {},
        }
        for r in rows
    ]


def update_portfolio_settings(
    portfolio_id: str,
    cash_eur: float,
    benchmark_name: str,
    bench_perf: dict,
    bench_gics_l1: dict,
    bench_gics_l2: dict,
    bench_gics_l3: dict,
    bench_geo: dict,
    bench_fx: dict,
    actor_user: dict,
):
    if not has_permission(actor_user["role"], "can_write_fiche"):
        raise PermissionError("Action non autorisée pour un profil Read-Only.")
    con = _get_conn()
    con.execute(
        """
        UPDATE portfolios
        SET cash_eur = ?, benchmark_name = ?, bench_perf_json = ?,
            bench_gics_l1_json = ?, bench_gics_l2_json = ?, bench_gics_l3_json = ?, bench_geo_json = ?, bench_fx_json = ?
        WHERE portfolio_id = ?
        """,
        [
            float(cash_eur),
            benchmark_name,
            json.dumps(bench_perf),
            json.dumps(bench_gics_l1),
            json.dumps(bench_gics_l2),
            json.dumps(bench_gics_l3),
            json.dumps(bench_geo),
            json.dumps(bench_fx),
            portfolio_id,
        ],
    )
    con.close()
    log_event(
        actor_user["username"],
        "PORTFOLIO_UPDATED",
        f"Mise à jour paramètres & benchmark '{benchmark_name}' (Cash: {cash_eur:,.0f} €)",
        role=actor_user["role"],
    )


def get_portfolio_positions(portfolio_id: str) -> pd.DataFrame:
    init_portfolio_tables()
    con = _get_conn()
    df = con.execute(
        """
        SELECT ticker, name, quantity, average_price, currency, real_time_price,
               perf_1d, perf_wtd, perf_mtd, perf_ytd, div_yield,
               gics_l1, gics_l2, gics_l3, country,
               beta_override, max_dd_override, vol_override, var_override
        FROM portfolio_positions
        WHERE portfolio_id = ?
        ORDER BY ticker
        """,
        [portfolio_id],
    ).df()
    con.close()
    return df


def save_portfolio_positions(portfolio_id: str, portfolio_name: str, df_edited: pd.DataFrame, actor_user: dict, source_tag: str = "MANUAL_GRID"):
    if not has_permission(actor_user["role"], "can_write_fiche"):
        raise PermissionError("Action non autorisée pour un profil Read-Only.")
    con = _get_conn()
    con.execute("DELETE FROM portfolio_positions WHERE portfolio_id = ?", [portfolio_id])
    now = datetime.now()
    inserted = 0
    for _, row in df_edited.iterrows():
        tkr = str(row.get("ticker", "")).strip().upper()
        if not tkr or tkr == "NAN":
            continue
        qty = float(row.get("quantity", 0.0) or 0.0)
        avg_p = float(row.get("average_price", 0.0) or 0.0)
        rt_p = float(row["real_time_price"]) if pd.notna(row.get("real_time_price")) and float(row.get("real_time_price", 0)) > 0 else avg_p
        con.execute(
            """
            INSERT INTO portfolio_positions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                str(uuid.uuid4()),
                portfolio_id,
                tkr,
                str(row.get("name", "") or ""),
                qty,
                avg_p,
                str(row.get("currency", "EUR") or "EUR").strip(),
                rt_p,
                float(row.get("perf_1d", 0.0) or 0.0),
                float(row.get("perf_wtd", 0.0) or 0.0),
                float(row.get("perf_mtd", 0.0) or 0.0),
                float(row.get("perf_ytd", 0.0) or 0.0),
                float(row.get("div_yield", 0.0) or 0.0),
                str(row.get("gics_l1", "Non classé") or "Non classé").strip(),
                str(row.get("gics_l2", "Non classé") or "Non classé").strip(),
                str(row.get("gics_l3", "Non classé") or "Non classé").strip(),
                str(row.get("country", "Non classé") or "Non classé").strip(),
                float(row["beta_override"]) if pd.notna(row.get("beta_override")) else None,
                float(row["max_dd_override"]) if pd.notna(row.get("max_dd_override")) else None,
                float(row["vol_override"]) if pd.notna(row.get("vol_override")) else None,
                float(row["var_override"]) if pd.notna(row.get("var_override")) else None,
                now,
            ],
        )
        inserted += 1
    con.close()
    log_event(
        actor_user["username"],
        f"PORTFOLIO_POSITIONS_{source_tag}",
        f"Mise à jour de {inserted} lignes sur le portefeuille '{portfolio_name}' (Source: {source_tag})",
        role=actor_user["role"],
    )


def apply_order_execution_hook(
    portfolio_id: str,
    ticker: str,
    side: str,
    quantity: float,
    exec_price: float,
    currency: str,
    fx_rate_to_eur: float,
    actor_user: dict,
    meta: dict = None,
):
    """
    # HOOK FUTUR MODULE OMS / PASSAGE D'ORDRES :
    Met à jour automatiquement le PRU (Average Price), la quantité en position et le Cash EUR du portefeuille
    lors de l'exécution d'un ordre BUY ou SELL.
    """
    if not has_permission(actor_user["role"], "can_write_fiche"):
        raise PermissionError("Action non autorisée pour un profil Read-Only.")
    init_portfolio_tables()
    con = _get_conn()
    tkr = ticker.strip().upper()
    side = side.strip().upper()
    meta = meta or {}

    row = con.execute(
        "SELECT pos_id, quantity, average_price FROM portfolio_positions WHERE portfolio_id = ? AND ticker = ?",
        [portfolio_id, tkr],
    ).fetchone()

    trade_amount_eur = (quantity * exec_price) / (fx_rate_to_eur if fx_rate_to_eur else 1.0)
    now = datetime.now()

    if side == "BUY":
        if row:
            pos_id, old_qty, old_avg = row
            new_qty = old_qty + quantity
            new_avg = ((old_qty * old_avg) + (quantity * exec_price)) / new_qty if new_qty > 0 else exec_price
            con.execute(
                "UPDATE portfolio_positions SET quantity = ?, average_price = ?, real_time_price = ?, updated_at = ? WHERE pos_id = ?",
                [new_qty, new_avg, exec_price, now, pos_id],
            )
        else:
            con.execute(
                """
                INSERT INTO portfolio_positions VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, 0, ?, ?, ?, ?, NULL, NULL, NULL, NULL, ?)
                """,
                [
                    str(uuid.uuid4()), portfolio_id, tkr, meta.get("name", ""), quantity, exec_price,
                    currency, exec_price, meta.get("gics_l1", "Non classé"), meta.get("gics_l2", "Non classé"),
                    meta.get("gics_l3", "Non classé"), meta.get("country", "Non classé"), now
                ],
            )
        con.execute("UPDATE portfolios SET cash_eur = cash_eur - ? WHERE portfolio_id = ?", [trade_amount_eur, portfolio_id])

    elif side == "SELL":
        if not row or row[1] < quantity:
            con.close()
            raise ValueError(f"Position insuffisante sur {tkr} pour vendre {quantity} titres.")
        pos_id, old_qty, old_avg = row
        new_qty = old_qty - quantity
        if new_qty == 0:
            con.execute("DELETE FROM portfolio_positions WHERE pos_id = ?", [pos_id])
        else:
            con.execute(
                "UPDATE portfolio_positions SET quantity = ?, real_time_price = ?, updated_at = ? WHERE pos_id = ?",
                [new_qty, exec_price, now, pos_id],
            )
        con.execute("UPDATE portfolios SET cash_eur = cash_eur + ? WHERE portfolio_id = ?", [trade_amount_eur, portfolio_id])

    con.close()
    log_event(
        actor_user["username"],
        f"OMS_ORDER_{side}",
        f"Exécution {side} {quantity} {tkr} @ {exec_price} {currency} (Impact Cash: {trade_amount_eur:,.2f} €)",
        ticker=tkr,
        role=actor_user["role"],
    )

def delete_portfolio(portfolio_id: str, actor_user: dict):
    if not has_permission(actor_user["role"], "can_write_fiche"):
        raise PermissionError("Action non autorisée pour un profil Read-Only.")
    con = _get_conn()
    row = con.execute("SELECT name FROM portfolios WHERE portfolio_id = ?", [portfolio_id]).fetchone()
    p_name = row[0] if row else portfolio_id
    con.execute("DELETE FROM portfolio_positions WHERE portfolio_id = ?", [portfolio_id])
    con.execute("DELETE FROM portfolios WHERE portfolio_id = ?", [portfolio_id])
    con.close()
    log_event(
        actor_user["username"],
        "PORTFOLIO_DELETED",
        f"Suppression du portefeuille '{p_name}' ({portfolio_id})",
        role=actor_user["role"],
    )
