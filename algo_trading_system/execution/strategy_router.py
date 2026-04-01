"""
execution/strategy_router.py
-----------------------------
Signal Logic Layer — fuses FeatureEngine output + AI output into TradeSignal.

Accepts TWO AI output formats transparently:
  v1 (game_theorist.py)   : dict with keys recommended_stance, is_trap_probability,
                            confidence_score  (per-candle SentimentResult)
  v2 (game_theorist_v2.py): MarketRegime Pydantic object with regime, trap_bias,
                            confidence, rsi_threshold, vwap_weight

The adapter function `normalise_ai_context()` converts either format into a
unified SignalContext so the rest of the logic is format-agnostic.

Regime-adaptive thresholds (v2 only):
  TRENDING_BULL/BEAR : rsi_threshold raised to 75-80 (trends stay overbought longer)
  RANGING            : rsi_threshold lowered to 65 (mean-revert earlier)
  HIGH_VOL_BREAKOUT  : confidence gate raised to 60 (require stronger conviction)
  AVOID              : always PASS regardless of technicals
"""

import logging
from dataclasses import dataclass
from typing import Literal, Optional, Union

logger = logging.getLogger(__name__)

# ── Default thresholds (used when v1 AI or no regime info) ───────────────────
TRAP_VETO_THRESH  = 70
MIN_AI_CONFIDENCE = 40
RSI_OB_DEFAULT    = 68.0
RSI_OS_DEFAULT    = 32.0
RSI_TREND_LOW     = 45.0
RSI_TREND_HIGH    = 65.0
BP_BUY_MIN        = 0.55
BP_SELL_MAX       = 0.45


# ── Unified internal context ──────────────────────────────────────────────────

@dataclass
class SignalContext:
    """
    Normalised AI context consumed by evaluate_trade_signal().
    Created from either v1 SentimentResult dict or v2 MarketRegime object.
    """
    stance:       str    # Fade | Follow | Wait | AVOID
    trap_prob:    int    # 0-100
    confidence:   int    # 0-100
    rsi_ob:       float  # overbought threshold (regime-adaptive)
    rsi_os:       float  # oversold threshold
    vwap_weight:  float  # 1.0 = VWAP is hard filter, 0.5 = soft filter
    raw:          dict   # original dict for DB logging


def normalise_ai_context(ai_context) -> SignalContext:
    """
    Convert v1 dict or v2 MarketRegime into a unified SignalContext.

    v1 dict keys: recommended_stance, is_trap_probability, confidence_score
    v2 object attrs: regime, trap_bias, confidence, rsi_threshold, vwap_weight
    """
    # ── v2 MarketRegime (Pydantic object) ─────────────────────────────────────
    if hasattr(ai_context, "regime"):
        regime    = ai_context.regime
        trap_prob = ai_context.trap_bias
        conf      = ai_context.confidence
        rsi_ob    = float(ai_context.rsi_threshold)
        vwap_w    = float(ai_context.vwap_weight)

        # Map regime to stance
        stance_map = {
            "TRENDING_BULL":    "Follow",
            "TRENDING_BEAR":    "Follow",
            "RANGING":          "Fade",
            "HIGH_VOL_BREAKOUT":"Wait",
            "AVOID":            "Wait",
        }
        stance = stance_map.get(regime, "Wait")

        # AVOID regime: force trap_prob to 100 so trap veto always fires
        if regime == "AVOID":
            trap_prob = 100

        # HIGH_VOL_BREAKOUT: raise confidence gate
        if regime == "HIGH_VOL_BREAKOUT":
            conf = min(conf, 35)  # force below MIN_AI_CONFIDENCE → PASS

        raw = {
            "recommended_stance":  stance,
            "is_trap_probability": trap_prob,
            "confidence_score":    conf,
            "reasoning":           getattr(ai_context, "reasoning", ""),
            "regime":              regime,
        }
        return SignalContext(
            stance=stance, trap_prob=trap_prob, confidence=conf,
            rsi_ob=rsi_ob, rsi_os=100.0 - rsi_ob,
            vwap_weight=vwap_w, raw=raw,
        )

    # ── v1 SentimentResult dict ───────────────────────────────────────────────
    if isinstance(ai_context, dict):
        return SignalContext(
            stance=str(ai_context.get("recommended_stance", "Wait")),
            trap_prob=int(ai_context.get("is_trap_probability", 100)),
            confidence=int(ai_context.get("confidence_score", 0)),
            rsi_ob=RSI_OB_DEFAULT,
            rsi_os=RSI_OS_DEFAULT,
            vwap_weight=1.0,
            raw=ai_context,
        )

    # Unknown format — safe fallback
    logger.warning("Unknown ai_context type %s — defaulting to PASS", type(ai_context))
    return SignalContext(
        stance="Wait", trap_prob=100, confidence=0,
        rsi_ob=RSI_OB_DEFAULT, rsi_os=RSI_OS_DEFAULT,
        vwap_weight=1.0, raw={},
    )


# ── Output type ───────────────────────────────────────────────────────────────

@dataclass
class TradeSignal:
    """
    Output of evaluate_trade_signal(). Consumed by OrderExecutor.
    action:    BUY | SELL | PASS
    reason:    logged to DB and dashboard
    stop_loss: ATR-based SL price (None if PASS)
    target:    ATR-based target price (None if PASS)
    quantity:  set by OrderExecutor after position sizing
    confidence: AI confidence score for logging
    """
    action:     Literal["BUY", "SELL", "PASS"]
    reason:     str
    stop_loss:  Optional[float] = None
    target:     Optional[float] = None
    quantity:   int = 0
    confidence: int = 0


# ── Main signal function ──────────────────────────────────────────────────────

def evaluate_trade_signal(
    technicals: dict,
    ai_context: Union[dict, object],
) -> TradeSignal:
    """
    Pure function — no side effects, no I/O.
    Accepts v1 dict or v2 MarketRegime object for ai_context.

    Args:
        technicals: dict from FeatureEngine.get_latest()
        ai_context: v1 SentimentResult dict OR v2 MarketRegime object

    Returns:
        TradeSignal with action BUY | SELL | PASS and full reasoning.
    """
    # FIX: Validate required technical indicators exist and are valid
    required_keys = ["close", "vwap", "rsi_14", "atr_14", "buy_pressure"]
    missing = [k for k in required_keys if technicals.get(k) is None]
    
    if missing:
        logger.error("Missing technical indicators: %s", missing)
        return TradeSignal(
            action="PASS",
            reason=f"Data quality issue: missing {missing}",
            confidence=0,
        )
    
    ctx = normalise_ai_context(ai_context)

    close        = float(technicals["close"])
    vwap         = float(technicals["vwap"])
    rsi          = float(technicals["rsi_14"])
    atr          = float(technicals["atr_14"])
    buy_pressure = float(technicals["buy_pressure"])
    
    # FIX: Validate ranges to catch data quality issues
    if not (0 <= rsi <= 100):
        logger.error("Invalid RSI value: %s (must be 0-100)", rsi)
        return TradeSignal(
            action="PASS",
            reason=f"Invalid RSI: {rsi:.1f}",
            confidence=0,
        )
    
    if atr <= 0:
        logger.error("Invalid ATR value: %s (must be > 0)", atr)
        return TradeSignal(
            action="PASS",
            reason=f"Invalid ATR: {atr:.4f}",
            confidence=0,
        )
    
    if not (0 <= buy_pressure <= 1):
        logger.warning("Buy pressure out of range: %s (clamping to [0,1])", buy_pressure)
        buy_pressure = max(0.0, min(1.0, buy_pressure))
    
    if close <= 0 or vwap <= 0:
        logger.error("Invalid price data: close=%s, vwap=%s", close, vwap)
        return TradeSignal(
            action="PASS",
            reason="Invalid price data",
            confidence=ctx.confidence,
        )

    # ── Gate 1: Trap veto ─────────────────────────────────────────────────────
    if ctx.trap_prob > TRAP_VETO_THRESH:
        return TradeSignal(
            action="PASS",
            reason=f"Trap veto: trap_prob={ctx.trap_prob} > {TRAP_VETO_THRESH}",
            confidence=ctx.confidence,
        )

    # ── Gate 2: AI says Wait ──────────────────────────────────────────────────
    if ctx.stance == "Wait":
        return TradeSignal(
            action="PASS",
            reason=f"AI stance=Wait (confidence={ctx.confidence})",
            confidence=ctx.confidence,
        )

    # ── Gate 3: Confidence ────────────────────────────────────────────────────
    if ctx.confidence < MIN_AI_CONFIDENCE:
        return TradeSignal(
            action="PASS",
            reason=f"AI confidence too low: {ctx.confidence} < {MIN_AI_CONFIDENCE}",
            confidence=ctx.confidence,
        )

    # ── VWAP filter strength (regime-adaptive) ────────────────────────────────
    # vwap_weight=1.0 → hard filter (price must be clearly above/below VWAP)
    # vwap_weight=0.5 → soft filter (allow trades near VWAP in ranging markets)
    vwap_margin = atr * (1.0 - ctx.vwap_weight)  # 0 when weight=1.0, atr*0.5 when weight=0.5
    above_vwap  = close > (vwap - vwap_margin)
    below_vwap  = close < (vwap + vwap_margin)

    # ── Adaptive features (new alpha layer) ───────────────────────────────────
    w_obi      = float(technicals.get("w_obi", 0.0))
    w_obi_prev = float(technicals.get("w_obi_prev", 0.0))
    rsi_pct    = float(technicals.get("rsi_percentile", 0.5))

    # ── PRIMARY: Order Flow Imbalance signals (leading indicator) ─────────────
    # W-OBI spike from neutral to strong = institutional order flow shift.
    # This fires BEFORE RSI moves, giving 1-2 candle lead time.

    # OBI-driven BUY: sudden bid-side liquidity surge
    if (w_obi > 0.25 and w_obi_prev < 0.10
            and rsi_pct < 0.80
            and above_vwap):
        stop   = round(close - atr * 1.5, 2)
        target = round(close + atr * 3.0, 2)
        return TradeSignal(
            action="BUY",
            reason=(f"OBI surge BUY: w_obi={w_obi:.2f} (prev={w_obi_prev:.2f}), "
                    f"rsi_pct={rsi_pct:.2f}, above VWAP"),
            stop_loss=stop, target=target, confidence=ctx.confidence,
        )

    # OBI-driven SELL: sudden ask-side liquidity surge
    if (w_obi < -0.25 and w_obi_prev > -0.10
            and rsi_pct > 0.20
            and below_vwap):
        stop   = round(close + atr * 1.5, 2)
        target = round(close - atr * 3.0, 2)
        return TradeSignal(
            action="SELL",
            reason=(f"OBI surge SELL: w_obi={w_obi:.2f} (prev={w_obi_prev:.2f}), "
                    f"rsi_pct={rsi_pct:.2f}, below VWAP"),
            stop_loss=stop, target=target, confidence=ctx.confidence,
        )

    # ── SECONDARY: Adaptive RSI signals (replaces hardcoded thresholds) ───────

    # Fade overbought SELL: RSI in top 10% of recent range
    if (ctx.stance == "Fade" and rsi_pct > 0.90
            and above_vwap and buy_pressure > BP_BUY_MIN):
        stop   = round(close + atr * 1.5, 2)
        target = round(close - atr * 3.0, 2)
        return TradeSignal(
            action="SELL",
            reason=(f"Adaptive fade SELL: rsi_pct={rsi_pct:.2f} (RSI={rsi:.1f}), "
                    f"above VWAP, bp={buy_pressure:.2f}"),
            stop_loss=stop, target=target, confidence=ctx.confidence,
        )

    # Fade oversold BUY: RSI in bottom 10% of recent range
    if (ctx.stance == "Fade" and rsi_pct < 0.10
            and below_vwap and buy_pressure < BP_SELL_MAX):
        stop   = round(close - atr * 1.5, 2)
        target = round(close + atr * 3.0, 2)
        return TradeSignal(
            action="BUY",
            reason=(f"Adaptive fade BUY: rsi_pct={rsi_pct:.2f} (RSI={rsi:.1f}), "
                    f"below VWAP, bp={buy_pressure:.2f}"),
            stop_loss=stop, target=target, confidence=ctx.confidence,
        )

    # ── TERTIARY: Original RSI threshold signals (fallback) ───────────────────

    # Signal: Fade overbought SELL (original logic)
    if (ctx.stance == "Fade" and rsi > ctx.rsi_ob
            and above_vwap and buy_pressure > BP_BUY_MIN):
        stop   = round(close + atr * 1.5, 2)
        target = round(close - atr * 3.0, 2)
        return TradeSignal(
            action="SELL",
            reason=(f"Fade overbought: RSI={rsi:.1f}>{ctx.rsi_ob:.0f}, "
                    f"above VWAP, bp={buy_pressure:.2f}, trap={ctx.trap_prob}"),
            stop_loss=stop, target=target, confidence=ctx.confidence,
        )

    # ── Signal: Fade oversold BUY ─────────────────────────────────────────────
    if (ctx.stance == "Fade" and rsi < ctx.rsi_os
            and below_vwap and buy_pressure < BP_SELL_MAX):
        stop   = round(close - atr * 1.5, 2)
        target = round(close + atr * 3.0, 2)
        return TradeSignal(
            action="BUY",
            reason=(f"Fade oversold: RSI={rsi:.1f}<{ctx.rsi_os:.0f}, "
                    f"below VWAP, bp={buy_pressure:.2f}, trap={ctx.trap_prob}"),
            stop_loss=stop, target=target, confidence=ctx.confidence,
        )

    # ── Signal: Follow momentum BUY ───────────────────────────────────────────
    if (ctx.stance == "Follow" and above_vwap
            and RSI_TREND_LOW <= rsi <= RSI_TREND_HIGH
            and buy_pressure > BP_BUY_MIN):
        stop   = round(close - atr * 1.5, 2)
        target = round(close + atr * 3.0, 2)
        return TradeSignal(
            action="BUY",
            reason=(f"Follow BUY: RSI={rsi:.1f} in [{RSI_TREND_LOW},{RSI_TREND_HIGH}], "
                    f"above VWAP, bp={buy_pressure:.2f}"),
            stop_loss=stop, target=target, confidence=ctx.confidence,
        )

    # ── Signal: Follow momentum SELL ─────────────────────────────────────────
    if (ctx.stance == "Follow" and below_vwap
            and RSI_TREND_LOW <= rsi <= RSI_TREND_HIGH
            and buy_pressure < BP_SELL_MAX):
        stop   = round(close + atr * 1.5, 2)
        target = round(close - atr * 3.0, 2)
        return TradeSignal(
            action="SELL",
            reason=(f"Follow SELL: RSI={rsi:.1f} in [{RSI_TREND_LOW},{RSI_TREND_HIGH}], "
                    f"below VWAP, bp={buy_pressure:.2f}"),
            stop_loss=stop, target=target, confidence=ctx.confidence,
        )

    return TradeSignal(
        action="PASS",
        reason=(f"No clean setup: stance={ctx.stance}, RSI={rsi:.1f}, "
                f"{'above' if close>vwap else 'below'} VWAP, bp={buy_pressure:.2f}"),
        confidence=ctx.confidence,
    )
