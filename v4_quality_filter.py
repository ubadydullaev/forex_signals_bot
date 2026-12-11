
"""
V4 Signal Quality Filter
Advanced Analysis bilan asosiy V4 signallarini tasdiqlaydi.
Faqat yopilgan shamlar ma'lumotidan foydalanadi.
"""

from typing import Any, Dict, Tuple


MIN_ADVANCED_ADX = 20.0
MIN_RSI_BUY = 50.0
MAX_RSI_BUY = 68.0
MIN_RSI_SELL = 32.0
MAX_RSI_SELL = 50.0


def approve_v4_signal(
    signal: Dict[str, Any],
    advanced: Dict[str, Any],
) -> Tuple[bool, str]:

    if not isinstance(signal, dict):
        return False, "V4 signal formati noto'g'ri"

    if not isinstance(advanced, dict):
        return False, "Advanced Analysis natijasi mavjud emas"

    side = str(signal.get("side", "")).upper()

    if side not in ("BUY", "SELL"):
        return False, "Signal yo'nalishi noto'g'ri"

    advanced_signal = str(
        advanced.get("signal", "HOLD")
    ).upper()

    # 1. Ikkala strategiya yo'nalishi bir xil bo'lishi shart.
    if advanced_signal != side:
        return False, (
            f"Strategiyalar mos emas: "
            f"V4={side}, Advanced={advanced_signal}"
        )

    structure = advanced.get("structure") or {}
    market = advanced.get("market") or {}

    if not isinstance(structure, dict):
        return False, "Advanced structure ma'lumoti noto'g'ri"

    if not isinstance(market, dict):
        return False, "Advanced market ma'lumoti noto'g'ri"

    # 2. Lokal trend tasdiqlashi.
    expected_trend = (
        "BULLISH" if side == "BUY" else "BEARISH"
    )

    if structure.get("trend") != expected_trend:
        return False, "Lokal trend signalni tasdiqlamadi"

    # 3. Yuqori timeframe yo'nalishi tasdiqlashi.
    if structure.get("higher_timeframe_bias") != expected_trend:
        return False, "Yuqori timeframe yo'nalishi mos emas"

    # 4. ADX kuchsiz bo'lgan holatlarni chiqarib tashlash.
    adx = market.get("adx")

    try:
        adx = float(adx)
    except (TypeError, ValueError):
        return False, "ADX ma'lumoti mavjud emas"

    if adx < MIN_ADVANCED_ADX:
        return False, f"ADX past: {adx:.1f}"

    # 5. DI yo'nalishi signal bilan mos bo'lishi shart.
    try:
        plus_di = float(market.get("plus_di"))
        minus_di = float(market.get("minus_di"))
    except (TypeError, ValueError):
        return False, "DI ma'lumotlari mavjud emas"

    if side == "BUY" and plus_di <= minus_di:
        return False, "BUY uchun +DI tasdiqlamadi"

    if side == "SELL" and minus_di <= plus_di:
        return False, "SELL uchun -DI tasdiqlamadi"

    # 6. Haddan tashqari cho'zilgan momentumdan ehtiyot bo'lish.
    try:
        rsi = float(market.get("rsi"))
    except (TypeError, ValueError):
        return False, "RSI ma'lumoti mavjud emas"

    if side == "BUY":
        if not MIN_RSI_BUY <= rsi <= MAX_RSI_BUY:
            return False, f"BUY uchun RSI mos emas: {rsi:.1f}"

    else:
        if not MIN_RSI_SELL <= rsi <= MAX_RSI_SELL:
            return False, f"SELL uchun RSI mos emas: {rsi:.1f}"

    # 7. Advanced score va yo'nalish farqi.
    try:
        buy_score = int(advanced.get("buy_score", 0))
        sell_score = int(advanced.get("sell_score", 0))
        margin = int(advanced.get("score_margin", 0))
    except (TypeError, ValueError):
        return False, "Advanced score ma'lumotlari noto'g'ri"

    if side == "BUY" and buy_score <= sell_score:
        return False, "BUY score ustun emas"

    if side == "SELL" and sell_score <= buy_score:
        return False, "SELL score ustun emas"

    if margin < 12:
        return False, f"Score farqi yetarli emas: {margin}"

    return True, "Barcha sifat filtrlari tasdiqlandi"
      
