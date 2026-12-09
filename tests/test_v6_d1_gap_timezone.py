
import unittest
import warnings
from datetime import datetime, timezone

from v6.models import Candle
from v6.data_adapter import _inspect_candle_gaps


def timestamp_utc(year, month, day):
    return int(
        datetime(
            year, month, day,
            tzinfo=timezone.utc,
        ).timestamp() * 1000
    )


def make_candle(year, month, day):
    return Candle(
        timestamp=timestamp_utc(year, month, day),
        open=1.0,
        high=1.1,
        low=0.9,
        close=1.0,
        volume=100.0,
        is_closed=True,
        source="test",
    )


class TestV6D1GapTimezone(unittest.TestCase):

    def inspect(self, dates, source="dukascopy"):
        candles = [
            make_candle(year, month, day)
            for year, month, day in dates
        ]

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return _inspect_candle_gaps(
                candles,
                "D1",
                source,
                "EURUSD",
            )

    def test_friday_to_sunday_is_not_a_gap(self):
        gaps = self.inspect([
            (2026, 12, 4),
            (2026, 12, 6),
        ])

        self.assertEqual(gaps, [])

    def test_friday_to_monday_is_not_a_gap(self):
        gaps = self.inspect([
            (2026, 12, 4),
            (2026, 12, 7),
        ])

        self.assertEqual(gaps, [])

    def test_friday_to_tuesday_detects_monday(self):
        gaps = self.inspect([
            (2026, 12, 4),
            (2026, 12, 8),
        ])

        self.assertEqual(len(gaps), 1)
        self.assertEqual(
            gaps[0]["missing_dates"],
            ["2026-12-07"],
        )

    def test_forexsb_uses_utc_dates(self):
        gaps = self.inspect(
            [
                (2026, 12, 4),
                (2026, 12, 7),
            ],
            source="forexsb",
        )

        self.assertEqual(gaps, [])


if __name__ == "__main__":
    unittest.main()
