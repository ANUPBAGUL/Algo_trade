"""
weekend_review.py
-----------------
Module 10: Automated Post-Mortem & Self-Correction Engine.

Run every Sunday night to analyse all losing trades from the past 7 days,
feed them back to Gemini, and extract structured lessons.

What it does:
  1. Connects to trade_logs.db via aiosqlite.
  2. Fetches all rows where paper_net_pnl < 0 (past 7 days).
  3. For each losing trade, builds a "hindsight" prompt and calls Gemini.
  4. Saves the AI's self-critique to a new `ai_learning_logs` table.
  5. Writes a human-readable weekly_report.txt to logs/.

Output schema (LearningInsight):
  identified_flaw               : str   — what went wrong in the original logic
  prompt_improvement_suggestion : str   — how to fix the master prompt
  severity_of_mistake           : int   — 1 (minor) to 10 (catastrophic)

Usage:
  python weekend_review.py                    # uses DB_PATH from .env
  python weekend_review.py --seed             # seed fake losing trades then run
  python weekend_review.py --dry-run          # print prompts, skip Gemini calls
  python weekend_review.py --days 14          # look back 14 days instead of 7

Requires:
  GEMINI_API_KEY in .env
  pip install aiosqlite google-generativeai python-dotenv
"""

import argparse
import asyncio
import json
import logging
import os
import sys
from datetime import datetime, timezone, timedelta
from typing import Optional

import aiosqlite

# ── Bootstrap path so we can import config/settings ──────────────────────────
sys.path.insert(0, os.path.dirname(__file__))
from dotenv import load_dotenv
load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
DB_PATH        = os.getenv("DB_PATH", "algo_trading_system/database/trading.db")
REPORT_PATH    = os.path.join("logs", "weekly_report.txt")
REVIEW_DELAY_S = 2.0    # seconds between Gemini calls (rate limit guard)
LOOKBACK_DAYS  = 7

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("weekend_review")

# ── Gemini setup ──────────────────────────────────────────────────────────────
try:
    import google.generativeai as genai
    _GEMINI_AVAILABLE = bool(GEMINI_API_KEY)
    if _GEMINI_AVAILABLE:
        genai.configure(api_key=GEMINI_API_KEY)
except ImportError:
    _GEMINI_AVAILABLE = False
    logger.warning("google-generativeai not installed — Gemini calls will be skipped.")

# ── DB schemas ────────────────────────────────────────────────────────────────

_CREATE_LEARNING_LOGS = """
CREATE TABLE IF NOT EXISTS ai_learning_logs (
    id                            INTEGER PRIMARY KEY AUTOINCREMENT,
    reviewed_at                   TEXT    NOT NULL,
    trade_log_id                  INTEGER,          -- FK to trade_logs.id
    instrument_key                TEXT,
    trade_timestamp               TEXT,
    net_pnl                       REAL,
    original_ai_stance            TEXT,
    original_trap_prob            INTEGER,
    identified_flaw               TEXT    NOT NULL,
    prompt_improvement_suggestion TEXT    NOT NULL,
    severity_of_mistake           INTEGER NOT NULL,
    raw_gemini_response           TEXT              -- full JSON for audit
);
"""

_INSERT_LEARNING_LOG = """
INSERT INTO ai_learning_logs (
    reviewed_at, trade_log_id, instrument_key, trade_timestamp,
    net_pnl, original_ai_stance, original_trap_prob,
    identified_flaw, prompt_improvement_suggestion,
    severity_of_mistake, raw_gemini_response
) VALUES (
    :reviewed_at, :trade_log_id, :instrument_key, :trade_timestamp,
    :net_pnl, :original_ai_stance, :original_trap_prob,
    :identified_flaw, :prompt_improvement_suggestion,
    :severity_of_mistake, :raw_gemini_response
);
"""

# ── Gemini response schema ────────────────────────────────────────────────────

_REVIEW_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "identified_flaw": {
            "type": "string",
        },
        "prompt_improvement_suggestion": {
            "type": "string",
        },
        "severity_of_mistake": {
            "type": "integer",
        },
    },
    "required": [
        "identified_flaw",
        "prompt_improvement_suggestion",
        "severity_of_mistake",
    ],
}

_SYSTEM_PROMPT = """You are a ruthlessly honest quantitative trading post-mortem analyst.
Your job is to identify exactly why an AI trading signal failed in the Indian equity market.
You have access to the original AI prediction, the market technicals at the time, and the
outcome (a losing trade). You must be specific, not generic. Vague answers like "the market
was unpredictable" are unacceptable. Identify the concrete logical flaw.
Respond ONLY with the JSON object. No markdown, no preamble."""


# ── Prompt builder ────────────────────────────────────────────────────────────

def _build_review_prompt(trade: dict) -> str:
    ai_ctx = trade.get("ai_context") or {}
    if isinstance(ai_ctx, str):
        try:
            ai_ctx = json.loads(ai_ctx)
        except json.JSONDecodeError:
            ai_ctx = {}

    symbol    = (trade.get("instrument_key") or "UNKNOWN").replace("NSE_EQ|", "").replace("NSE_FO|", "")
    timestamp = trade.get("timestamp", "unknown time")
    net_pnl   = trade.get("paper_net_pnl") or trade.get("net_pnl") or 0.0
    close     = trade.get("close", 0)
    vwap      = trade.get("vwap", 0)
    rsi       = trade.get("rsi_14", 0)
    atr       = trade.get("atr_14", 0)
    bp        = trade.get("buy_pressure", 0)
    obi       = trade.get("obi", 0)
    action    = trade.get("final_action", "UNKNOWN")
    reason    = trade.get("reason", "")

    original_stance    = ai_ctx.get("recommended_stance", "Unknown")
    original_trap      = ai_ctx.get("is_trap_probability", "Unknown")
    original_conf      = ai_ctx.get("confidence_score", "Unknown")
    original_reasoning = ai_ctx.get("reasoning", "No reasoning recorded.")
    retail_action      = ai_ctx.get("retail_expected_action", "Not recorded.")
    inst_action        = ai_ctx.get("institutional_expected_action", "Not recorded.")
    sentiment          = ai_ctx.get("headline_sentiment", "Unknown")

    price_vs_vwap = "ABOVE" if close > vwap else "BELOW"
    rsi_label     = "OVERBOUGHT" if rsi > 70 else ("OVERSOLD" if rsi < 30 else "NEUTRAL")

    return f"""You previously analyzed this stock setup and generated a trading signal. That signal resulted in a LOSING TRADE.

INSTRUMENT: {symbol}
TRADE TIME: {timestamp}
ACTION TAKEN: {action}
NET PnL: Rs.{net_pnl:.2f} (LOSS)
SIGNAL REASON: {reason}

--- ORIGINAL TECHNICALS AT SIGNAL TIME ---
Price:        Rs.{close:.2f} ({price_vs_vwap} VWAP of Rs.{vwap:.2f})
RSI(14):      {rsi:.1f} [{rsi_label}]
ATR(14):      {atr:.2f}
Buy Pressure: {bp:.2f} (0=all selling, 1=all buying)
OBI:          {obi:.4f}

--- YOUR ORIGINAL AI PREDICTION ---
Headline Sentiment:           {sentiment}
Recommended Stance:           {original_stance}
Trap Probability:             {original_trap}%
Confidence Score:             {original_conf}%
Your Reasoning:               {original_reasoning}
Retail Expected Action:       {retail_action}
Institutional Expected Action:{inst_action}

--- REALITY CHECK ---
Your prediction was WRONG. The trade resulted in a loss.
The market moved AGAINST your expected direction.

--- YOUR TASK ---
Analyze the flaw in your original logic with brutal honesty.
- Did you overweight the news headline and ignore a technical contradiction?
- Did you misread the RSI/VWAP relationship?
- Was the trap probability too low given the actual setup?
- Did you confuse retail panic with institutional distribution?
- Was your confidence score unjustifiably high?

Output your self-critique as a JSON object only."""


# ── Gemini caller ─────────────────────────────────────────────────────────────

async def _call_gemini_review(prompt: str, dry_run: bool = False) -> Optional[dict]:
    """
    Call Gemini with the hindsight review prompt.
    Returns parsed LearningInsight dict or None on failure.
    """
    if dry_run:
        logger.info("[DRY RUN] Skipping Gemini call. Prompt preview:\n%s\n", prompt[:300])
        return {
            "identified_flaw":               "[DRY RUN] No Gemini call made.",
            "prompt_improvement_suggestion": "[DRY RUN] No suggestion.",
            "severity_of_mistake":           0,
        }

    if not _GEMINI_AVAILABLE:
        logger.warning("Gemini unavailable — returning stub insight.")
        return {
            "identified_flaw":               "Gemini API not available (no key or package missing).",
            "prompt_improvement_suggestion": "Set GEMINI_API_KEY in .env and install google-generativeai.",
            "severity_of_mistake":           0,
        }

    try:
        model = genai.GenerativeModel(
            model_name="gemini-1.5-flash",
            system_instruction=_SYSTEM_PROMPT,
            generation_config=genai.GenerationConfig(
                response_mime_type="application/json",
                response_schema=_REVIEW_RESPONSE_SCHEMA,
                temperature=0.3,
                max_output_tokens=512,
            ),
        )
        response = await asyncio.to_thread(model.generate_content, prompt)
        raw      = response.text.strip()

        # Strip accidental markdown fences
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]

        data = json.loads(raw)
        data["severity_of_mistake"] = max(1, min(10, int(data.get("severity_of_mistake", 5))))
        return data

    except Exception as exc:
        logger.error("Gemini review call failed: %s", exc)
        return None


# ── DB helpers ────────────────────────────────────────────────────────────────

async def _fetch_losing_trades(conn: aiosqlite.Connection, days: int) -> list[dict]:
    """Fetch all losing paper trades from the past `days` days."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    async with conn.execute(
        """
        SELECT id, timestamp, instrument_key, close, vwap, rsi_14, atr_14,
               buy_pressure, obi, ai_context, trap_prob, ai_stance,
               final_action, reason, paper_net_pnl
        FROM   trade_logs
        WHERE  timestamp >= ?
          AND  paper_net_pnl < 0
          AND  final_action IN ('BUY', 'SELL')
        ORDER  BY paper_net_pnl ASC
        """,
        (cutoff,),
    ) as cur:
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def _save_insight(
    conn: aiosqlite.Connection,
    trade: dict,
    insight: dict,
    raw_response: str,
):
    ai_ctx = trade.get("ai_context") or {}
    if isinstance(ai_ctx, str):
        try:
            ai_ctx = json.loads(ai_ctx)
        except json.JSONDecodeError:
            ai_ctx = {}

    row = {
        "reviewed_at":                   datetime.now(timezone.utc).isoformat(),
        "trade_log_id":                  trade.get("id"),
        "instrument_key":                trade.get("instrument_key"),
        "trade_timestamp":               trade.get("timestamp"),
        "net_pnl":                       trade.get("paper_net_pnl"),
        "original_ai_stance":            ai_ctx.get("recommended_stance"),
        "original_trap_prob":            trade.get("trap_prob"),
        "identified_flaw":               insight.get("identified_flaw", ""),
        "prompt_improvement_suggestion": insight.get("prompt_improvement_suggestion", ""),
        "severity_of_mistake":           insight.get("severity_of_mistake", 5),
        "raw_gemini_response":           raw_response,
    }
    await conn.execute(_INSERT_LEARNING_LOG, row)
    await conn.commit()


# ── Report writer ─────────────────────────────────────────────────────────────

def _write_report(insights: list[dict], report_path: str, days: int):
    """Write a human-readable weekly_report.txt."""
    os.makedirs(os.path.dirname(report_path), exist_ok=True)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    lines = [
        "=" * 70,
        f"  ALGO-GT WEEKLY SELF-CORRECTION REPORT",
        f"  Generated : {now}",
        f"  Period    : Last {days} days",
        f"  Losing trades reviewed: {len(insights)}",
        "=" * 70,
        "",
    ]

    if not insights:
        lines += [
            "  No losing trades found in this period.",
            "  Either the system had a perfect week or paper_net_pnl was not recorded.",
            "",
        ]
    else:
        # Sort by severity descending
        sorted_insights = sorted(insights, key=lambda x: x.get("severity", 0), reverse=True)

        for i, item in enumerate(sorted_insights, 1):
            severity = item.get("severity", 0)
            severity_bar = "#" * severity + "-" * (10 - severity)

            lines += [
                f"  [{i}] {item.get('symbol', 'UNKNOWN')}  |  "
                f"PnL: Rs.{item.get('net_pnl', 0):.2f}  |  "
                f"Action: {item.get('action', '?')}  |  "
                f"Time: {item.get('timestamp', '?')[:19]}",
                "",
                f"  Severity [{severity_bar}] {severity}/10",
                "",
                f"  IDENTIFIED FLAW:",
                f"  {item.get('flaw', 'Not recorded.')}",
                "",
                f"  PROMPT IMPROVEMENT SUGGESTION:",
                f"  {item.get('suggestion', 'Not recorded.')}",
                "",
                f"  Original AI Stance : {item.get('original_stance', '?')}",
                f"  Original Trap Prob : {item.get('trap_prob', '?')}%",
                "-" * 70,
                "",
            ]

        # Summary section
        avg_severity = sum(i.get("severity", 0) for i in insights) / len(insights)
        worst        = max(insights, key=lambda x: x.get("severity", 0))
        lines += [
            "=" * 70,
            "  SUMMARY",
            "=" * 70,
            f"  Total losing trades  : {len(insights)}",
            f"  Average severity     : {avg_severity:.1f}/10",
            f"  Worst trade          : {worst.get('symbol')} "
            f"(severity {worst.get('severity')}/10, PnL Rs.{worst.get('net_pnl', 0):.2f})",
            "",
            "  TOP PROMPT IMPROVEMENTS TO IMPLEMENT:",
        ]
        for i, item in enumerate(sorted_insights[:3], 1):
            lines.append(f"  {i}. {item.get('suggestion', '')[:120]}")
        lines += ["", "=" * 70, ""]

    report_text = "\n".join(lines)
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report_text)

    return report_text


# ── Seed helper (for offline testing) ────────────────────────────────────────

async def _seed_losing_trades(conn: aiosqlite.Connection):
    """Insert 3 fake losing trades using the canonical calculate_real_world_pnl cost function."""
    logger.info("Seeding 3 fake losing trades for testing...")

    sys.path.insert(0, os.path.dirname(__file__))
    from execution.virtual_portfolio import calculate_real_world_pnl

    raw_trades = [
        {
            "timestamp":      (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
            "instrument_key": "NSE_EQ|RELIANCE",
            "close": 2548.75, "vwap": 2480.00, "rsi_14": 74.2, "atr_14": 18.5,
            "buy_pressure": 0.79, "obi": 0.0041, "poc_price": 2460.0,
            "ai_context": json.dumps({
                "headline_sentiment": "Positive",
                "retail_expected_action": "Retail chasing breakout",
                "institutional_expected_action": "Smart money distributing",
                "is_trap_probability": 35, "recommended_stance": "Follow",
                "confidence_score": 72, "reasoning": "Strong momentum with positive news catalyst.",
            }),
            "trap_prob": 35, "ai_stance": "Follow", "final_action": "BUY",
            "stop_loss": 2521.0, "target": 2603.0, "quantity": 8,
            "reason": "Follow momentum BUY: RSI neutral, price ABOVE VWAP",
            "entry": 2548.75, "exit": 2521.00,
        },
        {
            "timestamp":      (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(),
            "instrument_key": "NSE_EQ|INFY",
            "close": 1382.50, "vwap": 1430.00, "rsi_14": 26.8, "atr_14": 12.1,
            "buy_pressure": 0.21, "obi": -0.0055, "poc_price": 1420.0,
            "ai_context": json.dumps({
                "headline_sentiment": "Negative",
                "retail_expected_action": "Panic selling",
                "institutional_expected_action": "Institutions accumulating at oversold levels",
                "is_trap_probability": 22, "recommended_stance": "Fade",
                "confidence_score": 68, "reasoning": "RSI deeply oversold, institutions likely absorbing retail panic.",
            }),
            "trap_prob": 22, "ai_stance": "Fade", "final_action": "BUY",
            "stop_loss": 1364.35, "target": 1418.80, "quantity": 14,
            "reason": "Fade oversold: RSI=26.8<32, price BELOW VWAP",
            "entry": 1382.50, "exit": 1364.35,
        },
        {
            "timestamp":      (datetime.now(timezone.utc) - timedelta(days=3)).isoformat(),
            "instrument_key": "NSE_EQ|HDFCBANK",
            "close": 1621.30, "vwap": 1635.00, "rsi_14": 48.1, "atr_14": 8.2,
            "buy_pressure": 0.38, "obi": -0.0031, "poc_price": 1630.0,
            "ai_context": json.dumps({
                "headline_sentiment": "Negative",
                "retail_expected_action": "Retail selling on negative news",
                "institutional_expected_action": "Smart money shorting into bounce",
                "is_trap_probability": 28, "recommended_stance": "Follow",
                "confidence_score": 61, "reasoning": "Bearish momentum with price below VWAP.",
            }),
            "trap_prob": 28, "ai_stance": "Follow", "final_action": "SELL",
            "stop_loss": 1633.6, "target": 1596.7, "quantity": 12,
            "reason": "Follow momentum SELL: price BELOW VWAP, buy_pressure=0.38",
            "entry": 1621.30, "exit": 1633.60,
        },
    ]

    for t in raw_trades:
        action = t["final_action"]
        qty    = t["quantity"]
        entry  = t.pop("entry")
        exit_p = t.pop("exit")

        # Use canonical cost function — same as VirtualPortfolio.close_position()
        if action == "BUY":
            cost = calculate_real_world_pnl(entry, exit_p, qty)
        else:
            cost = calculate_real_world_pnl(exit_p, entry, qty)

        gross = (exit_p - entry) * qty if action == "BUY" else (entry - exit_p) * qty

        await conn.execute(
            """
            INSERT INTO trade_logs (
                timestamp, instrument_key, close, vwap, rsi_14, atr_14,
                buy_pressure, obi, poc_price, ai_context, trap_prob, ai_stance,
                final_action, stop_loss, target, quantity, reason,
                is_paper_trade, paper_entry_price, paper_exit_price,
                paper_gross_pnl, paper_costs, paper_net_pnl, paper_cost_detail
            ) VALUES (
                :timestamp, :instrument_key, :close, :vwap, :rsi_14, :atr_14,
                :buy_pressure, :obi, :poc_price, :ai_context, :trap_prob, :ai_stance,
                :final_action, :stop_loss, :target, :quantity, :reason,
                1, :entry, :exit_p, :gross, :fees, :net_pnl, :cost_detail
            )
            """,
            {
                **t,
                "entry":       entry,
                "exit_p":      exit_p,
                "gross":       round(gross, 4),
                "fees":        cost["fees"],
                "net_pnl":     cost["net_pnl"],
                "cost_detail": json.dumps(cost["cost_breakdown"]),
            },
        )
    await conn.commit()
    logger.info("Seeded %d losing trades.", len(raw_trades))


# ── Main review loop ──────────────────────────────────────────────────────────

async def run_weekend_review(
    db_path:  str  = DB_PATH,
    days:     int  = LOOKBACK_DAYS,
    dry_run:  bool = False,
    seed:     bool = False,
):
    """
    Main entry point for the weekend review.

    Args:
        db_path:  Path to trade_logs.db.
        days:     How many days back to look for losing trades.
        dry_run:  If True, skip actual Gemini API calls.
        seed:     If True, insert fake losing trades before running.
    """
    logger.info("Starting weekend review (lookback=%d days, dry_run=%s)", days, dry_run)
    os.makedirs(os.path.dirname(db_path), exist_ok=True)

    async with aiosqlite.connect(db_path) as conn:
        conn.row_factory = aiosqlite.Row

        # Ensure tables exist + migrate schema (idempotent)
        await conn.execute("PRAGMA journal_mode=WAL;")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS trade_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT, instrument_key TEXT, close REAL,
                vwap REAL, rsi_14 REAL, atr_14 REAL, buy_pressure REAL,
                obi REAL, poc_price REAL, ai_context TEXT, trap_prob INTEGER,
                ai_stance TEXT, final_action TEXT, stop_loss REAL, target REAL,
                quantity INTEGER, reason TEXT, is_paper_trade INTEGER DEFAULT 0,
                paper_entry_price REAL, paper_exit_price REAL,
                paper_gross_pnl REAL, paper_costs REAL, paper_net_pnl REAL,
                paper_cost_detail TEXT
            )
        """)
        await conn.execute(_CREATE_LEARNING_LOGS)
        # Migrate existing DBs that predate paper trading columns
        paper_cols = [
            ("is_paper_trade",    "INTEGER NOT NULL DEFAULT 0"),
            ("paper_entry_price", "REAL"),
            ("paper_exit_price",  "REAL"),
            ("paper_gross_pnl",   "REAL"),
            ("paper_costs",       "REAL"),
            ("paper_net_pnl",     "REAL"),
            ("paper_cost_detail", "TEXT"),
        ]
        async with conn.execute("PRAGMA table_info(trade_logs)") as cur:
            existing_cols = {row[1] async for row in cur}
        for col, typedef in paper_cols:
            if col not in existing_cols:
                await conn.execute(f"ALTER TABLE trade_logs ADD COLUMN {col} {typedef}")
        await conn.commit()

        if seed:
            await _seed_losing_trades(conn)

        # Fetch losing trades
        losing_trades = await _fetch_losing_trades(conn, days)
        logger.info("Found %d losing trades in the past %d days.", len(losing_trades), days)

        if not losing_trades:
            logger.info("No losing trades found. Writing empty report.")
            report = _write_report([], REPORT_PATH, days)
            print(report)
            return

        # Process each trade
        all_insights = []
        for idx, trade in enumerate(losing_trades, 1):
            symbol = (trade.get("instrument_key") or "").replace("NSE_EQ|", "")
            net_pnl = trade.get("paper_net_pnl") or 0.0
            logger.info(
                "[%d/%d] Reviewing %s | PnL: Rs.%.2f",
                idx, len(losing_trades), symbol, net_pnl,
            )

            prompt  = _build_review_prompt(trade)
            insight = await _call_gemini_review(prompt, dry_run=dry_run)

            if insight is None:
                logger.warning("No insight returned for trade %s — skipping.", trade.get("id"))
                continue

            raw_response = json.dumps(insight)
            await _save_insight(conn, trade, insight, raw_response)

            all_insights.append({
                "symbol":           symbol,
                "timestamp":        trade.get("timestamp"),
                "net_pnl":          net_pnl,
                "action":           trade.get("final_action"),
                "original_stance":  trade.get("ai_stance"),
                "trap_prob":        trade.get("trap_prob"),
                "flaw":             insight.get("identified_flaw"),
                "suggestion":       insight.get("prompt_improvement_suggestion"),
                "severity":         insight.get("severity_of_mistake", 5),
            })

            logger.info(
                "  Flaw     : %s",
                insight.get("identified_flaw", "")[:100],
            )
            logger.info(
                "  Severity : %d/10",
                insight.get("severity_of_mistake", 0),
            )

            # Rate limit guard between calls
            if idx < len(losing_trades):
                await asyncio.sleep(REVIEW_DELAY_S)

        # Write report
        report = _write_report(all_insights, REPORT_PATH, days)
        print("\n" + report)
        logger.info("Report written to %s", REPORT_PATH)
        logger.info("Insights saved to ai_learning_logs table.")


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AlgoGT Weekend Self-Correction Engine")
    parser.add_argument("--seed",    action="store_true", help="Seed fake losing trades before running")
    parser.add_argument("--dry-run", action="store_true", help="Skip Gemini API calls (print prompts only)")
    parser.add_argument("--days",    type=int, default=LOOKBACK_DAYS, help="Lookback window in days (default: 7)")
    parser.add_argument("--db",      type=str, default=DB_PATH, help="Path to trade_logs.db")
    args = parser.parse_args()

    asyncio.run(run_weekend_review(
        db_path=args.db,
        days=args.days,
        dry_run=args.dry_run,
        seed=args.seed,
    ))
