import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from v6.telegram_format import (
    format_signal_times,
    get_signal_type_line,
)


class TestSignalFormatting(unittest.TestCase):

    def make_result(self, timeframe, side="BUY", trend="SHORT-TERM | MTF: BULLISH"):
        return SimpleNamespace(
            signal=SimpleNamespace(
                timeframe=timeframe,
                side=side,
            ),
            trend=trend,
        )

    def test_countertrend_label(self):
        result = self.make_result(
            "M15-CT",
            side="SELL",
            trend="SHORT-TERM | MTF: BULLISH",
        )

        text = get_signal_type_line(result)

        self.assertIn("COUNTER-TREND", text)
        self.assertIn("QARAMA-QARSHI", text)
        self.assertIn("🔻", text)

    def test_short_term_aligned_label(self):
        result = self.make_result(
            "M15-ST",
            side="BUY",
            trend="SHORT-TERM | MTF: BULLISH",
        )

        text = get_signal_type_line(result)

        self.assertIn("QISQA MUDDATLI SIGNAL", text)
        self.assertIn("Asosiy yo‘nalish bo‘yicha", text)

    def test_main_signal_label(self):
        result = self.make_result(
            "M15",
            side="BUY",
            trend="BULLISH",
        )

        self.assertIn(
            "ASOSIY YO‘NALISH SIGNALI",
            get_signal_type_line(result),
        )

    def test_signal_time_contains_both_clocks(self):
        # 2026-12-09 09:35 UTC da yopilgan M15 sham.
        close_time = datetime(
            2026, 12, 9, 9, 35,
            tzinfo=timezone.utc,
        )

        open_time_ms = int(
            close_time.timestamp() * 1000
        ) - 15 * 60 * 1000

        candles = {
            "M15": [
                SimpleNamespace(timestamp=open_time_ms)
            ]
        }

        text = format_signal_times(candles)

        self.assertIn("O‘zbekiston vaqti", text)
        self.assertIn("ForexClub MT5 vaqti", text)
        self.assertIn("14:35", text)
        self.assertIn("11:35", text)


if __name__ == "__main__":
    unittest.main()
