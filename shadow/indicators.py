"""Stdlib ports of the research indicators (Wilder RMA, EMA, SMA, ATR, ADX, regime)."""
from __future__ import annotations

import math
from bisect import bisect_right


def _isnan(x: float) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def wilder_rma(values: list[float], length: int) -> list[float]:
    n = len(values)
    out = [float("nan")] * n
    if n < length:
        return out
    start = 0
    while start < n and _isnan(values[start]):
        start += 1
    i = start
    while i + length <= n and any(_isnan(values[j]) for j in range(i, i + length)):
        i += 1
    if i + length > n:
        return out
    out[i + length - 1] = sum(values[i : i + length]) / length
    for j in range(i + length, n):
        x = values[j]
        prev = out[j - 1]
        if _isnan(x) or _isnan(prev):
            out[j] = float("nan")
        else:
            out[j] = (prev * (length - 1) + x) / length
    return out


def ema(arr: list[float], length: int) -> list[float]:
    """Pandas ewm(span=length, adjust=False): first value seeds the EMA."""
    n = len(arr)
    out = [float("nan")] * n
    if n == 0:
        return out
    alpha = 2.0 / (length + 1.0)
    # start at first finite
    i = 0
    while i < n and _isnan(arr[i]):
        i += 1
    if i >= n:
        return out
    out[i] = float(arr[i])
    for j in range(i + 1, n):
        x = arr[j]
        if _isnan(x) or _isnan(out[j - 1]):
            out[j] = float("nan") if _isnan(x) else out[j - 1]
            if _isnan(x):
                out[j] = float("nan")
            else:
                out[j] = alpha * x + (1.0 - alpha) * out[j - 1]
        else:
            out[j] = alpha * x + (1.0 - alpha) * out[j - 1]
    return out


def sma(arr: list[float], length: int) -> list[float]:
    n = len(arr)
    out = [float("nan")] * n
    if n < length:
        return out
    acc = 0.0
    nan_count = 0
    for i, x in enumerate(arr):
        if _isnan(x):
            nan_count += 1
        else:
            acc += x
        if i >= length:
            old = arr[i - length]
            if _isnan(old):
                nan_count -= 1
            else:
                acc -= old
        if i >= length - 1 and nan_count == 0:
            out[i] = acc / length
    return out


def true_range(high: list[float], low: list[float], close: list[float]) -> list[float]:
    n = len(close)
    tr = [0.0] * n
    if n == 0:
        return tr
    tr[0] = high[0] - low[0]
    for i in range(1, n):
        tr[i] = max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
    return tr


def atr(high, low, close, length: int = 14) -> list[float]:
    return wilder_rma(true_range(high, low, close), length)


def adx(high, low, close, length: int = 14):
    n = len(close)
    plus_dm = [0.0] * n
    minus_dm = [0.0] * n
    for i in range(1, n):
        up = high[i] - high[i - 1]
        down = low[i - 1] - low[i]
        plus_dm[i] = up if (up > down and up > 0) else 0.0
        minus_dm[i] = down if (down > up and down > 0) else 0.0
    tr = true_range(high, low, close)
    atr_w = wilder_rma(tr, length)
    pdm = wilder_rma(plus_dm, length)
    mdm = wilder_rma(minus_dm, length)
    plus_di = [float("nan")] * n
    minus_di = [float("nan")] * n
    dx = [float("nan")] * n
    for i in range(n):
        a = atr_w[i]
        if _isnan(a) or a == 0:
            continue
        plus_di[i] = 100.0 * pdm[i] / a
        minus_di[i] = 100.0 * mdm[i] / a
        denom = plus_di[i] + minus_di[i]
        if denom > 0:
            dx[i] = 100.0 * abs(plus_di[i] - minus_di[i]) / denom
    return wilder_rma(dx, length), plus_di, minus_di


def prior_donchian(high: list[float], low: list[float], n: int):
    ph = [float("nan")] * len(high)
    pl = [float("nan")] * len(low)
    if len(high) <= n:
        return ph, pl
    # rolling max/min of last n bars, shifted 1
    for i in range(n, len(high)):
        window_h = high[i - n : i]
        window_l = low[i - n : i]
        if any(_isnan(x) for x in window_h + window_l):
            continue
        ph[i] = max(window_h)
        pl[i] = min(window_l)
    return ph, pl


def align_last_closed(t_close_ltf: list[int], t_open_htf: list[int], values: list[float], htf_ms: int) -> list[float]:
    htf_close = [t + htf_ms for t in t_open_htf]
    out = [float("nan")] * len(t_close_ltf)
    for i, tc in enumerate(t_close_ltf):
        idx = bisect_right(htf_close, tc) - 1
        if idx >= 0:
            out[i] = values[idx]
    return out


def add_market_regime(daily_close: list[float], sma_len: int = 200, slope_days: int = 20):
    s = sma(daily_close, sma_len)
    slope = [float("nan")] * len(s)
    for i in range(slope_days, len(s)):
        if not _isnan(s[i]) and not _isnan(s[i - slope_days]):
            slope[i] = s[i] - s[i - slope_days]
    codes = [float("nan")] * len(s)  # 1 bull, -1 bear, 0 side
    for i, c in enumerate(daily_close):
        if _isnan(s[i]) or _isnan(slope[i]):
            continue
        if c > s[i] and slope[i] > 0:
            codes[i] = 1.0
        elif c < s[i] and slope[i] < 0:
            codes[i] = -1.0
        else:
            codes[i] = 0.0
    return s, slope, codes


def rising(cond: list[bool]) -> list[bool]:
    out = [False] * len(cond)
    for i in range(1, len(cond)):
        out[i] = bool(cond[i]) and (not bool(cond[i - 1]))
    if cond:
        out[0] = False
    return out
