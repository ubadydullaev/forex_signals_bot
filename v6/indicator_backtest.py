
"""V6 — leakage-controlled indicator backtest."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from .indicator_engine import calculate_signals


def calculate_metrics(returns):
    values = pd.Series(returns).dropna().astype(float)

    if values.empty:
        return {
            "trades": 0,
            "win_rate": None,
            "profit_factor": None,
            "expectancy": None,
            "max_drawdown_pct": None,
            "sharpe_per_trade": None,
            "total_return_pct": None,
        }

    wins = values[values > 0]
    losses = values[values < 0]

    profit = float(wins.sum())
    loss = float(abs(losses.sum()))

    equity = (1 + values).cumprod()
    drawdown = (equity / equity.cummax() - 1) * 100

    std = float(values.std(ddof=1)) if len(values) > 1 else 0.0

    return {
        "trades": len(values),
        "win_rate": float((values > 0).mean() * 100),
        "profit_factor": (
            profit / loss if loss > 0
            else (float("inf") if profit > 0 else None)
        ),
        "expectancy": float(values.mean() * 100),
        "max_drawdown_pct": float(drawdown.min()),
        "sharpe_per_trade": (
            float(values.mean() / std) if std > 0 else None
        ),
        "total_return_pct": float((equity.iloc[-1] - 1) * 100),
    }


def evaluate_indicator(
    signal,
    open_prices,
    close_prices,
    holding_period=5,
    cost_bps=2.0,
):
    if holding_period < 1:
        raise ValueError("holding_period must be positive")

    if cost_bps < 0:
        raise ValueError("cost_bps cannot be negative")

    signal = pd.Series(signal).astype(float)
    entry = pd.Series(open_prices).shift(-1)
    exit_price = pd.Series(close_prices).shift(-holding_period)

    valid = (
        signal.isin([-1, 1])
        & entry.notna()
        & exit_price.notna()
        & (entry > 0)
        & (exit_price > 0)
    )

    gross = (
        exit_price[valid] / entry[valid] - 1
    ) * signal[valid]

    return (
        gross - cost_bps / 10000
    ).replace([np.inf, -np.inf], np.nan).dropna()


def run_research(
    csv_path,
    output_path="indicator_research_results.csv",
    holding_period=5,
    cost_bps=2.0,
    minimum_trades=30,
):
    path = Path(csv_path)

    if not path.is_file():
        raise FileNotFoundError(str(path))

    data = pd.read_csv(path)

    if len(data) < 500:
        raise ValueError("Kamida 500 ta tarixiy sham kerak")

    signals = calculate_signals(data)
    split = int(len(data) * 0.70)

    rows = []

    for name in signals.columns:
        returns = evaluate_indicator(
            signals[name],
            data["open"],
            data["close"],
            holding_period,
            cost_bps,
        )

        positions = np.flatnonzero(
            signals[name].isin([-1, 1]).to_numpy()
        )

        positions = positions[
            positions + holding_period < len(data)
        ]

        if len(positions) != len(returns):
            raise RuntimeError(f"Alignment error: {name}")

        # Embargo: training trade must finish before test starts.
        train_mask = positions + holding_period < split
        test_mask = positions >= split

        train = returns.iloc[np.flatnonzero(train_mask)]
        test = returns.iloc[np.flatnonzero(test_mask)]

        tm = calculate_metrics(train)
        om = calculate_metrics(test)

        eligible = (
            tm["trades"] >= minimum_trades
            and om["trades"] >= minimum_trades
        )

        pf = om["profit_factor"]
        profitable = (
            eligible
            and pf is not None
            and pf > 1
            and om["expectancy"] is not None
            and om["expectancy"] > 0
        )

        rows.append({
            "indicator": name,
            "eligible": eligible,
            "out_of_sample_profitable": profitable,
            "train_trades": tm["trades"],
            "train_win_rate": tm["win_rate"],
            "train_profit_factor": tm["profit_factor"],
            "test_trades": om["trades"],
            "test_win_rate": om["win_rate"],
            "test_profit_factor": om["profit_factor"],
            "test_expectancy_pct": om["expectancy"],
            "test_max_drawdown_pct": om["max_drawdown_pct"],
            "test_sharpe_per_trade": om["sharpe_per_trade"],
            "test_total_return_pct": om["total_return_pct"],
        })

    report = pd.DataFrame(rows)

    report = report.sort_values(
        ["out_of_sample_profitable",
         "test_profit_factor",
         "test_expectancy_pct"],
        ascending=[False, False, False],
        na_position="last",
    )

    report.to_csv(output_path, index=False)

    print("\n===== V6 INDICATOR RESEARCH =====")
    print("Candles:", len(data))
    print("Training:", split)
    print("Testing:", len(data) - split)
    print("Indicators:", len(report))
    print(
        "OOS profitable:",
        int(report["out_of_sample_profitable"].sum()),
    )
    print("Report:", output_path)
    print("\n", report.to_string(index=False))

    return report


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--csv", required=True)
    parser.add_argument(
        "--output",
        default="indicator_research_results.csv",
    )
    parser.add_argument("--holding", type=int, default=5)
    parser.add_argument("--cost-bps", type=float, default=2.0)
    parser.add_argument("--minimum-trades", type=int, default=30)

    args = parser.parse_args()

    run_research(
        args.csv,
        args.output,
        args.holding,
        args.cost_bps,
        args.minimum_trades,
    )


if __name__ == "__main__":
    main()
