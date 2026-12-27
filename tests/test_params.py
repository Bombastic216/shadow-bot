#!/usr/bin/python3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from shadow.hashes import verify_freeze_and_params, load_params


class TestParams(unittest.TestCase):
    def test_freeze_matches_params(self):
        v = verify_freeze_and_params(ROOT)
        self.assertTrue(v["ok"])
        self.assertEqual(v["freeze_file_sha256"], "20d2f010c0fd511393aa1bc9127b7a5a93d57c3a63d2d77de29b86d91ae9ad5d")
        self.assertEqual(v["freeze_content_sha256"], "c96617f8ffc140574f674456f256fe5b462a5671a3e83741686e110763ca24ba")
        self.assertEqual(v["keys"], ["H1_lb3_sl2.5_tr3.5_4h", "H2_n60_adx25_tr3.5_4h"])
        self.assertEqual(v["symbols"], ["BTCUSDT", "ETHUSDT", "SOLUSDT"])

    def test_risk_constants(self):
        p = load_params(ROOT)
        self.assertEqual(p["risk"]["start_usdt_per_book"], 1000.0)
        self.assertEqual(p["risk"]["risk_pct"], 0.5)
        self.assertEqual(p["risk"]["lev_cap"], 2.0)
        self.assertEqual(p["risk"]["dd_stop_pct_book"], 15.0)
        self.assertEqual(p["risk"]["dd_stop_pct_strategy"], 15.0)
        self.assertFalse(p["risk"]["dd_stop_combined_both_strategies"])
        self.assertEqual(p["costs"]["fee_entry"], 0.0005)
        self.assertEqual(p["costs"]["slippage"], 0.00015)
        self.assertEqual(p["interval"], "4h")

    def test_only_two_strategies(self):
        p = load_params(ROOT)
        self.assertEqual(len(p["strategies"]), 2)


if __name__ == "__main__":
    unittest.main()
