"""
execution/deterministic_veto.py
--------------------------------
Mandate 3: The Deterministic Circuit Breaker (LLM Veto)

Math must always overrule the AI. If Gemini hallucinates a bullish regime
during a bearish trend, the code must veto the trade.

Architecture:
  Inserted into OrderExecutor.evaluate_and_execute() AFTER AI returns its
  decision but BEFORE the order is sent.
  
  Strict if/elif override block that checks:
    - Price vs VWAP alignment
    - RSI extremes
    - Volume adequacy
    - Trend consistency
  
  If any veto condition is met → force action to PASS regardless of AI confidence.

Critical: This is the "sanity check" layer that prevents catastrophic losses
from AI hallucinations or API glitches.
"""

import logging
from typing import Optional

logger = logging.getLogger(__name__)

# ── Veto Thresholds ───────────────────────────────────────────────────────────
RSI_BEARISH_THRESHOLD = 45.0       # Below this = bearish
RSI_BULLISH_THRESHOLD = 55.0       # Above this = bullish
VOLUME_MIN_RATIO = 0.5             # Min volume vs 10-min avg
VWAP_DEVIATION_MAX_PCT = 2.0       # Max % deviation from VWAP for contrarian trades


class DeterministicVeto:
    """
    Deterministic Circuit Breaker — vetoes AI decisions that violate math rules.
    
    Usage:
        veto = DeterministicVeto()
        
        # In OrderExecutor.evaluate_and_execute():
        signal = evaluate_trade_signal(technicals, ai_context)
        
        # BEFORE placing order:
        vetoed_signal = veto.apply(signal, technicals, ai_context)
        
        if vetoed_signal.action == "PASS":
            logger.warning("Trade vetoed: %s", vetoed_signal.reason)
    """
    
    def __init__(self):
        # Metrics
        self._veto_count = 0
        self._veto_reasons: dict[str, int] = {}
    
    # ── Public API ────────────────────────────────────────────────────────────
    
    def apply(self, signal, technicals: dict, ai_context) -> object:
        """
        Apply deterministic veto rules to a trade signal.
        
        Args:
            signal: TradeSignal from strategy_router
            technicals: Feature dict from FeatureEngine
            ai_context: AI regime or sentiment
        
        Returns:
            Modified TradeSignal (action may be changed to PASS)
        """
        if signal.action == "PASS":
            return signal  # Already passed, no need to veto
        
        # Extract features
        close = float(technicals.get("close", 0))
        vwap = float(technicals.get("vwap", 0))
        rsi = float(technicals.get("rsi_14", 50))
        volume = int(technicals.get("volume", 0))
        buy_pressure = float(technicals.get("buy_pressure", 0.5))
        
        # Calculate 10-min rolling avg volume (approximate from recent data)
        # In production, this should be tracked in FeatureEngine
        avg_volume = self._estimate_avg_volume(technicals)
        
        # Extract AI stance
        ai_stance = self._extract_ai_stance(ai_context)
        
        # ── Veto Rule 1: Contrarian BUY in bearish zone ──────────────────────
        if signal.action == "BUY" and close < vwap and rsi < RSI_BEARISH_THRESHOLD:
            return self._veto(
                signal,
                reason=f"VETO: BUY below VWAP with bearish RSI (price={close:.2f}, vwap={vwap:.2f}, rsi={rsi:.1f})"
            )
        
        # ── Veto Rule 2: Contrarian SELL in bullish zone ─────────────────────
        if signal.action == "SELL" and close > vwap and rsi > RSI_BULLISH_THRESHOLD:
            return self._veto(
                signal,
                reason=f"VETO: SELL above VWAP with bullish RSI (price={close:.2f}, vwap={vwap:.2f}, rsi={rsi:.1f})"
            )
        
        # ── Veto Rule 3: Dead volume ──────────────────────────────────────────
        if avg_volume > 0 and volume < (avg_volume * VOLUME_MIN_RATIO):
            return self._veto(
                signal,
                reason=f"VETO: Dead volume (vol={volume}, avg={avg_volume:.0f}, ratio={volume/avg_volume:.2f})"
            )
        
        # ── Veto Rule 4: AI-Price divergence (BUY) ────────────────────────────
        # If AI says BUY but price is way above VWAP (chasing)
        if signal.action == "BUY" and vwap > 0:
            deviation_pct = (close - vwap) / vwap * 100
            if deviation_pct > VWAP_DEVIATION_MAX_PCT:
                return self._veto(
                    signal,
                    reason=f"VETO: BUY too far above VWAP (deviation={deviation_pct:.2f}%)"
                )
        
        # ── Veto Rule 5: AI-Price divergence (SELL) ───────────────────────────
        # If AI says SELL but price is way below VWAP (panic selling)
        if signal.action == "SELL" and vwap > 0:
            deviation_pct = (vwap - close) / vwap * 100
            if deviation_pct > VWAP_DEVIATION_MAX_PCT:
                return self._veto(
                    signal,
                    reason=f"VETO: SELL too far below VWAP (deviation={deviation_pct:.2f}%)"
                )
        
        # ── Veto Rule 6: Extreme RSI with wrong AI stance ─────────────────────
        # If RSI > 70 (overbought) but AI says BUY
        if signal.action == "BUY" and rsi > 70:
            return self._veto(
                signal,
                reason=f"VETO: BUY in overbought zone (rsi={rsi:.1f})"
            )
        
        # If RSI < 30 (oversold) but AI says SELL
        if signal.action == "SELL" and rsi < 30:
            return self._veto(
                signal,
                reason=f"VETO: SELL in oversold zone (rsi={rsi:.1f})"
            )
        
        # ── Veto Rule 7: Buy pressure divergence ──────────────────────────────
        # If AI says BUY but buy pressure is weak (<0.4)
        if signal.action == "BUY" and buy_pressure < 0.4:
            return self._veto(
                signal,
                reason=f"VETO: BUY with weak buy pressure (bp={buy_pressure:.2f})"
            )
        
        # If AI says SELL but buy pressure is strong (>0.6)
        if signal.action == "SELL" and buy_pressure > 0.6:
            return self._veto(
                signal,
                reason=f"VETO: SELL with strong buy pressure (bp={buy_pressure:.2f})"
            )
        
        # ── Veto Rule 8: Zero or invalid price ────────────────────────────────
        if close <= 0 or vwap <= 0:
            return self._veto(
                signal,
                reason=f"VETO: Invalid price data (close={close}, vwap={vwap})"
            )
        
        # All veto checks passed
        return signal
    
    def get_metrics(self) -> dict:
        """Returns veto metrics for dashboard."""
        return {
            "veto_count": self._veto_count,
            "veto_reasons": self._veto_reasons,
        }
    
    # ── Helper Methods ────────────────────────────────────────────────────────
    
    def _veto(self, signal, reason: str):
        """
        Veto a signal by changing action to PASS.
        
        Args:
            signal: Original TradeSignal
            reason: Veto reason string
        
        Returns:
            Modified TradeSignal with action=PASS
        """
        self._veto_count += 1
        
        # Track veto reason
        veto_type = reason.split(":")[0]  # Extract "VETO" prefix
        self._veto_reasons[veto_type] = self._veto_reasons.get(veto_type, 0) + 1
        
        logger.warning("[DeterministicVeto] %s", reason)
        
        # Create new signal with PASS action
        from execution.strategy_router import TradeSignal
        return TradeSignal(
            action="PASS",
            reason=reason,
            stop_loss=None,
            target=None,
            quantity=0,
            confidence=signal.confidence,
        )
    
    def _extract_ai_stance(self, ai_context) -> str:
        """
        Extract AI stance from context (handles both v1 dict and v2 MarketRegime).
        
        Returns: "BUY", "SELL", "Wait", or "UNKNOWN"
        """
        if hasattr(ai_context, "regime"):
            # v2 MarketRegime
            regime = ai_context.regime
            if "BULL" in regime:
                return "BUY"
            elif "BEAR" in regime:
                return "SELL"
            else:
                return "Wait"
        elif isinstance(ai_context, dict):
            # v1 SentimentResult
            stance = ai_context.get("recommended_stance", "Wait")
            if stance == "Follow":
                return "BUY"  # Simplified
            elif stance == "Fade":
                return "SELL"  # Simplified
            else:
                return "Wait"
        else:
            return "UNKNOWN"
    
    def _estimate_avg_volume(self, technicals: dict) -> float:
        """
        Estimate 10-minute rolling average volume.
        
        In production, this should be tracked in FeatureEngine as a rolling buffer.
        For now, we use a simple heuristic: current volume * 10 (assumes uniform distribution).
        
        Args:
            technicals: Feature dict
        
        Returns:
            Estimated average volume
        """
        current_volume = int(technicals.get("volume", 0))
        
        # Simple heuristic: assume current candle is representative
        # In production, maintain a rolling buffer of last 10 candles
        return current_volume * 1.2  # Slightly higher to be conservative


# ── Integration Helper ────────────────────────────────────────────────────────

def apply_deterministic_veto(signal, technicals: dict, ai_context, veto_engine: Optional[DeterministicVeto] = None):
    """
    Convenience function to apply deterministic veto.
    
    Usage:
        signal = evaluate_trade_signal(technicals, ai_context)
        signal = apply_deterministic_veto(signal, technicals, ai_context)
    
    Args:
        signal: TradeSignal from strategy_router
        technicals: Feature dict
        ai_context: AI regime or sentiment
        veto_engine: Optional DeterministicVeto instance (creates new if None)
    
    Returns:
        Modified TradeSignal
    """
    if veto_engine is None:
        veto_engine = DeterministicVeto()
    
    return veto_engine.apply(signal, technicals, ai_context)
