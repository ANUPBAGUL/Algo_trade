"""
dashboard/app.py
----------------
Flask Control Center Dashboard — upgraded.

New endpoints vs original:
  GET /api/open_positions   — live positions from PositionMonitor (unrealised PnL)
  GET /api/regime           — current MarketRegime from GameTheoryEngineV2
  GET /api/paper_summary    — VirtualPortfolio snapshot (paper mode only)

Updated:
  GET /api/system_status    — now includes regime, open_position_count, paper_pnl
  GET /api/latest_trades    — now includes paper_net_pnl, paper_costs columns

Wiring:
  init_dashboard(risk_manager, executor=None, monitor=None, ai_engine=None)
  All components optional — dashboard degrades gracefully in standalone mode.
"""

import json
import logging
import os
import sqlite3
import subprocess
import sys
import threading
import asyncio
from datetime import datetime, timezone
from typing import Optional

from flask import Flask, jsonify, render_template, request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from config.settings import DB_PATH, PAPER_TRADING_MODE, UPSTOX_ACCESS_TOKEN, GROK_API_KEY, GEMINI_API_KEY, ANTHROPIC_API_KEY, AI_PROVIDER

logger = logging.getLogger(__name__)
app    = Flask(__name__)

# ── Shared engine state ───────────────────────────────────────────────────────
class ComponentRegistry:
    """Thread-safe singleton to share components between main thread and Flask thread."""
    _instance = None
    _lock = threading.Lock()
    
    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance.risk_manager = None
                    cls._instance.executor = None
                    cls._instance.monitor = None
                    cls._instance.ai_engine = None
                    cls._instance.ws_client = None
                    cls._instance.data_stitcher = None
                    cls._instance.reconciler = None
                    cls._instance.healer = None
                    cls._instance.trading_enabled = True
        return cls._instance

_registry = ComponentRegistry()
_review_status = {"running": False, "last_run": None, "last_result": None}


def init_dashboard(
    risk_manager,
    executor      = None,
    monitor       = None,
    ai_engine     = None,
    ws_client     = None,
    data_stitcher = None,
    reconciler    = None,
    healer        = None,
):
    """
    Wire live engine components into the dashboard.
    Call from main.py after all components are constructed.
    All parameters except risk_manager are optional.
    """
    _registry.risk_manager = risk_manager
    _registry.executor = executor
    _registry.monitor = monitor
    _registry.ai_engine = ai_engine
    _registry.ws_client = ws_client
    _registry.data_stitcher = data_stitcher
    _registry.reconciler = reconciler
    _registry.healer = healer
    logger.info(
        "Dashboard wired: risk=%s executor=%s monitor=%s ai=%s ws=%s stitcher=%s reconciler=%s healer=%s",
        bool(risk_manager), bool(executor), bool(monitor), bool(ai_engine),
        bool(ws_client), bool(data_stitcher), bool(reconciler), bool(healer),
    )


# ── DB helper ─────────────────────────────────────────────────────────────────

def _get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _query(sql: str, params: tuple = ()) -> list[dict]:
    try:
        with _get_db() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
    except sqlite3.Error as exc:
        logger.error("DB query error: %s", exc)
        return []


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/latest_trades")
def latest_trades():
    """Last 50 trade_log rows. Parses ai_context TEXT → dict."""
    rows = _query("SELECT * FROM trade_logs ORDER BY id DESC LIMIT 50")
    for row in rows:
        if row.get("ai_context"):
            try:
                row["ai_context"] = json.loads(row["ai_context"])
            except (json.JSONDecodeError, TypeError):
                row["ai_context"] = {}
        if row.get("paper_cost_detail"):
            try:
                row["paper_cost_detail"] = json.loads(row["paper_cost_detail"])
            except (json.JSONDecodeError, TypeError):
                row["paper_cost_detail"] = {}
    return jsonify(rows)


@app.route("/api/system_status")
def system_status():
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    counts    = _query(
        "SELECT final_action, COUNT(*) as cnt FROM trade_logs "
        "WHERE timestamp LIKE ? GROUP BY final_action",
        (f"{today}%",),
    )
    count_map     = {r["final_action"]: r["cnt"] for r in counts}
    total_signals = sum(count_map.values())
    trades_taken  = count_map.get("BUY", 0) + count_map.get("SELL", 0)

    # Risk manager stats
    if _registry.risk_manager is not None:
        stats         = _registry.risk_manager.get_session_stats()
        daily_pnl     = stats["daily_pnl"]
        daily_pnl_pct = stats["daily_pnl_pct"]
        kill_active   = stats["kill_switch"]
        kill_reason   = stats["kill_reason"]
        balance       = stats["current_balance"]
    else:
        daily_pnl = daily_pnl_pct = 0.0
        kill_active = False
        kill_reason = ""
        balance     = 100_000.0

    # Paper portfolio stats
    paper_pnl = None
    paper_pnl_pct = None
    if _registry.executor is not None and hasattr(_registry.executor, "_vp") and _registry.executor._vp:
        try:
            vp = _registry.executor._vp
            unrealised = sum(p.unrealised_pnl for p in vp._positions.values())
            total = vp._realised_pnl + unrealised
            paper_pnl = round(total, 4)
            paper_pnl_pct = round(total / vp._starting_balance * 100, 4) if vp._starting_balance else 0
        except Exception:
            pass

    # Open positions count
    open_pos_count = 0
    if _registry.monitor is not None:
        open_pos_count = len(_registry.monitor._positions)

    # Current AI regime
    regime_info = None
    if _registry.ai_engine is not None:
        try:
            r = _registry.ai_engine.get_current_regime()
            regime_info = {
                "regime":        r.regime,
                "trap_bias":     r.trap_bias,
                "confidence":    r.confidence,
                "rsi_threshold": r.rsi_threshold,
                "reasoning":     r.reasoning,
                "stale":         _registry.ai_engine.is_regime_stale(),
            }
        except Exception:
            pass

    # CRO Mandate Status Checks
    healing_active = False
    reconciling_active = False
    if _registry.executor is not None:
        if hasattr(_registry.executor, "_registry.healer") and _registry.executor._registry.healer is not None:
            if hasattr(_registry.executor._registry.healer, "is_degraded"):
                healing_active = _registry.executor._registry.healer.is_degraded()
        if hasattr(_registry.executor, "_registry.reconciler") and _registry.executor._registry.reconciler is not None:
            if hasattr(_registry.executor._registry.reconciler, "is_suspended"):
                reconciling_active = _registry.executor._registry.reconciler.is_suspended()

    return jsonify({
        "timestamp":        datetime.now(timezone.utc).isoformat(),
        "system_active":    not kill_active,
        "trading_enabled":  _registry.trading_enabled,
        "healing_active":   healing_active,
        "reconciling_active": reconciling_active,
        "kill_switch":      kill_active,
        "kill_reason":      kill_reason,
        "daily_pnl":        round(daily_pnl, 2),
        "daily_pnl_pct":    round(daily_pnl_pct, 2),
        "balance":          round(balance, 2),
        "total_signals":    total_signals,
        "trades_taken":     trades_taken,
        "passes":           count_map.get("PASS", 0),
        "buys":             count_map.get("BUY", 0),
        "sells":            count_map.get("SELL", 0),
        "paper_mode":       PAPER_TRADING_MODE,
        "paper_pnl":        paper_pnl,
        "paper_pnl_pct":    paper_pnl_pct,
        "open_positions":   open_pos_count,
        "regime":           regime_info,
    })


@app.route("/api/open_positions")
def open_positions():
    """Live open positions from PositionMonitor with unrealised PnL."""
    if _registry.monitor is None:
        return jsonify([])
    try:
        snap = _registry.monitor.get_open_positions()
        return jsonify([
            {"instrument_key": k, **v}
            for k, v in snap.items()
        ])
    except Exception as exc:
        logger.error("open_positions error: %s", exc)
        return jsonify([])


@app.route("/api/regime")
def current_regime():
    """Current MarketRegime from GameTheoryEngineV2."""
    if _registry.ai_engine is None:
        return jsonify({"regime": "UNKNOWN", "error": "AI engine not wired"})
    try:
        r = _registry.ai_engine.get_current_regime()
        return jsonify({
            "regime":        r.regime,
            "trap_bias":     r.trap_bias,
            "confidence":    r.confidence,
            "rsi_threshold": r.rsi_threshold,
            "vwap_weight":   r.vwap_weight,
            "reasoning":     r.reasoning,
            "stale":         _registry.ai_engine.is_regime_stale(),
        })
    except Exception as exc:
        return jsonify({"regime": "ERROR", "error": str(exc)})


@app.route("/api/paper_summary")
def paper_summary():
    """VirtualPortfolio full snapshot (paper mode only)."""
    if _registry.executor is None or not hasattr(_registry.executor, "_vp") or not _registry.executor._vp:
        return jsonify({"error": "Paper trading not active"})
    try:
        vp = _registry.executor._vp
        unrealised = sum(p.unrealised_pnl for p in vp._positions.values())
        total_pnl = vp._realised_pnl + unrealised
        return jsonify({
            "starting_balance": vp._starting_balance,
            "available_margin": round(vp._available_margin, 2),
            "realised_pnl": round(vp._realised_pnl, 4),
            "unrealised_pnl": round(unrealised, 4),
            "total_pnl": round(total_pnl, 4),
            "total_pnl_pct": round(total_pnl / vp._starting_balance * 100, 4) if vp._starting_balance else 0,
            "open_positions": [
                {
                    "instrument_key": p.instrument_key,
                    "side": p.side,
                    "quantity": p.quantity,
                    "entry_price": p.entry_price,
                    "current_price": p.current_price,
                    "unrealised_pnl": round(p.unrealised_pnl, 4),
                }
                for p in vp._positions.values()
            ],
            "trade_count": len(vp._trade_history),
        })
    except Exception as exc:
        return jsonify({"error": str(exc)})


@app.route("/api/kill_switch", methods=["POST"])
def manual_kill_switch():
    if _registry.risk_manager is not None:
        _registry.risk_manager.trigger_kill_switch("Manual kill via dashboard")
        return jsonify({"status": "ok", "message": "Kill switch triggered."})
    return jsonify({"status": "error", "message": "RiskManager not wired."}), 503


@app.route("/api/weekend_review", methods=["POST"])
def trigger_weekend_review():
    if _review_status["running"]:
        return jsonify({"status": "already_running", "message": "Review already in progress."}), 409

    body    = request.get_json(silent=True) or {}
    days    = int(body.get("days", 7))
    dry_run = bool(body.get("dry_run", False))

    def _run():
        _review_status["running"]     = True
        _review_status["last_result"] = None
        script = os.path.join(os.path.dirname(__file__), "..", "weekend_review.py")
        cmd    = [sys.executable, script, "--days", str(days)]
        if dry_run:
            cmd.append("--dry-run")
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=300,
                cwd=os.path.join(os.path.dirname(__file__), ".."),
            )
            _review_status["last_result"] = {
                "exit_code": result.returncode,
                "stdout":    result.stdout[-3000:] if result.stdout else "",
                "stderr":    result.stderr[-1000:] if result.stderr else "",
            }
        except subprocess.TimeoutExpired:
            _review_status["last_result"] = {"exit_code": -1, "stdout": "", "stderr": "Timed out"}
        except Exception as exc:
            _review_status["last_result"] = {"exit_code": -1, "stdout": "", "stderr": str(exc)}
        finally:
            _review_status["running"]  = False
            _review_status["last_run"] = datetime.now(timezone.utc).isoformat()

    threading.Thread(target=_run, daemon=True).start()
    return jsonify({"status": "started", "message": f"Review started ({days} days, dry_run={dry_run})."})


@app.route("/api/weekend_review/status")
def weekend_review_status():
    report_path = os.path.join(os.path.dirname(__file__), "..", "logs", "weekly_report.txt")
    report_text = ""
    if os.path.exists(report_path):
        try:
            with open(report_path, encoding="utf-8") as f:
                report_text = f.read()
        except Exception:
            pass
    return jsonify({
        "running":     _review_status["running"],
        "last_run":    _review_status["last_run"],
        "last_result": _review_status["last_result"],
        "report":      report_text,
    })


# ── Health check helpers ──────────────────────────────────────────────────────
# Two tiers:
#   _passive: reads in-memory state only, zero API calls (used by auto-poll)
#   _live:    real API ping, burns tokens/quota (used by manual button only)

_MODEL_MAP = {"anthropic": "claude-sonnet-4-20250514", "gemini": "gemini-2.5-flash", "grok": "grok-3-mini"}


def _get_upstox_status_passive():
    """Zero-cost: derive Upstox health from WebSocket state."""
    import time as _t
    if _registry.ws_client and _registry.ws_client._running and _registry.ws_client._last_recv_ts > 0:
        elapsed = _t.monotonic() - _registry.ws_client._last_recv_ts
        if elapsed < 30:
            return {"available": True, "status_code": 200, "error": None}
        return {"available": True, "status_code": 200, "error": f"No data in {elapsed:.0f}s"}
    return {"available": False, "status_code": None, "error": "WebSocket not connected"}


def _get_ai_status_passive():
    """Zero-cost: derive AI health from engine regime state."""
    model = _MODEL_MAP.get(AI_PROVIDER, "unknown")
    if _registry.ai_engine:
        regime = _registry.ai_engine.get_current_regime()
        if regime.confidence > 0 or not _registry.ai_engine.is_regime_stale():
            return {"available": True, "model": model, "error": None}
    key_ok = bool({"anthropic": ANTHROPIC_API_KEY, "gemini": GEMINI_API_KEY, "grok": GROK_API_KEY}.get(AI_PROVIDER))
    return {"available": key_ok, "model": model if key_ok else None,
            "error": None if key_ok else f"{AI_PROVIDER.upper()}_API_KEY not set"}


def _test_upstox_api_live():
    """Real HTTP ping to Upstox REST API. Manual health check only."""
    try:
        import requests
        resp = requests.get(
            "https://api.upstox.com/v2/market-quote/ltp?instrument_key=NSE_EQ|INE848E01016",
            headers={"Authorization": f"Bearer {UPSTOX_ACCESS_TOKEN}", "Accept": "application/json"},
            timeout=5,
        )
        return {"available": resp.status_code == 200, "status_code": resp.status_code,
                "error": None if resp.status_code == 200 else resp.text[:100]}
    except Exception as e:
        return {"available": False, "status_code": None, "error": str(e)[:100]}


def _test_ai_api_live():
    """Real API ping to AI provider. Manual health check only."""
    if AI_PROVIDER == "anthropic":
        if not ANTHROPIC_API_KEY:
            return {"available": False, "model": None, "error": "ANTHROPIC_API_KEY not set"}
        try:
            from anthropic import Anthropic
            Anthropic(api_key=ANTHROPIC_API_KEY).messages.create(
                model="claude-sonnet-4-20250514", max_tokens=4,
                messages=[{"role": "user", "content": "ping"}], timeout=8)
            return {"available": True, "model": "claude-sonnet-4-20250514", "error": None}
        except Exception as e:
            return {"available": False, "model": None, "error": str(e)[:100]}
    elif AI_PROVIDER == "gemini":
        if not GEMINI_API_KEY:
            return {"available": False, "model": None, "error": "GEMINI_API_KEY not set"}
        try:
            import google.generativeai as genai
            genai.configure(api_key=GEMINI_API_KEY)
            genai.GenerativeModel("gemini-pro").generate_content("ping", request_options={"timeout": 8})
            return {"available": True, "model": "gemini-2.5-flash", "error": None}
        except Exception as e:
            return {"available": False, "model": None, "error": str(e)[:100]}
    elif AI_PROVIDER == "grok":
        if not GROK_API_KEY:
            return {"available": False, "model": None, "error": "GROK_API_KEY not set"}
        try:
            from openai import OpenAI
            OpenAI(api_key=GROK_API_KEY, base_url="https://api.x.ai/v1").chat.completions.create(
                model="grok-3-mini", messages=[{"role": "user", "content": "ping"}],
                max_tokens=4, timeout=8)
            return {"available": True, "model": "grok-3-mini", "error": None}
        except Exception as e:
            return {"available": False, "model": None, "error": str(e)[:100]}
    return {"available": False, "model": None, "error": f"Unknown AI_PROVIDER: {AI_PROVIDER}"}

def _build_health(ai_test, upstox_test):
    """Shared health builder used by both passive and deep endpoints."""
    import time as _t
    health = {"timestamp": datetime.now(timezone.utc).isoformat(), "overall_status": "healthy",
              "components": {}, "data_flow": {}}
    issues = []
    ai_name = AI_PROVIDER.upper()

    # RiskManager
    if _registry.risk_manager:
        stats = _registry.risk_manager.get_session_stats()
        health["components"]["risk_manager"] = {
            "status": "halted" if stats["kill_switch"] else "healthy",
            "kill_switch": stats["kill_switch"], "kill_reason": stats["kill_reason"],
            "daily_pnl_pct": round(stats["daily_pnl_pct"], 2)}
        if stats["kill_switch"]: issues.append(f"Kill switch active: {stats['kill_reason']}")
    else:
        health["components"]["risk_manager"] = {"status": "not_wired"}; issues.append("RiskManager not wired")

    # OrderExecutor
    if _registry.executor:
        health["components"]["order_executor"] = {"status": "healthy", "paper_mode": PAPER_TRADING_MODE}
    else:
        health["components"]["order_executor"] = {"status": "not_wired"}; issues.append("OrderExecutor not wired")

    # PositionMonitor
    if _registry.monitor:
        health["components"]["position_monitor"] = {"status": "healthy", "open_positions": len(_registry.monitor._positions)}
    else:
        health["components"]["position_monitor"] = {"status": "not_wired"}; issues.append("PositionMonitor not wired")

    # AI Engine
    if _registry.ai_engine:
        try:
            regime = _registry.ai_engine.get_current_regime()
            is_stale = _registry.ai_engine.is_regime_stale()
            if not ai_test["available"]: st = "error"; issues.append(f"{ai_name} API unavailable: {ai_test['error']}")
            elif is_stale: st = "stale"; issues.append("AI regime is stale (>15 min)")
            else: st = "healthy"
            health["components"][f"{ai_name.lower()}_ai"] = {
                "status": st, "api_available": ai_test["available"], "regime": regime.regime,
                "confidence": regime.confidence, "stale": is_stale, "provider": AI_PROVIDER,
                "model": ai_test.get("model"), "error": ai_test.get("error")}
            health["data_flow"]["ai_running"] = ai_test["available"] and not is_stale
        except Exception as e:
            health["components"][f"{ai_name.lower()}_ai"] = {"status": "error", "error": str(e)}
            issues.append(f"AI engine error: {e}"); health["data_flow"]["ai_running"] = False
    else:
        health["components"][f"{ai_name.lower()}_ai"] = {
            "status": "error" if not ai_test["available"] else "not_wired",
            "api_available": ai_test["available"], "provider": AI_PROVIDER,
            "model": ai_test.get("model"), "error": ai_test.get("error")}
        issues.append(f"{ai_name} API unavailable" if not ai_test["available"] else "AI engine not wired")
        health["data_flow"]["ai_running"] = False

    # Upstox
    if _registry.ws_client:
        try:
            ws_running = _registry.ws_client._running
            last_recv = _registry.ws_client._last_recv_ts
            since = (_t.monotonic() - last_recv) if last_recv > 0 else 999999
            if not upstox_test["available"]: st = "error"; issues.append(f"Upstox API unavailable: {upstox_test['error']}")
            elif not ws_running: st = "error"; issues.append("WebSocket not running")
            elif since > 10: st = "stale"; issues.append(f"No data from Upstox in {since:.0f}s")
            else: st = "healthy"
            health["components"]["upstox_api"] = {
                "status": st, "api_available": upstox_test["available"],
                "api_status_code": upstox_test.get("status_code"), "ws_connected": ws_running,
                "last_data_ago_sec": round(since, 1) if last_recv > 0 else None,
                "error_count": _registry.ws_client._error_count, "error": upstox_test.get("error")}
            health["data_flow"]["upstox_sending_data"] = upstox_test["available"] and ws_running and since < 10
        except Exception as e:
            health["components"]["upstox_api"] = {"status": "error", "error": str(e)}
            issues.append(f"Upstox check error: {e}"); health["data_flow"]["upstox_sending_data"] = False
    else:
        health["components"]["upstox_api"] = {
            "status": "error" if not upstox_test["available"] else "not_wired",
            "api_available": upstox_test["available"], "ws_connected": False, "error": upstox_test.get("error")}
        issues.append("Upstox not available" if not upstox_test["available"] else "WebSocket not wired")
        health["data_flow"]["upstox_sending_data"] = False

    # DataStitcher
    if _registry.data_stitcher:
        try:
            mx = _registry.data_stitcher.get_all_metrics()
            tt = sum(m.get("ticks_received", 0) for m in mx.values())
            td = sum(m.get("ticks_dropped", 0) for m in mx.values())
            tc = sum(m.get("candles_closed", 0) for m in mx.values())
            dr = (td / tt * 100) if tt > 0 else 0
            if tt == 0: st = "no_data"; issues.append("DataStitcher not receiving any ticks")
            elif dr > 5: st = "degraded"; issues.append(f"High tick drop rate: {dr:.1f}%")
            else: st = "healthy"
            health["components"]["data_stitcher"] = {"status": st, "ticks_received": tt, "ticks_dropped": td, "candles_closed": tc, "drop_rate_pct": round(dr, 2)}
            health["data_flow"]["data_pipeline_active"] = tt > 0
        except Exception as e:
            health["components"]["data_stitcher"] = {"status": "error", "error": str(e)}
            issues.append(f"DataStitcher error: {e}"); health["data_flow"]["data_pipeline_active"] = False
    else:
        health["components"]["data_stitcher"] = {"status": "not_wired"}; health["data_flow"]["data_pipeline_active"] = False

    # StateReconciler
    if _registry.reconciler:
        try:
            m = _registry.reconciler.get_metrics(); s = _registry.reconciler.is_suspended()
            health["components"]["state_reconciler"] = {"status": "suspended" if s else "healthy", "reconcile_count": m.get("reconcile_count", 0), "mismatch_count": m.get("mismatch_count", 0), "ghost_kills": m.get("ghost_kills", 0), "suspended": s}
            if s: issues.append("State reconciler suspended trading")
        except Exception as e: health["components"]["state_reconciler"] = {"status": "error", "error": str(e)}
    else: health["components"]["state_reconciler"] = {"status": "not_wired"}

    # DataGapHealer
    if _registry.healer:
        try:
            m = _registry.healer.get_metrics(); d = _registry.healer.is_degraded()
            health["components"]["data_gap_healer"] = {"status": "degraded" if d else "healthy", "state": m.get("state", "UNKNOWN"), "gap_heals": m.get("gap_heals", 0), "candles_injected": m.get("candles_injected", 0)}
            if d: issues.append("Data gap healer in degraded state")
        except Exception as e: health["components"]["data_gap_healer"] = {"status": "error", "error": str(e)}
    else: health["components"]["data_gap_healer"] = {"status": "not_wired"}

    # Database
    try:
        with _get_db() as conn:
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            row = conn.execute("SELECT COUNT(*) as cnt FROM trade_logs WHERE timestamp LIKE ?", (f"{today}%",)).fetchone()
            count = row["cnt"] if row else 0
        health["components"]["database"] = {"status": "healthy", "path": DB_PATH, "today_signals": count}
        health["data_flow"]["database_recording"] = count > 0
    except Exception as e:
        health["components"]["database"] = {"status": "error", "error": str(e)}
        issues.append(f"Database error: {e}"); health["data_flow"]["database_recording"] = False

    # Overall
    ok = health["data_flow"].get("upstox_sending_data", False) and health["data_flow"].get("ai_running", False) and health["data_flow"].get("data_pipeline_active", False)
    health["data_flow"]["all_apis_healthy"] = ok
    if not ok:
        if not health["data_flow"].get("upstox_sending_data"): issues.append("Upstox API not sending data")
        if not health["data_flow"].get("ai_running"): issues.append(f"{ai_name} AI not running")
        if not health["data_flow"].get("data_pipeline_active"): issues.append("Data pipeline not active")
    if issues:
        health["overall_status"] = "degraded" if len(issues) < 3 else "critical"
        health["issues"] = issues
    return health


@app.route("/api/health_check")
def health_check():
    """Passive health check — reads in-memory state only. Zero API calls. Safe to auto-poll."""
    h = _build_health(_get_ai_status_passive(), _get_upstox_status_passive())
    h["mode"] = "passive"
    return jsonify(h)


@app.route("/api/health_check/deep", methods=["POST"])
def health_check_deep():
    """Deep health check — real API pings to Claude/Upstox. Manual button only."""
    h = _build_health(_test_ai_api_live(), _test_upstox_api_live())
    h["mode"] = "deep"
    return jsonify(h)


@app.route("/api/trading/start", methods=["POST"])
def start_trading():
    """Enable trading (resume after manual stop)."""
    
    if _registry.risk_manager and _registry.risk_manager.get_session_stats()["kill_switch"]:
        return jsonify({
            "status": "error",
            "message": "Cannot start trading: Kill switch is active. Restart the engine to reset."
        }), 400
    
    _registry.trading_enabled = True
    logger.info("Trading ENABLED via dashboard")
    
    return jsonify({
        "status": "ok",
        "message": "Trading enabled. System will resume taking trades.",
        "trading_enabled": True,
    })


@app.route("/api/trading/stop", methods=["POST"])
def stop_trading():
    """Disable trading (manual pause without killing positions)."""
    
    _registry.trading_enabled = False
    logger.info("Trading DISABLED via dashboard")
    
    return jsonify({
        "status": "ok",
        "message": "Trading disabled. Existing positions will be monitored but no new trades will be taken.",
        "trading_enabled": False,
    })


@app.route("/api/trading/status")
def trading_status():
    """Get current trading status."""
    kill_active = False
    if _registry.risk_manager:
        kill_active = _registry.risk_manager.get_session_stats()["kill_switch"]
    
    return jsonify({
        "trading_enabled": _registry.trading_enabled,
        "kill_switch_active": kill_active,
        "can_trade": _registry.trading_enabled and not kill_active,
    })


def is_trading_enabled():
    """Check if trading is enabled (for use by OrderExecutor)."""
    return _registry.trading_enabled


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.run(host="127.0.0.1", port=5050, debug=False, threaded=True)
