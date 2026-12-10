
"""V6 — Indicator historical research and walk-forward evaluation.

Input CSV columns:
open, high, low, close, volume
Optional: timestamp

Entry: next candle open.
Exit: close after configured holding period.
This is a research estimate, not broker execution.
"""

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
            "sharpe": None,
            "total_return_pct": None,
        }

    wins = values[values > 0]
    losses = values[values < 0]

    gross_profit = float(wins.sum())
    gross_loss = float(abs(losses.sum()))

    equity = (1.0 + values).cumprod()
    peak = equity.cummax()
    drawdown = (equity / peak - 1.0) * 100.0

    std = float(values.std(ddof=1)) if len(values) > 1 else 0.0
    sharpe = (
        float(values.mean() / std * np.sqrt(252))
        if std > 0 else None
    )

    return {
        "trades": int(len(values)),
        "win_rate": float((values > 0).mean() * 100),
        "profit_factor": (
            gross_profit / gross_loss if gross_loss > 0
            else (float("inf") if gross_profit > 0 else None)
        ),
        "expectancy": float(values.mean() * 100),
        "max_drawdown_pct": float(drawdown.min()),
        "sharpe": sharpe,
        "total_return_pct": float((equity.iloc[-1] - 1) * 100),
    }


def evaluate_indicator(
    signal,
    open_prices,
    close_prices,
    holding_period=5,
    cost_bps=2.0,
):
    """Evaluate one indicator without entering on its signal candle."""

    if holding_period < 1:
        raise ValueError("holding_period must be at least 1")

    if cost_bps < 0:
        raise ValueError("cost_bps cannot be negative")

    signal = pd.Series(signal).astype(float)

    # Signal is known only after candle close.
    # Entry occurs at the next candle open.
    entry = pd.Series(open_prices).shift(-1)

    # Exit at close after holding_period candles from entry.
    exit_price = pd.Series(close_prices).shift(-holding_period)

    valid = (
        signal.isin([-1, 1])
        & entry.notna()
        & exit_price.notna()
        & (entry > 0)
        & (exit_price > 0)
    )

    gross_return = (
        exit_price[valid] / entry[valid] - 1.0
    ) * signal[valid]

    # Approximate round-trip trading cost.
    net_return = gross_return - (cost_bps / 10000.0)

    return net_return.replace([np.inf, -np.inf], np.nan).dropna()


def run_research(
    csv_path,
    output_path="indicator_research_results.csv",
    holding_period=5,
    cost_bps=2.0,
    minimum_trades=30,
):
    path = Path(csv_path)

    if not path.is_file():
        raise FileNotFoundError(f"CSV not found: {path}")

    data = pd.read_csv(path)

    if len(data) < 500:
        raise ValueError(
            f"At least 500 candles required; received {len(data)}"
        )

    signals = calculate_signals(data)

    # Chronological split. No random shuffle.
    split = int(len(data) * 0.70)

    if split <= holding_period:
        raise ValueError("Insufficient training history")

    rows = []

    for name in signals.columns:
        returns = evaluate_indicator(
            signals[name],
            data["open"],
            data["close"],
            holding_period=holding_period,
            cost_bps=cost_bps,
        )

        # Split return records by their original signal timestamp.
        signal_positions = np.flatnonzero(
            signals[name].isin([-1, 1]).to_numpy()
        )

        valid_positions = signal_positions[
            signal_positions + holding_period < len(data)
        ]

        if len(valid_positions) != len(returns):
            raise RuntimeError(
                f"Return alignment error for {name}"
            )

        train_mask = valid_positions < split
        test_mask = valid_positions >= split

        train = returns.iloc[np.flatnonzero(train_mask)]
        test = returns.iloc[np.flatnonzero(test_mask)]

        train_metrics = calculate_metrics(train)
        test_metrics = calculate_metrics(test)

        # Full period is diagnostic only.
        full_metrics = calculate_metrics(returns)

        enough_data = (
            train_metrics["trades"] >= minimum_trades
            and test_metrics["trades"] >= minimum_trades
        )

        pf = test_metrics["profit_factor"]
        profitable_test = (
            pf is not None and pf > 1.0
            and test_metrics["expectancy"] is not None
            and test_metrics["expectancy"] > 0
        )

        rows.append({
            "indicator": name,
            "eligible": enough_data,
            "out_of_sample_profitable": (
                enough_data and profitable_test
            ),
            "train_trades": train_metrics["trades"],
            "train_win_rate": train_metrics["win_rate"],
            "train_profit_factor": train_metrics["profit_factor"],
            "train_expectancy_pct": train_metrics["expectancy"],
            "test_trades": test_metrics["trades"],
            "test_win_rate": test_metrics["win_rate"],
            "test_profit_factor": test_metrics["profit_factor"],
            "test_expectancy_pct": test_metrics["expectancy"],
            "test_max_drawdown_pct": test_metrics["max_drawdown_pct"],
            "test_sharpe": test_metrics["sharpe"],
            "test_total_return_pct": test_metrics["total_return_pct"],
            "full_trades": full_metrics["trades"],
        })

    report = pd.DataFrame(rows)

    report = report.sort_values(
        by=[
            "out_of_sample_profitable",
            "test_profit_factor",
            "test_expectancy_pct",
        ],
        ascending=[False, False, False],
        na_position="last",
    )

    report.to_csv(output_path, index=False)

    print("=" * 55)
    print("V6 — 50 INDICATOR RESEARCH REPORT")
    print("=" * 55)
    print(f"Historical candles: {len(data)}")
    print(f"Training candles: {split}")
    print(f"Test candles: {len(data) - split}")
    print(f"Holding period: {holding_period}")
    print(f"Round-trip cost: {cost_bps} bps")
    print(f"Indicators tested: {len(report)}")
    print(
        "OOS profitable:",
        int(report["out_of_sample_profitable"].sum()),
    )
    print(f"Saved: {output_path}")
    print("=" * 55)

    columns = [
        "indicator",
        "test_trades",
        "test_win_rate",
        "test_profit_factor",
        "test_expectancy_pct",
        "out_of_sample_profitable",
    ]

    print(report[columns].to_string(index=False))

    return report


def main():
    parser = argparse.ArgumentParser(
        description="V6 50-indicator historical research"
    )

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
        csv_path=args.csv,
        output_path=args.output,
        holding_period=args.holding,
        cost_bps=args.cost_bps,
        minimum_trades=args.minimum_trades,
    )


if __name__ == "__main__":
    main()
  
