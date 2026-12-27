"""Unsigned public Binance USDT-M market data only. Never sends keys or order calls."""
from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

ALLOWED_HOSTS = frozenset({"fapi.binance.com"})
ALLOWED_PATHS = frozenset({
    "/fapi/v1/klines",
    "/fapi/v1/fundingRate",
    "/fapi/v1/premiumIndex",
    "/fapi/v1/time",
    "/fapi/v1/ping",
})
BLOCKED_SUBSTR = (
    "/order",
    "/batchOrders",
    "/leverage",
    "/marginType",
    "/positionSide",
    "/algoOrder",
    "/openOrder",
    "/allOpenOrders",
    "/userTrades",
    "/listenKey",
    "/positionRisk",
    "/account",
    "/balance",
    "/commissionRate",
    "/apiKey",
    "/positionMargin",
    "/countdownCancelAll",
    "/adhoc",
    "/sign",
)
BLOCKED_QUERY_KEYS = frozenset({"signature", "signature32", "recvWindow"})
BLOCKED_HEADERS = ("X-MBX-APIKEY", "X-MBX-API-KEY", "BINANCE-API-KEY")
BASE = "https://fapi.binance.com"
TIMEOUT = 20
_CTX = ssl.create_default_context()


class SecurityError(RuntimeError):
    pass


def _check_url(url: str, params: dict | None, headers: dict | None) -> urllib.parse.ParseResult:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise SecurityError(f"only https allowed: {url}")
    if parsed.netloc not in ALLOWED_HOSTS:
        raise SecurityError(f"host not allowed: {parsed.netloc}")
    path = parsed.path or ""
    low = path.lower()
    for bad in BLOCKED_SUBSTR:
        if bad.lower() in low:
            raise SecurityError(f"blocked path fragment {bad}: {path}")
    if path not in ALLOWED_PATHS:
        raise SecurityError(f"path not in allowlist: {path}")
    q = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    if params:
        for k, v in params.items():
            q.setdefault(str(k), []).append(str(v))
    for k in q:
        if k in BLOCKED_QUERY_KEYS or k.lower() == "signature":
            raise SecurityError(f"signed/blocked query key refused: {k}")
    if headers:
        for h in headers:
            if h.upper() in {x.upper() for x in BLOCKED_HEADERS} or "APIKEY" in h.upper() or "API-KEY" in h.upper():
                raise SecurityError(f"API key header refused: {h}")
    return parsed


def public_get(path: str, params: dict | None = None) -> Any:
    if "://" in path:
        url = path
    else:
        if not path.startswith("/"):
            path = "/" + path
        url = BASE + path
    _check_url(url, params, None)
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    # re-check after encode
    _check_url(url, None, None)
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "varollab-shadow/1.0 (public, unsigned)"})
    # refuse if someone injected headers later — rebuild only User-Agent
    for hk, _hv in req.header_items():
        name = hk if isinstance(hk, str) else str(hk)
        if "apikey" in name.lower() or name.upper() in {x.upper() for x in BLOCKED_HEADERS}:
            raise SecurityError("request carried a key-like header")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=_CTX) as resp:
            raw = resp.read()
            return json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read()[:300] if e.fp else b""
        raise RuntimeError(f"HTTP {e.code} for {urllib.parse.urlparse(url).path}: {body!r}") from e


def fetch_klines(symbol: str, interval: str, start_ms: int | None = None, end_ms: int | None = None, limit: int = 1500) -> list[list]:
    out: list[list] = []
    cursor = start_ms
    limit = min(int(limit), 1500)
    while True:
        params: dict = {"symbol": symbol, "interval": interval, "limit": limit}
        if cursor is not None:
            params["startTime"] = int(cursor)
        if end_ms is not None:
            params["endTime"] = int(end_ms)
        batch = public_get("/fapi/v1/klines", params)
        if not batch:
            break
        out.extend(batch)
        last_open = int(batch[-1][0])
        if len(batch) < limit:
            break
        nxt = last_open + 1
        if end_ms is not None and nxt >= end_ms:
            break
        if cursor is not None and nxt <= cursor:
            break
        cursor = nxt
        if start_ms is None:
            break  # without a start, a single page of most-recent is enough
    # unique by open time
    seen = {}
    for row in out:
        seen[int(row[0])] = row
    return [seen[k] for k in sorted(seen)]


def fetch_funding(symbol: str, start_ms: int | None = None, end_ms: int | None = None) -> list[dict]:
    out: list[dict] = []
    cursor = start_ms
    while True:
        params: dict = {"symbol": symbol, "limit": 1000}
        if cursor is not None:
            params["startTime"] = int(cursor)
        if end_ms is not None:
            params["endTime"] = int(end_ms)
        batch = public_get("/fapi/v1/fundingRate", params)
        if not batch:
            break
        out.extend(batch)
        last = int(batch[-1]["fundingTime"])
        if len(batch) < 1000:
            break
        nxt = last + 1
        if end_ms is not None and nxt >= end_ms:
            break
        if cursor is not None and nxt <= cursor:
            break
        cursor = nxt
        if start_ms is None:
            break
    seen = {}
    for row in out:
        seen[int(row["fundingTime"])] = row
    return [seen[k] for k in sorted(seen)]
