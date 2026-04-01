"""
database/db_manager.py
----------------------
Async SQLite logging layer using aiosqlite.

Tables:
  trade_logs  — one row per evaluate_trade_signal() call (signal evaluation audit trail)
  orders      — one row per order submitted to Upstox (execution audit trail)

Design:
  - Single shared aiosqlite connection per DBManager instance.
  - All writes are fire-and-forget via asyncio.create_task() from the caller,
    so DB I/O never blocks the trading loop.
  - JSON fields (ai_context) stored as TEXT; query with json_extract() in SQLite.
  - DBManager.init() must be awaited once before any log calls.

Usage:
    db = DBManager()
    await db.init()
    await db.log_signal(signal_row)
    await db.log_order(order_row)
    await db.close()
"""

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Optional

import aiosqlite

from config.settings import DB_PATH

logger = logging.getLogger(__name__)

# ── SQL Schemas ───────────────────────────────────────────────────────────────

_CREATE_TRADE_LOGS = """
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
    ai_context      TEXT,           -- full SentimentResult JSON
    trap_prob       INTEGER,
    ai_stance       TEXT,
    final_action    TEXT    NOT NULL,  -- BUY | SELL | PASS
    stop_loss       REAL,
    target          REAL,
    quantity        INTEGER,
    reason          TEXT,
    is_paper_trade  INTEGER NOT NULL DEFAULT 0,  -- 1 = paper, 0 = live
    paper_entry_price REAL,          -- slippage-adjusted fill price
    paper_exit_price  REAL,          -- slippage-adjusted exit price
    paper_gross_pnl   REAL,
    paper_costs       REAL,          -- total Indian taxes + brokerage
    paper_net_pnl     REAL,
    paper_cost_detail TEXT           -- JSON breakdown of costs
);
"""

_CREATE_ORDERS = """
CREATE TABLE IF NOT EXISTS orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT    NOT NULL,
    instrument_key  TEXT    NOT NULL,
    side            TEXT    NOT NULL,   -- BUY | SELL
    quantity        INTEGER NOT NULL,
    order_type      TEXT    NOT NULL,   -- MARKET | LIMIT
    price           REAL,               -- limit price (NULL for market)
    upstox_order_id TEXT,
    status          TEXT,               -- PLACED | REJECTED | MOCK
    error_msg       TEXT
);
"""

_INSERT_TRADE_LOG = """
INSERT INTO trade_logs
    (timestamp, instrument_key, close, vwap, rsi_14, atr_14, buy_pressure,
     obi, poc_price, ai_context, trap_prob, ai_stance, final_action,
     stop_loss, target, quantity, reason,
     is_paper_trade, paper_entry_price, paper_exit_price,
     paper_gross_pnl, paper_costs, paper_net_pnl, paper_cost_detail)
VALUES
    (:timestamp, :instrument_key, :close, :vwap, :rsi_14, :atr_14, :buy_pressure,
     :obi, :poc_price, :ai_context, :trap_prob, :ai_stance, :final_action,
     :stop_loss, :target, :quantity, :reason,
     :is_paper_trade, :paper_entry_price, :paper_exit_price,
     :paper_gross_pnl, :paper_costs, :paper_net_pnl, :paper_cost_detail);
"""

_INSERT_ORDER = """
INSERT INTO orders
    (timestamp, instrument_key, side, quantity, order_type, price,
     upstox_order_id, status, error_msg)
VALUES
    (:timestamp, :instrument_key, :side, :quantity, :order_type, :price,
     :upstox_order_id, :status, :error_msg);
"""


# ── DB Manager ────────────────────────────────────────────────────────────────

class DBManager:
    """
    Async SQLite manager. One instance shared across the entire engine.

    All public methods are coroutines and safe to await from any async context.
    """

    def __init__(self, db_path: str = DB_PATH):
        self._db_path = db_path
        self._conn: Optional[aiosqlite.Connection] = None

    async def init(self):
        """Open connection and create tables. Must be called once at startup."""
        self._conn = await aiosqlite.connect(self._db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")   # concurrent reads
        await self._conn.execute(_CREATE_TRADE_LOGS)
        await self._conn.execute(_CREATE_ORDERS)
        await self._migrate_schema()
        await self._conn.commit()
        logger.info("DBManager initialised: %s", self._db_path)

    async def _migrate_schema(self):
        """Idempotent migration: add paper trading columns to existing DBs."""
        new_cols = [
            ("is_paper_trade",    "INTEGER NOT NULL DEFAULT 0"),
            ("paper_entry_price", "REAL"),
            ("paper_exit_price",  "REAL"),
            ("paper_gross_pnl",   "REAL"),
            ("paper_costs",       "REAL"),
            ("paper_net_pnl",     "REAL"),
            ("paper_cost_detail", "TEXT"),
        ]
        async with self._conn.execute("PRAGMA table_info(trade_logs)") as cur:
            existing = {row[1] async for row in cur}
        for col, typedef in new_cols:
            if col not in existing:
                await self._conn.execute(
                    f"ALTER TABLE trade_logs ADD COLUMN {col} {typedef}"
                )
                logger.info("DB migration: added column trade_logs.%s", col)

    async def close(self):
        if self._conn:
            await self._conn.close()
            self._conn = None

    # ── Write API ─────────────────────────────────────────────────────────────

    async def log_signal(
        self,
        technicals: dict,
        ai_context: dict,
        final_action: str,
        stop_loss: Optional[float] = None,
        target: Optional[float] = None,
        quantity: Optional[int] = None,
        reason: str = "",
        is_paper_trade: bool = False,
        paper_trade_result: Optional[dict] = None,
    ):
        """
        Insert one row into trade_logs.

        Args:
            technicals:         Feature dict from FeatureEngine.get_latest().
            ai_context:         SentimentResult dict from GameTheoryEngine.
            final_action:       "BUY" | "SELL" | "PASS"
            stop_loss:          Calculated stop-loss price (None if PASS).
            target:             Calculated target price (None if PASS).
            quantity:           Shares to trade (None if PASS).
            reason:             Human-readable reason string for the decision.
            is_paper_trade:     True when running in paper trading mode.
            paper_trade_result: Dict from TradeResult (entry/exit/costs/pnl).
        """
        if not self._conn:
            logger.error("DBManager not initialised — skipping log_signal")
            return

        ptr = paper_trade_result or {}

        # Handle both v1 dict (recommended_stance, is_trap_probability) and
        # v2 MarketRegime dict (regime, trap_bias, confidence)
        trap_prob = ai_context.get("is_trap_probability") or ai_context.get("trap_bias")
        ai_stance = ai_context.get("recommended_stance") or ai_context.get("regime")

        row = {
            "timestamp":          _now_iso(),
            "instrument_key":     technicals.get("instrument_key", ""),
            "close":              technicals.get("close", 0.0),
            "vwap":               technicals.get("vwap"),
            "rsi_14":             technicals.get("rsi_14"),
            "atr_14":             technicals.get("atr_14"),
            "buy_pressure":       technicals.get("buy_pressure"),
            "obi":                technicals.get("obi"),
            "poc_price":          technicals.get("poc_price"),
            "ai_context":         json.dumps(ai_context) if isinstance(ai_context, dict) else str(ai_context),
            "trap_prob":          trap_prob,
            "ai_stance":          ai_stance,
            "final_action":       final_action,
            "stop_loss":          stop_loss,
            "target":             target,
            "quantity":           quantity,
            "reason":             reason,
            "is_paper_trade":     1 if is_paper_trade else 0,
            "paper_entry_price":  ptr.get("entry_price"),
            "paper_exit_price":   ptr.get("exit_price"),
            "paper_gross_pnl":    ptr.get("gross_pnl"),
            "paper_costs":        ptr.get("total_costs"),
            "paper_net_pnl":      ptr.get("net_pnl"),
            "paper_cost_detail":  json.dumps(ptr.get("cost_breakdown")) if ptr.get("cost_breakdown") else None,
        }
        try:
            await self._conn.execute(_INSERT_TRADE_LOG, row)
            await self._conn.commit()
        except Exception as exc:
            logger.error("DB log_signal failed: %s", exc)

    async def log_order(
        self,
        instrument_key: str,
        side: str,
        quantity: int,
        order_type: str,
        price: Optional[float],
        upstox_order_id: Optional[str],
        status: str,
        error_msg: str = "",
    ):
        """Insert one row into orders table."""
        if not self._conn:
            logger.error("DBManager not initialised — skipping log_order")
            return

        row = {
            "timestamp":       _now_iso(),
            "instrument_key":  instrument_key,
            "side":            side,
            "quantity":        quantity,
            "order_type":      order_type,
            "price":           price,
            "upstox_order_id": upstox_order_id,
            "status":          status,
            "error_msg":       error_msg,
        }
        try:
            await self._conn.execute(_INSERT_ORDER, row)
            await self._conn.commit()
        except Exception as exc:
            logger.error("DB log_order failed: %s", exc)

    # ── Read API (for Flask dashboard) ────────────────────────────────────────

    async def get_recent_signals(self, limit: int = 50) -> list[dict]:
        """Return the most recent trade_logs rows as dicts."""
        if not self._conn:
            return []
        async with self._conn.execute(
            "SELECT * FROM trade_logs ORDER BY id DESC LIMIT ?", (limit,)
        ) as cursor:
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def get_daily_pnl_summary(self, date_str: str) -> dict:
        """
        Returns aggregate stats for a given date (YYYY-MM-DD).
        Used by RiskManager to check daily loss threshold.
        """
        if not self._conn:
            return {}
        async with self._conn.execute(
            """SELECT final_action, COUNT(*) as cnt
               FROM trade_logs
               WHERE timestamp LIKE ? AND final_action != 'PASS'
               GROUP BY final_action""",
            (f"{date_str}%",),
        ) as cursor:
            rows = await cursor.fetchall()
            return {r["final_action"]: r["cnt"] for r in rows}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
