"""
verify_system.py
----------------
Quantitative Auditor — Diagnostic Health Check Script.

Runs 4 automated audit suites against the local trade_logs.db and the
live codebase to verify the system is ready for live capital deployment.

Suites:
  1. Financial Math Audit     — re-derive net_pnl from raw prices, assert match
  2. AI Health & Hallucination — stance distribution, fallback rate
  3. Latency & State Audit    — average cycle time, bottleneck detection
  4. Data Integrity (Polars)  — corrupted tick injection, crash-safety check

Output: colour-coded terminal report (ANSI — no external dependencies).

Usage:
  python verify_system.py                  # audit live DB
  python verify_system.py --seed           # seed synthetic data then audit
  python verify_system.py --db path/to.db  # custom DB path
"""

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone, timedelta
from typing import Optional

import aiosqlite

sys.path.insert(0, os.path.dirname(__file__))
from dotenv import load_dotenv
load_dotenv()

DB_PATH = os.getenv("DB_PATH", "algo_trading_system/database/trading.db")

# Suppress noisy library logs during audit
logging.disable(logging.CRITICAL)

# ── ANSI colour helpers ───────────────────────────────────────────────────────

_RESET  = "\033[0m"
_BOLD   = "\033[1m"
_GREEN  = "\033[92m"
_YELLOW = "\033[93m"
_RED    = "\033[91m"
_CYAN   = "\033[96m"
_WHITE  = "\033[97m"
_DIM    = "\033[2m"

def _pass(msg):  return f"{_GREEN}{_BOLD}[PASS]{_RESET} {msg}"
def _fail(msg):  return f"{_RED}{_BOLD}[FAIL]{_RESET} {msg}"
def _warn(msg):  return f"{_YELLOW}{_BOLD}[WARN]{_RESET} {msg}"
def _info(msg):  return f"{_CYAN}[INFO]{_RESET} {msg}"
def _head(msg):  return f"\n{_BOLD}{_WHITE}{msg}{_RESET}"
def _dim(msg):   return f"{_DIM}{msg}{_RESET}"


# ── Result collector ──────────────────────────────────────────────────────────

class AuditReport:
    def __init__(self):
        self.lines:   list[str] = []
        self.passed:  int = 0
        self.failed:  int = 0
        self.warned:  int = 0

    def add(self, line: str, status: str = "info"):
        self.lines.append(line)
        if status == "pass":  self.passed += 1
        elif status == "fail": self.failed += 1
        elif status == "warn": self.warned += 1

    def print(self):
        for line in self.lines:
            print(line)


report = AuditReport()


# ── Suite 1: Financial Math Audit ─────────────────────────────────────────────

async def audit_financial_math(conn: aiosqlite.Connection):
    report.add(_head("SUITE 1 — Financial Math Audit"))
    report.add(_dim("  Re-deriving net_pnl from raw prices for last 20 completed trades..."))

    from execution.virtual_portfolio import calculate_real_world_pnl

    async with conn.execute("""
        SELECT id, instrument_key, paper_entry_price, paper_exit_price,
               quantity, paper_net_pnl, final_action
        FROM   trade_logs
        WHERE  paper_entry_price IS NOT NULL
          AND  paper_exit_price  IS NOT NULL
          AND  quantity          IS NOT NULL
          AND  paper_net_pnl     IS NOT NULL
          AND  final_action IN ('BUY', 'SELL')
        ORDER  BY id DESC
        LIMIT  20
    """) as cur:
        rows = [dict(r) for r in await cur.fetchall()]

    if not rows:
        report.add(_warn("  No completed paper trades found — skipping math audit."), "warn")
        report.add(_dim("  Run with --seed to populate synthetic trades."))
        return

    errors   = []
    checked  = 0

    for row in rows:
        entry    = float(row["paper_entry_price"])
        exit_p   = float(row["paper_exit_price"])
        qty      = int(row["quantity"])
        db_pnl   = float(row["paper_net_pnl"])
        action   = row["final_action"]

        # For BUY trades: entry=buy, exit=sell. For SELL (short): flip.
        if action == "BUY":
            result = calculate_real_world_pnl(entry, exit_p, qty)
        else:
            result = calculate_real_world_pnl(exit_p, entry, qty)

        recalc_pnl = result["net_pnl"]
        delta      = abs(recalc_pnl - db_pnl)
        checked   += 1

        if delta > 0.01:
            errors.append({
                "id":       row["id"],
                "symbol":   row["instrument_key"],
                "db_pnl":   db_pnl,
                "recalc":   recalc_pnl,
                "delta":    delta,
            })

    if errors:
        for e in errors:
            report.add(
                _fail(f"  MATH ERROR trade#{e['id']} {e['symbol']}: "
                      f"DB=Rs.{e['db_pnl']:.4f} recalc=Rs.{e['recalc']:.4f} "
                      f"delta=Rs.{e['delta']:.4f}"),
                "fail",
            )
    else:
        report.add(
            _pass(f"  All {checked} trades: recalculated net_pnl matches DB within Rs.0.01"),
            "pass",
        )
        report.add(_dim(f"  Checked: {checked} trades | Max delta: "
                        f"Rs.{max((abs(calculate_real_world_pnl(float(r['paper_entry_price']), float(r['paper_exit_price']), int(r['quantity']))['net_pnl'] - float(r['paper_net_pnl'])) for r in rows if r['final_action']=='BUY'), default=0.0):.6f}"))


# ── Suite 2: AI Health & Hallucination Check ──────────────────────────────────

async def audit_ai_health(conn: aiosqlite.Connection):
    report.add(_head("SUITE 2 — AI Health & Hallucination Check"))
    report.add(_dim("  Scanning last 100 ai_context entries..."))

    async with conn.execute("""
        SELECT ai_context, trap_prob, ai_stance
        FROM   trade_logs
        WHERE  ai_context IS NOT NULL
        ORDER  BY id DESC
        LIMIT  100
    """) as cur:
        rows = [dict(r) for r in await cur.fetchall()]

    if not rows:
        report.add(_warn("  No AI context entries found — skipping AI audit."), "warn")
        return

    total        = len(rows)
    fallbacks    = 0
    stance_count = {"Fade": 0, "Follow": 0, "Wait": 0, "Unknown": 0}
    parse_errors = 0

    for row in rows:
        raw = row.get("ai_context") or ""
        try:
            ctx = json.loads(raw) if isinstance(raw, str) else raw
        except (json.JSONDecodeError, TypeError):
            parse_errors += 1
            continue

        # Fallback detection: trap_prob=100 AND confidence=0 = SAFE_FALLBACK
        trap = ctx.get("is_trap_probability", 0)
        conf = ctx.get("confidence_score", 100)
        if trap == 100 and conf == 0:
            fallbacks += 1

        stance = ctx.get("recommended_stance", "Unknown")
        if stance in stance_count:
            stance_count[stance] += 1
        else:
            stance_count["Unknown"] += 1

    fallback_pct = fallbacks / total * 100
    wait_pct     = stance_count["Wait"] / total * 100

    # Fallback rate check
    if fallback_pct > 20:
        report.add(
            _fail(f"  HIGH FALLBACK RATE: {fallback_pct:.1f}% of calls returned SAFE_FALLBACK "
                  f"({fallbacks}/{total}) — check GEMINI_API_KEY and network."),
            "fail",
        )
    elif fallback_pct > 5:
        report.add(
            _warn(f"  Fallback rate: {fallback_pct:.1f}% ({fallbacks}/{total}) — "
                  f"occasional API timeouts detected."),
            "warn",
        )
    else:
        report.add(
            _pass(f"  Fallback rate: {fallback_pct:.1f}% ({fallbacks}/{total}) — healthy"),
            "pass",
        )

    # Stance distribution
    dist_str = "  |  ".join(
        f"{k}: {v/total*100:.0f}% ({v})" for k, v in stance_count.items() if v > 0
    )
    report.add(_info(f"  Stance distribution: {dist_str}"))

    # Wait dominance check
    if wait_pct >= 99:
        report.add(
            _fail(f"  PROMPT CALIBRATION WARNING: AI outputs 'Wait' {wait_pct:.0f}% of the time — "
                  f"prompt is too conservative or API is returning stubs."),
            "fail",
        )
    elif wait_pct > 70:
        report.add(
            _warn(f"  AI 'Wait' stance is {wait_pct:.0f}% — consider tuning confidence thresholds."),
            "warn",
        )
    else:
        report.add(
            _pass(f"  Stance distribution looks healthy (Wait={wait_pct:.0f}%)"),
            "pass",
        )

    # Parse error check
    if parse_errors > 0:
        report.add(
            _warn(f"  {parse_errors} ai_context rows failed JSON parsing — possible DB corruption."),
            "warn",
        )
    else:
        report.add(_pass(f"  All {total} ai_context rows parsed cleanly"), "pass")


# ── Suite 3: Latency & State Audit ───────────────────────────────────────────

async def audit_latency(conn: aiosqlite.Connection):
    report.add(_head("SUITE 3 — Latency & State Audit"))
    report.add(_dim("  Analysing timestamp deltas between consecutive signal rows..."))

    LATENCY_LIMIT_S = 2.5

    async with conn.execute("""
        SELECT timestamp
        FROM   trade_logs
        ORDER  BY id DESC
        LIMIT  100
    """) as cur:
        rows = [dict(r) for r in await cur.fetchall()]

    if len(rows) < 2:
        report.add(_warn("  Fewer than 2 rows — cannot compute latency. Run --seed first."), "warn")
        return

    # Parse timestamps and compute deltas between consecutive rows
    timestamps = []
    for row in rows:
        ts_str = row.get("timestamp", "")
        try:
            # Handle both +00:00 and Z suffixes
            ts_str = ts_str.replace("Z", "+00:00")
            ts = datetime.fromisoformat(ts_str)
            timestamps.append(ts)
        except (ValueError, AttributeError):
            continue

    if len(timestamps) < 2:
        report.add(_warn("  Could not parse enough timestamps for latency analysis."), "warn")
        return

    # Deltas between consecutive rows (most recent first -> reverse for chronological)
    timestamps.reverse()
    deltas = [
        abs((timestamps[i+1] - timestamps[i]).total_seconds())
        for i in range(len(timestamps) - 1)
        if 0 < abs((timestamps[i+1] - timestamps[i]).total_seconds()) < 300  # ignore gaps > 5min
    ]

    if not deltas:
        report.add(_warn("  No valid inter-row deltas found (all gaps > 5 min or single session)."), "warn")
        return

    avg_delta = sum(deltas) / len(deltas)
    max_delta = max(deltas)
    min_delta = min(deltas)
    p95_delta = sorted(deltas)[int(len(deltas) * 0.95)]

    report.add(_info(
        f"  Rows analysed: {len(deltas)+1} | "
        f"avg={avg_delta:.2f}s | min={min_delta:.2f}s | "
        f"max={max_delta:.2f}s | p95={p95_delta:.2f}s"
    ))

    if avg_delta > LATENCY_LIMIT_S:
        # Distinguish between real latency and seed data (seed uses 60s spacing)
        if avg_delta >= 59.0 and min_delta >= 59.0:
            report.add(
                _warn(f"  Latency check skipped: timestamps appear to be seeded/synthetic "
                      f"(all deltas ~{avg_delta:.0f}s). Run with live data for real latency audit."),
                "warn",
            )
        else:
            report.add(
                _fail(f"  LATENCY BOTTLENECK: avg cycle time {avg_delta:.2f}s > {LATENCY_LIMIT_S}s limit. "
                      f"Check Gemini API response time and DB write speed."),
                "fail",
            )
    elif p95_delta > LATENCY_LIMIT_S * 2:
        report.add(
            _warn(f"  p95 latency {p95_delta:.2f}s is high — occasional slow Gemini calls detected."),
            "warn",
        )
    else:
        report.add(
            _pass(f"  Average cycle time {avg_delta:.2f}s is within {LATENCY_LIMIT_S}s limit"),
            "pass",
        )

    # Check for timestamp ordering anomalies (out-of-order writes)
    out_of_order = sum(1 for i in range(len(timestamps)-1) if timestamps[i+1] < timestamps[i])
    if out_of_order > 0:
        report.add(
            _warn(f"  {out_of_order} out-of-order timestamp(s) detected — possible concurrent write issue."),
            "warn",
        )
    else:
        report.add(_pass("  Timestamp ordering is consistent — no out-of-order writes"), "pass")


# ── Suite 4: Data Integrity (Polars Corruption Check) ────────────────────────

async def audit_data_integrity():
    report.add(_head("SUITE 4 — Data Integrity & Polars Corruption Check"))
    report.add(_dim("  Injecting corrupted ticks into FeatureEngine pipeline..."))

    from features.feature_engine import FeatureEngine
    from datetime import datetime, timezone

    engine       = FeatureEngine()
    warnings_log = []
    loop_crashed = False

    # Patch logger to capture warnings without printing them
    import logging as _logging
    _logging.disable(_logging.NOTSET)
    captured = []

    class _CapHandler(_logging.Handler):
        def emit(self, record):
            captured.append(record.getMessage())

    cap_handler = _CapHandler()
    fe_logger   = _logging.getLogger("features.feature_engine")
    fe_logger.addHandler(cap_handler)
    fe_logger.setLevel(_logging.DEBUG)

    base_ts = datetime(2024, 1, 15, 3, 45, 0, tzinfo=timezone.utc)

    def _make_candle(ts, o, h, l, c, vol=10000):
        return {
            "instrument_key": "NSE_EQ|TEST",
            "interval_min":   1,
            "open_time":      ts,
            "open": o, "high": h, "low": l, "close": c,
            "volume": vol, "obi": 0.001,
        }

    # Seed 5 clean candles first
    for i in range(5):
        ts = base_ts + timedelta(minutes=i)
        engine.ingest(_make_candle(ts, 500.0, 502.0, 499.0, 501.0))

    # ── Corruption test cases ─────────────────────────────────────────────────
    corruption_cases = [
        ("None close price",    _make_candle(base_ts + timedelta(minutes=5), 500.0, 502.0, 499.0, None)),
        ("String close price",  _make_candle(base_ts + timedelta(minutes=6), 500.0, 502.0, 499.0, "bad")),
        ("Negative volume",     _make_candle(base_ts + timedelta(minutes=7), 500.0, 502.0, 499.0, 501.0, vol=-100)),
        ("Zero OHLC",           _make_candle(base_ts + timedelta(minutes=8), 0.0, 0.0, 0.0, 0.0)),
        ("NaN-like string vol", {**_make_candle(base_ts + timedelta(minutes=9), 500.0, 502.0, 499.0, 501.0), "volume": "NaN"}),
    ]

    results = []
    for label, bad_candle in corruption_cases:
        try:
            result = engine.ingest(bad_candle)
            # If it returned empty dict or didn't crash — acceptable
            survived = True
            crashed  = False
        except Exception as exc:
            survived = False
            crashed  = True
            loop_crashed = True

        results.append((label, survived, crashed))

    # Verify clean candles still work after corruption injection
    clean_after = False
    try:
        ts = base_ts + timedelta(minutes=20)
        feat = engine.ingest(_make_candle(ts, 500.0, 502.0, 499.0, 501.0))
        clean_after = bool(feat and feat.get("close") == 501.0)
    except Exception:
        clean_after = False

    fe_logger.removeHandler(cap_handler)
    _logging.disable(_logging.CRITICAL)

    # Report results
    crash_count = sum(1 for _, _, c in results if c)
    if crash_count > 0:
        report.add(
            _fail(f"  {crash_count} corrupted tick(s) CRASHED the engine — asyncio loop would die."),
            "fail",
        )
        for label, survived, crashed in results:
            if crashed:
                report.add(_fail(f"    CRASH on: {label}"), "fail")
    else:
        report.add(
            _pass(f"  All {len(corruption_cases)} corrupted ticks handled without crashing"),
            "pass",
        )
        for label, survived, crashed in results:
            report.add(_dim(f"    Survived: {label} -> result={'empty/skipped' if not survived else 'processed'}"))

    if clean_after:
        report.add(
            _pass("  Engine continues processing clean candles after corruption injection"),
            "pass",
        )
    else:
        report.add(
            _fail("  Engine FAILED to process clean candles after corruption — state corrupted."),
            "fail",
        )

    # Check for negative volume handling
    neg_vol_case = next((r for r in results if "Negative volume" in r[0]), None)
    if neg_vol_case and not neg_vol_case[2]:
        report.add(_pass("  Negative volume tick handled gracefully (no crash)"), "pass")


# ── Seed helper ───────────────────────────────────────────────────────────────

async def _seed_audit_data(conn: aiosqlite.Connection):
    """Insert synthetic trades with known PnL values for math audit."""
    from execution.virtual_portfolio import calculate_real_world_pnl

    print(_info("  Seeding synthetic audit data..."))

    await conn.execute("""
        CREATE TABLE IF NOT EXISTS trade_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT, instrument_key TEXT NOT NULL, close REAL NOT NULL,
            vwap REAL, rsi_14 REAL, atr_14 REAL, buy_pressure REAL,
            obi REAL, poc_price REAL, ai_context TEXT, trap_prob INTEGER,
            ai_stance TEXT, final_action TEXT NOT NULL, stop_loss REAL,
            target REAL, quantity INTEGER, reason TEXT,
            is_paper_trade INTEGER DEFAULT 1,
            paper_entry_price REAL, paper_exit_price REAL,
            paper_gross_pnl REAL, paper_costs REAL, paper_net_pnl REAL,
            paper_cost_detail TEXT
        )
    """)

    # Migrate existing DBs
    async with conn.execute("PRAGMA table_info(trade_logs)") as cur:
        existing = {row[1] async for row in cur}
    for col, typedef in [
        ("is_paper_trade", "INTEGER DEFAULT 1"), ("paper_entry_price", "REAL"),
        ("paper_exit_price", "REAL"), ("paper_gross_pnl", "REAL"),
        ("paper_costs", "REAL"), ("paper_net_pnl", "REAL"), ("paper_cost_detail", "TEXT"),
    ]:
        if col not in existing:
            await conn.execute(f"ALTER TABLE trade_logs ADD COLUMN {col} {typedef}")

    # Synthetic trades: varied prices, quantities, BUY and SELL
    trades = [
        ("NSE_EQ|RELIANCE", 2900.0, 2910.0, 100, "BUY",  "Follow momentum BUY"),
        ("NSE_EQ|INFY",     1400.0, 1385.0,  50, "BUY",  "Fade oversold BUY"),
        ("NSE_EQ|TCS",      3500.0, 3520.0,  20, "BUY",  "Follow momentum BUY"),
        ("NSE_EQ|HDFCBANK", 1620.0, 1608.0,  30, "SELL", "Follow momentum SELL"),
        ("NSE_EQ|WIPRO",     480.0,  475.0, 200, "SELL", "Fade overbought SELL"),
        ("NSE_EQ|BAJFINANCE",7200.0,7250.0,   5, "BUY",  "Follow momentum BUY"),
        ("NSE_EQ|ICICIBANK", 950.0,  945.0,  80, "SELL", "Fade overbought SELL"),
        ("NSE_EQ|AXISBANK",  980.0,  992.0,  60, "BUY",  "Follow momentum BUY"),
    ]

    # Stances with realistic distribution (not all Wait)
    stances = ["Follow", "Fade", "Follow", "Wait", "Fade", "Follow", "Wait", "Follow"]
    trap_probs = [15, 22, 18, 35, 28, 12, 40, 20]

    now = datetime.now(timezone.utc)
    for i, (sym, entry, exit_p, qty, action, reason) in enumerate(trades):
        if action == "BUY":
            cost = calculate_real_world_pnl(entry, exit_p, qty)
        else:
            cost = calculate_real_world_pnl(exit_p, entry, qty)

        gross = (exit_p - entry) * qty if action == "BUY" else (entry - exit_p) * qty
        ts    = (now - timedelta(minutes=len(trades) - i)).isoformat()

        ai_ctx = json.dumps({
            "headline_sentiment":           "Positive" if i % 2 == 0 else "Negative",
            "retail_expected_action":       "Retail buying" if i % 2 == 0 else "Retail selling",
            "institutional_expected_action":"Smart money accumulating",
            "is_trap_probability":          trap_probs[i],
            "recommended_stance":           stances[i],
            "confidence_score":             60 + i * 3,
            "reasoning":                    f"Synthetic audit trade #{i+1}",
        })

        await conn.execute("""
            INSERT INTO trade_logs (
                timestamp, instrument_key, close, vwap, rsi_14, atr_14,
                buy_pressure, obi, poc_price, ai_context, trap_prob, ai_stance,
                final_action, quantity, reason, is_paper_trade,
                paper_entry_price, paper_exit_price, paper_gross_pnl,
                paper_costs, paper_net_pnl, paper_cost_detail
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            ts, sym, exit_p, entry * 0.99, 50.0 + i, 10.0, 0.55, 0.002, entry * 0.98,
            ai_ctx, trap_probs[i], stances[i], action, qty, reason, 1,
            entry, exit_p, round(gross, 4), cost["fees"], cost["net_pnl"],
            json.dumps(cost["cost_breakdown"]),
        ))

    await conn.commit()
    print(_info(f"  Seeded {len(trades)} synthetic trades."))


# ── Main ──────────────────────────────────────────────────────────────────────

async def run_audit(db_path: str, seed: bool):
    width = 68
    print(f"\n{_BOLD}{_WHITE}{'=' * width}{_RESET}")
    print(f"{_BOLD}{_WHITE}  ALGO-GT SYSTEM DIAGNOSTIC AUDIT{_RESET}")
    print(f"{_BOLD}{_WHITE}  DB: {db_path}{_RESET}")
    print(f"{_BOLD}{_WHITE}  Time: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}{_RESET}")
    print(f"{_BOLD}{_WHITE}{'=' * width}{_RESET}")

    os.makedirs(os.path.dirname(db_path) if os.path.dirname(db_path) else ".", exist_ok=True)

    async with aiosqlite.connect(db_path) as conn:
        conn.row_factory = aiosqlite.Row

        if seed:
            await _seed_audit_data(conn)

        await audit_financial_math(conn)
        await audit_ai_health(conn)
        await audit_latency(conn)

    # Suite 4 is pure Python — no DB needed
    await audit_data_integrity()

    # ── Final summary ─────────────────────────────────────────────────────────
    report.print()

    total = report.passed + report.failed + report.warned
    print(f"\n{_BOLD}{_WHITE}{'=' * width}{_RESET}")
    print(f"{_BOLD}{_WHITE}  AUDIT SUMMARY{_RESET}")
    print(f"{_BOLD}{_WHITE}{'=' * width}{_RESET}")
    print(f"  {_GREEN}{_BOLD}PASS{_RESET}  {report.passed}")
    print(f"  {_YELLOW}{_BOLD}WARN{_RESET}  {report.warned}")
    print(f"  {_RED}{_BOLD}FAIL{_RESET}  {report.failed}")
    print(f"  {'─' * 20}")
    print(f"  Total checks: {total}")

    if report.failed == 0 and report.warned == 0:
        print(f"\n  {_GREEN}{_BOLD}SYSTEM READY FOR LIVE CAPITAL DEPLOYMENT{_RESET}")
    elif report.failed == 0:
        print(f"\n  {_YELLOW}{_BOLD}SYSTEM READY WITH WARNINGS — review before going live{_RESET}")
    else:
        print(f"\n  {_RED}{_BOLD}SYSTEM NOT READY — resolve FAIL items before live trading{_RESET}")

    print(f"{_BOLD}{_WHITE}{'=' * width}{_RESET}\n")

    return report.failed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AlgoGT Diagnostic Audit")
    parser.add_argument("--seed", action="store_true", help="Seed synthetic data before auditing")
    parser.add_argument("--db",   type=str, default=DB_PATH, help="Path to trade_logs.db")
    args = parser.parse_args()

    failed = asyncio.run(run_audit(db_path=args.db, seed=args.seed))
    sys.exit(1 if failed > 0 else 0)
