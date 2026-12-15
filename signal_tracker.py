import logging
from datetime import datetime, timezone

TIMEFRAME_MS = {
    "M15": 15 * 60 * 1000,
    "M30": 30 * 60 * 1000,
    "H1": 60 * 60 * 1000,
    "H4": 4 * 60 * 60 * 1000,
}

MAX_TRACKED_SIGNALS = 500

TERMINAL_STATUSES = {
    "TP1_HIT",
    "TP2_HIT",
    "TP3_HIT",
    "SL_HIT",
    "SL_AFTER_TP1",
    "SL_AFTER_TP2",
    "SL_AFTER_TP3",
    "AMBIGUOUS",
    "AMBIGUOUS_AFTER_TP1",
}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def signal_timestamp_ms(value):
    dt = datetime.fromisoformat(
        str(value).replace("Z", "+00:00")
    )

    if dt.tzinfo is None:
        raise ValueError("Signal vaqtida timezone yo'q")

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

    tps = [float(x) for x in all_tps[:3]]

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
        "result_recorded_at": None,
        "diagnostics": {
            name: signal[name]
            for name in (
                "score",
                "adx",
                "plus_di",
                "minus_di",
                "rsi",
                "atr",
                "ema20",
                "ema50",
                "ema200",
                "h1_direction",
                "h4_direction",
                "d1_direction",
                "signal_body_ratio",
                "ema20_distance_atr",
            )
            if name in signal
        },
        "created_at": utc_now(),
    }

    logging.info("Tracker: %s ro'yxatga olindi", key)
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

    while len(tracked) > MAX_TRACKED_SIGNALS and finished:
        key, _ = finished.pop(0)
        tracked.pop(key, None)


def price_digits(symbol):
    if symbol in ("US500", "DE30"):
        return 1
    if symbol in ("XAUUSD", "BRENT", "BTCUSD", "ETHUSD"):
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
        "🟣 <b>KELAJAK SARI</b>",
        "",
        f"📊 <b>{symbol} — {item['side']}</b>",
        f"⏱ Timeframe: <b>{item['timeframe']}</b>",
        "━━━━━━━━━━━━━━",
        f"🎯 Entry: <code>{fmt(item['entry'])}</code>",
        f"🛑 SL: <code>{fmt(item['sl'])}</code>",
        "",
    ]

    for index, tp in enumerate(item.get("tps", [])):
        mark = (
            "✅"
            if index + 1 in item.get("hit_tps", [])
            else "▫️"
        )
        lines.append(
            f"{mark} TP{index + 1}: <code>{fmt(tp)}</code>"
        )

    lines.extend(["━━━━━━━━━━━━━━", ""])

    if event.startswith("TP"):
        lines.extend([
            f"🎯 <b>{event} HIT</b>",
            f"{event} darajasiga yetdi.",
        ])

    elif event.startswith("SL_AFTER_TP"):
        level = event.replace("SL_AFTER_", "")
        lines.extend([
            f"🛑 <b>SL — {level} DAN KEYIN</b>",
            f"Signal avval {level} ga yetgan. "
            "Bu TP1 dan oldingi zarar hisoblanmaydi.",
        ])

    elif event == "SL":
        lines.extend([
            "🛑 <b>STOP LOSS HIT</b>",
            "TP1 ga yetmasdan stop-lossga tegdi.",
        ])

    elif event == "AMBIGUOUS_AFTER_TP1":
        lines.extend([
            "⚠️ <b>AMBIGUOUS — TP1 DAN KEYIN</b>",
            "TP1 avval qayd etilgan. Keyingi shamda "
            "TP va SL ketma-ketligini aniqlab bo'lmadi.",
        ])

    elif event == "AMBIGUOUS":
        lines.extend([
            "⚠️ <b>AMBIGUOUS</b>",
            "Bir sham ichida TP va SL darajalariga tegdi. "
            "Qaysi biri birinchi bo'lganini aniqlab bo'lmadi.",
        ])

    lines.extend([
        "",
        f"🕯 Signal: {item['signal_candle_time']}",
        "📍 Natija sham vaqti: "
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
        notified = set(item.get("notified_to", []))

    message = format_result(item, event)

    for user_id in item.get("delivered_to", []):
        user_id = str(user_id)

        if user_id in notified:
            continue

        try:
            send_telegram(user_id, message)
            notified.add(user_id)
            changed = True
        except Exception:
            logging.exception(
                "Natija xabari yuborilmadi: %s %s",
                user_id,
                event,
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


def set_terminal_result(item, status, candle):
    item["status"] = status
    item["result_candle_time"] = candle.get("time")
    item["result_recorded_at"] = utc_now()


def migrate_old_results(tracked):
    """
    Eski versiyada TP1/TP2 ga yetib, keyin SL bo'lgan
    signallar SL_HIT deb noto'g'ri qayd etilgan.
    Ularni yangi alohida statusga o'tkazadi.
    """
    changed = False

    for item in tracked.values():
        status = item.get("status")
        hit_tps = sorted(set(
            int(x) for x in item.get("hit_tps", [])
        ))

        if status == "SL_HIT" and hit_tps:
            level = max(hit_tps)
            item["status"] = f"SL_AFTER_TP{level}"
            item.setdefault(
                "result_recorded_at",
                item.get("created_at") or utc_now(),
            )
            changed = True

            logging.info(
                "Eski natija tuzatildi: %s -> SL_AFTER_TP%s",
                item.get("symbol"),
                level,
            )

        elif status == "AMBIGUOUS" and 1 in hit_tps:
            item["status"] = "AMBIGUOUS_AFTER_TP1"
            item.setdefault(
                "result_recorded_at",
                item.get("created_at") or utc_now(),
            )
            changed = True

    return changed


def evaluate_tracked_signals(state, candle_cache, send_telegram):
    tracked = state.setdefault("tracked_signals", {})
    changed = migrate_old_results(tracked)

    for key, item in list(tracked.items()):
        status = item.get("status", "OPEN")

        if status in TERMINAL_STATUSES:
            continue

        if status != "OPEN":
            continue

        candles = candle_cache.get(
            (item["symbol"], item["timeframe"]),
            [],
        )

        if not candles:
            continue

        start = int(item["signal_candle_end_ms"])

        hit_tps = set(
            int(x) for x in item.get("hit_tps", [])
        )

        tps = [
            float(x)
            for x in item.get("tps", [])
        ]

        for candle in candles:
            candle_ms = int(candle["timestamp"])

            if candle_ms < start:
                continue

            sl_hit = candle_hits_sl(item, candle)

            touched = []

            for index, tp in enumerate(tps, start=1):
                if index in hit_tps:
                    continue

                if candle_hits_tp(item, candle, tp):
                    touched.append(index)

            # Bir shamda SL va yangi TP tegsa,
            # ularning ketma-ketligi noma'lum.
            if sl_hit and touched:
                if 1 in hit_tps:
                    status = "AMBIGUOUS_AFTER_TP1"
                else:
                    status = "AMBIGUOUS"

                set_terminal_result(item, status, candle)
                changed = True

                logging.warning(
                    "Tracker %s: %s",
                    status,
                    key,
                )

                changed |= notify_event(
                    item,
                    status,
                    send_telegram,
                )
                break

            if sl_hit:
                if hit_tps:
                    level = max(hit_tps)
                    status = f"SL_AFTER_TP{level}"
                    event = status
                else:
                    status = "SL_HIT"
                    event = "SL"

                set_terminal_result(item, status, candle)
                changed = True

                logging.info(
                    "Tracker %s: %s",
                    status,
                    key,
                )

                changed |= notify_event(
                    item,
                    event,
                    send_telegram,
                )
                break

            if touched:
                for index in touched:
                    hit_tps.add(index)
                    item["hit_tps"] = sorted(hit_tps)

                    event = f"TP{index}"
                    changed = True

                    logging.info(
                        "Tracker %s: %s",
                        event,
                        key,
                    )

                    changed |= notify_event(
                        item,
                        event,
                        send_telegram,
                    )

                item["result_candle_time"] = candle.get("time")

                if len(hit_tps) >= len(tps):
                    final_level = len(tps)
                    status = f"TP{final_level}_HIT"

                    set_terminal_result(
                        item,
                        status,
                        candle,
                    )

                    changed = True
                    break

    return changed
