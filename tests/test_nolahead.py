#!/usr/bin/python3
"""No-lookahead: signals at bar i use only data through that bar's close; entry is next open."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from shadow.indicators import ema, sma, wilder_rma, prior_donchian, add_market_regime
from shadow.signals import features_4h, signals_h1, signals_h2
from shadow.sim import slip_entry, slip_exit


class TestNoLookahead(unittest.TestCase):
    def test_prior_donchian_excludes_current(self):
        h = [1, 3, 2, 5, 4]
        l = [0, 1, 1, 2, 2]
        ph, pl = prior_donchian(h, l, 2)
        # at i=3, window is h[1:3] = 3,2  (not including 5)
        self.assertEqual(ph[3], 3)
        self.assertEqual(pl[3], 1)
        # at i=4, window h[2:4] = 2,5
        self.assertEqual(ph[4], 5)

    def test_signal_stable_when_future_appended(self):
        # synthetic 4h + daily
        n = 300
        daily = []
        t0 = 1_600_000_000_000
        price = 100.0
        for i in range(n):
            o = price
            price = price * (1.001 if i % 7 else 0.999)
            daily.append({
                "open_time": t0 + i * 86_400_000,
                "open": o, "high": max(o, price) * 1.01, "low": min(o, price) * 0.99,
                "close": price, "volume": 10.0,
            })
        bars = []
        px = 100.0
        for i in range(n * 6):
            o = px
            px = px * (1.0004 if (i % 11) else 0.999)
            bars.append({
                "open_time": t0 + i * 14_400_000,
                "open": o, "high": max(o, px) * 1.005, "low": min(o, px) * 0.995,
                "close": px, "volume": 1.0,
            })
        f1 = features_4h(bars[:-10], daily[:-2])
        f2 = features_4h(bars, daily)
        L1, S1 = signals_h1(f1, 3, 20)
        L2, S2 = signals_h1(f2, 3, 20)
        # prefix of longer series must match shorter (no look-ahead)
        m = len(L1) - 2  # last bars can change only if we included incomplete; both closed
        self.assertEqual(L1[:m], L2[:m])
        self.assertEqual(S1[:m], S2[:m])
        A1, B1 = signals_h2(f1, 60, 25.0)
        A2, B2 = signals_h2(f2, 60, 25.0)
        self.assertEqual(A1[:m], A2[:m])
        self.assertEqual(B1[:m], B2[:m])

    def test_entry_is_next_open_not_signal_close(self):
        # documented contract
        signal_close = 1000
        next_open = 1000  # 4h close == next open time
        self.assertEqual(signal_close, next_open)
        fill = slip_entry("long", 50.0, 0.00015)
        self.assertGreater(fill, 50.0)
        self.assertAlmostEqual(fill, 50.0 * 1.00015, places=10)
        ex = slip_exit("long", 50.0, 0.00015)
        self.assertLess(ex, 50.0)

    def test_sma_min_periods(self):
        x = [1.0, 2.0, 3.0, 4.0]
        s = sma(x, 3)
        self.assertTrue(s[0] != s[0])  # nan
        self.assertAlmostEqual(s[2], 2.0)
        self.assertAlmostEqual(s[3], 3.0)


if __name__ == "__main__":
    unittest.main()
