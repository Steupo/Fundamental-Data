import numpy as np


def calculate_max_drawdown(returns, initial_nav: float = 100.0) -> dict:
    clean = [float(r) for r in returns if r is not None and np.isfinite(float(r))]
    if not clean:
        return {"final_nav": float(initial_nav), "max_drawdown": np.nan, "nav_series": [float(initial_nav)]}

    nav = float(initial_nav)
    peak = float(initial_nav)
    max_drawdown = 0.0
    nav_series = [nav]

    for r in clean:
        nav = nav * (1.0 + r)
        nav_series.append(nav)
        if nav > peak:
            peak = nav
        drawdown = (nav - peak) / peak if peak > 0 else 0.0
        if drawdown < max_drawdown:
            max_drawdown = drawdown

    return {
        "final_nav": nav,
        "max_drawdown": max_drawdown,
        "nav_series": nav_series,
    }


if __name__ == "__main__":
    monthly_returns = [
        0.025, 0.018, -0.042, -0.035, 0.012,
        0.028, -0.015, 0.031, -0.050, 0.008, 0.022, 0.015,
    ]
    res = calculate_max_drawdown(monthly_returns)
    print(f"Maximum Drawdown: {round(res['max_drawdown'] * 100, 4)}%")
