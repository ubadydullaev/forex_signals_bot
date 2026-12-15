#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
KELAJAK SARI — HISTORICAL BACKTEST

Read-only auditor.
Jonli bot kodini, Telegramni yoki signal state fayllarini o'zgartirmaydi.

Strategiya:
- bot_v4.py dagi aynan engine.analyze()
- M15 signal timeframe
- H1/H4 tasdiq
- D1 yo'nalish bonusi va bozor filtrlari
- Botning o'z market-data funksiyalari
- Faqat yopilgan shamlar
- Keyingi M15 sham OPEN narxida taxminiy kirish
- Signalning asl SL/TP narxlari o'zgartirilmaydi
- TP1 dan keyingi SL TP1 muvaffaqiyatini bekor qilmaydi
- Bir shamda SL va yangi TP tegsa AMBIGUOUS
"""

from __future__ import annotations

import os
import sys
import json
import math
import logging
from pathlib import Path
from datetime import datetime, timezone

# bot_v4.py importi uchun zarur muhit.
# Bu qiymatlar Telegram yoki GitHub'ga so'rov yuborish uchun ishlatilmaydi.
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "AUDIT_ONLY")
os.environ.setdefault("TELEGRAM_CHAT_ID", "0")
os.environ.setdefault("CLOUDFLARE_WORKER_URL", "https://example.invalid")
os.environ.setdefault("WEBHOOK_SECRET", "AUDIT_ONLY")
os.environ.setdefault("GITHUB_TOKEN", "AUDIT_ONLY")
os.environ.setdefault("GITHUB_REPOSITORY", "AUDIT_ONLY/AUDIT_ONLY")

import bot_v4 as engine


ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "ai_auditor" / "reports"

# 500 ta M15 signal shamini tekshirish.
TEST_BARS = 500

# Indikatorlar uchun kamida 220 ta oldingi sham.
MIN_HISTORY = 220

# Botning o'z Dukascopy funksiyasidagi lookback kunlarini
# faqat shu alohida auditor jarayonida uzaytiramiz.
# Jonli botning TIMEFRAME_DATA sozlamalari o'zgarmaydi.
LOOKBACK_DAYS = {
    "15m": 20,
    "1h": 60,
    "4h": 200,
    "1d": 700,
}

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


def utc_now_ms():
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def prepare_engine_history():
    """
    Botning tarixiy ma'lumot olish funksiyasi ishlatiladi.
    Faqat shu auditor jarayonidagi lookback muddatlari uzaytiriladi.
    """
    for interval, days in LOOKBACK_DAYS.items():
        if interval not in engine.TIMEFRAME_DATA:
            raise RuntimeError(
                f"bot_v4.py TIMEFRAME_DATA ichida {interval} yo'q"
            )

        tf_code, _, candle_ms = engine.TIMEFRAME_DATA[interval]

        engine.TIMEFRAME_DATA[interval] = (
            tf_code,
            days,
            candle_ms,
        )


def validate_candles(candles, symbol, timeframe):
    if not isinstance(candles, list):
        raise RuntimeError(
            f"{symbol} {timeframe}: candle ro'yxati noto'g'ri"
        )

    cleaned = []
    seen = set()

    for candle in candles:
        try:
            ts = int(candle["timestamp"])

            if ts in seen:
                continue

            values = [
                float(candle["open"]),
                float(candle["high"]),
                float(candle["low"]),
                float(candle["close"]),
            ]

            if not all(math.isfinite(x) and x > 0 for x in values):
                continue

            op, hi, lo, cl = values

            if not (lo <= op <= hi and lo <= cl <= hi):
                continue

            duration = TIMEFRAMES[timeframe][1]

            # Botning o'z funksiyasi ham yopilmagan shamlarni
            # chiqarib tashlaydi. Bu yerda qayta tekshiramiz.
            if ts + duration > utc_now_ms():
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
            f"{symbol} {timeframe}: shamlar yetarli emas "
            f"({len(cleaned)} ta)"
        )

    return cleaned


def fetch_history(symbol, timeframe):
    interval, _ = TIMEFRAMES[timeframe]

    # Aynan bot_v4.py ning o'z data adapteri.
    candles = engine.get_candles(symbol, interval)

    candles = validate_candles(
        candles,
        symbol,
        timeframe,
    )

    logging.info(
        "%s %s: %s yopilgan sham",
        symbol,
        timeframe,
        len(candles),
    )

    return candles


def get_higher_timeframes(history, signal_close_ms):
    """
    Signal paytida hali yopilmagan H1/H4/D1 shamlarini
    tahlildan chiqarib tashlaydi.
    """
    result = {}

    for timeframe in ("H1", "H4", "D1"):
        interval, duration = TIMEFRAMES[timeframe]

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


def hits_tp(side, candle, target):
    if side == "BUY":
        return float(candle["high"]) >= target

    return float(candle["low"]) <= target


def hits_sl(side, candle, stop):
    if side == "BUY":
        return float(candle["low"]) <= stop

    return float(candle["high"]) >= stop


def simulate_trade(signal, m15, entry_index):
    """
    Signalning SL va TP darajalari asl holida saqlanadi.
    Entry keyingi M15 sham OPEN narxida taxmin qilinadi.
    """
    if entry_index >= len(m15):
        return None

    side = signal["side"]

    if side not in ("BUY", "SELL"):
        return None

    entry = float(m15[entry_index]["open"])
    original_entry = float(signal["entry"])
    stop = float(signal["sl"])
    targets = [float(x) for x in signal["tps"][:3]]

    if len(targets) != 3:
        return None

    if not all(math.isfinite(x) for x in [entry, stop, *targets]):
        return None

    if side == "BUY":
        if not stop < original_entry < targets[0]:
            return None

        # Entry gap bilan SL yoki TP1 dan o'tib ketgan bo'lsa,
        # bunday savdoni odatiy trade sifatida hisoblamaymiz.
        if not stop < entry < targets[0]:
            return {
                "symbol": signal["symbol"],
                "timeframe": signal["timeframe"],
                "side": side,
                "signal_time": signal["candle_time"],
                "entry_time": m15[entry_index]["time"],
                "status": "GAP_INVALID",
                "tp1_success": False,
                "sl_before_tp1": False,
                "sl_after_tp1": False,
                "ambiguous": False,
                "hit_tps": [],
                "score": signal["score"],
            }

    else:
        if not targets[0] < original_entry < stop:
            return None

        if not targets[0] < entry < stop:
            return {
                "symbol": signal["symbol"],
                "timeframe": signal["timeframe"],
                "side": side,
                "signal_time": signal["candle_time"],
                "entry_time": m15[entry_index]["time"],
                "status": "GAP_INVALID",
                "tp1_success": False,
                "sl_before_tp1": False,
                "sl_after_tp1": False,
                "ambiguous": False,
                "hit_tps": [],
                "score": signal["score"],
            }

    risk = abs(entry - stop)

    if risk <= 0:
        return None

    hit_tps = set()
    status = "OPEN"
    exit_time = None
    sl_after_tp1 = False
    ambiguous = False

    # 500 ta M15 shamgacha yoki ma'lumot tugaguncha.
    end_index = min(len(m15), entry_index + 501)

    for index in range(entry_index, end_index):
        candle = m15[index]

        sl_hit = hits_sl(side, candle, stop)

        newly_touched = [
            number
            for number, target in enumerate(targets, start=1)
            if number not in hit_tps
            and hits_tp(side, candle, target)
        ]

        # Bir sham ichida SL va yangi TP tegsa,
        # OHLC ma'lumotidan qaysi biri oldin bo'lganini bilib bo'lmaydi.
        if sl_hit and newly_touched:
            status = "AMBIGUOUS"
            ambiguous = True
            exit_time = candle["time"]
            break

        if sl_hit:
            exit_time = candle["time"]

            if 1 in hit_tps:
                status = "TP1_SUCCESS_SL_AFTER"
                sl_after_tp1 = True
            else:
                status = "SL_BEFORE_TP1"

            break

        if newly_touched:
            hit_tps.update(newly_touched)

            if 3 in hit_tps:
                status = "TP3"
                exit_time = candle["time"]
                break

            if 2 in hit_tps:
                status = "TP2"
            elif 1 in hit_tps:
                status = "TP1"

    if status == "OPEN":
        exit_time = m15[end_index - 1]["time"]

    return {
        "symbol": signal["symbol"],
        "timeframe": signal["timeframe"],
        "side": side,
        "score": signal["score"],
        "signal_time": signal["candle_time"],
        "entry_time": m15[entry_index]["time"],
        "exit_time": exit_time,
        "signal_close_entry": original_entry,
        "actual_entry": entry,
        "sl": stop,
        "tp1": targets[0],
        "tp2": targets[1],
        "tp3": targets[2],
        "risk_price": risk,
        "hit_tps": sorted(hit_tps),
        "status": status,
        "tp1_success": 1 in hit_tps,
        "sl_before_tp1": status == "SL_BEFORE_TP1",
        "sl_after_tp1": sl_after_tp1,
        "ambiguous": ambiguous,
        "adx": signal["adx"],
        "rsi": signal["rsi"],
        "atr": signal["atr"],
    }


def run_symbol(symbol):
    history = {}

    for timeframe in ("M15", "H1", "H4", "D1"):
        history[timeframe] = fetch_history(
            symbol,
            timeframe,
        )

    m15 = history["M15"]

    if len(m15) < MIN_HISTORY + TEST_BARS + 1:
        raise RuntimeError(
            f"{symbol}: M15 tarixiy shamlar soni "
            f"{len(m15)}. Kamida "
            f"{MIN_HISTORY + TEST_BARS + 1} kerak."
        )

    first_index = len(m15) - TEST_BARS - 1
    trades = []

    for index in range(first_index, len(m15) - 1):
        signal_candle = m15[index]

        signal_close_ms = (
            int(signal_candle["timestamp"])
            + TIMEFRAMES["M15"][1]
        )

        higher = get_higher_timeframes(
            history,
            signal_close_ms,
        )

        if higher is None:
            continue

        # Signal paytida mavjud bo'lgan M15 shamlarigina.
        m15_prefix = m15[:index + 1]

        try:
            # Aynan bot_v4.py dagi amaldagi strategiya.
            signal = engine.analyze(
                symbol,
                "M15",
                m15_prefix,
                higher["H1"],
                higher["H4"],
                higher["D1"],
                m15_prefix,
            )

        except Exception:
            logging.exception(
                "%s M15 signal tahlilida xato",
                symbol,
            )
            continue

        if signal is None:
            continue

        # Signal yopilgandan keyingi M15 sham OPEN narxi.
        trade = simulate_trade(
            signal,
            m15,
            index + 1,
        )

        if trade is not None:
            trades.append(trade)

    return trades


def summarize(trades):
    total = len(trades)

    tp1 = sum(
        bool(x.get("tp1_success"))
        for x in trades
    )

    sl_before = sum(
        bool(x.get("sl_before_tp1"))
        for x in trades
    )

    sl_after = sum(
        bool(x.get("sl_after_tp1"))
        for x in trades
    )

    ambiguous = sum(
        bool(x.get("ambiguous"))
        for x in trades
    )

    opened = sum(
        x.get("status") == "OPEN"
        for x in trades
    )

    gap_invalid = sum(
        x.get("status") == "GAP_INVALID"
        for x in trades
    )

    decided = tp1 + sl_before

    win_rate = (
        round(tp1 / decided * 100, 2)
        if decided
        else None
    )

    return {
        "total": total,
        "tp1_success": tp1,
        "sl_before_tp1": sl_before,
        "sl_after_tp1": sl_after,
        "ambiguous": ambiguous,
        "open": opened,
        "gap_invalid": gap_invalid,
        "decided": decided,
        "win_rate": win_rate,
    }


def build_markdown(report):
    summary = report["summary"]

    lines = [
        "# KELAJAK SARI — HISTORICAL BACKTEST",
        "",
        f"Generated: {report['generated_at']}",
        "",
        "## Umumiy natija",
        "",
        f"- Jami signallar: {summary['total']}",
        f"- TP1 ga yetgan: {summary['tp1_success']}",
        f"- TP1 gacha SL: {summary['sl_before_tp1']}",
        f"- TP1 dan keyingi SL: {summary['sl_after_tp1']}",
        f"- Noaniq: {summary['ambiguous']}",
        f"- Hali ochiq: {summary['open']}",
        f"- Gap sababli yaroqsiz: {summary['gap_invalid']}",
        f"- Hisoblangan win rate: {summary['win_rate']}%",
        "",
        "Win rate = TP1 / (TP1 + TP1 gacha SL).",
        "TP1 dan keyingi SL TP1 muvaffaqiyatini bekor qilmaydi.",
        "",
        "## Instrumentlar bo'yicha",
        "",
        "| Instrument | Jami | TP1 | TP1 gacha SL | TP1 dan keyingi SL | Noaniq | Ochiq | Win rate |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for symbol, result in report["by_symbol"].items():
        lines.append(
            f"| {symbol} "
            f"| {result['total']} "
            f"| {result['tp1_success']} "
            f"| {result['sl_before_tp1']} "
            f"| {result['sl_after_tp1']} "
            f"| {result['ambiguous']} "
            f"| {result['open']} "
            f"| {result['win_rate']}% |"
        )

    if report["failures"]:
        lines += [
            "",
            "## Ma'lumot yoki tahlil xatolari",
            "",
        ]

        for symbol, error in report["failures"].items():
            lines.append(f"- {symbol}: {error}")

    lines += [
        "",
        "## Metodologiya va cheklovlar",
        "",
        "- Signal qoidalari bot_v4.py dagi analyze() dan olinadi.",
        "- Signal timeframe: M15.",
        "- H1 va H4 yo'nalishi tasdiqlanadi.",
        "- D1 yo'nalishi va bozor filtrlari bot kodidagidek ishlaydi.",
        "- Faqat signal vaqtida yopilgan shamlar ishlatiladi.",
        "- Kirish keyingi M15 sham OPEN narxida taxmin qilinadi.",
        "- SL va TP asl signal darajalarida qoladi.",
        "- Bir shamda SL va yangi TP tegsa AMBIGUOUS.",
        "- Bir shamda bir nechta TP tegsa, ularning barchasi qayd qilinadi.",
        "- Spread, komissiya va slippage kiritilmagan.",
        "- Binance BTC/ETH spot narxi broker CFD narxidan farq qilishi mumkin.",
        "- Bu broker ijrosi emas, tarixiy OHLC simulyatsiyasi.",
        "- Jonli Kelajak sari fayllari o'zgartirilmagan.",
        "",
    ]

    return "\n".join(lines)


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    prepare_engine_history()

    # Instrumentlar ro'yxati amaldagi V4 kodidan olinadi.
    symbols = list(engine.SYMBOLS)

    logging.info("KELAJAK SARI backtest boshlandi")
    logging.info("Instrumentlar: %s", symbols)

    all_trades = []
    failures = {}

    for symbol in symbols:
        try:
            trades = run_symbol(symbol)
            all_trades.extend(trades)

            logging.info(
                "%s: %s ta signal tekshirildi",
                symbol,
                len(trades),
            )

        except Exception as exc:
            failures[symbol] = str(exc)

            logging.exception(
                "%s backtest xatosi",
                symbol,
            )

    by_symbol = {}

    for symbol in symbols:
        symbol_trades = [
            trade
            for trade in all_trades
            if trade["symbol"] == symbol
        ]

        by_symbol[symbol] = summarize(symbol_trades)

    report = {
        "bot": "KELAJAK SARI",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "strategy_source": "bot_v4.py -> analyze()",
        "signal_timeframe": "M15",
        "higher_timeframes": ["H1", "H4", "D1"],
        "test_bars_per_symbol": TEST_BARS,
        "entry_model": "Next M15 candle open",
        "tp_sl_levels": "Original signal levels, unchanged",
        "tp1_after_sl_rule": (
            "TP1 success remains success if SL is hit later"
        ),
        "same_candle_rule": "AMBIGUOUS if SL and new TP both touched",
        "costs_included": False,
        "summary": summarize(all_trades),
        "by_symbol": by_symbol,
        "failures": failures,
        "trades": all_trades,
    }

    json_path = OUT / "kelajak_backtest.json"
    csv_path = OUT / "kelajak_backtest.csv"
    md_path = OUT / "kelajak_backtest.md"

    json_path.write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    try:
        import pandas as pd

        pd.DataFrame(all_trades).to_csv(
            csv_path,
            index=False,
        )

    except Exception:
        logging.exception("CSV hisobot yozilmadi")

    markdown = build_markdown(report)

    md_path.write_text(
        markdown,
        encoding="utf-8",
    )

    print(markdown)

    if failures:
        logging.warning(
            "Ba'zi instrumentlar tekshirilmay qoldi: %s",
            list(failures),
        )

    if not all_trades:
        raise RuntimeError(
            "Hech qanday signal tekshirilmadi. "
            "Ma'lumot manbasi va strategiya loglarini tekshiring."
        )

    logging.info("BACKTEST FINISHED")


if __name__ == "__main__":
    main()
