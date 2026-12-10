
"""V6 — 50 Indicator Research Engine.

All signals use closed-candle OHLCV data.
No future candles are used to calculate current signals.
"""

import numpy as np
import pandas as pd

from .indicator_registry import INDICATOR_NAMES


def _ema(s, n):
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def _sma(s, n):
    return s.rolling(n, min_periods=n).mean()


def _wma(s, n):
    weights = np.arange(1, n + 1, dtype=float)
    return s.rolling(n).apply(
        lambda x: np.dot(x, weights) / weights.sum(),
        raw=True,
    )


def _rsi(close, n=14):
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(
        alpha=1/n, adjust=False, min_periods=n
    ).mean()
    avg_loss = loss.ewm(
        alpha=1/n, adjust=False, min_periods=n
    ).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    result = 100 - 100 / (1 + rs)
    result = result.mask((avg_loss == 0) & (avg_gain > 0), 100)
    result = result.mask((avg_loss == 0) & (avg_gain == 0), 50)
    return result


def _true_range(df):
    previous = df.close.shift(1)
    return pd.concat([
        df.high - df.low,
        (df.high - previous).abs(),
        (df.low - previous).abs(),
    ], axis=1).max(axis=1)


def _atr(df, n=14):
    return _true_range(df).ewm(
        alpha=1/n, adjust=False, min_periods=n
    ).mean()


def _direction(a, b):
    return pd.Series(
        np.where(a > b, 1, np.where(a < b, -1, 0)),
        index=a.index,
    ).where(a.notna() & b.notna())


def _rolling_breakout(close, upper, lower):
    return pd.Series(
        np.where(close > upper, 1, np.where(close < lower, -1, 0)),
        index=close.index,
    ).where(upper.notna() & lower.notna())


def validate_candles(data):
    required = {"open", "high", "low", "close", "volume"}
    missing = required - set(data.columns)
    if missing:
        raise ValueError(f"Missing OHLCV columns: {sorted(missing)}")

    df = data.copy()
    for col in required:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    if df[list(required)].isna().any().any():
        raise ValueError("OHLCV contains missing or invalid values")

    if not np.isfinite(df[list(required)].to_numpy()).all():
        raise ValueError("OHLCV contains infinite values")

    if (df[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("Prices must be positive")

    if (df.volume < 0).any():
        raise ValueError("Volume cannot be negative")

    if (df.high < df[["open", "close", "low"]].max(axis=1)).any():
        raise ValueError("Invalid candle high")

    if (df.low > df[["open", "close", "high"]].min(axis=1)).any():
        raise ValueError("Invalid candle low")

    if "timestamp" in df.columns:
        df["timestamp"] = pd.to_datetime(
            df["timestamp"], utc=True, errors="raise"
        )
        if not df.timestamp.is_monotonic_increasing:
            raise ValueError("Timestamps must be ascending")
        if df.timestamp.duplicated().any():
            raise ValueError("Duplicate timestamps")

    return df.reset_index(drop=True)


def calculate_signals(data):
    df = validate_candles(data)
    o, h, l, c, v = (
        df.open, df.high, df.low, df.close, df.volume
    )

    signals = {}

    def add(name, value):
        signals[name] = value.astype(float)

    # 1–9: Moving averages
    ema20, ema50, ema200 = _ema(c, 20), _ema(c, 50), _ema(c, 200)
    sma20, sma50, sma150 = _sma(c, 20), _sma(c, 50), _sma(c, 150)

    add("EMA_20", _direction(c, ema20))
    add("EMA_50", _direction(c, ema50))
    add("EMA_200", _direction(c, ema200))
    add("SMA_20", _direction(c, sma20))
    add("SMA_50", _direction(c, sma50))
    add("SMA_150", _direction(c, sma150))
    add("WMA_20", _direction(c, _wma(c, 20)))

    half = _wma(c, 10)
    full = _wma(c, 20)
    root = _wma(2 * half - full, 4)
    add("HMA_20", _direction(c, root))

    vwma = (c * v).rolling(20).sum() / v.rolling(20).sum().replace(0, np.nan)
    add("VWMA_20", _direction(c, vwma))

    # 10–19: Momentum
    macd_line = _ema(c, 12) - _ema(c, 26)
    macd_signal = _ema(macd_line, 9)
    add("MACD", _direction(macd_line, macd_signal))

    rsi = _rsi(c)
    add("RSI_14", pd.Series(
        np.where(rsi > 55, 1, np.where(rsi < 45, -1, 0)),
        index=c.index
    ).where(rsi.notna()))

    lowest = l.rolling(14).min()
    highest = h.rolling(14).max()
    stoch = 100 * (c - lowest) / (highest - lowest).replace(0, np.nan)
    add("STOCHASTIC", pd.Series(
        np.where(stoch > 55, 1, np.where(stoch < 45, -1, 0)),
        index=c.index
    ).where(stoch.notna()))

    typical = (h + l + c) / 3
    mean = typical.rolling(20).mean()
    mad = typical.rolling(20).apply(
        lambda x: np.mean(np.abs(x - np.mean(x))), raw=True
    )
    cci = (typical - mean) / (0.015 * mad.replace(0, np.nan))
    add("CCI_20", pd.Series(
        np.where(cci > 50, 1, np.where(cci < -50, -1, 0)),
        index=c.index
    ).where(cci.notna()))

    williams = -100 * (highest - c) / (highest - lowest).replace(0, np.nan)
    add("WILLIAMS_R", pd.Series(
        np.where(williams > -50, 1, np.where(williams < -50, -1, 0)),
        index=c.index
    ).where(williams.notna()))

    roc = c.pct_change(12) * 100
    add("ROC_12", _direction(roc, pd.Series(0, index=c.index)))

    momentum = c - c.shift(10)
    add("MOMENTUM_10", _direction(momentum, pd.Series(0, index=c.index)))

    trix = _ema(_ema(_ema(c, 15), 15), 15).pct_change() * 100
    add("TRIX_15", _direction(trix, pd.Series(0, index=c.index)))

    diff = c.diff()
    abs_diff = diff.abs()
    tsi = (
        diff.ewm(span=25, adjust=False).mean()
        .ewm(span=13, adjust=False).mean()
    ) / (
        abs_diff.ewm(span=25, adjust=False).mean()
        .ewm(span=13, adjust=False).mean()
    ).replace(0, np.nan) * 100
    add("TSI", pd.Series(
        np.where(tsi > 0, 1, np.where(tsi < 0, -1, 0)),
        index=c.index
    ).where(tsi.notna()))

    ppo = 100 * (_ema(c, 12) - _ema(c, 26)) / _ema(c, 26)
    add("PPO", _direction(ppo, _ema(ppo, 9)))

    # 20: ADX and directional indicators
    up = h.diff()
    down = -l.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    atr14 = _atr(df)
    plus_di = 100 * plus_dm.ewm(alpha=1/14, adjust=False).mean() / atr14
    minus_di = 100 * minus_dm.ewm(alpha=1/14, adjust=False).mean() / atr14
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    adx = dx.ewm(alpha=1/14, adjust=False).mean()
    add("ADX_DI", pd.Series(
        np.where((adx >= 20) & (plus_di > minus_di), 1,
        np.where((adx >= 20) & (minus_di > plus_di), -1, 0)),
        index=c.index
    ).where(adx.notna()))

    # 21: Supertrend
    midpoint = (h + l) / 2
    upper = midpoint + 3 * atr14
    lower = midpoint - 3 * atr14
    st_dir = pd.Series(0.0, index=c.index)
    for i in range(1, len(df)):
        if pd.isna(atr14.iloc[i]):
            continue
        if c.iloc[i] > upper.iloc[i-1]:
            st_dir.iloc[i] = 1
        elif c.iloc[i] < lower.iloc[i-1]:
            st_dir.iloc[i] = -1
        else:
            st_dir.iloc[i] = st_dir.iloc[i-1]
    add("SUPERTREND", st_dir.where(atr14.notna()))

    # 22: Bollinger Bands
    mid = _sma(c, 20)
    sd = c.rolling(20).std()
    add("BOLLINGER", _rolling_breakout(c, mid + 2*sd, mid - 2*sd))

    # 23: ATR breakout
    add("ATR_BREAKOUT", _rolling_breakout(
        c, c.shift(1) + atr14.shift(1), c.shift(1) - atr14.shift(1)
    ))

    # 24: Keltner
    add("KELTNER", _rolling_breakout(c, _ema(c, 20) + 2*atr14,
                                      _ema(c, 20) - 2*atr14))

    # 25: Donchian
    add("DONCHIAN", _rolling_breakout(
        c, h.rolling(20).max().shift(1), l.rolling(20).min().shift(1)
    ))

    # 26: Standard deviation breakout
    add("STDDEV_BREAKOUT", _rolling_breakout(c, mid + sd, mid - sd))

    # 27: Choppiness — trend direction only when market is not choppy
    tr_sum = _true_range(df).rolling(14).sum()
    chop = 100 * np.log10(
        tr_sum / (h.rolling(14).max() - l.rolling(14).min()).replace(0, np.nan)
    ) / np.log10(14)
    add("CHOPPINESS", pd.Series(
        np.where((chop < 50) & (c > ema20), 1,
        np.where((chop < 50) & (c < ema20), -1, 0)),
        index=c.index
    ).where(chop.notna()))

    # 28: Historical volatility — direction comes from price trend
    hv = c.pct_change().rolling(20).std() * np.sqrt(252) * 100
    add("HISTORICAL_VOLATILITY", _direction(c, ema20).where(hv.notna()))

    # 29: Ulcer Index — risk filter with directional trend
    drawdown = 100 * (c / c.rolling(14).max() - 1)
    ulcer = np.sqrt((drawdown ** 2).rolling(14).mean())
    add("ULCER_INDEX", _direction(c, ema50).where(ulcer.notna()))

    # 30: Session VWAP (UTC daily reset; tick volume may be proxy)
    if "timestamp" in df.columns:
        session = df.timestamp.dt.floor("D")
    else:
        session = pd.Series(0, index=c.index)
    pv = typical * v
    session_pv = pv.groupby(session).cumsum()
    session_volume = v.groupby(session).cumsum()
    session_vwap = session_pv / session_volume.replace(0, np.nan)
    add("SESSION_VWAP", _direction(c, session_vwap))

    # 31: OBV
    obv = (np.sign(c.diff()).fillna(0) * v).cumsum()
    add("OBV", _direction(_ema(obv, 5), _ema(obv, 20)))

    # 32: MFI
    raw_money = typical * v
    positive = raw_money.where(typical.diff() > 0, 0).rolling(14).sum()
    negative = raw_money.where(typical.diff() < 0, 0).rolling(14).sum()
    mfi_ratio = positive / negative.replace(0, np.nan)
    mfi = 100 - 100 / (1 + mfi_ratio)
    add("MFI", pd.Series(
        np.where(mfi > 55, 1, np.where(mfi < 45, -1, 0)),
        index=c.index
    ).where(mfi.notna()))

    # 33: Chaikin Money Flow
    mfm = ((c-l) - (h-c)) / (h-l).replace(0, np.nan)
    cmf = (mfm * v).rolling(20).sum() / v.rolling(20).sum().replace(0, np.nan)
    add("CMF", _direction(cmf, pd.Series(0, index=c.index)))

    # 34: Accumulation / Distribution
    ad = (mfm.fillna(0) * v).cumsum()
    add("ACCUMULATION_DISTRIBUTION", _direction(_ema(ad, 5), _ema(ad, 20)))

    # 35: Force Index
    force = c.diff() * v
    add("FORCE_INDEX", _direction(_ema(force, 13), pd.Series(0, index=c.index)))

    # 36–37: Breakout rules
    add("DONCHIAN_BREAKOUT_20", _rolling_breakout(
        c, h.rolling(20).max().shift(1), l.rolling(20).min().shift(1)
    ))
    add("TURTLE_BREAKOUT_55", _rolling_breakout(
        c, h.rolling(55).max().shift(1), l.rolling(55).min().shift(1)
    ))

    # 38: Previous-candle pivot points
    pp = (h.shift(1) + l.shift(1) + c.shift(1)) / 3
    add("PIVOT_POINTS", _direction(c, pp))

    # 39: Fibonacci 50% of previous 50-bar range
    swing_hi = h.rolling(50).max().shift(1)
    swing_lo = l.rolling(50).min().shift(1)
    fib_mid = swing_lo + (swing_hi - swing_lo) * 0.5
    add("FIBONACCI_50", _direction(c, fib_mid))

    # 40: Fractal breakout — prior five-bar confirmed extrema
    fractal_hi = h.rolling(5, center=True).max().shift(3)
    fractal_lo = l.rolling(5, center=True).min().shift(3)
    add("FRACTAL_BREAKOUT", _rolling_breakout(c, fractal_hi, fractal_lo))

    # 41: Heikin Ashi direction
    ha_close = (o + h + l + c) / 4
    ha_open = (o.shift(1) + c.shift(1)) / 2
    add("HEIKIN_ASHI", _direction(ha_close, ha_open))

    # 42: BOS — close breaks previous swing range
    prior_high = h.rolling(20).max().shift(1)
    prior_low = l.rolling(20).min().shift(1)
    add("MARKET_STRUCTURE_BOS", _rolling_breakout(c, prior_high, prior_low))

    # 43: CHOCH — change of EMA trend direction
    trend_dir = _direction(ema20, ema50)
    add("MARKET_STRUCTURE_CHOCH", trend_dir.where(trend_dir != trend_dir.shift(1), 0))

    # 44: Fair Value Gap — detect three-candle imbalance
    bullish_fvg = l > h.shift(2)
    bearish_fvg = h < l.shift(2)
    add("FAIR_VALUE_GAP", pd.Series(
        np.where(bullish_fvg, 1, np.where(bearish_fvg, -1, 0)),
        index=c.index
    ).where(h.shift(2).notna() & l.shift(2).notna()))

    # 45: Liquidity sweep — wick takes prior high/low, close returns inside
    old_high = h.rolling(20).max().shift(1)
    old_low = l.rolling(20).min().shift(1)
    sweep_buy = (l < old_low) & (c > old_low)
    sweep_sell = (h > old_high) & (c < old_high)
    add("LIQUIDITY_SWEEP", pd.Series(
        np.where(sweep_buy, 1, np.where(sweep_sell, -1, 0)),
        index=c.index
    ).where(old_high.notna() & old_low.notna()))

    # 46: Order block proxy — last opposite candle before range breakout
    bullish_ob = (c.shift(1) < o.shift(1)) & (c > h.shift(1))
    bearish_ob = (c.shift(1) > o.shift(1)) & (c < l.shift(1))
    add("ORDER_BLOCK", pd.Series(
        np.where(bullish_ob, 1, np.where(bearish_ob, -1, 0)),
        index=c.index
    ))

    # 47: Support/resistance proximity and rejection
    support = l.rolling(20).min().shift(1)
    resistance = h.rolling(20).max().shift(1)
    support_reject = (l <= support * 1.001) & (c > support)
    resistance_reject = (h >= resistance * 0.999) & (c < resistance)
    add("SUPPORT_RESISTANCE", pd.Series(
        np.where(support_reject, 1, np.where(resistance_reject, -1, 0)),
        index=c.index
    ).where(support.notna() & resistance.notna()))

    # 48: Rolling anchored VWAP proxy
    avwap = (typical * v).rolling(50).sum() / v.rolling(50).sum().replace(0, np.nan)
    add("ANCHORED_VWAP_50", _direction(c, avwap))

    # 49: VWAP deviation
    vwap_dev = (c - avwap) / c.rolling(50).std().replace(0, np.nan)
    add("VWAP_DEVIATION", pd.Series(
        np.where(vwap_dev > 0.5, 1, np.where(vwap_dev < -0.5, -1, 0)),
        index=c.index
    ).where(vwap_dev.notna()))

    # 50: EMA crossover
    add("EMA_CROSS_20_50", _direction(ema20, ema50))

    result = pd.DataFrame(signals, index=df.index)

    if tuple(result.columns) != INDICATOR_NAMES:
        missing = set(INDICATOR_NAMES) - set(result.columns)
        extra = set(result.columns) - set(INDICATOR_NAMES)
        raise RuntimeError(f"Registry mismatch. Missing={missing}, extra={extra}")

    return result.replace([np.inf, -np.inf], np.nan)
  
