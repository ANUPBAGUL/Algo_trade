"""
dashboard/seed_db.py
--------------------
Inserts 5 realistic fake trade_log rows into the SQLite database so you can
test the Flask dashboard immediately without running the live trading engine.

Usage:
    python dashboard/seed_db.py
    python dashboard/app.py
    # open http://127.0.0.1:5050
"""

import json
import os
import sqlite3
import sys
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from config.settings import DB_PATH

# ── Ensure DB directory exists ────────────────────────────────────────────────
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

# ── Table creation (idempotent) ───────────────────────────────────────────────
_DDL = """
CREATE TABLE IF NOT EXISTS trade_logs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT    NOT NULL,
    instrument_key  TEXT    NOT NULL,
    close           REAL    NOT NULL,
    vwap            REAL,
    rsi_14          REAL,
    atr_14          REAL,
    buy_pressure    REAL,
    obi             REAL,
    poc_price       REAL,
    ai_context      TEXT,
    trap_prob       INTEGER,
    ai_stance       TEXT,
    final_action    TEXT    NOT NULL,
    stop_loss       REAL,
    target          REAL,
    quantity        INTEGER,
    reason          TEXT
);
CREATE TABLE IF NOT EXISTS orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT    NOT NULL,
    instrument_key  TEXT    NOT NULL,
    side            TEXT    NOT NULL,
    quantity        INTEGER NOT NULL,
    order_type      TEXT    NOT NULL,
    price           REAL,
    upstox_order_id TEXT,
    status          TEXT,
    error_msg       TEXT
);
"""

# ── Seed rows ─────────────────────────────────────────────────────────────────
now = datetime.now(timezone.utc)

ROWS = [
    {
        "timestamp":      (now - timedelta(minutes=10)).isoformat(),
        "instrument_key": "NSE_EQ|RELIANCE",
        "close":          2548.75,
        "vwap":           2480.00,
        "rsi_14":         74.2,
        "atr_14":         18.5,
        "buy_pressure":   0.79,
        "obi":            0.0041,
        "poc_price":      2460.0,
        "ai_context": json.dumps({
            "headline_sentiment":           "Positive",
            "retail_expected_action":       "Retail chasing breakout aggressively, FOMO buying",
            "institutional_expected_action":"Smart money distributing into retail buying at resistance",
            "is_trap_probability":          82,
            "recommended_stance":           "Fade",
            "confidence_score":             78,
            "reasoning":                    "Classic bull trap: RSI overbought, price extended above VWAP, high retail FOMO on positive headline.",
        }),
        "trap_prob":    82,
        "ai_stance":    "Fade",
        "final_action": "PASS",
        "stop_loss":    None,
        "target":       None,
        "quantity":     None,
        "reason":       "Trap veto: is_trap_probability=82 > 70",
    },
    {
        "timestamp":      (now - timedelta(minutes=8)).isoformat(),
        "instrument_key": "NSE_EQ|INFY",
        "close":          1382.50,
        "vwap":           1430.00,
        "rsi_14":         26.8,
        "atr_14":         12.1,
        "buy_pressure":   0.21,
        "obi":           -0.0055,
        "poc_price":      1420.0,
        "ai_context": json.dumps({
            "headline_sentiment":           "Negative",
            "retail_expected_action":       "Panic selling, stop-losses being triggered",
            "institutional_expected_action":"Institutions quietly accumulating at oversold levels",
            "is_trap_probability":          18,
            "recommended_stance":           "Fade",
            "confidence_score":             71,
            "reasoning":                    "Bear trap setup: RSI deeply oversold, price below VWAP, institutions likely absorbing retail panic.",
        }),
        "trap_prob":    18,
        "ai_stance":    "Fade",
        "final_action": "BUY",
        "stop_loss":    1364.35,
        "target":       1418.80,
        "quantity":     14,
        "reason":       "Fade oversold: RSI=26.8<32, price BELOW VWAP, buy_pressure=0.21, trap=18",
    },
    {
        "timestamp":      (now - timedelta(minutes=6)).isoformat(),
        "instrument_key": "NSE_EQ|TCS",
        "close":          3512.00,
        "vwap":           3490.00,
        "rsi_14":         55.3,
        "atr_14":         9.8,
        "buy_pressure":   0.63,
        "obi":            0.0022,
        "poc_price":      3480.0,
        "ai_context": json.dumps({
            "headline_sentiment":           "Positive",
            "retail_expected_action":       "Momentum buyers entering on breakout confirmation",
            "institutional_expected_action":"Institutions accumulating on pullbacks, trend intact",
            "is_trap_probability":          14,
            "recommended_stance":           "Follow",
            "confidence_score":             68,
            "reasoning":                    "Clean momentum setup: RSI neutral, price above VWAP, institutional accumulation confirmed by OBI.",
        }),
        "trap_prob":    14,
        "ai_stance":    "Follow",
        "final_action": "BUY",
        "stop_loss":    3497.30,
        "target":       3541.40,
        "quantity":     5,
        "reason":       "Follow momentum BUY: RSI=55.3 in [45.0,65.0], price ABOVE VWAP, buy_pressure=0.63",
    },
    {
        "timestamp":      (now - timedelta(minutes=4)).isoformat(),
        "instrument_key": "NSE_EQ|HDFCBANK",
        "close":          1621.30,
        "vwap":           1635.00,
        "rsi_14":         48.1,
        "atr_14":         8.2,
        "buy_pressure":   0.51,
        "obi":           -0.0008,
        "poc_price":      1630.0,
        "ai_context": json.dumps({
            "headline_sentiment":           "Neutral",
            "retail_expected_action":       "Mixed signals, retail undecided",
            "institutional_expected_action":"Institutions waiting for clearer direction",
            "is_trap_probability":          35,
            "recommended_stance":           "Wait",
            "confidence_score":             38,
            "reasoning":                    "Ambiguous setup: RSI neutral, price near VWAP, no clear institutional bias.",
        }),
        "trap_prob":    35,
        "ai_stance":    "Wait",
        "final_action": "PASS",
        "stop_loss":    None,
        "target":       None,
        "quantity":     None,
        "reason":       "AI stance=Wait (confidence=38)",
    },
    {
        "timestamp":      (now - timedelta(minutes=2)).isoformat(),
        "instrument_key": "NSE_EQ|WIPRO",
        "close":          478.90,
        "vwap":           492.00,
        "rsi_14":         38.5,
        "atr_14":         4.1,
        "buy_pressure":   0.38,
        "obi":           -0.0031,
        "poc_price":      488.0,
        "ai_context": json.dumps({
            "headline_sentiment":           "Negative",
            "retail_expected_action":       "Retail selling on negative news, momentum shorts entering",
            "institutional_expected_action":"Smart money shorting into dead-cat bounce attempts",
            "is_trap_probability":          22,
            "recommended_stance":           "Follow",
            "confidence_score":             62,
            "reasoning":                    "Bearish momentum: price below VWAP, sell pressure dominant, institutions aligned with downtrend.",
        }),
        "trap_prob":    22,
        "ai_stance":    "Follow",
        "final_action": "SELL",
        "stop_loss":    485.05,
        "target":       466.60,
        "quantity":     41,
        "reason":       "Follow momentum SELL: RSI=38.5 in [45.0,65.0]... wait — RSI below range, no clean setup",
    },
]

# ── Insert ────────────────────────────────────────────────────────────────────
def seed():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(_DDL)

    inserted = 0
    for row in ROWS:
        conn.execute("""
            INSERT INTO trade_logs
                (timestamp, instrument_key, close, vwap, rsi_14, atr_14,
                 buy_pressure, obi, poc_price, ai_context, trap_prob, ai_stance,
                 final_action, stop_loss, target, quantity, reason)
            VALUES
                (:timestamp, :instrument_key, :close, :vwap, :rsi_14, :atr_14,
                 :buy_pressure, :obi, :poc_price, :ai_context, :trap_prob, :ai_stance,
                 :final_action, :stop_loss, :target, :quantity, :reason)
        """, row)
        inserted += 1

    conn.commit()
    conn.close()
    print(f"Seeded {inserted} rows into {DB_PATH}")
    print("Now run:  python dashboard/app.py")
    print("Open:     http://127.0.0.1:5050")


if __name__ == "__main__":
    seed()
