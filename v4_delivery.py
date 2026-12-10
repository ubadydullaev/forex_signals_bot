import uuid
import logging

import bot_v4 as engine


# =========================================================
# V4 HELPER DELIVERY
# V4 STRATEGIYASIGA TEGILMAYDI
# =========================================================

BOT_LABEL = "🟠 FOREX SIGNALS V4 — YORDAMCHI BOT"

ADMIN_ID = str(engine.ADMIN_ID)

_original_format_signal = engine.format_signal
_original_send_telegram = engine.send_telegram

_signal_messages = {}


# =========================================================
# PUBLIC SIGNAL FORMAT
# =========================================================

def format_public_signal(signal):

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
        rr = signal["reward_risks"][index]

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
        "Bu avtomatik savdo tavsiyasi emas."
    ])

    return "\n".join(lines)


# =========================================================
# SIGNAL MESSAGE REGISTRY
# =========================================================

def format_signal_for_delivery(signal):

    full_message = _original_format_signal(signal)
    public_message = format_public_signal(signal)

    marker = "__V4_SIGNAL_" + uuid.uuid4().hex + "__"

    _signal_messages[marker] = {
        "admin": (
            BOT_LABEL
            + "\n\n"
            + full_message
        ),
        "public": public_message,
    }

    return marker


# =========================================================
# TELEGRAM ROUTER
# =========================================================

def route_telegram_message(chat_id, message):

    recipient = str(chat_id)

    variants = _signal_messages.get(message)

    if variants is not None:

        if recipient == ADMIN_ID:
            final_message = variants["admin"]
        else:
            final_message = variants["public"]

    else:
        # Signal kuzatuvi va boshqa xizmat xabarlari
        # ham V4 yordamchi bot nomi bilan yuboriladi.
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

# Faqat xabar yuborish va formatlash funksiyalari almashtiriladi.
# Tahlil, indikatorlar, SL, TP, score va strategiya o'zgarmaydi.

engine.format_signal = format_signal_for_delivery
engine.send_telegram = route_telegram_message


# =========================================================
# START
# =========================================================

if __name__ == "__main__":

    logging.info(
        "V4 HELPER ishga tushmoqda"
    )

    engine.main()
