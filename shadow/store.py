"""SQLite store for shadow monitor. History is never deleted."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS manifest (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  json TEXT NOT NULL,
  created_at_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS bars (
  symbol TEXT NOT NULL,
  tf TEXT NOT NULL,
  open_time INTEGER NOT NULL,
  open REAL, high REAL, low REAL, close REAL, volume REAL,
  close_time INTEGER,
  valid INTEGER NOT NULL DEFAULT 1,
  invalid_reason TEXT,
  PRIMARY KEY (symbol, tf, open_time)
);
CREATE TABLE IF NOT EXISTS funding (
  symbol TEXT NOT NULL,
  funding_time INTEGER NOT NULL,
  rate REAL NOT NULL,
  PRIMARY KEY (symbol, funding_time)
);
CREATE TABLE IF NOT EXISTS signals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts_ms INTEGER NOT NULL,
  ts_istanbul TEXT NOT NULL,
  ts_utc TEXT NOT NULL,
  strategy TEXT NOT NULL,
  symbol TEXT NOT NULL,
  side TEXT,
  signal_bar_open_ms INTEGER,
  status TEXT NOT NULL,
  reason TEXT,
  extra TEXT
);
CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  strategy TEXT NOT NULL,
  symbol TEXT NOT NULL,
  side TEXT NOT NULL,
  signal_ms INTEGER,
  entry_ms INTEGER,
  exit_ms INTEGER,
  entry_raw REAL,
  entry_fill REAL,
  exit_raw REAL,
  exit_fill REAL,
  sl_init REAL,
  sl_last REAL,
  trail_dist REAL,
  sl_dist REAL,
  qty REAL,
  notional REAL,
  cap_bound INTEGER,
  fee_entry REAL,
  fee_exit REAL,
  slippage_usdt REAL,
  funding REAL,
  pnl REAL,
  r_multiple REAL,
  reason TEXT,
  status TEXT NOT NULL,
  extreme REAL,
  last_1m_ms INTEGER
);
CREATE TABLE IF NOT EXISTS equity (
  ts_ms INTEGER NOT NULL,
  strategy TEXT NOT NULL,
  symbol TEXT NOT NULL,
  equity REAL NOT NULL,
  peak REAL NOT NULL,
  dd_pct REAL NOT NULL,
  PRIMARY KEY (ts_ms, strategy, symbol)
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts_ms INTEGER NOT NULL,
  level TEXT NOT NULL,
  kind TEXT NOT NULL,
  strategy TEXT,
  symbol TEXT,
  message TEXT NOT NULL,
  extra TEXT
);
CREATE TABLE IF NOT EXISTS gaps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts_ms INTEGER NOT NULL,
  symbol TEXT,
  tf TEXT,
  from_ms INTEGER,
  to_ms INTEGER,
  reason TEXT,
  marked_invalid INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS books (
  strategy TEXT NOT NULL,
  symbol TEXT NOT NULL,
  equity REAL NOT NULL,
  peak REAL NOT NULL,
  max_dd_pct REAL NOT NULL,
  status TEXT NOT NULL,
  risk_json TEXT,
  PRIMARY KEY (strategy, symbol)
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def set_meta(conn, key, value) -> None:
    conn.execute(
        "INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)),
    )


def get_meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    return row["value"]


def log_event(conn, ts_ms, level, kind, message, strategy=None, symbol=None, extra=None):
    conn.execute(
        "INSERT INTO events(ts_ms,level,kind,strategy,symbol,message,extra) VALUES(?,?,?,?,?,?,?)",
        (ts_ms, level, kind, strategy, symbol, message, json.dumps(extra) if extra is not None else None),
    )
