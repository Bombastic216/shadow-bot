"""Forward-only shadow engine. Warms history for indicators; no historical virtual trades."""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import public_client as pub
from .hashes import load_params, strategy_code_sha256, sha256_file, verify_freeze_and_params
from .indicators import _isnan
from .signals import features_4h, signals_h1, signals_h2
from .sim import (
    FEE,
    SLIP,
    RiskState,
    bar_valid,
    can_enter,
    funding_cost,
    qty_from_risk,
    register_entry,
    register_exit,
    slip_entry,
    slip_exit,
    walk_trail,
    istanbul_day,
)
from .store import connect, get_meta, log_event, set_meta

TZ = ZoneInfo("Europe/Istanbul")
TF_MS = 14_400_000
WARMUP_DAYS = 400


def now_ms() -> int:
    return int(time.time() * 1000)


def fmt_ist(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S %Z")


def fmt_utc(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def kline_rows(raw: list) -> list[dict]:
    out = []
    for r in raw:
        o, h, l, c = float(r[1]), float(r[2]), float(r[3]), float(r[4])
        rec = {
            "open_time": int(r[0]),
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": float(r[5]),
            "close_time": int(r[6]),
            "valid": 1 if bar_valid(o, h, l, c) else 0,
            "invalid_reason": None if bar_valid(o, h, l, c) else "bad_ohlc",
        }
        out.append(rec)
    return out


def upsert_bars(conn, symbol, tf, rows):
    for b in rows:
        conn.execute(
            """INSERT INTO bars(symbol,tf,open_time,open,high,low,close,volume,close_time,valid,invalid_reason)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(symbol,tf,open_time) DO UPDATE SET
                 open=excluded.open, high=excluded.high, low=excluded.low, close=excluded.close,
                 volume=excluded.volume, close_time=excluded.close_time,
                 valid=excluded.valid, invalid_reason=excluded.invalid_reason""",
            (
                symbol, tf, b["open_time"], b["open"], b["high"], b["low"], b["close"],
                b["volume"], b.get("close_time"), b["valid"], b.get("invalid_reason"),
            ),
        )


def load_bars(conn, symbol, tf) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM bars WHERE symbol=? AND tf=? ORDER BY open_time",
        (symbol, tf),
    ).fetchall()
    return [dict(r) for r in rows]


def detect_gaps(bars: list[dict], tf_ms: int) -> list[tuple[int, int]]:
    gaps = []
    prev = None
    for b in bars:
        t = int(b["open_time"])
        if prev is not None and t - prev > tf_ms + 1000:
            gaps.append((prev + tf_ms, t))
        prev = t
    return gaps


def risk_from_json(s: str | None) -> RiskState:
    st = RiskState()
    if not s:
        return st
    d = json.loads(s)
    st.day_key = d.get("day_key")
    st.day_start_equity = float(d.get("day_start_equity", 1000))
    st.trades_today = int(d.get("trades_today", 0))
    st.consec_loss = int(d.get("consec_loss", 0))
    st.paused_until_day = d.get("paused_until_day")
    return st


def risk_to_json(st: RiskState) -> str:
    return json.dumps({
        "day_key": st.day_key,
        "day_start_equity": st.day_start_equity,
        "trades_today": st.trades_today,
        "consec_loss": st.consec_loss,
        "paused_until_day": st.paused_until_day,
    })


class ShadowEngine:
    def __init__(self, root: Path, db_path: Path):
        self.root = root
        self.db_path = db_path
        self.params = load_params(root)
        self.verify = verify_freeze_and_params(root)

    def _init_books(self, conn):
        start = float(self.params["risk"]["start_usdt_per_book"])
        for strat in self.params["strategies"]:
            for sym in self.params["symbols"]:
                conn.execute(
                    """INSERT OR IGNORE INTO books(strategy,symbol,equity,peak,max_dd_pct,status,risk_json)
                       VALUES(?,?,?,?,?,?,?)""",
                    (strat, sym, start, start, 0.0, "active", risk_to_json(RiskState(day_start_equity=start))),
                )

    def ensure_started(self, conn) -> int:
        existing = get_meta(conn, "monitor_start_ms")
        if existing:
            return int(existing)
        ts = now_ms()
        start = float(self.params["risk"]["start_usdt_per_book"])
        planned_end = datetime.fromtimestamp(ts / 1000, tz=timezone.utc) + timedelta(
            days=int(self.params["planned_horizon_months"]) * 30
        )
        # 9 calendar months
        dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).astimezone(TZ)
        month = dt.month + 9
        year = dt.year + (month - 1) // 12
        month = (month - 1) % 12 + 1
        try:
            end_dt = dt.replace(year=year, month=month)
        except ValueError:
            end_dt = dt.replace(year=year, month=month, day=28)
        end_ms = int(end_dt.timestamp() * 1000)
        manifest = {
            "monitor_start_ms": ts,
            "monitor_start_istanbul": fmt_ist(ts),
            "monitor_start_utc": fmt_utc(ts),
            "planned_end_ms": end_ms,
            "planned_end_istanbul": fmt_ist(end_ms),
            "horizon_months": 9,
            "hashes": self.verify,
            "params_sha256": sha256_file(self.root / "config" / "params.json"),
            "strategy_code_sha256": strategy_code_sha256(self.root),
            "freeze_file_sha256": self.verify["freeze_file_sha256"],
            "freeze_content_sha256": self.verify["freeze_content_sha256"],
            "freeze_ref": "research3_freeze.json (round 3, frozen 2026-12-01 23:55:39 +03)",
            "strategies": self.params["strategies"],
            "symbols": self.params["symbols"],
            "risk": self.params["risk"],
            "costs": self.params["costs"],
            "book_structure": self.params["risk"]["book_structure"],
            "start_usdt_per_book": start,
            "note": "Forward shadow only. Warmup history is for indicators. No virtual trades are opened on bars that closed before monitor_start_ms. No API keys. No order endpoints. Params never auto-update.",
        }
        conn.execute(
            "INSERT OR REPLACE INTO manifest(id,json,created_at_ms) VALUES(1,?,?)",
            (json.dumps(manifest, ensure_ascii=False, indent=2), ts),
        )
        set_meta(conn, "monitor_start_ms", str(ts))
        set_meta(conn, "planned_end_ms", str(end_ms))
        man_path = Path(self.db_path).parent / "MANIFEST.json"
        man_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
        log_event(conn, ts, "INFO", "START", f"Shadow monitor started at {fmt_ist(ts)}", extra=manifest["hashes"])
        return ts

    def warmup(self, conn):
        end = now_ms()
        start = end - WARMUP_DAYS * 86_400_000
        for sym in self.params["symbols"]:
            daily = kline_rows(pub.fetch_klines(sym, "1d", start, end))
            h4 = kline_rows(pub.fetch_klines(sym, "4h", start, end))
            upsert_bars(conn, sym, "1d", daily)
            upsert_bars(conn, sym, "4h", h4)
            # recent 1m only (2 days buffer) — not used to invent past trades
            m1 = kline_rows(pub.fetch_klines(sym, "1m", end - 2 * 86_400_000, end))
            upsert_bars(conn, sym, "1m", m1)
            funds = pub.fetch_funding(sym, end - 14 * 86_400_000, end)
            for f in funds:
                conn.execute(
                    "INSERT OR REPLACE INTO funding(symbol,funding_time,rate) VALUES(?,?,?)",
                    (sym, int(f["fundingTime"]), float(f["fundingRate"])),
                )
            for tf, ms in (("1d", 86_400_000), ("4h", TF_MS), ("1m", 60_000)):
                bars = [b for b in load_bars(conn, sym, tf) if b["valid"]]
                for a, b in detect_gaps(bars, ms):
                    conn.execute(
                        "INSERT INTO gaps(ts_ms,symbol,tf,from_ms,to_ms,reason,marked_invalid) VALUES(?,?,?,?,?,?,1)",
                        (now_ms(), sym, tf, a, b, "missing_bars"),
                    )
                    log_event(conn, now_ms(), "WARN", "DATA_GAP", f"{sym} {tf} gap {a}-{b}", symbol=sym)
            n4 = conn.execute("SELECT COUNT(*) c FROM bars WHERE symbol=? AND tf='4h'", (sym,)).fetchone()["c"]
            n1 = conn.execute("SELECT COUNT(*) c FROM bars WHERE symbol=? AND tf='1d'", (sym,)).fetchone()["c"]
            log_event(conn, now_ms(), "INFO", "WARMUP", f"{sym} loaded 4h={n4} 1d={n1} (indicator warmup only)", symbol=sym)
        set_meta(conn, "warmup_done", "1")

    def _closed_4h(self, bars, now):
        # a 4h bar is closed if open_time + TF_MS <= now
        return [b for b in bars if int(b["open_time"]) + TF_MS <= now]

    def _book(self, conn, strat, sym):
        return dict(conn.execute("SELECT * FROM books WHERE strategy=? AND symbol=?", (strat, sym)).fetchone())

    def _update_dd(self, conn, strat, sym, equity, ts):
        book = self._book(conn, strat, sym)
        peak = max(float(book["peak"]), equity)
        dd = (peak - equity) / peak * 100.0 if peak > 0 else 0.0
        max_dd = max(float(book["max_dd_pct"]), dd)
        conn.execute(
            "UPDATE books SET equity=?, peak=?, max_dd_pct=? WHERE strategy=? AND symbol=?",
            (equity, peak, max_dd, strat, sym),
        )
        conn.execute(
            "INSERT OR REPLACE INTO equity(ts_ms,strategy,symbol,equity,peak,dd_pct) VALUES(?,?,?,?,?,?)",
            (ts, strat, sym, equity, peak, dd),
        )
        return dd, max_dd

    def _strategy_combined_dd(self, conn, strat) -> float:
        rows = list(conn.execute("SELECT equity, peak FROM books WHERE strategy=?", (strat,)))
        eq = sum(float(r["equity"]) for r in rows)
        # combined peak is tracked as sum of peaks (conservative) vs historical combined peak
        # Use sum of current peaks as a ceiling; also reconstruct from equity table if present
        start = float(self.params["risk"]["start_usdt_per_book"]) * len(rows)
        # walk last combined via equity snapshots at same ts is sparse; use max of (sum peaks) and running
        peak = 0.0
        times = [r[0] for r in conn.execute(
            "SELECT DISTINCT ts_ms FROM equity WHERE strategy=? ORDER BY ts_ms", (strat,)
        ).fetchall()]
        if not times:
            peak = start
            dd = (peak - eq) / peak * 100.0 if peak else 0.0
            return dd
        run_peak = start
        max_dd = 0.0
        for t in times:
            snap = conn.execute(
                "SELECT SUM(equity) s, COUNT(*) n FROM equity e WHERE strategy=? AND ts_ms=("
                "SELECT MAX(ts_ms) FROM equity WHERE strategy=? AND symbol=e.symbol AND ts_ms<=?)",
                (strat, strat, t),
            ).fetchone()
            s = snap["s"]
            if s is None:
                continue
            # books with no snapshot yet at t still hold their starting equity
            s = float(s) + (len(rows) - int(snap["n"])) * float(self.params["risk"]["start_usdt_per_book"])
            run_peak = max(run_peak, float(s))
            max_dd = max(max_dd, (run_peak - float(s)) / run_peak * 100.0 if run_peak else 0)
        run_peak = max(run_peak, eq)
        max_dd = max(max_dd, (run_peak - eq) / run_peak * 100.0 if run_peak else 0)
        return max_dd

    def _stop_book(self, conn, strat, sym, why, ts):
        conn.execute("UPDATE books SET status=? WHERE strategy=? AND symbol=?", ("stopped:" + why, strat, sym))
        log_event(conn, ts, "ERROR", "STOP", f"{strat} {sym} stopped: {why}", strategy=strat, symbol=sym)

    def _stop_strategy(self, conn, strat, why, ts):
        conn.execute(
            "UPDATE books SET status=? WHERE strategy=? AND status='active'",
            ("stopped:" + why, strat),
        )
        log_event(conn, ts, "ERROR", "STOP_STRATEGY", f"{strat} stopped: {why}", strategy=strat)

    def _open_trade(self, conn, strat, sym):
        return conn.execute(
            "SELECT * FROM trades WHERE strategy=? AND symbol=? AND status='open'",
            (strat, sym),
        ).fetchone()

    def _log_signal(self, conn, ts, strat, sym, side, bar_ms, status, reason, extra=None):
        conn.execute(
            """INSERT INTO signals(ts_ms,ts_istanbul,ts_utc,strategy,symbol,side,signal_bar_open_ms,status,reason,extra)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (ts, fmt_ist(ts), fmt_utc(ts), strat, sym, side, bar_ms, status, reason,
             json.dumps(extra, ensure_ascii=False) if extra else None),
        )

    def manage_open(self, conn, start_ms, now):
        opens = list(conn.execute("SELECT * FROM trades WHERE status='open'"))
        for tr in opens:
            strat, sym = tr["strategy"], tr["symbol"]
            book = self._book(conn, strat, sym)
            if not str(book["status"]).startswith("active"):
                continue
            # refresh 1m
            last = int(tr["last_1m_ms"] or tr["entry_ms"])
            raw = pub.fetch_klines(sym, "1m", last, now)
            rows = kline_rows(raw)
            upsert_bars(conn, sym, "1m", rows)
            funds_raw = list(conn.execute(
                "SELECT funding_time AS fundingTime, rate AS fundingRate FROM funding WHERE symbol=? AND funding_time>=? ORDER BY funding_time",
                (sym, int(tr["entry_ms"])),
            ))
            # also fetch latest funding
            for f in pub.fetch_funding(sym, last - 8 * 3600_000, now):
                conn.execute(
                    "INSERT OR REPLACE INTO funding(symbol,funding_time,rate) VALUES(?,?,?)",
                    (sym, int(f["fundingTime"]), float(f["fundingRate"])),
                )
            bars = [b for b in load_bars(conn, sym, "1m") if int(b["open_time"]) >= int(tr["entry_ms"])]
            # gap check
            gaps = detect_gaps([b for b in bars if b["valid"] and int(b["open_time"]) >= last], 60_000)
            if gaps:
                for a, b in gaps:
                    if b - a > 120_000:
                        conn.execute(
                            "INSERT INTO gaps(ts_ms,symbol,tf,from_ms,to_ms,reason,marked_invalid) VALUES(?,?,?,?,?,?,1)",
                            (now, sym, "1m", a, b, "open_position_1m_gap"),
                        )
                        # flatten at first valid traded open after gap if present
                        after = [x for x in bars if x["valid"] and int(x["open_time"]) >= b]
                        if after:
                            self._close_trade(conn, tr, after[0]["open"], int(after[0]["open_time"]), "DATA_GAP_FLATTEN", now)
                        else:
                            log_event(conn, now, "WARN", "DATA_GAP", f"open trade gap, waiting for traded bar {sym}", strategy=strat, symbol=sym)
                        continue
            valid_bars = [b for b in bars if b["valid"] and int(b["open_time"]) >= last]
            if not valid_bars:
                continue
            mode_init = "H1" in strat
            reason, raw_ex, ex_ms, extreme, sl = walk_trail(
                tr["side"],
                float(tr["entry_fill"]),
                float(tr["sl_dist"]),
                float(tr["trail_dist"]),
                valid_bars,
                int(tr["entry_ms"]) if last <= int(tr["entry_ms"]) else last,
                float(tr["extreme"]) if tr["extreme"] is not None else None,
                float(tr["sl_last"]) if tr["sl_last"] is not None else None,
            )
            if reason == "INVALID_BAR":
                conn.execute(
                    "INSERT INTO gaps(ts_ms,symbol,tf,from_ms,to_ms,reason,marked_invalid) VALUES(?,?,?,?,?,?,1)",
                    (now, sym, "1m", ex_ms, ex_ms, "bad_ohlc"),
                )
                log_event(conn, now, "WARN", "INVALID_BAR", f"{sym} 1m invalid at {ex_ms}", strategy=strat, symbol=sym)
                # do not invent an exit
                continue
            if reason:
                self._close_trade(conn, tr, raw_ex, ex_ms, reason, now, extreme, sl)
            else:
                last_1m = int(valid_bars[-1]["open_time"])
                conn.execute(
                    "UPDATE trades SET extreme=?, sl_last=?, last_1m_ms=? WHERE id=?",
                    (extreme, sl, last_1m, tr["id"]),
                )

    def _close_trade(self, conn, tr, raw_exit, exit_ms, reason, now, extreme=None, sl=None):
        side = tr["side"]
        fill_exit = slip_exit(side, float(raw_exit))
        qty = float(tr["qty"])
        fee_x = qty * fill_exit * FEE
        funds = [dict(r) for r in conn.execute(
            "SELECT funding_time AS fundingTime, rate AS fundingRate FROM funding WHERE symbol=?",
            (tr["symbol"],),
        )]
        bars = load_bars(conn, tr["symbol"], "1m")
        fund = funding_cost(side, qty, int(tr["entry_ms"]), int(exit_ms), funds, bars)
        entry_fill = float(tr["entry_fill"])
        gross = qty * (fill_exit - entry_fill) if side == "long" else qty * (entry_fill - fill_exit)
        # slippage vs raw
        slip_usdt = abs(qty * (entry_fill - float(tr["entry_raw"]))) + abs(qty * (fill_exit - float(raw_exit)))
        pnl = gross - float(tr["fee_entry"]) - fee_x - fund
        risk = qty * float(tr["sl_dist"])
        r_mult = pnl / risk if risk else None
        book = self._book(conn, tr["strategy"], tr["symbol"])
        equity2 = float(book["equity"]) + pnl
        st = risk_from_json(book["risk_json"])
        register_exit(st, pnl, int(exit_ms), equity2)
        conn.execute(
            """UPDATE trades SET exit_ms=?, exit_raw=?, exit_fill=?, sl_last=?, fee_exit=?, slippage_usdt=?,
               funding=?, pnl=?, r_multiple=?, reason=?, status='closed', extreme=?, last_1m_ms=? WHERE id=?""",
            (
                int(exit_ms), float(raw_exit), fill_exit, sl if sl is not None else tr["sl_last"],
                fee_x, slip_usdt, fund, pnl, r_mult, reason, extreme, int(exit_ms), tr["id"],
            ),
        )
        conn.execute("UPDATE books SET equity=?, risk_json=? WHERE strategy=? AND symbol=?",
                     (equity2, risk_to_json(st), tr["strategy"], tr["symbol"]))
        dd, max_dd = self._update_dd(conn, tr["strategy"], tr["symbol"], equity2, int(exit_ms))
        log_event(conn, int(exit_ms), "INFO", "EXIT",
                  f"{tr['strategy']} {tr['symbol']} {side} {reason} pnl={pnl:.4f} R={r_mult}",
                  strategy=tr["strategy"], symbol=tr["symbol"])
        # stop rules
        if max_dd >= float(self.params["risk"]["dd_stop_pct_book"]) - 1e-12:
            self._stop_book(conn, tr["strategy"], tr["symbol"], "max_dd_book_15pct", int(exit_ms))
        comb = self._strategy_combined_dd(conn, tr["strategy"])
        if comb >= float(self.params["risk"]["dd_stop_pct_strategy"]) - 1e-12:
            self._stop_strategy(conn, tr["strategy"], "max_dd_strategy_15pct", int(exit_ms))

    def process_signals(self, conn, start_ms, now, planned_end_ms):
        # concurrent open signals across books are allowed (independent books) and always logged
        for sym in self.params["symbols"]:
            daily = [b for b in load_bars(conn, sym, "1d") if b["valid"]]
            h4_all = load_bars(conn, sym, "4h")
            h4 = [b for b in h4_all if b["valid"]]
            if len(h4) < 80 or len(daily) < 220:
                log_event(conn, now, "WARN", "WARMUP_SHORT", f"{sym} not enough history", symbol=sym)
                continue
            # do not evaluate the still-open 4h bar
            closed = self._closed_4h(h4, now)
            if len(closed) < 80:
                continue
            feat = features_4h(closed, daily)
            # gaps among closed bars after start: mark invalid, skip those bars
            gap_starts = set()
            for a, b in detect_gaps(closed, TF_MS):
                if b >= start_ms:
                    conn.execute(
                        "INSERT INTO gaps(ts_ms,symbol,tf,from_ms,to_ms,reason,marked_invalid) VALUES(?,?,?,?,?,?,1)",
                        (now, sym, "4h", a, b, "missing_4h"),
                    )
                    gap_starts.add(a)
            sH1 = self.params["strategies"]["H1_lb3_sl2.5_tr3.5_4h"]
            sH2 = self.params["strategies"]["H2_n60_adx25_tr3.5_4h"]
            L1, S1 = signals_h1(feat, lookback=int(sH1["lookback"]), ema_len=int(sH1["ema_len"]))
            L2, S2 = signals_h2(
                feat,
                donchian_n=int(sH2["donchian_n"]),
                adx_min=float(sH2["adx_min"]),
                vol_lo=float(sH2["vol_lo"]),
                vol_hi=float(sH2["vol_hi"]),
            )
            specs = [
                ("H1_lb3_sl2.5_tr3.5_4h", L1, S1, sH1),
                ("H2_n60_adx25_tr3.5_4h", L2, S2, sH2),
            ]
            times = feat["open_time"]
            n = len(times)
            # only bars whose CLOSE is after monitor start
            for i in range(n):
                close_ms = times[i] + TF_MS
                if close_ms <= start_ms:
                    continue  # historical / pre-start — never trade
                if close_ms > now:
                    continue
                if times[i] in gap_starts:
                    continue
                # skip if this signal was already logged
                for strat, Ls, Ss, spec in specs:
                    if not (Ls[i] or Ss[i]):
                        continue
                    side = "long" if Ls[i] else "short"
                    already = conn.execute(
                        "SELECT status FROM signals WHERE strategy=? AND symbol=? AND signal_bar_open_ms=? AND side=? "
                        "ORDER BY id DESC LIMIT 1",
                        (strat, sym, times[i], side),
                    ).fetchone()
                    if already and already["status"] in ("filled", "skipped"):
                        continue
                    # pending signals are retried; do not duplicate a live pending row unnecessarily
                    if already and already["status"] == "pending":
                        # still call handler to try the next open
                        pass
                    self._handle_signal(conn, strat, spec, sym, side, i, feat, start_ms, now, planned_end_ms)

    def _handle_signal(self, conn, strat, spec, sym, side, i, feat, start_ms, now, planned_end_ms):
        bar_ms = int(feat["open_time"][i])
        close_ms = bar_ms + TF_MS
        entry_ms = close_ms  # next candle open
        ts = close_ms
        # overlapping/concurrent: if another book in same strategy is open, still log
        other_open = conn.execute(
            "SELECT symbol FROM trades WHERE strategy=? AND status='open'", (strat,)
        ).fetchall()
        extra = {"concurrent_open": [r["symbol"] for r in other_open]}
        if now >= planned_end_ms:
            self._log_signal(conn, ts, strat, sym, side, bar_ms, "skipped", "horizon_ended", extra)
            return
        book = self._book(conn, strat, sym)
        if not str(book["status"]).startswith("active"):
            self._log_signal(conn, ts, strat, sym, side, bar_ms, "skipped", "book_stopped:" + book["status"], extra)
            return
        if self._open_trade(conn, strat, sym):
            self._log_signal(conn, ts, strat, sym, side, bar_ms, "skipped", "already_in_position", extra)
            return
        atr_v = feat["atr"][i]
        if _isnan(atr_v) or atr_v <= 0:
            self._log_signal(conn, ts, strat, sym, side, bar_ms, "skipped", "invalid_atr", extra)
            return
        st = risk_from_json(book["risk_json"])
        ok, why = can_enter(st, entry_ms, float(book["equity"]))
        if not ok:
            self._log_signal(conn, ts, strat, sym, side, bar_ms, "skipped", why, extra)
            conn.execute("UPDATE books SET risk_json=? WHERE strategy=? AND symbol=?", (risk_to_json(st), strat, sym))
            return
        # next bar must exist and be a traded open
        nxt = conn.execute(
            "SELECT * FROM bars WHERE symbol=? AND tf='4h' AND open_time=?",
            (sym, entry_ms),
        ).fetchone()
        if nxt is None:
            if now < entry_ms + 60_000:
                self._log_signal(conn, ts, strat, sym, side, bar_ms, "pending", "waiting_next_open", extra)
            else:
                # maybe not yet upserted — try fetch
                raw = pub.fetch_klines(sym, "4h", entry_ms, entry_ms + TF_MS)
                upsert_bars(conn, sym, "4h", kline_rows(raw))
                nxt = conn.execute(
                    "SELECT * FROM bars WHERE symbol=? AND tf='4h' AND open_time=?",
                    (sym, entry_ms),
                ).fetchone()
            if nxt is None:
                if now >= entry_ms + 15 * 60_000:
                    self._log_signal(conn, now, strat, sym, side, bar_ms, "skipped", "next_bar_missing", extra)
                    conn.execute(
                        "INSERT INTO gaps(ts_ms,symbol,tf,from_ms,to_ms,reason,marked_invalid) VALUES(?,?,?,?,?,?,1)",
                        (now, sym, "4h", entry_ms, entry_ms + TF_MS, "entry_bar_missing"),
                    )
                return
        if not nxt["valid"]:
            self._log_signal(conn, ts, strat, sym, side, bar_ms, "skipped", "next_bar_invalid", extra)
            return
        raw_entry = float(nxt["open"])
        fill_entry = slip_entry(side, raw_entry)
        if strat.startswith("H1"):
            sl_dist = float(atr_v) * float(spec["sl_atr"])
            trail_dist = float(atr_v) * float(spec["trail_k"])
        else:
            sl_dist = float(atr_v) * float(spec["trail_k"])
            trail_dist = sl_dist
        qty, bound = qty_from_risk(float(book["equity"]), sl_dist, fill_entry)
        if qty <= 0:
            self._log_signal(conn, ts, strat, sym, side, bar_ms, "skipped", "qty_zero", extra)
            return
        if side == "long":
            sl_init = fill_entry - sl_dist
        else:
            sl_init = fill_entry + sl_dist
        fee_e = qty * fill_entry * FEE
        register_entry(st)
        conn.execute("UPDATE books SET risk_json=? WHERE strategy=? AND symbol=?", (risk_to_json(st), strat, sym))
        conn.execute(
            """INSERT INTO trades(strategy,symbol,side,signal_ms,entry_ms,entry_raw,entry_fill,sl_init,sl_last,
               trail_dist,sl_dist,qty,notional,cap_bound,fee_entry,slippage_usdt,funding,status,extreme,last_1m_ms)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,'open',?,?)""",
            (
                strat, sym, side, bar_ms, entry_ms, raw_entry, fill_entry, sl_init, sl_init,
                trail_dist, sl_dist, qty, qty * fill_entry, int(bound), fee_e,
                abs(qty * (fill_entry - raw_entry)), fill_entry, entry_ms,
            ),
        )
        self._log_signal(conn, ts, strat, sym, side, bar_ms, "filled", "entered_next_open", extra)
        log_event(conn, entry_ms, "INFO", "ENTRY", f"{strat} {sym} {side} @ {fill_entry}", strategy=strat, symbol=sym)

    def refresh_market(self, conn, now):
        for sym in self.params["symbols"]:
            # incremental 4h/1d/1m
            def last_t(tf):
                row = conn.execute(
                    "SELECT MAX(open_time) t FROM bars WHERE symbol=? AND tf=?", (sym, tf)
                ).fetchone()
                return int(row["t"]) if row["t"] is not None else now - WARMUP_DAYS * 86_400_000
            for tf, lookback in (("1d", 86_400_000), ("4h", TF_MS), ("1m", 60_000)):
                start = last_t(tf)  # resync last bar
                raw = pub.fetch_klines(sym, tf, start, now)
                upsert_bars(conn, sym, tf, kline_rows(raw))
            for f in pub.fetch_funding(sym, last_t("4h") - 8 * 3600_000, now):
                conn.execute(
                    "INSERT OR REPLACE INTO funding(symbol,funding_time,rate) VALUES(?,?,?)",
                    (sym, int(f["fundingTime"]), float(f["fundingRate"])),
                )

    def run_once(self) -> dict:
        # refuse if params/hashes drifted
        ver = verify_freeze_and_params(self.root)
        conn = connect(self.db_path)
        try:
            self._init_books(conn)
            if get_meta(conn, "warmup_done") != "1":
                self.warmup(conn)
            start_ms = self.ensure_started(conn)
            planned_end = int(get_meta(conn, "planned_end_ms"))
            now = now_ms()
            self.refresh_market(conn, now)
            self.manage_open(conn, start_ms, now)
            self.process_signals(conn, start_ms, now, planned_end)
            conn.commit()
            return {
                "ok": True,
                "start": fmt_ist(start_ms),
                "now": fmt_ist(now),
                "hashes": ver,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
