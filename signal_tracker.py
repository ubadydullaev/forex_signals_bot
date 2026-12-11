import logging
from datetime import datetime

TIMEFRAME_MS = {
    "M15": 15 * 60 * 1000,
    "M30": 30 * 60 * 1000,
    "H1": 60 * 60 * 1000,
    "H4": 4 * 60 * 60 * 1000,
}

MAX_TRACKED_SIGNALS = 500


def signal_timestamp_ms(value):
    dt = datetime.fromisoformat(
        str(value).replace("Z", "+00:00")
    )

    if dt.tzinfo is None:
        raise ValueError("Timezone yo'q")

    return int(dt.timestamp() * 1000)


def register_tracked_signal(state, signal, record):
    delivered = sorted(set(
        str(x) for x in record.get("delivered_to", [])
    ))

    if not delivered:
        return False

    tf = signal["timeframe"]

    if tf not in TIMEFRAME_MS:
        return False

    candle_time = signal["candle_time"]

    key = (
        f"{signal['symbol']}_{tf}_"
        f"{candle_time}_{signal['side']}"
    )

    tracked = state.setdefault("tracked_signals", {})

    if key in tracked:
        item = tracked[key]

        item["delivered_to"] = sorted(set(
            item.get("delivered_to", []) + delivered
        ))

        return False

    all_tps = signal.get("tps", [])

    if not all_tps and signal.get("tp1") is not None:
        all_tps = [signal["tp1"]]

    # V4 strategiyasidagi TP darajalaridan
    # dastlabki uchtasini kuzatamiz.
    tps = [
        float(x)
        for x in all_tps[:3]
    ]

    if not tps:
        return False

    tracked[key] = {
        "symbol": signal["symbol"],
        "timeframe": tf,
        "side": signal["side"],

        "entry": float(signal["entry"]),
        "sl": float(signal["sl"]),

        "tps": tps,
        "tp1": tps[0],

        "hit_tps": [],

        "signal_candle_time": candle_time,

        "signal_candle_end_ms": (
            signal_timestamp_ms(candle_time)
            + TIMEFRAME_MS[tf]
        ),

        "delivered_to": delivered,

        "tp_notified_to": {
            f"TP{i + 1}": []
            for i in range(len(tps))
        },

        "notified_to": [],

        "status": "OPEN",

        "result_candle_time": None,

        "diagnostics": {
            name: signal[name]
            for name in (
                "score",
                "adx",
                "plus_di",
                "minus_di",
                "rsi",
                "atr",
                "atr_risk_ratio",
                "ema20",
                "ema50",
                "ema200",
                "supertrend",
                "h1_direction",
                "h4_direction",
                "structure_buy",
                "structure_sell",
            )
            if name in signal
        },

        "created_at": datetime.now().astimezone().isoformat(),
    }

    logging.info(
        "Tracker: %s ro'yxatga olindi",
        key
    )

    prune_tracker(tracked)

    return True


def prune_tracker(tracked):
    if len(tracked) <= MAX_TRACKED_SIGNALS:
        return

    finished = [
        (key, item)
        for key, item in tracked.items()
        if item.get("status") != "OPEN"
    ]

    finished.sort(
        key=lambda x: x[1].get("created_at", "")
    )

    while (
        len(tracked) > MAX_TRACKED_SIGNALS
        and finished
    ):
        key, _ = finished.pop(0)
        tracked.pop(key, None)


def price_digits(symbol):
    if symbol in ("US500", "DE30"):
        return 1

    if symbol in ("XAUUSD", "BRENT", "BTCUSD"):
        return 2

    if symbol == "XAGUSD" or symbol.endswith("JPY"):
        return 3

    return 5


def format_result(item, event):
    symbol = item["symbol"]
    digits = price_digits(symbol)

    def fmt(value):
        return f"{float(value):.{digits}f}"

    lines = [
        "🟠 <b>FOREX SIGNALS V4</b>",
        "",
        f"📊 <b>{symbol} — {item['side']}</b>",
        f"⏱ Timeframe: <b>{item['timeframe']}</b>",
        "━━━━━━━━━━━━━━",
        f"🎯 Entry: <code>{fmt(item['entry'])}</code>",
        f"🛑 SL: <code>{fmt(item['sl'])}</code>",
        "",
    ]

    for index, tp in enumerate(item.get("tps", [])):
        mark = "✅" if index + 1 in item.get("hit_tps", []) else "▫️"

        lines.append(
            f"{mark} TP{index + 1}: "
            f"<code>{fmt(tp)}</code>"
        )

    lines.extend([
        "━━━━━━━━━━━━━━",
        "",
    ])

    if event.startswith("TP"):
        lines.extend([
            f"🎯 <b>{event} HIT</b>",
            f"{event} darajasiga yetdi.",
        ])

    elif event == "SL":
        lines.extend([
            "🛑 <b>STOP LOSS HIT</b>",
            "Stop-loss darajasiga yetdi.",
        ])

    elif event == "AMBIGUOUS":
        lines.extend([
            "⚠️ <b>AMBIGUOUS</b>",
            "Bir sham ichida TP va SL darajalariga tegdi.",
            "Qaysi biri birinchi bo'lganini aniqlab bo'lmadi.",
        ])

    lines.extend([
        "",
        f"🕯 Signal: {item['signal_candle_time']}",
        f"📍 Natija sham vaqti: "
        f"{item.get('result_candle_time') or 'Kutilmoqda'}",
        "",
        "ℹ️ Natija yopilgan shamlar asosida tekshirildi.",
    ])

    return "\n".join(lines)


def notify_event(item, event, send_telegram):
    changed = False

    if event.startswith("TP"):
        notified = set(
            item.setdefault(
                "tp_notified_to", {}
            ).setdefault(event, [])
        )

    else:
        notified = set(
            item.get("notified_to", [])
        )

    message = format_result(item, event)

    for user_id in item.get("delivered_to", []):
        user_id = str(user_id)

        if user_id in notified:
            continue

        try:
            send_telegram(
                user_id,
                message
            )

            notified.add(user_id)
            changed = True

        except Exception:
            logging.exception(
                "Natija xabari yuborilmadi: %s %s",
                user_id,
                event
            )

    if event.startswith("TP"):
        item["tp_notified_to"][event] = sorted(notified)
    else:
        item["notified_to"] = sorted(notified)

    return changed


def candle_hits_tp(item, candle, tp):
    if item["side"] == "BUY":
        return float(candle["high"]) >= tp

    return float(candle["low"]) <= tp


def candle_hits_sl(item, candle):
    sl = float(item["sl"])

    if item["side"] == "BUY":
        return float(candle["low"]) <= sl

    return float(candle["high"]) >= sl


def evaluate_tracked_signals(
    state,
    candle_cache,
    send_telegram
):
    tracked = state.setdefault(
        "tracked_signals", {}
    )

    changed = False

    terminal_statuses = (
        "TP1_HIT",
        "SL_HIT",
        "AMBIGUOUS",
        "TP2_HIT",
        "TP3_HIT",
    )

    for key, item in list(tracked.items()):

        status = item.get("status", "OPEN")

        # Eski tracker formatidagi yakunlangan
        # signallar qayta hisoblanmaydi.
        if status in terminal_statuses:
            continue

        if status != "OPEN":
            continue

        candles = candle_cache.get(
            (
                item["symbol"],
                item["timeframe"]
            ),
            []
        )

        if not candles:
            continue

        start = int(
            item["signal_candle_end_ms"]
        )

        hit_tps = set(
            int(x)
            for x in item.get("hit_tps", [])
        )

        tps = [
            float(x)
            for x in item.get("tps", [])
        ]

        for candle in candles:

            candle_time = int(
                candle["timestamp"]
            )

            if candle_time < start:
                continue

            sl_hit = candle_hits_sl(
                item,
                candle
            )

            touched = []

            for index, tp in enumerate(tps, start=1):

                if index in hit_tps:
                    continue

                if candle_hits_tp(
                    item,
                    candle,
                    tp
                ):
                    touched.append(index)

            # Bitta shamda SL va TP:
            # ketma-ketlikni aniqlab bo'lmaydi.
            if sl_hit and touched:

                item["status"] = "AMBIGUOUS"

                item["result_candle_time"] = candle.get(
                    "time"
                )

                changed = True

                logging.warning(
                    "Tracker AMBIGUOUS: %s",
                    key
                )

                changed |= notify_event(
                    item,
                    "AMBIGUOUS",
                    send_telegram
                )

                break

            # Faqat SL tegdi.
            if sl_hit:

                item["status"] = "SL_HIT"

                item["result_candle_time"] = candle.get(
                    "time"
                )

                changed = True

                logging.info(
                    "Tracker SL: %s",
                    key
                )

                changed |= notify_event(
                    item,
                    "SL",
                    send_telegram
                )

                break

            # TP darajalari.
            if touched:

                for index in touched:

                    hit_tps.add(index)

                    item["hit_tps"] = sorted(
                        hit_tps
                    )

                    event = f"TP{index}"

                    changed = True

                    logging.info(
                        "Tracker %s: %s",
                        event,
                        key
                    )

                    changed |= notify_event(
                        item,
                        event,
                        send_telegram
                    )

                item["result_candle_time"] = candle.get(
                    "time"
                )

                # Oxirgi kuzatilayotgan TP ga yetdi.
                if len(hit_tps) >= len(tps):

                    final_level = len(tps)

                    item["status"] = (
                        f"TP{final_level}_HIT"
                    )

                    changed = True

                    break

    return changed
