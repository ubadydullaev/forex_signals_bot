#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
KELAJAK SARI — STRATEGY-FAITHFUL HISTORICAL BACKTEST

- Faqat bot_v4.py dagi amaldagi analyze() strategiyasidan foydalanadi.
- Instrumentlar bot_v4.py dan olinadi.
- M15 kirish signallari, H1/H4 tasdiqlari, D1 bonus.
- Faqat yopilgan shamlar.
- Signal yopilgandan keyingi sham OPEN narxida kirish.
- TP1/TP2/TP3 va SL alohida kuzatiladi.
- TP1 dan keyingi SL TP1 muvaffaqiyatini bekor qilmaydi.
- Bir shamda TP va SL tegsa AMBIGUOUS.
- Botning jonli kodiga tegmaydi.
"""

from __future__ import annotations

import os
import sys
import json
import math
import time
import logging
import subprocess
from pathlib import Path
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "ai_auditor" / "reports"
DATA = ROOT / "ai_auditor" / "market_data"

# bot_v4.py importida talab qilinadigan muhit qiymatlari.
# Bu skript Telegram xabar yubormaydi va state saqlamaydi.
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "AUDIT_ONLY")
os.environ.setdefault("TELEGRAM_CHAT_ID", "0")
os.environ.setdefault("CLOUDFLARE_WORKER_URL", "https://example.invalid")
os.environ.setdefault("WEBHOOK_SECRET", "AUDIT_ONLY")
os.environ.setdefault("GITHUB_TOKEN", "AUDIT_ONLY")
os.environ.setdefault("GITHUB_REPOSITORY", "AUDIT_ONLY/AUDIT_ONLY")

import bot_v4 as engine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)

BINANCE_URL = "https://data-api.binance.vision/api/v3/klines"

# Backtest uzunligi. 500 ta M15 shamdan keyingi davr tekshiriladi.
TEST_BARS = 500
MIN_HISTORY = 220

# Ma'lumot olish uchun tarixiy oraliqlar.
LOOKBACK_DAYS = {
    "m15": 120,
    "h1": 240,
    "h4": 500,
    "d1": 900,
}

INTERVALS = {
    "M15": ("m15", 15 * 60 * 1000),
    "H1": ("h1", 60 * 60 * 1000),
    "H4": ("h4", 4 * 60 * 60 * 1000),
    "D1": ("d1", 24 * 60 * 60 * 1000),
}

session = requests.Session()
session.headers.update({"User-Agent": "KelajakSari-Auditor/1.0"})


def valid_candle(row):
    try:
        values = [
            float(row["open"]),
            float(row["high"]),
            float(row["low"]),
            float(row["close"]),
        ]
        if not all(math.isfinite(x) and x > 0 for x in values):
            return False

        op, hi, lo, cl = values
        return lo <= op <= hi and lo <= cl <= hi and lo <= hi
    except (KeyError, TypeError, ValueError):
        return False


def normalize(rows, duration_ms):
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    unique = {}

    for row in rows:
        try:
            ts = int(row["timestamp"])

            # Faqat to'liq yopilgan shamlar.
            if ts + duration_ms > now_ms:
                continue

            candle = {
                "timestamp": ts,
                "time": datetime.fromtimestamp(
                    ts / 1000, timezone.utc
                ).isoformat(),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": row.get("volume"),
            }

            if valid_candle(candle):
                unique[ts] = candle

        except (KeyError, TypeError, ValueError, OverflowError):
            continue

    return sorted(unique.values(), key=lambda x: x["timestamp"])


def fetch_binance(symbol, interval, duration_ms):
    pair = engine.BINANCE_SYMBOLS[symbol]
    binance_interval = {
        "m15": "15m",
        "h1": "1h",
        "h4": "4h",
        "d1": "1d",
    }[interval]

    end_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    start_ms = end_ms - LOOKBACK_DAYS[interval] * 86400000
    rows = []

    while start_ms < end_ms:
        response = session.get(
            BINANCE_URL,
            params={
                "symbol": pair,
                "interval": binance_interval,
                "startTime": start_ms,
                "endTime": end_ms,
                "limit": 1000,
            },
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()

        if not isinstance(payload, list) or not payload:
            break

        for item in payload:
            try:
                rows.append({
                    "timestamp": int(item[0]),
                    "open": float(item[1]),
                    "high": float(item[2]),
                    "low": float(item[3]),
                    "close": float(item[4]),
                    "volume": float(item[5]),
                })
            except (IndexError, TypeError, ValueError):
                continue

        last_ts = int(payload[-1][0])
        next_start = last_ts + duration_ms

        if next_start <= start_ms:
            break

        start_ms = next_start
        time.sleep(0.15)

    return normalize(rows, duration_ms)


def fetch_dukascopy(symbol, interval, duration_ms):
    instrument = engine.DUKASCOPY_SYMBOLS[symbol]
    days = LOOKBACK_DAYS[interval]

    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=days)).strftime("%Y-%m-%d")
    end = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    DATA.mkdir(parents=True, exist_ok=True)

    filename = (
        f"audit_{instrument}_{interval}_"
        f"{now.strftime('%Y%m%d%H%M%S')}"
    )
    output = DATA / (filename + ".json")

    command = [
        "npx", "--no-install", "dukascopy-node",
        "-i", instrument,
        "-from", start,
        "-to", end,
        "-t", interval,
        "-f", "json",
        "-dir", str(DATA.resolve()),
        "-fn", filename,
        "--cache",
        "--retries", "3",
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )

    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "")[-2000:]
        raise RuntimeError(f"Dukascopy xatosi: {detail}")

    if not output.exists():
        raise RuntimeError("Dukascopy fayli topilmadi")

    with output.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)

    if not isinstance(raw, list):
        raise RuntimeError("Dukascopy JSON formati noto'g'ri")

    return normalize(raw, duration_ms)


def fetch_history(symbol, timeframe):
    interval, duration_ms = INTERVALS[timeframe]

    if symbol in engine.BINANCE_SYMBOLS:
        candles = fetch_binance(symbol, interval, duration_ms)
    else:
        candles = fetch_dukascopy(symbol, interval, duration_ms)

    if len(candles) < MIN_HISTORY + 2:
        raise RuntimeError(
            f"{symbol} {timeframe}: tarix yetarli emas "
            f"({len(candles)} sham)"
        )

    logging.info(
        "%s %s: %s yopilgan sham",
        symbol, timeframe, len(candles),
    )
    return candles


def frame(candles):
    return pd.DataFrame(candles).reset_index(drop=True)


def closed_higher_timeframes(history, signal_close_ms):
    result = {}

    for tf in ("H1", "H4", "D1"):
        candles = history.get(tf, [])
        duration = INTERVALS[tf][1]

        # Yuqori timeframe shamining yopilish vaqti
        # signal shamining yopilishidan kech bo'lmasligi kerak.
        closed = [
            c for c in candles
            if c["timestamp"] + duration <= signal_close_ms
        ]

        if len(closed) >= MIN_HISTORY:
            result[tf] = closed

    return result


def side_hits_tp(side, candle, price):
    if side == "BUY":
        return float(candle["high"]) >= price
    return float(candle["low"]) <= price


def side_hits_sl(side, candle, price):
    if side == "BUY":
        return float(candle["low"]) <= price
    return float(candle["high"]) >= price


def inspect_trade(signal, candles, entry_index):
    side = signal["side"]
    entry = float(candles[entry_index]["open"])

    original_entry = float(signal["entry"])
    original_sl = float(signal["sl"])
    original_tps = [float(x) for x in signal["tps"][:3]]

    # Signal yopilgandan keyin narx keskin sakrab,
    # rejalashtirilgan SL/TP oralig'idan chiqib ketsa,
    # bunday savdoni sun'iy ravishda qabul qilmaymiz.
    if side == "BUY":
        if not original_sl < entry < original_tps[0]:
            return None
        risk = original_entry - original_sl
        if risk <= 0:
            return None

        shift = entry - original_entry
        sl = original_sl + shift
        tps = [x + shift for x in original_tps]

    else:
        if not original_tps[0] < entry < original_sl:
            return None
        risk = original_sl - original_entry
        if risk <= 0:
            return None

        shift = entry - original_entry
        sl = original_sl + shift
        tps = [x + shift for x in original_tps]

    hit_tps = set()
    post_tp1_sl = False
    ambiguous = False
    final_status = "OPEN"
    exit_time = None
    max_hold = min(len(candles), entry_index + 500)

    for j in range(entry_index, max_hold):
        candle = candles[j]
        sl_hit = side_hits_sl(side, candle, sl)

        touched = [
            n for n, tp in enumerate(tps, start=1)
            if n not in hit_tps and side_hits_tp(side, candle, tp)
        ]

        # Bir sham ichida SL va yangi TP tegsa,
        # ularning ketma-ketligi OHLC dan aniqlanmaydi.
        if sl_hit and touched:
            ambiguous = True
            final_status = "AMBIGUOUS"
            exit_time = candle["time"]
            break

        if sl_hit:
            exit_time = candle["time"]

            if 1 in hit_tps:
                post_tp1_sl = True
                final_status = "TP1_SUCCESS_SL_AFTER"
            else:
                final_status = "SL_BEFORE_TP1"

            break

        if touched:
            hit_tps.update(touched)

            if 3 in hit_tps:
                final_status = "TP3"
                exit_time = candle["time"]
                break

            if 2 in hit_tps:
                final_status = "TP2"
            elif 1 in hit_tps:
                final_status = "TP1"

    if final_status == "OPEN":
        exit_time = candles[max_hold - 1]["time"]

    return {
        "symbol": signal["symbol"],
        "timeframe": signal["timeframe"],
        "side": side,
        "score": signal["score"],
        "signal_time": signal["candle_time"],
        "entry_time": candles[entry_index]["time"],
        "exit_time": exit_time,
        "signal_close_entry": original_entry,
        "actual_entry": entry,
        "sl": sl,
        "tp1": tps[0],
        "tp2": tps[1],
        "tp3": tps[2],
        "hit_tps": sorted(hit_tps),
        "status": final_status,
        "tp1_success": 1 in hit_tps,
        "sl_before_tp1": final_status == "SL_BEFORE_TP1",
        "sl_after_tp1": post_tp1_sl,
        "ambiguous": ambiguous,
        "adx": signal["adx"],
        "rsi": signal["rsi"],
        "atr": signal["atr"],
        "risk_price": risk,
    }


def run_symbol(symbol):
    history = {}

    for tf in ("M15", "H1", "H4", "D1"):
        history[tf] = fetch_history(symbol, tf)

    m15 = history["M15"]

    first = max(
        MIN_HISTORY,
        len(m15) - TEST_BARS - 1,
    )

    trades = []
    next_free = first

    for i in range(first, len(m15) - 1):
        if i < next_free:
            continue

        signal_candle = m15[i]
        signal_close_ms = (
            signal_candle["timestamp"]
            + INTERVALS["M15"][1]
        )

        higher = closed_higher_timeframes(
            history,
            signal_close_ms,
        )

        if not all(tf in higher for tf in ("H1", "H4", "D1")):
            continue

        try:
            signal = engine.analyze(
                symbol=symbol,
                timeframe="M15",
                candles=m15[:i + 1],
                h1=higher["H1"],
                h4=higher["H4"],
                d1=higher["D1"],
                m15=m15[:i + 1],
            )
        except Exception:
            logging.exception("%s M15 signal tahlilida xato", symbol)
            continue

        if signal is None:
            continue

        # Signal shamidan keyingi sham OPEN narxida kirish.
        trade = inspect_trade(signal, m15, i + 1)

        if trade is None:
            continue

        trades.append(trade)

        # Bir savdo tugamaguncha shu instrumentda
        # parallel yangi pozitsiya ochilmaydi.
        if trade["exit_time"]:
            exit_index = next(
                (
                    k for k in range(i + 1, len(m15))
                    if m15[k]["time"] == trade["exit_time"]
                ),
                i + 1,
            )
            next_free = max(i + 1, exit_index)

    return trades


def summarize(trades):
    total = len(trades)

    tp1 = sum(x["tp1_success"] for x in trades)
    sl = sum(x["sl_before_tp1"] for x in trades)
    post = sum(x["sl_after_tp1"] for x in trades)
    ambiguous = sum(x["ambiguous"] for x in trades)
    opened = sum(x["status"] == "OPEN" for x in trades)

    decided = tp1 + sl

    return {
        "total": total,
        "tp1_success": tp1,
        "sl_before_tp1": sl,
        "sl_after_tp1": post,
        "ambiguous": ambiguous,
        "open": opened,
        "decided": decided,
        "win_rate": round(tp1 / decided * 100, 2) if decided else None,
    }


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    all_trades = []
    failures = {}

    # Instrumentlar ro'yxati faqat amaldagi bot_v4.py dan olinadi.
    symbols = list(engine.SYMBOLS)

    logging.info("Kelajak sari backtest boshlandi")
    logging.info("Instrumentlar: %s", symbols)

    for symbol in symbols:
        try:
            trades = run_symbol(symbol)
            all_trades.extend(trades)
            logging.info("%s: %s savdo", symbol, len(trades))
        except Exception as exc:
            failures[symbol] = str(exc)
            logging.exception("%s backtest bajarilmadi", symbol)

    summary = summarize(all_trades)

    by_symbol = {}
    for symbol in symbols:
        rows = [x for x in all_trades if x["symbol"] == symbol]
        by_symbol[symbol] = summarize(rows)

    report = {
        "bot": "KELAJAK SARI",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "method": {
            "strategy": "bot_v4.py analyze()",
            "signal_timeframe": "M15",
            "higher_timeframes": ["H1", "H4", "D1"],
            "entry": "Next M15 candle open",
            "closed_candles_only": True,
            "tp1_after_sl_rule": "TP1 remains a success if SL is hit later",
            "same_candle_tp_sl": "AMBIGUOUS",
            "spread_commission_slippage": "Not included unless separately supplied",
            "historical_bars_per_symbol": TEST_BARS,
        },
        "summary": summary,
        "by_symbol": by_symbol,
        "failures": failures,
        "trades": all_trades,
    }

    json_path = OUT / "kelajak_backtest.json"
    csv_path = OUT / "kelajak_backtest.csv"
    md_path = OUT / "kelajak_backtest.md"

    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    pd.DataFrame(all_trades).to_csv(
        csv_path,
        index=False,
    )

    lines = [
        "# KELAJAK SARI — TARIXIY BACKTEST",
        "",
        f"Tekshiruv: {report['generated_at']}",
        "",
        f"- Jami savdo: {summary['total']}",
        f"- TP1 ga yetgan: {summary['tp1_success']}",
        f"- TP1 gacha SL: {summary['sl_before_tp1']}",
        f"- TP1 dan keyingi SL: {summary['sl_after_tp1']}",
        f"- Noaniq: {summary['ambiguous']}",
        f"- Ochiq: {summary['open']}",
        f"- Win rate: {summary['win_rate']}%",
        "",
        "## Instrumentlar",
        "",
        "| Instrument | Jami | TP1 | TP1 gacha SL | TP1 dan keyingi SL | Noaniq | Win rate |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]

    for symbol, item in by_symbol.items():
        lines.append(
            f"| {symbol} | {item['total']} | "
            f"{item['tp1_success']} | {item['sl_before_tp1']} | "
            f"{item['sl_after_tp1']} | {item['ambiguous']} | "
            f"{item['win_rate']}% |"
        )

    if failures:
        lines += ["", "## Ma'lumot olish xatolari", ""]
        for symbol, error in failures.items():
            lines.append(f"- {symbol}: {error}")

    lines += [
        "",
        "## Cheklovlar",
        "",
        "- Bu tarixiy simulyatsiya, broker ijrosi emas.",
        "- Spread, komissiya va slippage kiritilmagan.",
        "- Binance BTC/ETH spot narxi broker CFD narxidan farq qilishi mumkin.",
        "- Bir shamda SL va TP tegsa AMBIGUOUS deb belgilanadi.",
        "- Kelajak sari jonli strategiyasi o'zgartirilmagan.",
        "",
    ]

    md_path.write_text("\n".join(lines), encoding="utf-8")

    print("\n".join(lines))
    print("\nBACKTEST FINISHED")


if __name__ == "__main__":
    main()
