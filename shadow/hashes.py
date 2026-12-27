"""Hash and freeze-parameter verification. Never mutates params."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def strategy_code_sha256(root: Path | None = None) -> str:
    root = root or ROOT
    files = sorted((root / "shadow").glob("*.py"))
    h = hashlib.sha256()
    for p in files:
        h.update(p.name.encode())
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\n")
    return h.hexdigest()


def load_params(root: Path | None = None) -> dict:
    root = root or ROOT
    return json.loads((root / "config" / "params.json").read_text())


def verify_freeze_and_params(root: Path | None = None) -> dict:
    root = root or ROOT
    params = load_params(root)
    freeze_path = root / params["freeze_file"]
    if not freeze_path.exists():
        raise RuntimeError(f"missing freeze file: {freeze_path}")
    file_sha = sha256_file(freeze_path)
    if file_sha != params["expected_freeze_file_sha256"]:
        raise RuntimeError(
            f"freeze file SHA256 mismatch: got {file_sha} expected {params['expected_freeze_file_sha256']}"
        )
    freeze = json.loads(freeze_path.read_text())
    if freeze.get("content_sha256") != params["expected_freeze_content_sha256"]:
        raise RuntimeError("freeze content_sha256 field does not match expected")
    keys = list(params["allowed_freeze_keys"])
    selected = {s["spec"] for s in freeze.get("selected", []) if s.get("status") == "selected"}
    for k in keys:
        if k not in selected and k not in freeze.get("selected_keys", []):
            raise RuntimeError(f"{k} is not a selected key in research3_freeze.json")
        if "4h" not in k:
            raise RuntimeError(f"{k} is not a 4h spec")
    # programmatic param parse from keys (must match JSON)
    h1 = params["strategies"]["H1_lb3_sl2.5_tr3.5_4h"]
    if not (
        h1["hyp"] == "H1_pull_trail"
        and h1["tf"] == "4h"
        and h1["lookback"] == 3
        and float(h1["sl_atr"]) == 2.5
        and float(h1["trail_k"]) == 3.5
        and int(h1["ema_len"]) == 20
    ):
        raise RuntimeError("H1 params do not match frozen key H1_lb3_sl2.5_tr3.5_4h")
    h2 = params["strategies"]["H2_n60_adx25_tr3.5_4h"]
    if not (
        h2["hyp"] == "H2_trend_adx"
        and h2["tf"] == "4h"
        and int(h2["donchian_n"]) == 60
        and float(h2["adx_min"]) == 25.0
        and float(h2["trail_k"]) == 3.5
    ):
        raise RuntimeError("H2 params do not match frozen key H2_n60_adx25_tr3.5_4h")
    extra = set(params["strategies"]) - set(keys)
    if extra:
        raise RuntimeError(f"unexpected strategies in params: {extra}")
    params_sha = sha256_file(root / "config" / "params.json")
    code_sha = strategy_code_sha256(root)
    return {
        "ok": True,
        "freeze_file_sha256": file_sha,
        "freeze_content_sha256": freeze["content_sha256"],
        "params_sha256": params_sha,
        "strategy_code_sha256": code_sha,
        "frozen_at": freeze.get("frozen_at"),
        "keys": keys,
        "symbols": list(params["symbols"]),
    }
