"""
ai_engine/game_theorist_v2.py
------------------------------
Fix 3: Migrated AI Engine — google-genai SDK + Macro-Strategist Architecture.

Two critical changes from v1:

A) SDK Migration: google.generativeai → google.genai
   - Native Pydantic model support eliminates all JSON parsing errors.
   - Uses gemini-2.5-flash (faster, cheaper, better structured output).
   - response.parsed gives a typed object directly — no json.loads() needed.

B) Architectural shift: Micro-Manager → Macro-Strategist
   - OLD: AI called on every 1-min candle (every 4s) → latency bottleneck.
   - NEW: AI runs on a 15-min schedule OR on volume anomaly trigger.
   - AI declares a MarketRegime (e.g. "HIGH_VOL_TRENDING").
   - The Polars engine executes trades instantly (<10ms) using regime-specific
     thresholds, without waiting for LLM permission on every tick.

MarketRegime output:
  regime          : TRENDING_BULL | TRENDING_BEAR | RANGING | HIGH_VOL_BREAKOUT | AVOID
  trap_bias       : int 0-100 (overall session trap probability)
  confidence      : int 0-100
  rsi_threshold   : float (override RSI OB/OS level for this regime)
  vwap_weight     : float 0-1 (how much to weight VWAP signal in this regime)
  reasoning       : str

Usage:
    engine = GameTheoryEngineV2()
    # Called every 15 minutes or on volume spike:
    regime = await engine.evaluate_regime(news_headlines, session_technicals)
    # Called on every 1-min candle (pure Python, <1ms):
    signal = evaluate_trade_signal(technicals, regime)
"""

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, Field

from config.settings import GEMINI_API_KEY

logger = logging.getLogger(__name__)

# ── New SDK ───────────────────────────────────────────────────────────────────
try:
    from google import genai
    from google.genai import types as genai_types
    _GENAI_AVAILABLE = bool(GEMINI_API_KEY)
except ImportError:
    _GENAI_AVAILABLE = False
    logger.warning("google-genai not installed. Run: pip install google-genai")

GEMINI_MODEL    = "gemini-2.5-flash"
REGIME_INTERVAL = 15 * 60   # seconds between regime evaluations (15 min)
API_TIMEOUT_S   = 15.0


# ── Pydantic output schema ────────────────────────────────────────────────────

class MarketRegime(BaseModel):
    """
    Macro market regime declared by the AI every 15 minutes.
    The Polars execution engine uses these thresholds directly.
    """
    regime: str = Field(
        description="One of: TRENDING_BULL, TRENDING_BEAR, RANGING, HIGH_VOL_BREAKOUT, AVOID"
    )
    trap_bias: int = Field(
        ge=0, le=100,
        description="Overall session trap probability 0-100. High = institutions likely trapping retail."
    )
    confidence: int = Field(
        ge=0, le=100,
        description="AI confidence in this regime assessment 0-100."
    )
    rsi_threshold: float = Field(
        ge=50.0, le=90.0,
        description="RSI overbought threshold to use in this regime. Higher in trending markets."
    )
    vwap_weight: float = Field(
        ge=0.0, le=1.0,
        description="How strongly to weight VWAP signal. 1.0 = VWAP is primary filter."
    )
    reasoning: str = Field(
        description="One-sentence rationale for this regime declaration."
    )


# Safe fallback — returned when API is unavailable
REGIME_FALLBACK = MarketRegime(
    regime="AVOID",
    trap_bias=100,
    confidence=0,
    rsi_threshold=70.0,
    vwap_weight=1.0,
    reasoning="Fallback: AI unavailable. Defaulting to AVOID to protect capital.",
)

VALID_REGIMES = {"TRENDING_BULL", "TRENDING_BEAR", "RANGING", "HIGH_VOL_BREAKOUT", "AVOID"}

_SYSTEM_PROMPT = """You are a macro market regime analyst for Indian equity markets (NSE/BSE).
Your job is to assess the CURRENT SESSION'S overall character every 15 minutes.
You are NOT evaluating individual trades — you are setting the strategic context
that the execution engine will use for the next 15 minutes.

Regime definitions:
  TRENDING_BULL    : Strong uptrend, institutions accumulating, breakouts are real.
  TRENDING_BEAR    : Strong downtrend, distribution phase, bounces are traps.
  RANGING          : Price oscillating between support/resistance, fade extremes.
  HIGH_VOL_BREAKOUT: Unusual volume spike, potential regime change, high uncertainty.
  AVOID            : News-driven chaos, earnings, RBI policy day — do not trade.

Rules:
  - trap_bias > 70 means retail is likely being trapped. Set regime to AVOID or RANGING.
  - In TRENDING regimes, raise rsi_threshold to 75-80 (trends can stay overbought longer).
  - In RANGING regimes, lower rsi_threshold to 65 (mean-revert earlier).
  - vwap_weight = 1.0 in trending markets (VWAP is the key level).
  - vwap_weight = 0.5 in ranging markets (price oscillates around VWAP).
Respond ONLY with the JSON object matching the schema."""


def _build_regime_prompt(headlines: list[str], session_stats: dict) -> str:
    """Build the 15-minute regime evaluation prompt."""
    headline_block = "\n".join(f"  - {h}" for h in headlines[:5]) if headlines else "  - No major headlines."

    return f"""SESSION SNAPSHOT ({datetime.now(timezone.utc).strftime('%H:%M UTC')}):

RECENT NEWS HEADLINES:
{headline_block}

SESSION TECHNICAL SUMMARY:
  Instruments tracked : {session_stats.get('instrument_count', 0)}
  Avg RSI (session)   : {session_stats.get('avg_rsi', 50):.1f}
  % above VWAP        : {session_stats.get('pct_above_vwap', 50):.0f}%
  Avg buy pressure    : {session_stats.get('avg_buy_pressure', 0.5):.2f}
  Avg OBI             : {session_stats.get('avg_obi', 0):.4f}
  Session high/low    : {session_stats.get('session_high', 0):.2f} / {session_stats.get('session_low', 0):.2f}
  Volume vs avg       : {session_stats.get('volume_ratio', 1.0):.2f}x normal

Declare the current market regime for the next 15 minutes."""


class GameTheoryEngineV2:
    """
    Macro-Strategist AI Engine (google-genai SDK).

    Evaluates market regime every 15 minutes. The execution engine
    uses the cached regime for all intraday trade decisions between updates.

    Usage:
        engine = GameTheoryEngineV2()
        # In your 15-min scheduler:
        regime = await engine.evaluate_regime(headlines, session_stats)
        # In your 1-min candle handler (instant, no API call):
        current_regime = engine.get_current_regime()
    """

    def __init__(self, api_key: Optional[str] = None):
        key = api_key or GEMINI_API_KEY
        if not key:
            raise ValueError("GEMINI_API_KEY not set.")

        if _GENAI_AVAILABLE:
            self._client = genai.Client(api_key=key)
        else:
            self._client = None

        self._current_regime: MarketRegime = REGIME_FALLBACK
        self._last_eval_ts:   float        = 0.0
        self._lock = asyncio.Lock()
        logger.info("GameTheoryEngineV2 initialised (model=%s)", GEMINI_MODEL)

    # ── Public API ────────────────────────────────────────────────────────────

    def get_current_regime(self) -> MarketRegime:
        """
        Returns the cached regime. Called on every 1-min candle.
        Zero latency — just a dict read.
        """
        return self._current_regime

    def is_regime_stale(self) -> bool:
        """True if the regime hasn't been updated in > REGIME_INTERVAL seconds."""
        return (time.monotonic() - self._last_eval_ts) > REGIME_INTERVAL

    async def evaluate_regime(
        self,
        headlines:     list[str],
        session_stats: dict,
        force:         bool = False,
    ) -> MarketRegime:
        """
        Call Gemini to declare the current market regime.
        Skips the call if the cached regime is still fresh (< 15 min old),
        unless force=True.

        Args:
            headlines:     List of recent news headline strings.
            session_stats: Aggregated session metrics from FeatureEngine.
            force:         Force a new evaluation even if cache is fresh.

        Returns:
            MarketRegime (always valid — falls back to AVOID on error).
        """
        if not force and not self.is_regime_stale():
            logger.debug("Regime cache fresh — skipping API call.")
            return self._current_regime

        async with self._lock:
            # Double-check after acquiring lock
            if not force and not self.is_regime_stale():
                return self._current_regime

            regime = await self._call_gemini(headlines, session_stats)
            self._current_regime = regime
            self._last_eval_ts   = time.monotonic()
            logger.info(
                "Regime updated: %s | trap=%d | conf=%d | rsi_thresh=%.1f",
                regime.regime, regime.trap_bias, regime.confidence, regime.rsi_threshold,
            )
            return regime

    # ── Internal ──────────────────────────────────────────────────────────────

    async def _call_gemini(
        self,
        headlines:     list[str],
        session_stats: dict,
    ) -> MarketRegime:
        """Call Gemini with Pydantic schema — no JSON parsing needed."""
        if not _GENAI_AVAILABLE or not self._client:
            logger.warning("google-genai unavailable — returning AVOID fallback.")
            return MarketRegime(**REGIME_FALLBACK.model_dump())

        prompt = _build_regime_prompt(headlines, session_stats)

        try:
            response = await asyncio.wait_for(
                asyncio.to_thread(
                    self._client.models.generate_content,
                    model=GEMINI_MODEL,
                    contents=prompt,
                    config=genai_types.GenerateContentConfig(
                        system_instruction=_SYSTEM_PROMPT,
                        response_mime_type="application/json",
                        response_schema=MarketRegime,
                        temperature=0.2,
                        max_output_tokens=256,
                    ),
                ),
                timeout=API_TIMEOUT_S,
            )

            # Native Pydantic parsing — no json.loads(), no KeyError risk
            regime = response.parsed
            if not isinstance(regime, MarketRegime):
                raise ValueError(f"Unexpected response type: {type(regime)}")

            # Validate regime string
            if regime.regime not in VALID_REGIMES:
                logger.warning("Invalid regime '%s' — coercing to AVOID.", regime.regime)
                regime.regime = "AVOID"

            return regime

        except asyncio.TimeoutError:
            logger.error("Gemini regime call timed out after %.1fs", API_TIMEOUT_S)
        except Exception as exc:
            logger.error("Gemini regime call failed: %s", exc)

        return MarketRegime(**REGIME_FALLBACK.model_dump())
