"""Virtual fills: next-bar open, taker+slip, 1m trail, funding. Never invents untraded prices."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Istanbul")

FEE = 0.0005
SLIP = 0.00015
RISK_PCT = 0.5
LEV_CAP = 2.0
DAILY_LOSS_PCT = 2.0
MAX_TRADES_DAY = 5
MAX_CONSEC_LOSS = 3


def istanbul_day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(TZ).strftime("%Y-%m-%d")


def slip_entry(side: str, raw: float, slip: float = SLIP) -> float:
    return raw * (1 + slip) if side == "long" else raw * (1 - slip)


def slip_exit(side: str, raw: float, slip: float = SLIP) -> float:
    return raw * (1 - slip) if side == "long" else raw * (1 + slip)


def qty_from_risk(equity: float, sl_dist: float, price: float) -> tuple[float, bool]:
    if sl_dist <= 0 or price <= 0 or equity <= 0:
        return 0.0, False
    q = (equity * RISK_PCT / 100.0) / sl_dist
    cap = equity * LEV_CAP / price
    if q > cap:
        return float(cap), True
    return float(q), False


@dataclass
class RiskState:
    day_key: str | None = None
    day_start_equity: float = 1000.0
    trades_today: int = 0
    consec_loss: int = 0
    paused_until_day: str | None = None


def rollover(state: RiskState, now_ms: int, equity: float) -> None:
    d = istanbul_day(now_ms)
    if state.day_key != d:
        state.day_key = d
        state.day_start_equity = equity
        state.trades_today = 0
        if state.paused_until_day is not None and d > state.paused_until_day:
            state.paused_until_day = None


def can_enter(state: RiskState, now_ms: int, equity: float) -> tuple[bool, str]:
    rollover(state, now_ms, equity)
    d = state.day_key or istanbul_day(now_ms)
    if state.paused_until_day is not None and d <= state.paused_until_day:
        return False, "pause_3loss"
    if state.day_start_equity > 0:
        dd = (state.day_start_equity - equity) / state.day_start_equity * 100.0
        if dd >= DAILY_LOSS_PCT:
            return False, "daily_loss_limit"
    if state.trades_today >= MAX_TRADES_DAY:
        return False, "max_trades_day"
    if equity <= 0:
        return False, "ruined"
    return True, "ok"


def register_entry(state: RiskState) -> None:
    state.trades_today += 1


def register_exit(state: RiskState, pnl: float, exit_ms: int, equity_after: float) -> None:
    rollover(state, exit_ms, equity_after)
    if pnl < 0:
        state.consec_loss += 1
        if state.consec_loss >= MAX_CONSEC_LOSS:
            state.paused_until_day = istanbul_day(exit_ms)
    else:
        state.consec_loss = 0


def bar_valid(o, h, l, c) -> bool:
    try:
        o, h, l, c = float(o), float(h), float(l), float(c)
    except (TypeError, ValueError):
        return False
    if not all(math.isfinite(x) and x > 0 for x in (o, h, l, c)):
        return False
    if h < l:
        return False
    if c > h + 1e-12 or c < l - 1e-12 or o > h + 1e-12 or o < l - 1e-12:
        return False
    return True


def walk_trail(
    side: str,
    entry_px: float,
    init_sl_dist: float,
    trail_dist: float,
    bars_1m: list[dict],
    start_from_ms: int,
    extreme: float | None = None,
    sl: float | None = None,
) -> tuple[str | None, float | None, int | None, float, float]:
    """Process 1m bars in order. Returns (reason, raw_exit, exit_ms, new_extreme, new_sl).
    Conservative: gap through SL fills at the *traded* open; same-bar SL first (no TP in trail).
    """
    if extreme is None:
        extreme = entry_px
    if sl is None:
        sl = entry_px - init_sl_dist if side == "long" else entry_px + init_sl_dist
    first = True
    for b in bars_1m:
        ts = int(b["open_time"])
        if ts < start_from_ms:
            continue
        o, h, l, c = float(b["open"]), float(b["high"]), float(b["low"]), float(b["close"])
        if not bar_valid(o, h, l, c):
            return "INVALID_BAR", None, ts, extreme, sl
        if not first:
            if side == "long" and o <= sl:
                return "SL_GAP", o, ts, extreme, sl
            if side == "short" and o >= sl:
                return "SL_GAP", o, ts, extreme, sl
        first = False
        if side == "long":
            if l <= sl:
                return "SL", sl, ts, extreme, sl
            if h > extreme:
                extreme = h
                sl = max(sl, extreme - trail_dist)
        else:
            if h >= sl:
                return "SL", sl, ts, extreme, sl
            if l < extreme:
                extreme = l
                sl = min(sl, extreme + trail_dist)
    return None, None, None, extreme, sl


def funding_cost(side: str, qty: float, entry_ms: int, exit_ms: int, funds: list[dict], bars_1m: list[dict]) -> float:
    if qty <= 0 or not funds:
        return 0.0
    total = 0.0
    # index 1m by open time for closest close at/before funding
    times = [int(b["open_time"]) for b in bars_1m]
    from bisect import bisect_right
    for f in funds:
        ts = int(f["fundingTime"] if "fundingTime" in f else f["ts"])
        if ts <= entry_ms or ts > exit_ms:
            continue
        rate = float(f["fundingRate"] if "fundingRate" in f else f["rate"])
        j = bisect_right(times, ts) - 1
        if j < 0:
            continue
        px = float(bars_1m[j]["close"])
        if px <= 0:
            continue
        signed = rate if side == "long" else -rate
        total += qty * px * signed
    return float(total)
