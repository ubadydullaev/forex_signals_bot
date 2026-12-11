"""
V4 Signal Quality Filter
Advanced Analysis bilan V4 signallarini ehtiyotkor tasdiqlash.
"""

from typing import Any, Dict, Tuple

MIN_ADVANCED_DIRECTIONAL_SCORE = 55
MIN_HOLD_SCORE_MARGIN = 20
MIN_CONFIRMED_SCORE_MARGIN = 12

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

    try:
        buy_score = int(advanced.get("buy_score", 0))
        sell_score = int(advanced.get("sell_score", 0))
        margin = int(advanced.get("score_margin", 0))
    except (TypeError, ValueError):
        return False, "Advanced score ma'lumotlari noto'g'ri"

    advanced_signal = str(
        advanced.get("signal", "HOLD")
    ).upper()

    if advanced_signal not in ("BUY", "SELL", "HOLD"):
        return False, "Advanced signal qiymati noto'g'ri"

    if advanced_signal in ("BUY", "SELL"):

        if advanced_signal != side:
            return False, (
                f"Strategiyalar mos emas: "
                f"V4={side}, Advanced={advanced_signal}"
            )

        if margin < MIN_CONFIRMED_SCORE_MARGIN:
            return False, f"Score farqi yetarli emas: {margin}"

    else:
        # HOLD holatida yo'nalish ballari alohida tekshiriladi.
        direction_score = (
            buy_score if side == "BUY" else sell_score
        )

        opposite_score = (
            sell_score if side == "BUY" else buy_score
        )

        if direction_score < MIN_ADVANCED_DIRECTIONAL_SCORE:
            return False, (
                f"Advanced yo'nalish balli past: "
                f"{direction_score}"
            )

        if direction_score <= opposite_score:
            return False, "Advanced yo'nalish ustun emas"

        if margin < MIN_HOLD_SCORE_MARGIN:
            return False, (
                f"HOLD uchun score farqi yetarli emas: {margin}"
            )

    structure = advanced.get("structure")
    market = advanced.get("market")

    if not isinstance(structure, dict):
        return False, "Structure ma'lumoti noto'g'ri"

    if not isinstance(market, dict):
        return False, "Market ma'lumoti noto'g'ri"

    expected_trend = (
        "BULLISH" if side == "BUY" else "BEARISH"
    )

    if structure.get("trend") != expected_trend:
        return False, "Lokal trend tasdiqlamadi"

    if structure.get("higher_timeframe_bias") != expected_trend:
        return False, "Yuqori timeframe yo'nalishi mos emas"

    try:
        adx = float(market.get("adx"))
        plus_di = float(market.get("plus_di"))
        minus_di = float(market.get("minus_di"))
        rsi = float(market.get("rsi"))
    except (TypeError, ValueError):
        return False, "Advanced indikator ma'lumotlari noto'g'ri"

    if adx < MIN_ADVANCED_ADX:
        return False, f"ADX past: {adx:.1f}"

    if side == "BUY":

        if plus_di <= minus_di:
            return False, "BUY uchun +DI tasdiqlamadi"

        if not MIN_RSI_BUY <= rsi <= MAX_RSI_BUY:
            return False, f"BUY RSI mos emas: {rsi:.1f}"

        if buy_score <= sell_score:
            return False, "BUY score ustun emas"

    else:

        if minus_di <= plus_di:
            return False, "SELL uchun -DI tasdiqlamadi"

        if not MIN_RSI_SELL <= rsi <= MAX_RSI_SELL:
            return False, f"SELL RSI mos emas: {rsi:.1f}"

        if sell_score <= buy_score:
            return False, "SELL score ustun emas"

    return True, (
        "V4 va Advanced yo'nalishi tasdiqlandi; "
        "trend, HTF, RSI, ADX va DI mos"
    )
