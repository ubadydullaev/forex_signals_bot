
import unittest

import numpy as np
import pandas as pd

from v6.indicator_registry import INDICATORS, INDICATOR_COUNT
from v6.indicator_engine import calculate_signals, validate_candles
from v6.indicator_backtest import (
    calculate_metrics,
    evaluate_indicator,
)


def make_data(size=800):
    rng = np.random.default_rng(42)
    returns = rng.normal(0.0001, 0.003, size)
    close = 2000 * np.exp(np.cumsum(returns))

    open_price = np.roll(close, 1)
    open_price[0] = close[0]

    high = np.maximum(open_price, close) * 1.001
    low = np.minimum(open_price, close) * 0.999

    return pd.DataFrame({
        "timestamp": pd.date_range(
            "2024-01-01", periods=size, freq="h", tz="UTC"
        ),
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
        "volume": rng.uniform(100, 1000, size),
    })


class TestIndicatorResearch(unittest.TestCase):

    def test_registry_has_50_indicators(self):
        self.assertEqual(INDICATOR_COUNT, 50)
        self.assertEqual(len(INDICATORS), 50)

    def test_indicator_names_are_unique(self):
        names = [name for name, _ in INDICATORS]
        self.assertEqual(len(names), len(set(names)))

    def test_engine_returns_50_columns(self):
        signals = calculate_signals(make_data())
        self.assertEqual(signals.shape[1], 50)

    def test_signals_have_only_valid_values(self):
        signals = calculate_signals(make_data())

        for column in signals.columns:
            values = signals[column].dropna().unique()
            self.assertTrue(
                set(values).issubset({-1.0, 0.0, 1.0}),
                msg=f"Invalid signal in {column}",
            )

    def test_engine_rejects_missing_columns(self):
        with self.assertRaises(ValueError):
            calculate_signals(pd.DataFrame({
                "open": [1],
                "close": [1],
            }))

    def test_engine_rejects_invalid_ohlc(self):
        data = make_data(20)
        data.loc[5, "high"] = 1

        with self.assertRaises(ValueError):
            validate_candles(data)

    def test_engine_does_not_use_future_candles(self):
        data = make_data(500)

        full = calculate_signals(data)
        partial = calculate_signals(data.iloc[:400])

        pd.testing.assert_series_equal(
            full.iloc[399],
            partial.iloc[-1],
            check_names=False,
        )

    def test_backtest_enters_after_signal_candle(self):
        signals = pd.Series([1, 0, 0, 0])
        opens = pd.Series([100, 100, 100, 100])
        closes = pd.Series([100, 105, 106, 107])

        result = evaluate_indicator(
            signals,
            opens,
            closes,
            holding_period=2,
            cost_bps=0,
        )

        self.assertEqual(len(result), 1)
        self.assertAlmostEqual(result.iloc[0], 0.06)

    def test_backtest_applies_cost(self):
        result = evaluate_indicator(
            pd.Series([1, 0, 0]),
            pd.Series([100, 100, 100]),
            pd.Series([100, 101, 102]),
            holding_period=1,
            cost_bps=10,
        )

        self.assertAlmostEqual(result.iloc[0], 0.009)

    def test_metrics(self):
        result = calculate_metrics(
            [0.02, -0.01, 0.03, -0.01]
        )

        self.assertEqual(result["trades"], 4)
        self.assertAlmostEqual(result["win_rate"], 50)
        self.assertGreater(result["profit_factor"], 1)

    def test_invalid_holding_period(self):
        with self.assertRaises(ValueError):
            evaluate_indicator(
                [1], [100], [101], holding_period=0
            )


if __name__ == "__main__":
    unittest.main()
          
