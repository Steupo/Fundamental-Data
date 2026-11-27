import numpy as np


def calculate_historical_var(returns, confidence_level: float = 0.95) -> float:
    clean = [float(r) for r in returns if r is not None and np.isfinite(float(r))]
    if not clean:
        return np.nan
    sorted_returns = sorted(clean)
    tail_percent = 1.0 - confidence_level
    index = max(0, min(len(sorted_returns) - 1, int(len(sorted_returns) * tail_percent)))
    return float(sorted_returns[index])


if __name__ == "__main__":
    monthly_returns = [
        0.018, -0.025, 0.032, 0.005, -0.041,
        0.012, 0.028, -0.015, 0.009, -0.052,
        0.021, 0.014, -0.008, 0.035, -0.019,
        0.011, -0.031, 0.024, -0.004, 0.017,
    ]
    v95 = calculate_historical_var(monthly_returns, confidence_level=0.95)
    print(f"Historical VaR (95%): {round(v95 * 100, 2)}%")
