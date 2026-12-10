
"""Historical backtest for the 50-indicator ensemble gate.

CSV columns: open, high, low, close, volume.
Optional timestamp column must be chronological.
Entry: next candle open.
Exit: close after the selected holding period.
"""

import argparse

import numpy as np
import pandas as pd

from .indicator_engine import calculate_signals
from .indicator_ensemble import evaluate_vote_row


def trade_return(side, entry, exit_price, cost_bps):
    if entry <= 0 or exit_price <= 0:
        raise ValueError("Prices must be positive")

    direction = 1.0 if side == "BUY" else -1.0
    gross = ((exit_price / entry) - 1.0) * direction
    return gross - cost_bps / 10000.0


def metrics(returns):
    values = pd.Series(returns, dtype=float).dropna()

    if values.empty:
        return {
            "trades": 0,
            "win_rate_pct": None,
            "profit_factor": None,
            "expectancy_pct": None,
            "max_drawdown_pct": None,
            "total_return_pct": None,
        }

    wins = values[values > 0]
    losses = values[values < 0]

    gross_profit = float(wins.sum())
    gross_loss = float(abs(losses.sum()))

    equity = (1.0 + values).cumprod()
    drawdown = equity / equity.cummax() - 1.0

    if gross_loss > 0:
        profit_factor = gross_profit / gross_loss
    elif gross_profit > 0:
        profit_factor = float("inf")
    else:
        profit_factor = None

    return {
        "trades": int(len(values)),
        "win_rate_pct": float((values > 0).mean() * 100),
        "profit_factor": profit_factor,
        "expectancy_pct": float(values.mean() * 100),
        "max_drawdown_pct": float(drawdown.min() * 100),
        "total_return_pct": float((equity.iloc[-1] - 1) * 100),
    }


def run_backtest(
    csv_path,
    output_path="ensemble_backtest_results.csv",
    holding_period=5,
    cost_bps=2.0,
):
    if holding_period < 1:
        raise ValueError("holding_period must be at least 1")

    if cost_bps < 0:
        raise ValueError("cost_bps cannot be negative")

    data = pd.read_csv(csv_path)

    if len(data) < 1000:
        raise ValueError("At least 1000 candles are required")

    signals = calculate_signals(data)
    split = int(len(data) * 0.70)

    trades = []
    index = 0
    last_index = len(data) - holding_period - 1

    # Do not open overlapping positions.
    while index <= last_index:
        vote = evaluate_vote_row(signals.iloc[index])

        if not vote["confirmed"]:
            index += 1
            continue

        side = vote["direction"]
        entry_index = index + 1
        exit_index = index + holding_period

        entry = float(data.iloc[entry_index]["open"])
        exit_price = float(data.iloc[exit_index]["close"])

        result = trade_return(
            side,
            entry,
            exit_price,
            cost_bps,
        )

        trades.append({
            "signal_index": index,
            "entry_index": entry_index,
            "exit_index": exit_index,
            "side": side,
            "return_pct": result * 100,
            "available_indicators": vote["available"],
            "active_groups": vote["active_groups"],
            "agreeing_groups": vote["agreeing_groups"],
            "agreement_pct": vote["agreement"] * 100,
        })

        index = exit_index + 1

    # Exclude trades that cross the train/test boundary.
    train = [
        trade for trade in trades
        if trade["exit_index"] < split
    ]
    test = [
        trade for trade in trades
        if trade["entry_index"] >= split
    ]

    train_metrics = metrics(
        [trade["return_pct"] / 100 for trade in train]
    )
    test_metrics = metrics(
        [trade["return_pct"] / 100 for trade in test]
    )

    report = pd.DataFrame(trades)
    report.to_csv(output_path, index=False)

    print("\n===== 50 INDICATOR ENSEMBLE BACKTEST =====")
    print("Candles:", len(data))
    print("Training candles:", split)
    print("Testing candles:", len(data) - split)
    print("All completed trades:", len(trades))
    print("Training metrics:", train_metrics)
    print("Out-of-sample metrics:", test_metrics)
    print("Trade report:", output_path)

    return {
        "train": train_metrics,
        "test": test_metrics,
        "trades": trades,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", required=True)
    parser.add_argument(
        "--output",
        default="ensemble_backtest_results.csv",
    )
    parser.add_argument("--holding", type=int, default=5)
    parser.add_argument("--cost-bps", type=float, default=2.0)

    args = parser.parse_args()

    run_backtest(
        args.csv,
        args.output,
        args.holding,
        args.cost_bps,
    )


if __name__ == "__main__":
    main()
  
