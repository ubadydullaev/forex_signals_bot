
import logging
import time
import uuid

import bot_v4 as engine
import v4_state_store


# =========================================================
# FOREX V4 — DELIVERY + STATE CONNECTION
# Strategiya va instrumentlar o'zgartirilmaydi.
# =========================================================

BOT_LABEL = "🟠 FOREX SIGNALS V4"

ADMIN_ID = str(engine.ADMIN_ID)

_original_format_signal = engine.format_signal
_original_send_telegram = engine.send_telegram

_signal_messages = {}

MARKER_TTL_SECONDS = 600


# =========================================================
# SAFE STATE CONNECTION
# =========================================================

v4_state_store.configure(engine)

engine.load_state = v4_state_store.load_state
engine.save_state = v4_state_store.save_state


# =========================================================
# SIGNAL VALIDATION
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
        raise ValueError(
            "Signal yo'nalishi noto'g'ri"
        )

    if not signal["tps"]:
        raise ValueError(
            "TP darajalari mavjud emas"
        )

    if len(signal["tps"]) != len(
        signal["reward_risks"]
    ):
        raise ValueError(
            "TP va RR soni mos emas"
        )

    return True


# =========================================================
# MARKER CLEANUP
# =========================================================

def cleanup_markers():

    now = time.monotonic()

    expired = [
        marker
        for marker, item in _signal_messages.items()
        if now - item["created"] > MARKER_TTL_SECONDS
    ]

    for marker in expired:
        _signal_messages.pop(marker, None)


# =========================================================
# PUBLIC SIGNAL FORMAT
# =========================================================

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
        f"{emoji} <b>{symbol} — {side}</b>",
        f"⏱ Timeframe: <b>{timeframe}</b>",
        "━━━━━━━━━━━━━━",
        f"🎯 Entry: <code>{fmt(signal['entry'])}</code>",
        f"🛑 Stop Loss: <code>{fmt(signal['sl'])}</code>",
        "",
        "<b>TAKE PROFIT</b>",
    ]

    for index, tp in enumerate(signal["tps"]):

        rr = float(
            signal["reward_risks"][index]
        )

        lines.append(
            f"✅ TP{index + 1}: "
            f"<code>{fmt(tp)}</code> "
            f"({rr:.2f}R)"
        )

    lines.extend([
        "━━━━━━━━━━━━━━",
        f"📊 Signal score: <b>{signal['score']}/100</b>",
        "🕯 Yopilgan sham asosida",
        "",
        "⚠️ Avval demo hisobda tekshiring.",
        "Bu avtomatik savdo tavsiyasi emas.",
    ])

    return "\n".join(lines)


# =========================================================
# SIGNAL MESSAGE REGISTRY
# =========================================================

def format_signal_for_delivery(signal):

    cleanup_markers()

    validate_signal(signal)

    admin_message = _original_format_signal(
        signal
    )

    public_message = format_public_signal(
        signal
    )

    marker = (
        "__V4_SIGNAL_"
        + uuid.uuid4().hex
        + "__"
    )

    _signal_messages[marker] = {
        "admin": (
            BOT_LABEL
            + "\n\n"
            + admin_message
        ),

        "public": public_message,

        "created": time.monotonic(),
    }

    return marker


# =========================================================
# TELEGRAM ROUTER
# =========================================================

def route_telegram_message(chat_id, message):

    recipient = str(chat_id)

    cleanup_markers()

    variants = _signal_messages.get(message)

    if variants is not None:

        if recipient == ADMIN_ID:
            final_message = variants["admin"]

        else:
            final_message = variants["public"]

    else:

        final_message = (
            BOT_LABEL
            + "\n\n"
            + str(message)
        )

    return _original_send_telegram(
        recipient,
        final_message
    )


# =========================================================
# ENGINE CONNECTION
# =========================================================

engine.format_signal = format_signal_for_delivery

engine.send_telegram = route_telegram_message


# =========================================================
# START
# =========================================================

if __name__ == "__main__":

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s"
    )

    logging.info(
        "FOREX V4 DELIVERY + SAFE STATE ishga tushmoqda"
    )

    logging.info(
        "TP1 / TP2 / TP3 tracker ulandi"
    )

    logging.info(
        "GitHub conflict recovery ulandi"
    )

    engine.main()
