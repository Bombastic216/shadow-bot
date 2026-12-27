"""Frozen H1 pullback-trail and H2 ADX-filtered trend signals. No parameter mutation."""
from __future__ import annotations

from .indicators import (
    _isnan,
    adx,
    align_last_closed,
    atr,
    add_market_regime,
    ema,
    prior_donchian,
    rising,
    sma,
)

DAY_MS = 86_400_000


def features_4h(bar4, daily, slope_bars: int = 10):
    """bar4/daily: list of dicts with open_time, open, high, low, close, volume."""
    h = [float(b["high"]) for b in bar4]
    l = [float(b["low"]) for b in bar4]
    c = [float(b["close"]) for b in bar4]
    t = [int(b["open_time"]) for b in bar4]
    close_t = [x + 14_400_000 for x in t]
    ema20 = ema(c, 20)
    ema50 = ema(c, 50)
    slope = [float("nan")] * len(ema50)
    for i in range(slope_bars, len(ema50)):
        if not _isnan(ema50[i]) and not _isnan(ema50[i - slope_bars]):
            slope[i] = ema50[i] - ema50[i - slope_bars]
    atr14 = atr(h, l, c, 14)
    atr_sma = sma(atr14, 50)
    adx_v, plus_di, minus_di = adx(h, l, c, 14)
    d_close = [float(b["close"]) for b in daily]
    d_open = [int(b["open_time"]) for b in daily]
    _, _, d_code = add_market_regime(d_close)
    regime = align_last_closed(close_t, d_open, d_code, DAY_MS)
    return {
        "open_time": t,
        "open": [float(b["open"]) for b in bar4],
        "high": h,
        "low": l,
        "close": c,
        "ema20": ema20,
        "ema50": ema50,
        "ema50_slope": slope,
        "atr": atr14,
        "atr_sma": atr_sma,
        "adx": adx_v,
        "regime_code": regime,
    }


def signals_h1(feat: dict, lookback: int = 3, ema_len: int = 20) -> tuple[list[bool], list[bool]]:
    c = feat["close"]
    h = feat["high"]
    l = feat["low"]
    ema = feat["ema20"] if ema_len == 20 else feat["ema50"]
    ema20 = feat["ema20"]
    ema50 = feat["ema50"]
    rc = feat["regime_code"]
    n = len(c)
    touch = [False] * n
    for i in range(n):
        if _isnan(ema[i]):
            continue
        touch[i] = (l[i] <= ema[i]) and (h[i] >= ema[i])
    prev_touch = [False] * n
    for i in range(n):
        ok = False
        for k in range(1, lookback + 1):
            if i - k >= 0 and touch[i - k]:
                ok = True
                break
        prev_touch[i] = ok
    long_c = [False] * n
    short_c = [False] * n
    for i in range(1, n):
        if _isnan(ema[i]) or _isnan(ema20[i]) or _isnan(ema50[i]) or _isnan(rc[i]):
            continue
        if rc[i] == 1 and ema20[i] > ema50[i] and prev_touch[i] and c[i] > ema[i] and c[i] > c[i - 1]:
            long_c[i] = True
        if rc[i] == -1 and ema20[i] < ema50[i] and prev_touch[i] and c[i] < ema[i] and c[i] < c[i - 1]:
            short_c[i] = True
    return rising(long_c), rising(short_c)


def signals_h2(
    feat: dict,
    donchian_n: int = 60,
    adx_min: float = 25.0,
    vol_lo: float = 0.75,
    vol_hi: float = 2.0,
) -> tuple[list[bool], list[bool]]:
    c = feat["close"]
    ph, pl = prior_donchian(feat["high"], feat["low"], donchian_n)
    rc = feat["regime_code"]
    adx_v = feat["adx"]
    slope = feat["ema50_slope"]
    atr_v = feat["atr"]
    atr_sma = feat["atr_sma"]
    n = len(c)
    long_c = [False] * n
    short_c = [False] * n
    for i in range(n):
        if any(_isnan(x) for x in (rc[i], adx_v[i], slope[i], atr_v[i], atr_sma[i])):
            continue
        if atr_sma[i] <= 0:
            continue
        vol_ok = (atr_v[i] >= vol_lo * atr_sma[i]) and (atr_v[i] <= vol_hi * atr_sma[i])
        strong = adx_v[i] >= adx_min
        if not (vol_ok and strong):
            continue
        if rc[i] == 1 and slope[i] > 0 and not _isnan(ph[i]) and c[i] > ph[i]:
            long_c[i] = True
        if rc[i] == -1 and slope[i] < 0 and not _isnan(pl[i]) and c[i] < pl[i]:
            short_c[i] = True
    return rising(long_c), rising(short_c)
