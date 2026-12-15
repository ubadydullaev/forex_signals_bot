#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
KELAJAK SARI — XAUUSD DIAGNOSTIKA

Faqat o'qiydi:
- bot_v4.py strategiyasini o'zgartirmaydi;
- Telegramga signal yubormaydi;
- state faylini o'zgartirmaydi;
- faqat XAUUSD M15 tarixini tekshiradi.

Har bir shamda birinchi rad etish sababini va
indikator qiymatlarini hisobotga yozadi.
"""

from __future__ import annotations

import os
import json
import csv
import logging
from pathlib import Path
from datetime import datetime, timezone

# bot_v4.py importi uchun xavfsiz audit qiymatlari.
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "AUDIT_ONLY")
os.environ.setdefault("TELEGRAM_CHAT_ID", "0")
os.environ.setdefault("CLOUDFLARE_WORKER_URL", "https://example.invalid")
os.environ.setdefault("WEBHOOK_SECRET", "AUDIT_ONLY")
os.environ.setdefault("GITHUB_TOKEN", "AUDIT_ONLY")
os.environ.setdefault("GITHUB_REPOSITORY", "AUDIT_ONLY/AUDIT_ONLY")

import bot_v4 as engine


ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "ai_auditor" / "reports"

SYMBOL = "XAUUSD"
TEST_BARS = 300
MIN_HISTORY = 220

TIMEFRAMES = {
    "M15": ("15m", 15 * 60 * 1000),
    "H1": ("1h", 60 * 60 * 1000),
    "H4": ("4h", 4 * 60 * 60 * 1000),
    "D1": ("1d", 24 * 60 * 60 * 1000),
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)


def now_ms():
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def load_history(timeframe):
    interval, duration = TIMEFRAMES[timeframe]

    candles = engine.get_candles(SYMBOL, interval)

    if not isinstance(candles, list):
        raise RuntimeError(
            f"{timeframe}: ma'lumot ro'yxati noto'g'ri"
        )

    cleaned = []
    seen = set()
    current_ms = now_ms()

    for candle in candles:
        try:
            ts = int(candle["timestamp"])

            if ts in seen:
                continue

            op = float(candle["open"])
            hi = float(candle["high"])
            lo = float(candle["low"])
            cl = float(candle["close"])

            if not all(
                engine.valid_number(x) and x > 0
                for x in (op, hi, lo, cl)
            ):
                continue

            if not (lo <= op <= hi and lo <= cl <= hi):
                continue

            # Faqat to'liq yopilgan shamlar.
            if ts + duration > current_ms:
                continue

            item = dict(candle)
            item["timestamp"] = ts
            item["open"] = op
            item["high"] = hi
            item["low"] = lo
            item["close"] = cl

            if item.get("volume") is not None:
                try:
                    item["volume"] = float(item["volume"])
                except (TypeError, ValueError):
                    item["volume"] = None

            if not item.get("time"):
                item["time"] = datetime.fromtimestamp(
                    ts / 1000,
                    timezone.utc,
                ).isoformat()

            cleaned.append(item)
            seen.add(ts)

        except (KeyError, TypeError, ValueError, OverflowError):
            continue

    cleaned.sort(key=lambda x: x["timestamp"])

    if len(cleaned) < MIN_HISTORY + 2:
        raise RuntimeError(
            f"{timeframe}: shamlar yetarli emas: "
            f"{len(cleaned)} ta"
        )

    logging.info(
        "%s: %s ta yopilgan sham yuklandi",
        timeframe,
        len(cleaned),
    )

    return cleaned


def higher_history(history, signal_close_ms):
    result = {}

    for timeframe in ("H1", "H4", "D1"):
        _, duration = TIMEFRAMES[timeframe]

        closed = [
            candle
            for candle in history[timeframe]
            if int(candle["timestamp"]) + duration
            <= signal_close_ms
        ]

        if len(closed) < MIN_HISTORY:
            return None

        result[timeframe] = closed

    return result


def first_failure(reason, details):
    return {
        "status": "BLOCKED",
        "reason": reason,
        **details,
    }


def diagnose_bar(m15_prefix, higher):
    """
    bot_v4.py analyze() dagi XAUUSD shartlarini
    aynan shu tartibda tekshiradi.
    """

    details = {}

    if len(m15_prefix) < MIN_HISTORY:
        return first_failure(
            "M15_HISTORY",
            {"detail": "M15 tarixiy shamlar yetarli emas"},
        )

    frame = engine.make_frame(m15_prefix)

    if len(frame) < MIN_HISTORY:
        return first_failure(
            "M15_DATA",
            {"detail": "DataFrame ichida shamlar yetarli emas"},
        )

    close = frame["close"]

    e20 = float(engine.ema(close, 20).iloc[-1])
    e50 = float(engine.ema(close, 50).iloc[-1])
    e200 = float(engine.ema(close, 200).iloc[-1])

    rsi_value = float(engine.rsi(close).iloc[-1])
    atr_value = float(engine.atr(frame).iloc[-1])

    adx_series, plus_series, minus_series = engine.adx(frame)

    adx_value = float(adx_series.iloc[-1])
    plus_di = float(plus_series.iloc[-1])
    minus_di = float(minus_series.iloc[-1])

    entry = float(close.iloc[-1])
    current = m15_prefix[-1]

    details.update({
        "close": entry,
        "ema20": e20,
        "ema50": e50,
        "ema200": e200,
        "rsi": rsi_value,
        "adx": adx_value,
        "plus_di": plus_di,
        "minus_di": minus_di,
        "atr": atr_value,
    })

    if not all(
        engine.valid_number(x)
        for x in (
            e20, e50, e200, rsi_value,
            atr_value, adx_value, plus_di, minus_di,
        )
    ):
        return first_failure("INVALID_INDICATORS", details)

    if atr_value <= 0:
        return first_failure("ATR_INVALID", details)

    # 1. Lokal EMA trend.
    if e20 > e50 > e200 and entry > e20:
        side = "BUY"
    elif e20 < e50 < e200 and entry < e20:
        side = "SELL"
    else:
        return first_failure("EMA_TREND", details)

    details["side"] = side

    # 2. RSI.
    if side == "BUY" and not 50 <= rsi_value <= 68:
        return first_failure("RSI", details)

    if side == "SELL" and not 32 <= rsi_value <= 50:
        return first_failure("RSI", details)

    # 3. ADX.
    minimum_adx = engine.ADX_MIN["METALS"]

    if adx_value < minimum_adx:
        details["required_adx"] = minimum_adx
        return first_failure("ADX", details)

    # 4. DI yo'nalishi.
    if side == "BUY" and plus_di <= minus_di:
        return first_failure("DI_DIRECTION", details)

    if side == "SELL" and minus_di <= plus_di:
        return first_failure("DI_DIRECTION", details)

    # 5. H1 va H4 tasdig'i.
    h1_dir = engine.trend_direction(higher["H1"])
    h4_dir = engine.trend_direction(higher["H4"])
    d1_dir = engine.trend_direction(higher["D1"])

    expected = 1 if side == "BUY" else -1

    details["h1_direction"] = h1_dir
    details["h4_direction"] = h4_dir
    details["d1_direction"] = d1_dir

    if h1_dir != expected:
        return first_failure("H1_CONFIRMATION", details)

    if h4_dir != expected:
        return first_failure("H4_CONFIRMATION", details)

    # 6. XAUUSD metals filter: VWAP yoki Donchian.
    vwap = engine.anchored_vwap(m15_prefix, SYMBOL)
    upper, lower = engine.donchian(frame, 20)

    vwap_ok = False
    if vwap is not None:
        vwap_ok = (
            entry > vwap
            if side == "BUY"
            else entry < vwap
        )

    breakout_ok = False
    if upper is not None and lower is not None:
        breakout_ok = (
            entry > upper
            if side == "BUY"
            else entry < lower
        )

    details["vwap"] = vwap
    details["donchian_upper"] = upper
    details["donchian_lower"] = lower
    details["vwap_confirmed"] = vwap_ok
    details["breakout_confirmed"] = breakout_ok

    market_confirmed = engine.metals_filter(
        frame,
        m15_prefix,
        SYMBOL,
        side,
    )

    if not market_confirmed:
        return first_failure("METALS_VWAP_DONCHIAN", details)

    # 7. Botning amaldagi score hisoblash qoidasi.
    score = 25

    if h1_dir == expected and h4_dir == expected:
        score += 20

    if d1_dir == expected:
        score += 5

    if adx_value >= 25:
        score += 15
    elif adx_value >= minimum_adx:
        score += 10

    if side == "BUY" and 52 <= rsi_value <= 65:
        score += 15
    elif side == "SELL" and 35 <= rsi_value <= 48:
        score += 15
    else:
        score += 10

    macd_line, macd_signal = engine.macd(frame)

    if side == "BUY" and macd_line > macd_signal:
        score += 5
    elif side == "SELL" and macd_line < macd_signal:
        score += 5

    score += 15
    score = min(100, int(score))

    details["score"] = score
    details["minimum_score"] = engine.MIN_SCORE["METALS"]
    details["macd_line"] = macd_line
    details["macd_signal"] = macd_signal

    if score < engine.MIN_SCORE["METALS"]:
        return first_failure("SCORE_BELOW_78", details)

    # 8. Yakuniy tekshiruv: botning haqiqiy analyze() funksiyasi.
    actual = engine.analyze(
        SYMBOL,
        "M15",
        m15_prefix,
        higher["H1"],
        higher["H4"],
        higher["D1"],
        m15_prefix,
    )

    if actual is None:
        return first_failure(
            "ENGINE_MISMATCH",
            details,
        )

    details["actual_score"] = actual.get("score")
    details["actual_side"] = actual.get("side")

    return {
        "status": "PASS",
        "reason": "SIGNAL_CONDITIONS_MET",
        **details,
    }


def summarize(rows):
    counts = {}

    for row in rows:
        reason = row.get("reason", "UNKNOWN")
        counts[reason] = counts.get(reason, 0) + 1

    total = len(rows)
    passed = counts.get("SIGNAL_CONDITIONS_MET", 0)

    return {
        "total_bars": total,
        "passed": passed,
        "blocked": total - passed,
        "first_rejection_reasons": counts,
    }


def make_markdown(report):
    summary = report["summary"]
    latest = report.get("latest", {})

    lines = [
        "# KELAJAK SARI — XAUUSD DIAGNOSTIKA",
        "",
        f"Hisobot vaqti: {report['generated_at']}",
        f"Tekshirilgan shamlar: {summary['total_bars']}",
        f"Shartlardan o'tgan: {summary['passed']}",
        f"Rad etilgan: {summary['blocked']}",
        "",
        "## Birinchi rad etish sabablari",
        "",
        "| Sabab | Shamlar soni |",
        "|---|---:|",
    ]

    for reason, count in sorted(
        summary["first_rejection_reasons"].items(),
        key=lambda item: item[1],
        reverse=True,
    ):
        lines.append(f"| {reason} | {count} |")

    lines += [
        "",
        "## Eng oxirgi yopilgan M15 sham",
        "",
    ]

    for key, value in latest.items():
        lines.append(f"- {key}: {value}")

    lines += [
        "",
        "## Muhim izoh",
        "",
        "- Bu diagnostika, savdo signali emas.",
        "- Jonli bot strategiyasi o'zgartirilmagan.",
        "- Hisoblash bot_v4.py dagi XAUUSD shartlariga asoslangan.",
        "- Rad etish sababi birinchi bajarilmagan shart sifatida yoziladi.",
        "- Bu natijalar kelajakdagi foydani kafolatlamaydi.",
        "",
    ]

    return "\n".join(lines)


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    logging.info("XAUUSD diagnostika boshlandi")

    history = {
        timeframe: load_history(timeframe)
        for timeframe in ("M15", "H1", "H4", "D1")
    }

    m15 = history["M15"]

    if len(m15) < MIN_HISTORY + TEST_BARS + 1:
        raise RuntimeError(
            "M15 shamlar yetarli emas. "
            f"Kerak: {MIN_HISTORY + TEST_BARS + 1}, "
            f"mavjud: {len(m15)}"
        )

    first_index = len(m15) - TEST_BARS
    rows = []

    for index in range(first_index, len(m15)):
        candle = m15[index]

        signal_close_ms = (
            int(candle["timestamp"])
            + TIMEFRAMES["M15"][1]
        )

        higher = higher_history(
            history,
            signal_close_ms,
        )

        if higher is None:
            result = {
                "status": "BLOCKED",
                "reason": "HIGHER_HISTORY",
            }
        else:
            result = diagnose_bar(
                m15[:index + 1],
                higher,
            )

        row = {
            "time": candle.get("time"),
            "timestamp": candle["timestamp"],
            **result,
        }

        rows.append(row)

    summary = summarize(rows)

    report = {
        "bot": "KELAJAK SARI",
        "symbol": SYMBOL,
        "signal_timeframe": "M15",
        "test_bars": TEST_BARS,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "latest": rows[-1] if rows else {},
        "bars": rows,
        "read_only": True,
    }

    json_path = OUT / "xau_diagnostic.json"
    csv_path = OUT / "xau_diagnostic.csv"
    md_path = OUT / "xau_diagnostic.md"

    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # CSV uchun murakkab qiymatlarni matnga aylantiramiz.
    csv_rows = []
    for row in rows:
        csv_rows.append({
            key: (
                json.dumps(value, ensure_ascii=False)
                if isinstance(value, (dict, list))
                else value
            )
            for key, value in row.items()
        })

    if csv_rows:
        with csv_path.open(
            "w",
            newline="",
            encoding="utf-8-sig",
        ) as file:
            fieldnames = sorted({
    fieldnames = sorted({
    key
    for row in csv_rows
    for key in row.keys()
})

writer = csv.DictWriter(
    file,
    fieldnames=fieldnames,
    extrasaction="ignore",
)
            writer.writeheader()
            writer.writerows(csv_rows)

    markdown = make_markdown(report)
    md_path.write_text(markdown, encoding="utf-8")

    print(markdown)

    logging.info(
        "XAUUSD diagnostika tugadi: %s sham, %s o'tgan, %s rad etilgan",
        summary["total_bars"],
        summary["passed"],
        summary["blocked"],
    )


if __name__ == "__main__":
    main()
