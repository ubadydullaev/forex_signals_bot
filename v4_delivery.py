import logging
import time
import uuid
from datetime import datetime, timedelta, timezone

import bot_v4 as engine
import v4_state_store

v4_state_store.configure(engine)

BOT_LABEL = "🟣 KELAJAK SARI"
ADMIN_ID = str(engine.ADMIN_ID)

SIGNAL_COOLDOWN_MINUTES = 15

TERMINAL_STATUSES = {
    "SL_HIT",
    "SL_AFTER_TP1",
    "SL_AFTER_TP2",
    "SL_AFTER_TP3",
    "AMBIGUOUS",
    "AMBIGUOUS_AFTER_TP1",
    "TP1_HIT",
    "TP2_HIT",
    "TP3_HIT",
}

_original_format_signal = engine.format_signal
_original_send_telegram = engine.send_telegram
_original_get_delivery_record = engine.get_delivery_record
_original_analyze = engine.analyze
_original_merge_tracked_records = v4_state_store.merge_tracked_records

_signal_messages = {}
MARKER_TTL_SECONDS = 600


def utc_now():
    return datetime.now(timezone.utc)


def parse_datetime(value):
    if not value:
        return None

    try:
        result = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )

        if result.tzinfo is None:
            result = result.replace(tzinfo=timezone.utc)

        return result.astimezone(timezone.utc)

    except (TypeError, ValueError):
        return None


# =========================================================
# STATE MERGE — YANGI STATUS ESKI STATUSGA YUTQAZMASIN
# =========================================================

STATUS_PRIORITY = {
    "OPEN": 0,
    "SL_HIT": 1,
    "AMBIGUOUS": 2,
    "SL_AFTER_TP1": 3,
    "AMBIGUOUS_AFTER_TP1": 4,
    "TP1_HIT": 5,
    "SL_AFTER_TP2": 6,
    "TP2_HIT": 7,
    "SL_AFTER_TP3": 8,
    "TP3_HIT": 9,
}


def merge_tracked_records_safe(remote, local):
    result = _original_merge_tracked_records(remote, local)

    if not isinstance(remote, dict) or not isinstance(local, dict):
        return result

    old_status = str(remote.get("status", "OPEN"))
    new_status = str(local.get("status", "OPEN"))

    old_rank = STATUS_PRIORITY.get(old_status, 0)
    new_rank = STATUS_PRIORITY.get(new_status, 0)

    if new_rank > old_rank:
        result["status"] = new_status

    # TP darajalari yo'qolib ketmasin.
    result["hit_tps"] = sorted(set(
        int(x)
        for x in (
            remote.get("hit_tps", [])
            + local.get("hit_tps", [])
        )
    ))

    # Natija qayd qilingan eng yangi vaqt saqlanadi.
    old_time = parse_datetime(
        remote.get("result_recorded_at")
    )
    new_time = parse_datetime(
        local.get("result_recorded_at")
    )

    if old_time and new_time:
        result["result_recorded_at"] = (
            local.get("result_recorded_at")
            if new_time >= old_time
            else remote.get("result_recorded_at")
        )
    elif new_time:
        result["result_recorded_at"] = local.get(
            "result_recorded_at"
        )
    elif old_time:
        result["result_recorded_at"] = remote.get(
            "result_recorded_at"
        )

    return result


v4_state_store.merge_tracked_records = merge_tracked_records_safe


# =========================================================
# SIGNAL QUALITY GUARD
# =========================================================

def signal_quality_guard(signal, candles):
    symbol = str(signal.get("symbol", "")).upper()
    side = str(signal.get("side", "")).upper()
    group = str(signal.get("group", "")).upper()

    if not candles:
        return False, "Sham ma'lumoti yo'q"

    last = candles[-1]

    try:
        opening = float(last["open"])
        high = float(last["high"])
        low = float(last["low"])
        close = float(last["close"])

        entry = float(signal["entry"])
        atr = float(signal["atr"])
        ema20 = float(signal["ema20"])
        adx = float(signal["adx"])
        plus_di = float(signal["plus_di"])
        minus_di = float(signal["minus_di"])
        rsi = float(signal["rsi"])

    except (KeyError, TypeError, ValueError):
        return False, "Sifat filtri uchun indikatorlar yetishmaydi"

    candle_range = high - low

    if candle_range <= 0 or atr <= 0:
        return False, "Sham diapazoni yoki ATR noto'g'ri"

    body_ratio = abs(close - opening) / candle_range
    close_position = (close - low) / candle_range
    ema_distance = abs(entry - ema20) / atr

    # Haddan tashqari kech kirishdan himoya.
    max_extension = {
        "CRYPTO": 1.25,
        "FOREX": 0.90,
        "METALS": 1.00,
        "INDEX": 1.00,
    }.get(group, 0.90)

    if symbol == "AUDUSD":
        max_extension = 0.75
    elif symbol in ("USDCAD", "USDCHF"):
        max_extension = 0.85

    if ema_distance > max_extension:
        return False, (
            f"Narx EMA20 dan uzoqlashgan: "
            f"{ema_distance:.2f} ATR"
        )

    if group == "FOREX":
        # Signal shamining o'zi ham yo'nalishni tasdiqlashi kerak.
        if side == "BUY":
            if close <= opening:
                return False, "BUY uchun sham ko'tariluvchi emas"

            if close_position < 0.60:
                return False, "BUY sham yopilishi kuchsiz"

            di_gap = plus_di - minus_di

        elif side == "SELL":
            if close >= opening:
                return False, "SELL uchun sham pasayuvchi emas"

            if close_position > 0.40:
                return False, "SELL sham yopilishi kuchsiz"

            di_gap = minus_di - plus_di

        else:
            return False, "Signal yo'nalishi noto'g'ri"

        if symbol == "AUDUSD":
            min_adx = 23.0
            min_di_gap = 4.0
            min_body = 0.45

            if side == "BUY" and not 52 <= rsi <= 62:
                return False, f"AUDUSD BUY RSI mos emas: {rsi:.1f}"

            if side == "SELL" and not 38 <= rsi <= 48:
                return False, f"AUDUSD SELL RSI mos emas: {rsi:.1f}"

        else:
            min_adx = 20.0
            min_di_gap = 2.5
            min_body = 0.35

        if adx < min_adx:
            return False, f"ADX kuchsiz: {adx:.1f}"

        if di_gap < min_di_gap:
            return False, f"DI farqi kuchsiz: {di_gap:.1f}"

        if body_ratio < min_body:
            return False, (
                f"Signal sham tanasi kichik: "
                f"{body_ratio:.2f}"
            )

    signal["signal_body_ratio"] = round(body_ratio, 4)
    signal["signal_close_position"] = round(close_position, 4)
    signal["ema20_distance_atr"] = round(ema_distance, 4)

    return True, "Qo'shimcha sifat filtri tasdiqladi"


def guarded_analyze(*args, **kwargs):
    signal = _original_analyze(*args, **kwargs)

    if signal is None:
        return None

    candles = (
        args[2]
        if len(args) > 2
        else kwargs.get("candles", [])
    )

    approved, reason = signal_quality_guard(
        signal,
        candles,
    )

    if not approved:
        logging.info(
            "QUALITY BLOCK: %s %s %s — %s",
            signal.get("symbol"),
            signal.get("timeframe"),
            signal.get("side"),
            reason,
        )
        return None

    logging.info(
        "QUALITY PASS: %s %s %s | EMA distance=%.2f ATR",
        signal.get("symbol"),
        signal.get("timeframe"),
        signal.get("side"),
        signal.get("ema20_distance_atr", 0),
    )

    return signal


engine.analyze = guarded_analyze


# =========================================================
# DUPLICATE + COOLDOWN
# =========================================================

def duplicate_signal_blocked(state, signal):
    symbol = str(signal["symbol"]).upper()
    timeframe = str(signal["timeframe"]).upper()

    tracked = state.get("tracked_signals", {})

    if not isinstance(tracked, dict):
        return False

    latest_finished = None

    for item in tracked.values():
        if not isinstance(item, dict):
            continue

        if str(item.get("symbol", "")).upper() != symbol:
            continue

        if str(item.get("timeframe", "")).upper() != timeframe:
            continue

        status = str(
            item.get("status", "OPEN")
        ).upper()

        if status == "OPEN":
            logging.info(
                "DUPLICATE BLOCK: %s %s — oldingi signal OPEN",
                symbol,
                timeframe,
            )
            return True

        if status not in TERMINAL_STATUSES:
            continue

        # Haqiqiy qayd vaqti birinchi o'rinda.
        finished_time = parse_datetime(
            item.get("result_recorded_at")
        )

        if finished_time is None:
            finished_time = parse_datetime(
                item.get("result_candle_time")
            )

        if (
            finished_time is not None
            and (
                latest_finished is None
                or finished_time > latest_finished
            )
        ):
            latest_finished = finished_time

    if latest_finished is not None:
        elapsed = utc_now() - latest_finished
        cooldown = timedelta(
            minutes=SIGNAL_COOLDOWN_MINUTES
        )

        if elapsed < cooldown:
            remaining = (
                cooldown - elapsed
            ).total_seconds() / 60

            logging.info(
                "COOLDOWN BLOCK: %s %s — %.1f daqiqa qoldi",
                symbol,
                timeframe,
                remaining,
            )
            return True

    return False


def guarded_get_delivery_record(state, key, signature, users):
    parts = key.split("_")

    if len(parts) < 2:
        logging.warning("Delivery key noto'g'ri: %s", key)
        return None

    symbol = parts[0]
    timeframe = parts[1]

    # Muhim: avval blokni tekshiramiz.
    # Shunda bloklangan signal uchun bo'sh delivery record
    # state ichida yaratilmaydi.
    if duplicate_signal_blocked(
        state,
        {
            "symbol": symbol,
            "timeframe": timeframe,
        },
    ):
        return None

    return _original_get_delivery_record(
        state,
        key,
        signature,
        users,
    )


# =========================================================
# TELEGRAM FORMAT
# =========================================================

def validate_signal(signal):
    required = (
        "symbol",
        "side",
        "timeframe",
        "entry",
        "sl",
        "tps",
        "score",
        "reward_risks",
    )

    for key in required:
        if key not in signal:
            raise ValueError(
                f"Signal maydonida xato: {key}"
            )

    if signal["side"] not in ("BUY", "SELL"):
        raise ValueError("Signal yo'nalishi noto'g'ri")

    if not signal["tps"]:
        raise ValueError("TP mavjud emas")

    if len(signal["tps"]) != len(signal["reward_risks"]):
        raise ValueError("TP va RR soni mos emas")

    return True


def format_public_signal(signal):
    validate_signal(signal)

    symbol = signal["symbol"]
    side = signal["side"]
    timeframe = signal["timeframe"]

    digits = engine.price_digits(symbol)

    def fmt(value):
        return f"{float(value):.{digits}f}"

    emoji = "🟢" if side == "BUY" else "🔴"

    lines = [
        BOT_LABEL,
        "",
        f"📊 <b>{signal['group']}</b>",
        f"{emoji} <b>{symbol} — {side}</b>",
        f"⏱ Timeframe: <b>{timeframe}</b>",
        "━━━━━━━━━━━━━━",
        f"🎯 Entry: <code>{fmt(signal['entry'])}</code>",
        f"🛑 SL: <code>{fmt(signal['sl'])}</code>",
        "",
        "<b>TAKE PROFIT</b>",
    ]

    for index, tp in enumerate(signal["tps"]):
        rr = float(signal["reward_risks"][index])
        lines.append(
            f"✅ TP{index + 1}: "
            f"<code>{fmt(tp)}</code> ({rr:.2f}R)"
        )

    lines.extend([
        "━━━━━━━━━━━━━━",
        f"📈 Texnik ball: <b>{signal['score']}/100</b>",
        "ℹ️ Texnik ball ehtimollik yoki kafolat emas.",
        "⚠️ Avval demo hisobda tekshiring.",
    ])

    return "\n".join(lines)


def cleanup_markers():
    now = time.monotonic()

    expired = [
        marker
        for marker, item in _signal_messages.items()
        if now - item["created"] > MARKER_TTL_SECONDS
    ]

    for marker in expired:
        _signal_messages.pop(marker, None)


def format_signal_for_delivery(signal):
    cleanup_markers()
    validate_signal(signal)

    admin_message = (
        BOT_LABEL
        + "\n\n"
        + _original_format_signal(signal).replace(
            "Signal score:",
            "Texnik ball (ehtimollik emas):",
        )
    )

    public_message = format_public_signal(signal)

    marker = "__KELAJAK_SARI_" + uuid.uuid4().hex + "__"

    _signal_messages[marker] = {
        "admin": admin_message,
        "public": public_message,
        "created": time.monotonic(),
    }

    return marker


def route_telegram_message(chat_id, message):
    recipient = str(chat_id)

    cleanup_markers()

    variants = _signal_messages.get(message)

    if variants:
        if recipient == ADMIN_ID:
            final_message = variants["admin"]
        else:
            final_message = variants["public"]
    else:
        final_message = BOT_LABEL + "\n\n" + str(message)

    return _original_send_telegram(
        recipient,
        final_message,
    )


# =========================================================
# CONNECT TO ENGINE
# =========================================================

engine.load_state = v4_state_store.load_state
engine.save_state = v4_state_store.save_state

engine.get_delivery_record = guarded_get_delivery_record
engine.format_signal = format_signal_for_delivery
engine.send_telegram = route_telegram_message


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    logging.info("KELAJAK SARI DELIVERY ishga tushmoqda")
    logging.info("TP1 dan keyingi SL alohida hisoblanadi")
    logging.info("Eski TP1+SL natijalari migratsiya qilinadi")
    logging.info("AUDUSD kuchaytirilgan sifat filtri: ACTIVE")
    logging.info("Forex anti-chase filtri: ACTIVE")
    logging.info("Ochiq signal blokirovkasi: ACTIVE")
    logging.info(
        "Yakunlangan signaldan keyingi tanaffus: %s daqiqa",
        SIGNAL_COOLDOWN_MINUTES,
    )
    logging.info("Cooldown: result_recorded_at")
    logging.info("TP/SL tracker ulandi")
    logging.info("GitHub state saqlash tizimi ulandi")

    engine.main()
