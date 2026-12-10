
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from v6.indicator_registry import INDICATORS, INDICATOR_NAMES
from v6.indicator_ensemble import (
    evaluate_vote_row,
    apply_ensemble_filter,
)
from v6.models import AnalysisResult, Signal


def make_vote_row(buy_groups=(), sell_groups=()):
    values = {
        name: np.nan
        for name in INDICATOR_NAMES
    }

    for name, group in INDICATORS:
        if group in buy_groups:
            values[name] = 1.0
        elif group in sell_groups:
            values[name] = -1.0

    return pd.Series(values)


def make_result(side):
    signal = Signal(
        symbol="XAUUSD",
        timeframe="M15",
        side=side,
        entry=2000.0,
        stop_loss=1990.0 if side == "BUY" else 2010.0,
        take_profit=2020.0 if side == "BUY" else 1980.0,
        risk_reward=2.0,
        confidence=80.0,
        reason="Original V6 signal",
    )

    return AnalysisResult(
        symbol="XAUUSD",
        timeframe="M15",
        signal=signal,
        trend="BULLISH",
        strength=85.0,
        reasons=("Original V6 confirmation",),
    )


class TestIndicatorEnsemble(unittest.TestCase):

    def test_four_groups_can_confirm_buy(self):
        row = make_vote_row(
            buy_groups={
                "Trend",
                "Momentum",
                "Volatility",
                "Breakout",
            }
        )

        result = evaluate_vote_row(row)

        self.assertTrue(result["confirmed"])
        self.assertEqual(result["direction"], "BUY")
        self.assertGreaterEqual(result["available"], 30)
        self.assertGreaterEqual(result["agreeing_groups"], 4)

    def test_four_groups_can_confirm_sell(self):
        row = make_vote_row(
            sell_groups={
                "Trend",
                "Momentum",
                "Volatility",
                "Breakout",
            }
        )

        result = evaluate_vote_row(row)

        self.assertTrue(result["confirmed"])
        self.assertEqual(result["direction"], "SELL")

    def test_three_groups_are_not_enough(self):
        row = make_vote_row(
            buy_groups={
                "Trend",
                "Momentum",
                "Volatility",
            }
        )

        result = evaluate_vote_row(row)

        self.assertFalse(result["confirmed"])
        self.assertEqual(result["direction"], "HOLD")

    def test_opposing_groups_can_block_confirmation(self):
        row = make_vote_row(
            buy_groups={"Trend", "Momentum", "Volatility"},
            sell_groups={"Breakout", "Volume", "Structure"},
        )

        result = evaluate_vote_row(row)

        self.assertFalse(result["confirmed"])

    def test_risk_group_does_not_vote_directionally(self):
        row = make_vote_row(
            buy_groups={
                "Trend",
                "Momentum",
                "Volatility",
            },
            sell_groups={"Risk"},
        )

        result = evaluate_vote_row(row)

        self.assertFalse(result["confirmed"])
        self.assertEqual(result["active_groups"], 3)

    @patch("v6.indicator_ensemble.evaluate_candles")
    def test_confirmed_buy_is_allowed(self, mocked):
        mocked.return_value = {
            "confirmed": True,
            "direction": "BUY",
            "available": 40,
            "buy_groups": 5,
            "sell_groups": 1,
            "agreement": 0.8333,
            "group_votes": {
                "Trend": 1,
                "Momentum": 1,
                "Volatility": 1,
                "Breakout": 1,
                "Volume": 1,
                "Structure": -1,
            },
        }

        result = make_result("BUY")
        filtered = apply_ensemble_filter([result], [object()])

        self.assertEqual(filtered[0].signal.side, "BUY")
        self.assertEqual(filtered[0].signal.entry, 2000.0)
        self.assertIn("50I GATE PASSED", filtered[0].signal.reason)

    @patch("v6.indicator_ensemble.evaluate_candles")
    def test_unconfirmed_signal_becomes_hold(self, mocked):
        mocked.return_value = {
            "confirmed": False,
            "direction": "HOLD",
            "available": 20,
            "buy_groups": 2,
            "sell_groups": 1,
            "agreement": 0.6667,
            "group_votes": {},
        }

        result = make_result("BUY")
        filtered = apply_ensemble_filter([result], [object()])

        signal = filtered[0].signal

        self.assertEqual(signal.side, "HOLD")
        self.assertIsNone(signal.entry)
        self.assertIsNone(signal.stop_loss)
        self.assertIsNone(signal.take_profit)
        self.assertIsNone(signal.risk_reward)
        self.assertEqual(signal.confidence, 0.0)

    @patch("v6.indicator_ensemble.evaluate_candles")
    def test_opposite_ensemble_direction_blocks_signal(self, mocked):
        mocked.return_value = {
            "confirmed": True,
            "direction": "SELL",
            "available": 40,
            "buy_groups": 1,
            "sell_groups": 5,
            "agreement": 0.8333,
            "group_votes": {},
        }

        result = make_result("BUY")
        filtered = apply_ensemble_filter([result], [object()])

        self.assertEqual(filtered[0].signal.side, "HOLD")


if __name__ == "__main__":
    unittest.main()
  
