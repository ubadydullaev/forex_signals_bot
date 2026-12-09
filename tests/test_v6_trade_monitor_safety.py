
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from v6 import runner


class TestV6TradeMonitorSafety(unittest.TestCase):

    def make_trade(self, side="BUY"):
        if side == "BUY":
            stop_loss = 98.0
            take_profit = 103.0
        else:
            stop_loss = 103.0
            take_profit = 98.0

        return {
            "symbol": "EURUSD",
            "side": side,
            "timeframe": "M15",
            "entry": 100.0,
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "entry_timestamp": 1000,
            "last_checked_timestamp": 1000,
            "watch_users": ["100"],
            "notified_to": [],
            "outcome": None,
            "hit_timestamp": None,
            "status": "OPEN",
        }

    def make_candle(self, timestamp, low, high):
        return SimpleNamespace(
            timestamp=timestamp,
            low=low,
            high=high,
        )

    def make_state(self, side="BUY"):
        return {
            "signals": {},
            "open_trades": {
                "EURUSD|M15|1000|BUY": self.make_trade(side)
            },
        }

    def make_stats(self):
        return {
            "delivery_failed": 0,
            "closed_tp": 0,
            "closed_sl": 0,
            "closed_ambiguous": 0,
        }

    @patch.object(runner, "send_telegram", return_value=True)
    @patch.object(runner, "save_state", return_value="new-sha")
    def test_buy_take_profit(self, mock_save, mock_send):
        state = self.make_state("BUY")
        stats = self.make_stats()

        candles = {
            "M15": [
                self.make_candle(
                    timestamp=2000,
                    low=100.0,
                    high=104.0,
                )
            ]
        }

        runner.monitor_open_trades(
            "EURUSD",
            candles,
            state,
            "old-sha",
            stats,
        )

        trade = next(iter(state["open_trades"].values()))

        self.assertEqual(trade["outcome"], "TP")
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(stats["closed_tp"], 1)
        mock_send.assert_called_once()
        self.assertGreaterEqual(mock_save.call_count, 2)

    @patch.object(runner, "send_telegram", return_value=True)
    @patch.object(runner, "save_state", return_value="new-sha")
    def test_buy_stop_loss(self, mock_save, mock_send):
        state = self.make_state("BUY")
        stats = self.make_stats()

        candles = {
            "M15": [
                self.make_candle(
                    timestamp=2000,
                    low=97.0,
                    high=100.0,
                )
            ]
        }

        runner.monitor_open_trades(
            "EURUSD",
            candles,
            state,
            "old-sha",
            stats,
        )

        trade = next(iter(state["open_trades"].values()))

        self.assertEqual(trade["outcome"], "SL")
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(stats["closed_sl"], 1)
        mock_send.assert_called_once()

    @patch.object(runner, "send_telegram", return_value=True)
    @patch.object(runner, "save_state", return_value="new-sha")
    def test_sell_take_profit(self, mock_save, mock_send):
        state = self.make_state("SELL")
        stats = self.make_stats()

        candles = {
            "M15": [
                self.make_candle(
                    timestamp=2000,
                    low=97.0,
                    high=100.0,
                )
            ]
        }

        runner.monitor_open_trades(
            "EURUSD",
            candles,
            state,
            "old-sha",
            stats,
        )

        trade = next(iter(state["open_trades"].values()))

        self.assertEqual(trade["outcome"], "TP")
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(stats["closed_tp"], 1)
        mock_send.assert_called_once()

    @patch.object(runner, "send_telegram", return_value=True)
    @patch.object(runner, "save_state", return_value="new-sha")
    def test_sell_stop_loss(self, mock_save, mock_send):
        state = self.make_state("SELL")
        stats = self.make_stats()

        candles = {
            "M15": [
                self.make_candle(
                    timestamp=2000,
                    low=100.0,
                    high=104.0,
                )
            ]
        }

        runner.monitor_open_trades(
            "EURUSD",
            candles,
            state,
            "old-sha",
            stats,
        )

        trade = next(iter(state["open_trades"].values()))

        self.assertEqual(trade["outcome"], "SL")
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(stats["closed_sl"], 1)
        mock_send.assert_called_once()

    @patch.object(runner, "send_telegram", return_value=True)
    @patch.object(runner, "save_state", return_value="new-sha")
    def test_both_levels_touched_is_ambiguous(
        self,
        mock_save,
        mock_send,
    ):
        state = self.make_state("BUY")
        stats = self.make_stats()

        candles = {
            "M15": [
                self.make_candle(
                    timestamp=2000,
                    low=97.0,
                    high=104.0,
                )
            ]
        }

        runner.monitor_open_trades(
            "EURUSD",
            candles,
            state,
            "old-sha",
            stats,
        )

        trade = next(iter(state["open_trades"].values()))

        self.assertEqual(trade["outcome"], "AMBIGUOUS")
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(stats["closed_ambiguous"], 1)
        self.assertEqual(stats["closed_tp"], 0)
        self.assertEqual(stats["closed_sl"], 0)

        mock_send.assert_called_once()

        message = mock_send.call_args.args[1]
        self.assertIn("NOANIQ NATIJA", message)
        self.assertIn("Aniqlab bo'lmaydi", message)

    @patch.object(runner, "send_telegram")
    @patch.object(runner, "save_state")
    def test_entry_candle_is_not_used_for_outcome(
        self,
        mock_save,
        mock_send,
    ):
        state = self.make_state("BUY")
        stats = self.make_stats()

        # Entry shamining o'zida TP va SL ikkalasi tegadi.
        candles = {
            "M15": [
                self.make_candle(
                    timestamp=1000,
                    low=97.0,
                    high=104.0,
                )
            ]
        }

        runner.monitor_open_trades(
            "EURUSD",
            candles,
            state,
            "old-sha",
            stats,
        )

        trade = next(iter(state["open_trades"].values()))

        self.assertIsNone(trade["outcome"])
        self.assertEqual(trade["status"], "OPEN")
        self.assertEqual(stats["closed_tp"], 0)
        self.assertEqual(stats["closed_sl"], 0)
        self.assertEqual(stats["closed_ambiguous"], 0)

        mock_save.assert_not_called()
        mock_send.assert_not_called()

    def test_active_trade_blocks_same_symbol_timeframe(self):
        state = self.make_state("BUY")

        self.assertTrue(
            runner.has_active_trade(
                state,
                "EURUSD",
                "M15",
            )
        )

        self.assertFalse(
            runner.has_active_trade(
                state,
                "EURUSD",
                "H1",
            )
        )

        self.assertFalse(
            runner.has_active_trade(
                state,
                "GBPUSD",
                "M15",
            )
        )


if __name__ == "__main__":
    unittest.main()
