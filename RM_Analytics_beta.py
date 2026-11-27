import pandas as pd


def betacontributioncalculation(betacontrib: dict) -> float:
    return float(betacontrib["weight"]) * float(betacontrib["beta_3y_w_adj"])


def compute_portfolio_and_gics_beta(positions_records: list[dict]) -> tuple[float, dict[str, float]]:
    portfolio_beta = 0.0
    sector_beta: dict[str, float] = {}

    for pos in positions_records:
        weight = float(pos.get("weight", 0.0) or 0.0)
        beta = pos.get("beta_3y_w_adj")
        if beta is None or pd.isna(beta):
            continue
        contrib = weight * float(beta)
        portfolio_beta += contrib
        sector = str(pos.get("gics") or "Non classé").strip() or "Non classé"
        sector_beta[sector] = sector_beta.get(sector, 0.0) + contrib

    sector_beta_rounded = {k: round(v, 4) for k, v in sorted(sector_beta.items(), key=lambda x: -abs(x[1]))}
    return round(portfolio_beta, 4), sector_beta_rounded


if __name__ == "__main__":
    sample_portfolio = [
        {"ticker": "NVDA US Equity", "name": "NVIDIA Corp", "gics": "Semiconductors", "weight": 0.055, "beta_3y_w_adj": 1.62},
        {"ticker": "AAPL US Equity", "name": "Apple Inc", "gics": "Technology Hardware", "weight": 0.048, "beta_3y_w_adj": 1.10},
        {"ticker": "ASML NA Equity", "name": "ASML Holding NV", "gics": "Semiconductors", "weight": 0.042, "beta_3y_w_adj": 1.32},
        {"ticker": "MC FP Equity", "name": "LVMH Moet Hennessy", "gics": "Textiles & Luxury", "weight": 0.035, "beta_3y_w_adj": 1.04},
        {"ticker": "7974 JP Equity", "name": "Nintendo Co Ltd", "gics": "Entertainment", "weight": 0.020, "beta_3y_w_adj": 0.65},
    ]
    p_beta, s_beta = compute_portfolio_and_gics_beta(sample_portfolio)
    print(f"FCP Beta (3Y W Adj): {p_beta}")
    print(f"GICS Sector Breakdown: {s_beta}")
