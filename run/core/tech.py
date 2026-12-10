# run/core/tech.py
import pandas as pd
import numpy as np

def rsi(series: pd.Series, period: int = 14) -> float:
    delta = series.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = -delta.clip(upper=0).rolling(period).mean()
    rs = gain / loss.replace(0, np.nan)
    return float(100 - (100 / (1 + rs.iloc[-1]))) if not rs.empty else 50.0

def momentum(series: pd.Series, lookback: int = 5) -> float:
    if len(series) < lookback + 1:
        return 0.0
    return float((series.iloc[-1] / series.iloc[-lookback] - 1) * 100)

def fib_levels(high: float, low: float) -> dict:
    diff = high - low
    return {
        "0.236": high - diff * 0.236,
        "0.382": high - diff * 0.382,
        "0.5":   high - diff * 0.5,
        "0.618": high - diff * 0.618,
        "0.786": high - diff * 0.786,
    }

def tech_score(ohlc: pd.DataFrame, price: float) -> dict:
    """Return normalized scores in [-1, 1] plus raw values."""
    close = ohlc["close"]
    r = rsi(close)
    m = momentum(close)
    # simple alpha proxy: recent momentum vs 20-period
    alpha = m - momentum(close, 20)

    # Fibonacci proximity (last 50 bars)
    window = close.tail(50)
    fibs = fib_levels(window.max(), window.min())
    nearest = min(fibs.values(), key=lambda x: abs(x - price))
    fib_dist = abs(price - nearest) / price

    return {
        "rsi": r,
        "rsi_score": (50 - r) / 50,          # >0 oversold, <0 overbought
        "mom": m,
        "alpha": alpha,
        "fib_dist": fib_dist,
        "fib_score": max(0, 1 - fib_dist * 20),  # closer = stronger
    }
