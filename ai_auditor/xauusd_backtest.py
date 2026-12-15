#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
KELAJAK SARI — XAUUSD ONLY BACKTEST

Alohida tarixiy sinov.
Jonli bot fayllari, Telegram va signal state o'zgartirilmaydi.

Asosiy strategiya va savdo natijalarini hisoblash
ai_auditor/kelajak_backtest.py dan olinadi.
Faqat XAUUSD tekshiriladi.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path

from ai_auditor import kelajak_backtest as auditor


ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "ai_auditor" / "xauusd_reports"

SYMBOL = "XAUUSD"
TEST_BARS = 500

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)


def collect_volume_quality(original_fetch):
    stats = {}

    def tracked_fetch(symbol, timeframe):
        candles = original_fetch(symbol, timeframe)

        volumes = []

        for candle in candles:
            value = candle.get("volume")

            try:
                value = float(value)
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
            "missing_or_invalid_volume": len(candles) - len(volumes),
            "positive_volume_percent": (
                round(positive / len(candles) * 100, 2)
                if candles else 0
            ),
            "average_positive_volume": (
                round(
                    sum(value for value in volumes if value > 0)
                    / positive,
                    8,
                )
                if positive else None
            ),
        }

        logging.info(
            "%s %s: candles=%s, positive_volume=%s, "
            "missing=%s",
            symbol,
            timeframe,
            len(candles),
            positive,
            len(candles) - len(volumes),
        )

        return candles

    return tracked_fetch, stats


def add_xau_metadata(volume_stats):
    json_path = OUT / "kelajak_backtest.json"
    md_path = OUT / "kelajak_backtest.md"

    if not json_path.exists():
        raise RuntimeError(
            "Backtest JSON hisoboti yaratilmagan"
        )

    report = json.loads(
        json_path.read_text(encoding="utf-8")
    )

    report["scope"] = {
        "instrument": SYMBOL,
        "test_bars": TEST_BARS,
        "mode": "XAUUSD only",
        "live_bot_modified": False,
    }

    report["volume_quality"] = volume_stats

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
            "## XAUUSD hajm ma'lumotlari",
            "",
            "| Timeframe | Sham | Musbat volume | Nol volume | "
            "Noto'g'ri/mavjud emas |",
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
            "## Eslatma",
            "",
            "- Bu hisobot faqat XAUUSD uchun.",
            "- Volume sifati har bir timeframe bo'yicha tekshirildi.",
            "- TP1 dan keyingi SL TP1 muvaffaqiyatini bekor qilmaydi.",
            "- Spread, komissiya va slippage hisobga olinmagan.",
            "- Bu tarixiy OHLC simulyatsiyasi, broker ijrosi emas.",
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
            old_path.replace(new_path)


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    # Faqat shu alohida Python jarayonida XAUUSD qoladi.
    # Jonli botning SYMBOLS ro'yxati o'zgarmaydi.
    auditor.engine.SYMBOLS = [SYMBOL]

    auditor.TEST_BARS = TEST_BARS
    auditor.OUT = OUT

    original_fetch = auditor.fetch_history

    tracked_fetch, volume_stats = collect_volume_quality(
        original_fetch
    )

    auditor.fetch_history = tracked_fetch

    logging.info("=" * 55)
    logging.info("XAUUSD HISTORICAL BACKTEST BOSHLANDI")
    logging.info("Instrument: %s", SYMBOL)
    logging.info("M15 test shamlar: %s", TEST_BARS)
    logging.info("Strategiya: bot_v4.py -> analyze()")
    logging.info("=" * 55)

    try:
        auditor.main()

    except RuntimeError as exc:
        # Signal chiqmagan holatda ham yaratilgan hisobotni saqlaymiz.
        if "Hech qanday signal tekshirilmadi" not in str(exc):
            raise

        logging.warning(
            "Sinovda signal topilmadi. Ma'lumot va filtrlar hisobotda."
        )

    add_xau_metadata(volume_stats)
    rename_reports()

    logging.info("=" * 55)
    logging.info("XAUUSD BACKTEST YAKUNLANDI")
    logging.info("Hisobot papkasi: %s", OUT)
    logging.info("=" * 55)


if __name__ == "__main__":
    main()
