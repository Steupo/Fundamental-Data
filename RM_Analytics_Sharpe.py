import math
import numpy as np


def calculate_variance(returns, mean: float) -> float:
    clean = [float(r) for r in returns if r is not None and np.isfinite(float(r))]
    if not clean:
        return np.nan
    sum_squared_diff = sum((r - mean) ** 2 for r in clean)
    return sum_squared_diff / len(clean)


def compute_sharpe_from_returns(returns, annual_rf: float = 0.025, periods_per_year: int = 260) -> dict:
    clean = [float(r) for r in returns if r is not None and np.isfinite(float(r))]
    if len(clean) < 2:
        return {"mean": np.nan, "ann_return": np.nan, "ann_vol": np.nan, "sharpe": np.nan}

    mean_p = sum(clean) / len(clean)
    var_p = calculate_variance(clean, mean_p)
    vol_p = math.sqrt(var_p) if var_p and var_p > 0 else 0.0
    ann_return = (1.0 + mean_p) ** periods_per_year - 1.0
    ann_vol = vol_p * math.sqrt(periods_per_year)
    sharpe = (ann_return - annual_rf) / ann_vol if ann_vol > 0 else np.nan
    return {
        "mean": mean_p,
        "ann_return": ann_return,
        "ann_vol": ann_vol,
        "sharpe": sharpe,
    }


if __name__ == "__main__":
    sample_monthly = [0.015, -0.008, 0.022, 0.011, -0.014, 0.019, 0.005, -0.003, 0.028, 0.012, -0.009, 0.016]
    out = compute_sharpe_from_returns(sample_monthly, annual_rf=0.035, periods_per_year=12)
    print(f"Portfolio Annualized Return : {round(out['ann_return'] * 100, 4)}%")
    print(f"Portfolio Annualized Volatility : {round(out['ann_vol'] * 100, 4)}%")
    print(f"Portfolio Sharpe Ratio : {round(out['sharpe'], 4)}")
