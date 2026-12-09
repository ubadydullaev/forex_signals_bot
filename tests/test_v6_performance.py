import unittest

from v6.performance import (
    format_trade_performance_report,
    summarize_trade_performance,
)


class TestV6Performance(unittest.TestCase):

    def setUp(self):
        self.state = {
            "open_trades": {
                "trade1": {
                    "symbol": "EURUSD",
                    "timeframe": "M15",
                    "entry": 1.1000,
                    "stop_loss": 1.0990,
                    "take_profit": 1.1015,
                    "outcome": "TP",
                    "status": "CLOSED",
                },
                "trade2": {
                    "symbol": "EURUSD",
                    "timeframe": "M15",
                    "entry": 1.1000,
                    "stop_loss": 1.1010,
                    "take_profit": 1.0985,
                    "outcome": "SL",
                    "status": "CLOSED",
                },
                "trade3": {
                    "symbol": "XAUUSD",
                    "timeframe": "M30",
                    "entry": 2000.0,
                    "stop_loss": 1990.0,
                    "take_profit": 2015.0,
                    "outcome": "AMBIGUOUS",
                    "status": "CLOSED",
                },
                "trade4": {
                    "symbol": "XAUUSD",
                    "timeframe": "M30",
                    "entry": 2000.0,
                    "stop_loss": 1990.0,
                    "take_profit": 2015.0,
                    "outcome": None,
                    "status": "OPEN",
                },
            }
        }

    def test_win_rate_excludes_ambiguous_and_open(self):
        total = summarize_trade_performance(self.state)["total"]

        self.assertEqual(total["tp"], 1)
        self.assertEqual(total["sl"], 1)
        self.assertEqual(total["ambiguous"], 1)
        self.assertEqual(total["open"], 1)
        self.assertEqual(total["win_rate"], 50.0)

    def test_average_r(self):
        total = summarize_trade_performance(self.state)["total"]
        self.assertAlmostEqual(total["average_r"], 0.25)

    def test_symbol_breakdown(self):
        report = summarize_trade_performance(self.state)

        self.assertEqual(
            report["by_symbol"]["EURUSD"]["win_rate"],
            50.0,
        )
        self.assertEqual(
            report["by_symbol"]["XAUUSD"]["ambiguous"],
            1,
        )

    def test_timeframe_breakdown(self):
        report = summarize_trade_performance(self.state)

        self.assertEqual(
            report["by_timeframe"]["M30"]["open"],
            1,
        )

    def test_empty_state(self):
        report = summarize_trade_performance({"open_trades": {}})

        self.assertIsNone(report["total"]["win_rate"])
        self.assertIsNone(report["total"]["average_r"])

    def test_report_discloses_limitations(self):
        report = format_trade_performance_report(self.state)

        self.assertIn("AMBIGUOUS", report)
        self.assertIn("Spread, komissiya", report)
        self.assertIn("broker ijrosi", report)


if __name__ == "__main__":
    unittest.main()
      
