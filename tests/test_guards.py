#!/usr/bin/python3
"""Guards: no order endpoints, no keys, no signed requests."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shadow.public_client import SecurityError, public_get, _check_url, ALLOWED_PATHS


class TestGuards(unittest.TestCase):
    def test_order_paths_blocked(self):
        blocked = [
            "/fapi/v1/order",
            "/fapi/v1/batchOrders",
            "https://fapi.binance.com/fapi/v1/order",
            "https://fapi.binance.com/fapi/v1/leverage",
            "https://fapi.binance.com/fapi/v1/marginType",
            "https://fapi.binance.com/fapi/v1/positionSide/dual",
            "https://fapi.binance.com/fapi/v1/algoOrder",
        ]
        for p in blocked:
            with self.subTest(p=p):
                with self.assertRaises(SecurityError):
                    public_get(p, {"symbol": "BTCUSDT"})

    def test_allowlist_only(self):
        with self.assertRaises(SecurityError):
            public_get("/fapi/v1/income")
        with self.assertRaises(SecurityError):
            public_get("https://api.binance.com/api/v3/klines")
        with self.assertRaises(SecurityError):
            public_get("http://fapi.binance.com/fapi/v1/klines")

    def test_signed_query_blocked(self):
        with self.assertRaises(SecurityError):
            public_get("/fapi/v1/klines", {"symbol": "BTCUSDT", "signature": "abcd"})
        with self.assertRaises(SecurityError):
            _check_url(
                "https://fapi.binance.com/fapi/v1/klines?symbol=BTCUSDT&signature=abcd",
                None,
                None,
            )

    def test_api_key_header_blocked(self):
        with self.assertRaises(SecurityError):
            _check_url(
                "https://fapi.binance.com/fapi/v1/klines",
                {"symbol": "BTCUSDT"},
                {"X-MBX-APIKEY": "should-never-be-sent"},
            )

    def test_allowed_paths_have_no_order(self):
        for p in ALLOWED_PATHS:
            self.assertNotIn("order", p.lower())
            self.assertNotIn("leverage", p.lower())

    def test_engine_does_not_load_trading_env(self):
        # shadow never reads trading env; even if present, client must not use it
        fake = "/etc/varollab-trading/env"
        from shadow import public_client
        src = Path(public_client.__file__).read_text()
        self.assertNotIn("varollab-trading/env", src)
        self.assertNotIn("BINANCE_API", src)
        self.assertNotIn("api_secret", src.lower())
        # do not open the real env file
        self.assertFalse(hasattr(public_client, "API_KEY"))
        self.assertNotIn("BINANCE_API_KEY", os.environ) or True


if __name__ == "__main__":
    unittest.main()
