#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
KELAJAK SARI — XAUUSD INDEPENDENT TRADE BACKTEST

Faqat XAUUSD.
Jonli bot va uning strategiyasi o'zgartirilmaydi.

- M15 tarix: 60 kun
- M15 yuklash limiti: 4000 sham
- Test oynasi: 2500 sham
- Bir vaqtda faqat bitta pozitsiya
- Takroriy/ustma-ust signallar alohida bitim hisoblanmaydi
- TP1 dan keyingi SL TP1 muvaffaqiyatini bekor qilmaydi
"""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timezone
from pathlib import Path

from ai_auditor import kelajak_backtest as auditor


ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "ai_auditor" / "xauusd_reports"

SYMBOL = "XAUUSD"

TEST_BARS = 2500
M15_DOWNLOAD_LIMIT = 4000

LOOKBACK_DAYS = {
    "15m": 60,
    "1h": 100,
    "4h": 200,
    "1d": 700,
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)


def parse_time(value):
    if not value:
        return None

    try:
        return datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return None


def prepare_history():
    auditor.LOOKBACK_DAYS = dict(LOOKBACK_DAYS)
    auditor.TEST_BARS = TEST_BARS

    original_fetch = auditor.engine.get_dukascopy_candles

    def extended_fetch(symbol, interval, limit=1000):
        if interval == "15m":
            limit = M15_DOWNLOAD_LIMIT

        return original_fetch(
            symbol,
            interval,
            limit=limit,
        )

    # Faqat auditor jarayonida ishlaydi.
    # Jonli botning get_candles funksiyasi o'zgarmaydi.
    auditor.engine.get_dukascopy_candles = extended_fetch

    auditor.engine.SYMBOLS = [SYMBOL]
    auditor.OUT = OUT


def select_independent_trades(raw_trades):
    """
    Birinchi signal qabul qilinadi.
    Pozitsiya yopilmaguncha yangi signal qabul qilinmaydi.

    GAP_INVALID savdo hisoblanmaydi va pozitsiyani band qilmaydi.
    """

    ordered = sorted(
        raw_trades,
        key=lambda item: (
            parse_time(item.get("entry_time"))
            or datetime.max.replace(tzinfo=timezone.utc)
        ),
    )

    accepted = []
    skipped_overlap = 0
    invalid_gap = 0

    last_exit = None

    for trade in ordered:
        status = str(
            trade.get("status", "")
        ).upper()

        if status == "GAP_INVALID":
            invalid_gap += 1
            continue

        entry_time = parse_time(
            trade.get("entry_time")
        )

        exit_time = parse_time(
            trade.get("exit_time")
        )

        if entry_time is None or exit_time is None:
            logging.warning(
                "Vaqti aniqlanmagan signal o'tkazib yuborildi: %s",
                trade.get("signal_time"),
            )
            skipped_overlap += 1
            continue

        if last_exit is not None and entry_time <= last_exit:
            skipped_overlap += 1
            continue

        accepted.append(trade)
        last_exit = exit_time

    return accepted, {
        "raw_signal_candidates": len(raw_trades),
        "independent_trades": len(accepted),
        "overlap_signals_skipped": skipped_overlap,
        "gap_invalid": invalid_gap,
        "position_rule": (
            "One position at a time; next entry must be "
            "strictly after previous exit candle timestamp."
        ),
    }


def install_independent_filter():
    original_run_symbol = auditor.run_symbol
    stats = {}

    def filtered_run_symbol(symbol):
        raw = original_run_symbol(symbol)

        if symbol != SYMBOL:
            return raw

        selected, result = select_independent_trades(raw)
        stats[symbol] = result

        logging.info(
            "XAUUSD xom signal: %s",
            result["raw_signal_candidates"],
        )
        logging.info(
            "Mustaqil bitim: %s",
            result["independent_trades"],
        )
        logging.info(
            "Ustma-ust signallar o'tkazildi: %s",
            result["overlap_signals_skipped"],
        )
        logging.info(
            "GAP_INVALID: %s",
            result["gap_invalid"],
        )

        return selected

    auditor.run_symbol = filtered_run_symbol
    return stats


def collect_volume_quality(original_fetch):
    stats = {}

    def tracked_fetch(symbol, timeframe):
        candles = original_fetch(symbol, timeframe)

        volumes = []

        for candle in candles:
            try:
                value = float(candle.get("volume"))

                if math.isfinite(value):
                    volumes.append(value)

            except (TypeError, ValueError):
                pass

        positive = sum(value > 0 for value in volumes)
        zero = sum(value == 0 for value in volumes)
        negative = sum(value < 0 for value in volumes)

        stats[timeframe] = {
            "candles": len(candles),
            "volume_present": len(volumes),
            "positive_volume": positive,
            "zero_volume": zero,
            "negative_volume": negative,
            "missing_or_invalid_volume": (
                len(candles) - len(volumes)
            ),
            "positive_volume_percent": (
                round(positive / len(candles) * 100, 2)
                if candles else 0
            ),
        }

        logging.info(
            "%s %s: %s sham, %s musbat volume",
            symbol,
            timeframe,
            len(candles),
            positive,
        )

        return candles

    return tracked_fetch, stats


def update_report(volume_stats, trade_stats):
    json_path = OUT / "kelajak_backtest.json"
    md_path = OUT / "kelajak_backtest.md"

    if not json_path.exists():
        raise RuntimeError(
            "Backtest JSON hisoboti topilmadi"
        )

    report = json.loads(
        json_path.read_text(encoding="utf-8")
    )

    report["scope"] = {
        "instrument": SYMBOL,
        "test_bars": TEST_BARS,
        "m15_download_limit": M15_DOWNLOAD_LIMIT,
        "m15_lookback_days": LOOKBACK_DAYS["15m"],
        "mode": "XAUUSD independent trades",
        "live_bot_modified": False,
    }

    report["trade_independence"] = trade_stats.get(
        SYMBOL,
        {
            "raw_signal_candidates": 0,
            "independent_trades": 0,
            "overlap_signals_skipped": 0,
            "gap_invalid": 0,
        },
    )

    report["volume_quality"] = volume_stats

    report["methodology"] = {
        "signal_source": "bot_v4.py -> analyze()",
        "signal_timeframe": "M15",
        "confirmation": ["H1", "H4", "D1"],
        "entry": "Next M15 candle open",
        "position_limit": 1,
        "overlapping_signals": "Skipped",
        "tp1_after_sl": (
            "TP1 success remains success after later SL"
        ),
        "spread_commission_slippage_included": False,
        "execution_type": "Historical OHLC simulation",
    }

    json_path.write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    if md_path.exists():
        lines = [
            "",
            "## XAUUSD mustaqil bitimlar",
            "",
            (
                f"- Xom signal nomzodlari: "
                f"{report['trade_independence']['raw_signal_candidates']}"
            ),
            (
                f"- Mustaqil bitimlar: "
                f"{report['trade_independence']['independent_trades']}"
            ),
            (
                f"- Ustma-ust signallar o'tkazildi: "
                f"{report['trade_independence']['overlap_signals_skipped']}"
            ),
            (
                f"- GAP_INVALID: "
                f"{report['trade_independence']['gap_invalid']}"
            ),
            "",
            "## Volume sifati",
            "",
            "| TF | Shamlar | Musbat volume | Nol | Noto'g'ri/mavjud emas |",
            "|---|---:|---:|---:|---:|",
        ]

        for timeframe, item in volume_stats.items():
            lines.append(
                f"| {timeframe} "
                f"| {item['candles']} "
                f"| {item['positive_volume']} "
                f"| {item['zero_volume']} "
                f"| {item['missing_or_invalid_volume']} |"
            )

        lines.extend([
            "",
            "## Metodologiya",
            "",
            "- Faqat XAUUSD tekshirildi.",
            "- M15 test oynasi 2500 ta sham.",
            "- M15 tarixini yuklash limiti 4000 sham.",
            "- Bir vaqtda faqat bitta pozitsiya.",
            "- Oldingi pozitsiya yopilmaguncha yangi signal olinmaydi.",
            "- TP1 dan keyingi SL TP1 muvaffaqiyatini bekor qilmaydi.",
            "- Bir shamda SL va yangi TP tegsa AMBIGUOUS.",
            "- Spread, komissiya va slippage hisoblanmagan.",
            "- Bu broker ijrosi emas, tarixiy OHLC simulyatsiyasi.",
            "- Jonli bot fayllari o'zgartirilmagan.",
            "",
        ])

        with md_path.open("a", encoding="utf-8") as file:
            file.write("\n".join(lines))


def rename_reports():
    names = {
        "kelajak_backtest.json": "xauusd_backtest.json",
        "kelajak_backtest.csv": "xauusd_backtest.csv",
        "kelajak_backtest.md": "xauusd_backtest.md",
    }

    for old_name, new_name in names.items():
        old_path = OUT / old_name
        new_path = OUT / new_name

        if old_path.exists():
            if new_path.exists():
                new_path.unlink()

            old_path.replace(new_path)


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    prepare_history()

    original_fetch = auditor.fetch_history

    tracked_fetch, volume_stats = collect_volume_quality(
        original_fetch
    )

    auditor.fetch_history = tracked_fetch

    trade_stats = install_independent_filter()

    logging.info("=" * 60)
    logging.info("XAUUSD MUSTAQIL BACKTEST BOSHLANDI")
    logging.info("Test shamlar: %s", TEST_BARS)
    logging.info("M15 yuklash limiti: %s", M15_DOWNLOAD_LIMIT)
    logging.info("M15 lookback: %s kun", LOOKBACK_DAYS["15m"])
    logging.info("Bir vaqtda bitta pozitsiya")
    logging.info("=" * 60)

    try:
        auditor.main()

    except RuntimeError as exc:
        if "Hech qanday signal tekshirilmadi" not in str(exc):
            raise

        logging.warning(
            "Test oynasida hisoblanadigan signal topilmadi."
        )

    update_report(
        volume_stats,
        trade_stats,
    )

    rename_reports()

    logging.info("=" * 60)
    logging.info("XAUUSD MUSTAQIL BACKTEST YAKUNLANDI")
    logging.info("Hisobot: %s", OUT)
    logging.info("=" * 60)


if __name__ == "__main__":
    main()
