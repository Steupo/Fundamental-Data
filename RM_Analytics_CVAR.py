import numpy as np


def calculate_tail_risk(returns, confidence_level: float = 0.95) -> dict:
    clean = [float(r) for r in returns if r is not None and np.isfinite(float(r))]
    if not clean:
        return {"var": np.nan, "cvar": np.nan}

    sorted_returns = sorted(clean)
    tail_count = max(1, int(len(sorted_returns) * (1.0 - confidence_level)))
    tail_count = min(tail_count, len(sorted_returns))

    var_val = float(sorted_returns[tail_count - 1])
    tail_losses = sorted_returns[:tail_count]
    cvar_val = float(sum(tail_losses) / len(tail_losses))
    return {"var": var_val, "cvar": cvar_val}


if __name__ == "__main__":
    monthly_returns = [
        0.018, -0.025, 0.032, 0.005, -0.041, 0.012, 0.028, -0.015, 0.009, -0.058,
        0.021, 0.014, -0.008, 0.035, -0.019, 0.011, -0.031, 0.024, -0.004, 0.017,
        0.015, -0.012, 0.029, 0.007, -0.046, 0.019, 0.022, -0.018, 0.004, -0.027,
        0.026, 0.011, -0.009, 0.031, -0.022, 0.013, -0.034, 0.020, -0.002, 0.016,
    ]
    metrics = calculate_tail_risk(monthly_returns, confidence_level=0.95)
    print(f"Historical VaR (95%): {round(metrics['var'] * 100, 2)}%")
    print(f"Expected Shortfall / CVaR (95%): {round(metrics['cvar'] * 100, 2)}%")
