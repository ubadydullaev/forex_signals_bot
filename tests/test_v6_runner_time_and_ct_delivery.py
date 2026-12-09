
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from v6 import runner


class TestV6TimeAndCountertrendDelivery(unittest.TestCase):

    def make_candles(self):
        # M15 sham: 2026-12-09 09:20 UTC da ochilgan,
        # 09:35 UTC da yopilgan.
        timestamp = int(
            datetime(
                2026, 12, 9, 9, 20,
                tzinfo=timezone.utc,
            ).timestamp() * 1000
        )

        return {
            "M15": [
                SimpleNamespace(
                    timestamp=timestamp,
                    is_closed=True,
                    open=1.26500,
                    high=1.26600,
                    low=1.26300,
                    close=1.26400,
                )
            ]
        }

    def make_countertrend_result(self):
        signal = SimpleNamespace(
            symbol="GBPUSD",
            timeframe="M15-CT",
            side="SELL",
            entry=1.26400,
            stop_loss=1.26600,
            take_profit=1.26100,
            risk_reward=1.5,
            confidence=80.0,
            reason="COUNTER-TREND SHORT-TERM",
        )

        return SimpleNamespace(
            signal=signal,
            trend="SHORT-TERM | MTF: BULLISH",
            strength=80.0,
        )

    def test_runner_uses_correct_broker_and_uzbek_time(self):
        text = runner.get_signal_time_text(
            self.make_candles()
        )

        self.assertIn("O‘zbekiston vaqti", text)
        self.assertIn("ForexClub MT5 vaqti", text)

        # 09:35 UTC = 14:35 Uzbekistan
        # 09:35 UTC = 11:35 Athens (winter)
        self.assertIn("14:35", text)
        self.assertIn("11:35", text)

    def test_countertrend_is_formatted_for_admin_and_users(self):
        result = self.make_countertrend_result()
        candles = self.make_candles()

        with patch.object(runner, "ADMIN_ID", "100"):
            admin_message = runner.format_signal_for_user(
                result,
                "100",
                candles,
            )

            user_message = runner.format_signal_for_user(
                result,
                "200",
                candles,
            )

        for message in (admin_message, user_message):
            self.assertIn("COUNTER-TREND", message)
            self.assertIn("QARAMA-QARSHI", message)
            self.assertIn("M15-CT", message)
            self.assertIn("14:35", message)
            self.assertIn("11:35", message)
            self.assertIn("SL:", message) if "SL:" in message else self.assertIn("Stop Loss:", message)

        self.assertIn("Entry:", admin_message)
        self.assertIn("Kirish zonasi:", user_message)
        self.assertIn("TP:", user_message)


if __name__ == "__main__":
    unittest.main()
