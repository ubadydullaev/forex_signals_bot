#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
KELAJAK SARI — XAUUSD DIAGNOSTIKA

Faqat diagnostika:
- Jonli bot strategiyasini o'zgartirmaydi.
- Telegramga signal yubormaydi.
- State fayllarini o'zgartirmaydi.
- XAUUSD M15 signallarini tekshiradi.
- VWAP va volume ma'lumotlarini alohida tahlil qiladi.
- JSON, CSV va Markdown hisobot yaratadi.
"""

from __future__ import annotations

import os
import json
import csv
import logging
from pathlib import Path
from datetime import datetime, timezone

# Audit vaqtida bot importi uchun xavfsiz qiymatlar.
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "AUDIT_ONLY")
os.environ.setdefault("TELEGRAM_CHAT_ID", "0")
os.environ.setdefault(
    "CLOUDFLARE_WORKER_URL",
    "https://example.invalid",
)
os.environ.setdefault("WEBHOOK_SECRET", "AUDIT_ONLY")
os.environ.setdefault("GITHUB_TOKEN", "AUDIT_ONLY")
os.environ.setdefault(
    "GITHUB_REPOSITORY",
    "AUDIT_ONLY/AUDIT_ONLY",
)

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


def safe_float(value):
    try:
        if value is None:
            return None
        result = float(value)
        if not engine.valid_number(result):
            return None
        return result
    except (TypeError, ValueError, OverflowError):
        return None


def load_history(timeframe):
    interval, duration = TIMEFRAMES[timeframe]

    candles = engine.get_candles(SYMBOL, interval)

    if not isinstance(candles, list):
        raise RuntimeError(
            f"{timeframe}: candle ma'lumotlari noto'g'ri"
        )

    cleaned = []
    seen = set()
    current_ms = now_ms()

    for candle in candles:
        try:
            ts = int(candle["timestamp"])

            if ts in seen:
                continue

            op = safe_float(candle.get("open"))
            hi = safe_float(candle.get("high"))
            lo = safe_float(candle.get("low"))
            cl = safe_float(candle.get("close"))

            if None in (op, hi, lo, cl):
                continue

            if min(op, hi, lo, cl) <= 0:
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

            volume = safe_float(candle.get("volume"))
            item["volume"] = volume

            if not item.get("time"):
                item["time"] = datetime.fromtimestamp(
                    ts / 1000,
                    timezone.utc,
                ).isoformat()

            cleaned.append(item)
            seen.add(ts)

        except (
            KeyError,
            TypeError,
            ValueError,
            OverflowError,
        ):
            continue

    cleaned.sort(key=lambda x: x["timestamp"])

    required = MIN_HISTORY + TEST_BARS + 1

    if timeframe == "M15" and len(cleaned) < required:
        raise RuntimeError(
            f"M15 shamlar yetarli emas. "
            f"Kerak: {required}, mavjud: {len(cleaned)}"
        )

    if timeframe != "M15" and len(cleaned) < MIN_HISTORY + 2:
        raise RuntimeError(
            f"{timeframe}: shamlar yetarli emas: "
            f"{len(cleaned)}"
        )

    logging.info(
        "%s: %s ta yopilgan sham yuklandi",
        timeframe,
        len(cleaned),
    )

    return cleaned


def volume_statistics(candles):
    values = [c.get("volume") for c in candles]

    present = [v for v in values if v is not None]
    positive = [v for v in present if v > 0]
    zero = [v for v in present if v == 0]
    negative = [v for v in present if v < 0]

    return {
        "bars": len(values),
        "volume_present": len(present),
        "volume_missing": len(values) - len(present),
        "volume_positive": len(positive),
        "volume_zero": len(zero),
        "volume_negative": len(negative),
        "positive_volume_percent": (
            round(len(positive) / len(values) * 100, 2)
            if values else 0
        ),
        "average_positive_volume": (
            round(sum(positive) / len(positive), 6)
            if positive else None
        ),
        "total_positive_volume": (
            round(sum(positive), 6)
            if positive else 0
        ),
    }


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


def blocked(reason, details=None):
    result = {
        "status": "BLOCKED",
        "reason": reason,
    }

    if details:
        result.update(details)

    return result


def diagnose_bar(m15_prefix, higher):
    """
    XAUUSD shartlarini botdagi tekshiruv tartibiga
    muvofiq diagnostika qiladi.
    """

    if len(m15_prefix) < MIN_HISTORY:
        return blocked("M15_HISTORY")

    frame = engine.make_frame(m15_prefix)

    if len(frame) < MIN_HISTORY:
        return blocked("M15_DATA")

    close = frame["close"]

    e20 = safe_float(engine.ema(close, 20).iloc[-1])
    e50 = safe_float(engine.ema(close, 50).iloc[-1])
    e200 = safe_float(engine.ema(close, 200).iloc[-1])

    rsi_value = safe_float(engine.rsi(close).iloc[-1])
    atr_value = safe_float(engine.atr(frame).iloc[-1])

    adx_series, plus_series, minus_series = engine.adx(frame)

    adx_value = safe_float(adx_series.iloc[-1])
    plus_di = safe_float(plus_series.iloc[-1])
    minus_di = safe_float(minus_series.iloc[-1])

    entry = safe_float(close.iloc[-1])

    details = {
        "close": entry,
        "ema20": e20,
        "ema50": e50,
        "ema200": e200,
        "rsi": rsi_value,
        "adx": adx_value,
        "plus_di": plus_di,
        "minus_di": minus_di,
        "atr": atr_value,
    }

    if any(
        value is None
        for value in (
            e20,
            e50,
            e200,
            rsi_value,
            atr_value,
            adx_value,
            plus_di,
            minus_di,
            entry,
        )
    ):
        return blocked("INVALID_INDICATORS", details)

    if atr_value <= 0:
        return blocked("ATR_INVALID", details)

    # 1. EMA trend.
    if e20 > e50 > e200 and entry > e20:
        side = "BUY"
    elif e20 < e50 < e200 and entry < e20:
        side = "SELL"
    else:
        return blocked("EMA_TREND", details)

    details["side"] = side

    # 2. RSI.
    if side == "BUY" and not 50 <= rsi_value <= 68:
        return blocked("RSI", details)

    if side == "SELL" and not 32 <= rsi_value <= 50:
        return blocked("RSI", details)

    # 3. ADX.
    minimum_adx = engine.ADX_MIN["METALS"]

    if adx_value < minimum_adx:
        details["required_adx"] = minimum_adx
        return blocked("ADX", details)

    # 4. DI yo'nalishi.
    if side == "BUY" and plus_di <= minus_di:
        return blocked("DI_DIRECTION", details)

    if side == "SELL" and minus_di <= plus_di:
        return blocked("DI_DIRECTION", details)

    # 5. Yuqori timeframe tasdig'i.
    h1_dir = engine.trend_direction(higher["H1"])
    h4_dir = engine.trend_direction(higher["H4"])
    d1_dir = engine.trend_direction(higher["D1"])

    expected = 1 if side == "BUY" else -1

    details["h1_direction"] = h1_dir
    details["h4_direction"] = h4_dir
    details["d1_direction"] = d1_dir

    if h1_dir != expected:
        return blocked("H1_CONFIRMATION", details)

    if h4_dir != expected:
        return blocked("H4_CONFIRMATION", details)

    # 6. VWAP va Donchian.
    vwap = engine.anchored_vwap(m15_prefix, SYMBOL)
    upper, lower = engine.donchian(frame, 20)

    vwap = safe_float(vwap)
    upper = safe_float(upper)
    lower = safe_float(lower)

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

    # VWAP qiymati yo'q bo'lsa, alohida qayd etiladi.
    if vwap is None:
        details["vwap_status"] = "VWAP_NONE"
    elif vwap_ok:
        details["vwap_status"] = "VWAP_CONFIRMED"
    else:
        details["vwap_status"] = "VWAP_NOT_CONFIRMED"

    market_confirmed = engine.metals_filter(
        frame,
        m15_prefix,
        SYMBOL,
        side,
    )

    if not market_confirmed:
        return blocked("METALS_VWAP_DONCHIAN", details)

    # 7. Score hisoblash.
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

    macd_line = safe_float(macd_line)
    macd_signal = safe_float(macd_signal)

    if macd_line is None or macd_signal is None:
        return blocked("MACD_INVALID", details)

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
        return blocked("SCORE_BELOW_MINIMUM", details)

    # 8. Botning haqiqiy analyze() funksiyasi bilan solishtirish.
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
        return blocked("ENGINE_MISMATCH", details)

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

    vwap_none = sum(
        1 for row in rows
        if row.get("vwap") is None
        and row.get("reason") == "METALS_VWAP_DONCHIAN"
    )

    return {
        "total_bars": total,
        "passed": passed,
        "blocked": total - passed,
        "vwap_none_and_market_blocked": vwap_none,
        "first_rejection_reasons": counts,
    }


def make_markdown(report):
    summary = report["summary"]
    volume = report["volume_statistics"]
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
        "## M15 volume statistikasi",
        "",
        "| Ko'rsatkich | Qiymat |",
        "|---|---:|",
    ]

    for key, value in volume.items():
        lines.append(f"| {key} | {value} |")

    lines += [
        "",
        "## Oxirgi yopilgan M15 sham",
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
        "- Volume yo'qligi VWAP None sababini aniqlashga yordam beradi.",
        "- VWAP None bo'lishining boshqa sabablari ham bo'lishi mumkin.",
        "- Birinchi rad etish sababi qayd etiladi.",
        "- Natijalar kelajakdagi foydani kafolatlamaydi.",
        "",
    ]

    return "\n".join(lines)


def csv_safe(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)

    if value is None:
        return ""

    return value


def write_csv(path, rows):
    if not rows:
        logging.warning("CSV uchun ma'lumot yo'q")
        return

    csv_rows = [
        {key: csv_safe(value) for key, value in row.items()}
        for row in rows
    ]

    # Barcha qatorlardagi ustunlarni yig'amiz.
    fieldnames = sorted({
        key
        for row in csv_rows
        for key in row.keys()
    })

    with path.open(
        "w",
        newline="",
        encoding="utf-8-sig",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=fieldnames,
            extrasaction="ignore",
            restval="",
        )

        writer.writeheader()
        writer.writerows(csv_rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    logging.info("XAUUSD diagnostika boshlandi")

    history = {
        timeframe: load_history(timeframe)
        for timeframe in ("M15", "H1", "H4", "D1")
    }

    m15 = history["M15"]

    first_index = len(m15) - TEST_BARS
    tested_candles = m15[first_index:]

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
            result = blocked("HIGHER_HISTORY")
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

    volume_report = {
        "all_downloaded_m15": volume_statistics(m15),
        "tested_300_m15": volume_statistics(tested_candles),
    }

    # VWAP None bo'lgan rad etilgan holatlar.
    vwap_none_rows = [
        row for row in rows
        if row.get("reason") == "METALS_VWAP_DONCHIAN"
        and row.get("vwap") is None
    ]

    volume_report["vwap_none_blocked_cases"] = len(vwap_none_rows)

    report = {
        "bot": "KELAJAK SARI",
        "symbol": SYMBOL,
        "signal_timeframe": "M15",
        "test_bars": TEST_BARS,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "volume_statistics": volume_report,
        "latest": rows[-1] if rows else {},
        "bars": rows,
        "read_only": True,
    }

    json_path = OUT / "xau_diagnostic.json"
    csv_path = OUT / "xau_diagnostic.csv"
    md_path = OUT / "xau_diagnostic.md"

    # JSON.
    json_path.write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )

    # CSV.
    write_csv(csv_path, rows)

    # Markdown.
    markdown = make_markdown(report)
    md_path.write_text(markdown, encoding="utf-8")

    print(markdown)

    logging.info(
        "XAUUSD diagnostika tugadi: "
        "%s sham, %s o'tgan, %s rad etilgan",
        summary["total_bars"],
        summary["passed"],
        summary["blocked"],
    )

    logging.info("Hisobotlar saqlandi:")
    logging.info("%s", json_path)
    logging.info("%s", csv_path)
    logging.info("%s", md_path)


if __name__ == "__main__":
    main()
