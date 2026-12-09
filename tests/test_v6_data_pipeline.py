
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from v6 import data_adapter
from v6.data_pipeline import (
    _validate_history,
    get_verified_market_data,
    reset_provider_circuit_breaker,
)
from v6.models import Candle


class TestV6DataPipeline(unittest.TestCase):

    def setUp(self):
        reset_provider_circuit_breaker()

    def tearDown(self):
        reset_provider_circuit_breaker()

    def make_candles(self, count, timeframe, source, gap_after=None):
        duration = data_adapter.TIMEFRAME_SETTINGS[
            timeframe
        ]["duration_ms"]

        now_ms = int(
            datetime.now(timezone.utc).timestamp() * 1000
        )

        latest_open = (
            (now_ms // duration) * duration
            - 2 * duration
        )

        candles = []
        delta = 10.0 if source == "binance_spot" else 0.001
        price = 50000.0 if source == "binance_spot" else 1.10000

        for index in range(count):
            timestamp = (
                latest_open
                - (count - 1 - index) * duration
            )

            if gap_after is not None and index > gap_after:
                timestamp += duration

            candles.append(
                Candle(
                    timestamp=timestamp,
                    open=price,
                    high=price + delta,
                    low=price - delta,
                    close=price + delta / 2,
                    volume=100,
                    is_closed=True,
                    source=source,
                )
            )

        return candles

    def old_gap(self, timeframe, days_ago):
        duration = data_adapter.TIMEFRAME_SETTINGS[
            timeframe
        ]["duration_ms"]

        now_ms = int(
            datetime.now(timezone.utc).timestamp() * 1000
        )

        gap_to = now_ms - days_ago * 86_400_000

        return {
            "from": gap_to - duration * 2,
            "to": gap_to,
            "missing_intervals": 1,
        }

    def test_dukascopy_is_primary_provider(self):
        candles = self.make_candles(
            1000, "M15", "dukascopy"
        )

        with patch.object(
            data_adapter,
            "_fetch_dukascopy",
            return_value=candles,
        ) as mock_dukascopy:
            with patch.object(
                data_adapter,
                "_fetch_forexsb",
            ) as mock_forexsb:
                result = get_verified_market_data(
                    "EURUSD", "M15", 1000
                )

        self.assertEqual(len(result.candles), 1000)
        self.assertEqual(
            result.candles[-1].source,
            "dukascopy",
        )
        mock_dukascopy.assert_called_once()
        mock_forexsb.assert_not_called()

    def test_invalid_dukascopy_falls_back_to_forexsb(self):
        short_history = self.make_candles(
            250, "M15", "dukascopy"
        )

        forexsb_history = self.make_candles(
            1000, "M15", "forexsb"
        )

        with patch.object(
            data_adapter,
            "_fetch_dukascopy",
            return_value=short_history,
        ) as mock_dukascopy:
            with patch.object(
                data_adapter,
                "_fetch_forexsb",
                return_value=forexsb_history,
            ) as mock_forexsb:
                result = get_verified_market_data(
                    "EURUSD", "M15", 1000
                )

        self.assertEqual(len(result.candles), 1000)
        self.assertEqual(
            result.candles[-1].source,
            "forexsb",
        )
        mock_dukascopy.assert_called_once()
        mock_forexsb.assert_called_once()

    def test_timeframes_must_use_same_provider(self):
        m15 = self.make_candles(
            1000, "M15", "dukascopy"
        )

        m30_forexsb = self.make_candles(
            1000, "M30", "forexsb"
        )

        with patch.object(
            data_adapter,
            "_fetch_dukascopy",
            return_value=m15,
        ):
            get_verified_market_data(
                "EURUSD", "M15", 1000
            )

        with patch.object(
            data_adapter,
            "_fetch_dukascopy",
            side_effect=RuntimeError("Provider unavailable"),
        ):
            with patch.object(
                data_adapter,
                "_fetch_forexsb",
                return_value=m30_forexsb,
            ) as mock_forexsb:
                with self.assertRaisesRegex(
                    RuntimeError,
                    "manbasiga mos",
                ):
                    get_verified_market_data(
                        "EURUSD", "M30", 1000
                    )

        # Boshqa manbadan ma'lumot olishga urinmasligi kerak.
        mock_forexsb.assert_not_called()

    def test_same_provider_can_supply_multiple_timeframes(self):
        m15 = self.make_candles(
            1000, "M15", "dukascopy"
        )

        m30 = self.make_candles(
            1000, "M30", "dukascopy"
        )

        with patch.object(
            data_adapter,
            "_fetch_dukascopy",
            side_effect=[m15, m30],
        ) as mock_dukascopy:
            first = get_verified_market_data(
                "EURUSD", "M15", 1000
            )

            second = get_verified_market_data(
                "EURUSD", "M30", 1000
            )

        self.assertEqual(
            first.candles[-1].source,
            second.candles[-1].source,
        )
        self.assertEqual(mock_dukascopy.call_count, 2)

    def test_binance_gap_is_rejected(self):
        candles = self.make_candles(
            1000,
            "M15",
            "binance_spot",
            gap_after=500,
        )

        with patch.object(
            data_adapter,
            "_fetch_binance",
            return_value=candles,
        ):
            with self.assertRaises(RuntimeError):
                get_verified_market_data(
                    "BTCUSD", "M15", 1000
                )

    def test_valid_binance_history_passes(self):
        candles = self.make_candles(
            1000, "M15", "binance_spot"
        )

        with patch.object(
            data_adapter,
            "_fetch_binance",
            return_value=candles,
        ):
            result = get_verified_market_data(
                "BTCUSD", "M15", 1000
            )

        self.assertEqual(len(result.candles), 1000)
        self.assertEqual(
            result.candles[-1].source,
            "binance_spot",
        )

    def test_insufficient_history_is_rejected(self):
        candles = self.make_candles(
            250, "M15", "binance_spot"
        )

        with patch.object(
            data_adapter,
            "_fetch_binance",
            return_value=candles,
        ):
            with self.assertRaises(RuntimeError):
                get_verified_market_data(
                    "BTCUSD", "M15", 1000
                )

    def test_stale_m15_history_is_rejected(self):
        candles = self.make_candles(
            1000, "M15", "forexsb"
        )

        duration = data_adapter.TIMEFRAME_SETTINGS[
            "M15"
        ]["duration_ms"]

        for candle in candles:
            candle.timestamp -= 12 * duration

        with patch.object(
            data_adapter,
            "_inspect_candle_gaps",
            return_value=[],
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Eskirgan ma'lumot",
            ):
                _validate_history(
                    "XAUUSD",
                    "M15",
                    candles,
                    1000,
                )

    def test_recent_m15_history_passes_freshness_check(self):
        candles = self.make_candles(
            1000, "M15", "forexsb"
        )

        with patch.object(
            data_adapter,
            "_inspect_candle_gaps",
            return_value=[],
        ):
            _validate_history(
                "XAUUSD",
                "M15",
                candles,
                1000,
            )

    def test_multiple_old_isolated_d1_gaps_are_accepted(self):
        candles = self.make_candles(
            1000, "D1", "forexsb"
        )

        gaps = [
            self.old_gap("D1", 400),
            self.old_gap("D1", 250),
            self.old_gap("D1", 100),
        ]

        with patch.object(
            data_adapter,
            "_inspect_candle_gaps",
            return_value=gaps,
        ):
            _validate_history(
                "XAGUSD",
                "D1",
                candles,
                1000,
            )

    def test_old_isolated_h4_gap_is_accepted(self):
        candles = self.make_candles(
            1000, "H4", "forexsb"
        )

        gaps = [
            self.old_gap("H4", 120)
        ]

        with patch.object(
            data_adapter,
            "_inspect_candle_gaps",
            return_value=gaps,
        ):
            _validate_history(
                "GBPUSD",
                "H4",
                candles,
                1000,
            )

    def test_recent_gap_is_rejected(self):
        candles = self.make_candles(
            1000, "D1", "forexsb"
        )

        gaps = [
            self.old_gap("D1", 5)
        ]

        with patch.object(
            data_adapter,
            "_inspect_candle_gaps",
            return_value=gaps,
        ):
            with self.assertRaises(RuntimeError):
                _validate_history(
                    "XAUUSD",
                    "D1",
                    candles,
                    1000,
                )

    def test_multiple_missing_intervals_are_rejected(self):
        candles = self.make_candles(
            1000, "D1", "forexsb"
        )

        gap = self.old_gap("D1", 120)
        gap["missing_intervals"] = 2

        with patch.object(
            data_adapter,
            "_inspect_candle_gaps",
            return_value=[gap],
        ):
            with self.assertRaises(RuntimeError):
                _validate_history(
                    "XAGUSD",
                    "D1",
                    candles,
                    1000,
                )

    def test_old_gap_from_non_forexsb_is_rejected(self):
        candles = self.make_candles(
            1000, "D1", "dukascopy"
        )

        gaps = [
            self.old_gap("D1", 120)
        ]

        with patch.object(
            data_adapter,
            "_inspect_candle_gaps",
            return_value=gaps,
        ):
            with self.assertRaises(RuntimeError):
                _validate_history(
                    "XAUUSD",
                    "D1",
                    candles,
                    1000,
                )


if __name__ == "__main__":
    unittest.main()
