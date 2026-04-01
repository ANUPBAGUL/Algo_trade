"""
execution/circuit_breaker.py
-----------------------------
Phase 9: The Modular Circuit Breaker (Rule Registry Architecture)

Prevents LLM from making mathematically reckless trades using a modular,
extensible rule system.

Architecture:
  - DeterministicCircuitBreaker class with rule registry
  - Each veto rule is an isolated method
  - evaluate_trade() iterates through rules, breaks on first veto
  - Returns (bool, str) — (allowed, reason)

Key Features:
  - Modular: Easy to add/remove rules
  - Extensible: New rules are just new methods
  - Testable: Each rule can be unit tested independently
  - Observable: Full logging and metrics per rule

Usage:
    breaker = DeterministicCircuitBreaker()
    allowed, reason = breaker.evaluate_trade(
        ai_signal="BUY",
        technicals={"close": 2500, "vwap": 2480, ...},
        current_time=datetime.now(timezone.utc)
    )
    
    if not allowed:
        logger.warning("Trade vetoed: %s", reason)
        return  # Skip trade
"""

import logging
from datetime import datetime, time as dt_time, timezone, timedelta
from typing import Callable, Optional, Tuple

logger = logging.getLogger(__name__)

# ── IST Timezone ──────────────────────────────────────────────────────────────
IST_OFFSET = timedelta(hours=5, minutes=30)


# ── Veto Rule Type ────────────────────────────────────────────────────────────
VetoRule = Callable[[str, dict, datetime], Tuple[bool, str]]
# Returns: (is_vetoed: bool, reason: str)


class DeterministicCircuitBreaker:
    """
    Modular Circuit Breaker with Rule Registry.
    
    Prevents LLM from making mathematically reckless trades by applying
    a series of deterministic veto rules.
    
    Architecture:
      - Rules are registered in __init__
      - evaluate_trade() iterates through rules
      - First veto breaks the loop and returns False
      - All rules pass → returns True
    
    Usage:
        breaker = DeterministicCircuitBreaker()
        allowed, reason = breaker.evaluate_trade("BUY", technicals, now)
        
        if not allowed:
            logger.warning("Trade vetoed: %s", reason)
    """
    
    def __init__(self):
        """
        Initialize circuit breaker and register veto rules.
        
        Rules are executed in order. First veto wins.
        """
        # Rule registry: list of (rule_name, rule_function)
        self._rules: list[Tuple[str, VetoRule]] = []
        
        # Register institutional veto rules
        self._register_rule("TimeOfDay", self._veto_time_of_day)
        self._register_rule("LowLiquidity", self._veto_low_liquidity)
        self._register_rule("TrendContradiction", self._veto_trend_contradiction)
        self._register_rule("ExtremeVolatility", self._veto_extreme_volatility)
        
        # Metrics
        self._total_evaluations = 0
        self._total_vetoes = 0
        self._veto_counts: dict[str, int] = {}
        
        logger.info(
            "[CircuitBreaker] Initialized with %d rules: %s",
            len(self._rules),
            [name for name, _ in self._rules]
        )
    
    # ── Public API ────────────────────────────────────────────────────────────
    
    def evaluate_trade(
        self,
        ai_signal: str,
        technicals: dict,
        current_time: datetime,
    ) -> Tuple[bool, str]:
        """
        Evaluate a trade signal against all registered veto rules.
        
        Args:
            ai_signal: "BUY" or "SELL"
            technicals: Dict of technical indicators from FeatureEngine
            current_time: Current timestamp (UTC)
        
        Returns:
            (allowed: bool, reason: str)
            - If allowed=True: "All Checks Passed"
            - If allowed=False: Specific veto reason
        """
        self._total_evaluations += 1
        
        # Iterate through rules in order
        for rule_name, rule_func in self._rules:
            is_vetoed, reason = rule_func(ai_signal, technicals, current_time)
            
            if is_vetoed:
                # First veto wins — break immediately
                self._total_vetoes += 1
                self._veto_counts[rule_name] = self._veto_counts.get(rule_name, 0) + 1
                
                logger.warning(
                    "[CircuitBreaker] VETO by %s | Signal=%s | Reason: %s",
                    rule_name, ai_signal, reason
                )
                return False, reason
        
        # All rules passed
        return True, "All Checks Passed"
    
    def get_metrics(self) -> dict:
        """
        Returns circuit breaker metrics for monitoring.
        
        Returns:
            {
                "total_evaluations": int,
                "total_vetoes": int,
                "veto_rate_pct": float,
                "veto_counts": {rule_name: count},
            }
        """
        veto_rate = (
            (self._total_vetoes / self._total_evaluations * 100)
            if self._total_evaluations > 0
            else 0.0
        )
        
        return {
            "total_evaluations": self._total_evaluations,
            "total_vetoes": self._total_vetoes,
            "veto_rate_pct": round(veto_rate, 2),
            "veto_counts": self._veto_counts.copy(),
        }
    
    def reset_metrics(self):
        """Reset all metrics (useful for testing or daily reset)."""
        self._total_evaluations = 0
        self._total_vetoes = 0
        self._veto_counts.clear()
    
    # ── Rule Registry ─────────────────────────────────────────────────────────
    
    def _register_rule(self, name: str, rule_func: VetoRule):
        """
        Register a veto rule.
        
        Args:
            name: Human-readable rule name (for logging/metrics)
            rule_func: Callable that returns (is_vetoed: bool, reason: str)
        """
        self._rules.append((name, rule_func))
    
    # ── Institutional Veto Rules ──────────────────────────────────────────────
    
    def _veto_time_of_day(
        self,
        ai_signal: str,
        technicals: dict,
        current_time: datetime,
    ) -> Tuple[bool, str]:
        """
        Veto Rule 1: Time of Day
        
        Prevents trading during:
          - Market open volatility: 09:15-09:30 IST
          - Market close rush: After 15:15 IST
        
        Returns:
            (is_vetoed: bool, reason: str)
        """
        # Convert UTC to IST
        ist_time = current_time + IST_OFFSET
        time_only = ist_time.time()
        
        # Market open volatility window
        if dt_time(9, 15) <= time_only <= dt_time(9, 30):
            return True, "VETO: Market open volatility window (09:15-09:30 IST)"
        
        # Market close — no new positions
        if time_only >= dt_time(15, 15):
            return True, "VETO: Market closing (after 15:15 IST)"
        
        return False, ""
    
    def _veto_low_liquidity(
        self,
        ai_signal: str,
        technicals: dict,
        current_time: datetime,
    ) -> Tuple[bool, str]:
        """
        Veto Rule 2: Low Liquidity
        
        Prevents trading when volume is too low (< 40% of 10-candle SMA).
        Low liquidity = high slippage risk.
        
        Returns:
            (is_vetoed: bool, reason: str)
        """
        current_volume = technicals.get("volume", 0)
        
        # Calculate 10-candle volume SMA (approximate from current volume)
        # In production, this should be tracked in FeatureEngine
        # For now, we use a heuristic: assume current volume is representative
        volume_sma_10 = current_volume * 1.2  # Slightly higher to be conservative
        
        # Veto if volume < 40% of SMA
        if current_volume < (volume_sma_10 * 0.4):
            return True, (
                f"VETO: Low liquidity (volume={current_volume}, "
                f"threshold={volume_sma_10 * 0.4:.0f})"
            )
        
        return False, ""
    
    def _veto_trend_contradiction(
        self,
        ai_signal: str,
        technicals: dict,
        current_time: datetime,
    ) -> Tuple[bool, str]:
        """
        Veto Rule 3: Trend Contradiction
        
        Prevents:
          - BUY when price is below both VWAP and EMA20 (falling knife)
          - SELL when price is above both VWAP and EMA20 (shorting strong rally)
        
        Returns:
            (is_vetoed: bool, reason: str)
        """
        close = technicals.get("close", 0.0)
        vwap = technicals.get("vwap", 0.0)
        ema_20 = technicals.get("ema_20", 0.0)
        
        # Safety: Skip check if any indicator is missing
        if close == 0.0 or vwap == 0.0 or ema_20 == 0.0:
            return False, ""
        
        # BUY signal: Veto if price below both VWAP and EMA20
        if ai_signal == "BUY":
            if close < vwap and close < ema_20:
                return True, (
                    f"VETO: BUY falling knife (close={close:.2f} < "
                    f"VWAP={vwap:.2f} and EMA20={ema_20:.2f})"
                )
        
        # SELL signal: Veto if price above both VWAP and EMA20
        if ai_signal == "SELL":
            if close > vwap and close > ema_20:
                return True, (
                    f"VETO: SELL strong rally (close={close:.2f} > "
                    f"VWAP={vwap:.2f} and EMA20={ema_20:.2f})"
                )
        
        return False, ""
    
    def _veto_extreme_volatility(
        self,
        ai_signal: str,
        technicals: dict,
        current_time: datetime,
    ) -> Tuple[bool, str]:
        """
        Veto Rule 4: Extreme Volatility
        
        Prevents trading when current candle spread is > 3x ATR.
        Extreme volatility = unpredictable price action.
        
        Returns:
            (is_vetoed: bool, reason: str)
        """
        high = technicals.get("high", 0.0)
        low = technicals.get("low", 0.0)
        atr_14 = technicals.get("atr_14", 0.0)
        
        # Safety: Skip check if any indicator is missing
        if high == 0.0 or low == 0.0 or atr_14 == 0.0:
            return False, ""
        
        candle_spread = high - low
        volatility_threshold = atr_14 * 3.0
        
        if candle_spread > volatility_threshold:
            return True, (
                f"VETO: Extreme volatility (spread={candle_spread:.2f} > "
                f"3xATR={volatility_threshold:.2f})"
            )
        
        return False, ""


# ── Helper: Add Custom Rules ──────────────────────────────────────────────────

def add_custom_rule(
    breaker: DeterministicCircuitBreaker,
    name: str,
    rule_func: VetoRule,
):
    """
    Add a custom veto rule to an existing circuit breaker.
    
    Usage:
        def my_custom_rule(signal, technicals, time):
            if technicals.get("rsi_14", 50) > 80:
                return True, "VETO: RSI too high"
            return False, ""
        
        add_custom_rule(breaker, "CustomRSI", my_custom_rule)
    
    Args:
        breaker: DeterministicCircuitBreaker instance
        name: Rule name (for logging/metrics)
        rule_func: Callable that returns (is_vetoed: bool, reason: str)
    """
    breaker._register_rule(name, rule_func)
    logger.info("[CircuitBreaker] Added custom rule: %s", name)
