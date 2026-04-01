"""
ai_engine/game_theorist_claude.py
----------------------------------
Claude (Anthropic) AI Engine — Macro-Strategist Architecture.

Uses Anthropic's native async SDK for market regime analysis.
Claude Sonnet 4 provides high-quality structured reasoning with
reliable JSON output via assistant prefill.

Key design choices:
  - AsyncAnthropic client: true async, no thread-pool wrapper needed.
  - Assistant prefill '{{': forces Claude to emit raw JSON without
    markdown fences, eliminating the most common parsing failure mode.
  - Pydantic validation on every response: malformed fields are caught
    before they reach the execution engine.
  - Identical public API to GameTheoryEngineV2 and GrokGameTheoryEngine:
    get_current_regime(), is_regime_stale(), evaluate_regime().

MarketRegime output:
  regime          : TRENDING_BULL | TRENDING_BEAR | RANGING | HIGH_VOL_BREAKOUT | AVOID
  trap_bias       : int 0-100 (overall session trap probability)
  confidence      : int 0-100
  rsi_threshold   : float (override RSI OB/OS level for this regime)
  vwap_weight     : float 0-1 (how much to weight VWAP signal in this regime)
  reasoning       : str

Usage:
    engine = ClaudeGameTheoryEngine()
    regime = await engine.evaluate_regime(headlines, session_stats)
    current = engine.get_current_regime()  # cached, zero latency
"""

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, Field, ValidationError

from config.settings import ANTHROPIC_API_KEY

logger = logging.getLogger(__name__)

# ── Anthropic SDK ─────────────────────────────────────────────────────────────
try:
    from anthropic import AsyncAnthropic
    _ANTHROPIC_AVAILABLE = bool(ANTHROPIC_API_KEY)
except ImportError:
    _ANTHROPIC_AVAILABLE = False
    logger.warning("anthropic not installed. Run: pip install anthropic")

CLAUDE_MODEL    = "claude-sonnet-4-20250514"
REGIME_INTERVAL = 15 * 60   # 15 minutes between regime evaluations
API_TIMEOUT_S   = 20.0      # Claude can be slightly slower than Gemini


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
Your job is to assess the CURRENT SESSION's overall character every 15 minutes.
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

You MUST respond with ONLY a JSON object matching this exact schema:
{
  "regime": "TRENDING_BULL" | "TRENDING_BEAR" | "RANGING" | "HIGH_VOL_BREAKOUT" | "AVOID",
  "trap_bias": <int 0-100>,
  "confidence": <int 0-100>,
  "rsi_threshold": <float 50.0-90.0>,
  "vwap_weight": <float 0.0-1.0>,
  "reasoning": "<one sentence>"
}

No markdown, no explanation, no code fences. Just the JSON object."""


def _build_regime_prompt(headlines: list[str], session_stats: dict) -> str:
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


# ── JSON extraction ───────────────────────────────────────────────────────────

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _extract_json(text: str) -> dict:
    """
    Extract a JSON object from Claude's response.

    Handles three response patterns in order of likelihood:
      1. Raw JSON (from assistant prefill) — most common.
      2. JSON wrapped in markdown fences — fallback if prefill leaks.
      3. JSON embedded in prose — last resort regex extraction.

    Raises json.JSONDecodeError if no valid JSON found.
    """
    stripped = text.strip()

    # 1. Raw JSON (expected path with prefill)
    if stripped.startswith("{"):
        return json.loads(stripped)

    # 2. Markdown fenced block
    match = _JSON_BLOCK_RE.search(text)
    if match:
        return json.loads(match.group(1))

    # 3. Find first { ... } in the text
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return json.loads(text[start:end + 1])

    raise json.JSONDecodeError("No JSON object found in response", text, 0)


# ── Engine ────────────────────────────────────────────────────────────────────

class ClaudeGameTheoryEngine:
    """
    Macro-Strategist AI Engine (Anthropic Claude).

    Evaluates market regime every 15 minutes. The execution engine
    uses the cached regime for all intraday trade decisions between updates.

    Usage:
        engine = ClaudeGameTheoryEngine()
        regime = await engine.evaluate_regime(headlines, session_stats)
        current = engine.get_current_regime()
    """

    def __init__(self, api_key: Optional[str] = None):
        key = api_key or ANTHROPIC_API_KEY
        if not key:
            raise ValueError("ANTHROPIC_API_KEY not set in .env file.")

        if _ANTHROPIC_AVAILABLE:
            self._client = AsyncAnthropic(api_key=key)
        else:
            self._client = None

        self._current_regime: MarketRegime = REGIME_FALLBACK
        self._last_eval_ts: float = 0.0
        self._lock = asyncio.Lock()
        self._consecutive_errors: int = 0
        logger.info("ClaudeGameTheoryEngine initialised (model=%s)", CLAUDE_MODEL)

    # ── Public API ────────────────────────────────────────────────────────────

    def get_current_regime(self) -> MarketRegime:
        return self._current_regime

    def is_regime_stale(self) -> bool:
        return (time.monotonic() - self._last_eval_ts) > REGIME_INTERVAL

    async def evaluate_regime(
        self,
        headlines: list[str],
        session_stats: dict,
        force: bool = False,
    ) -> MarketRegime:
        if not force and not self.is_regime_stale():
            return self._current_regime

        async with self._lock:
            if not force and not self.is_regime_stale():
                return self._current_regime

            regime = await self._call_claude(headlines, session_stats)
            self._current_regime = regime
            self._last_eval_ts = time.monotonic()
            logger.info(
                "Regime updated: %s | trap=%d | conf=%d | rsi_thresh=%.1f",
                regime.regime, regime.trap_bias, regime.confidence, regime.rsi_threshold,
            )
            return regime

    # ── Internal ──────────────────────────────────────────────────────────────

    async def _call_claude(
        self,
        headlines: list[str],
        session_stats: dict,
    ) -> MarketRegime:
        if not _ANTHROPIC_AVAILABLE or not self._client:
            logger.warning("anthropic SDK unavailable — returning AVOID fallback.")
            return MarketRegime(**REGIME_FALLBACK.model_dump())

        prompt = _build_regime_prompt(headlines, session_stats)

        try:
            response = await asyncio.wait_for(
                self._client.messages.create(
                    model=CLAUDE_MODEL,
                    max_tokens=256,
                    temperature=0.2,
                    system=_SYSTEM_PROMPT,
                    messages=[
                        {"role": "user", "content": prompt},
                        # Prefill forces Claude to continue from '{',
                        # producing raw JSON without markdown fences.
                        {"role": "assistant", "content": "{"},
                    ],
                ),
                timeout=API_TIMEOUT_S,
            )

            # Reconstruct full JSON: prefill '{' + completion
            raw_text = "{" + response.content[0].text
            regime_dict = _extract_json(raw_text)
            regime = MarketRegime(**regime_dict)

            if regime.regime not in VALID_REGIMES:
                logger.warning("Invalid regime '%s' — coercing to AVOID.", regime.regime)
                regime.regime = "AVOID"

            self._consecutive_errors = 0
            logger.debug(
                "Claude API: %d input + %d output tokens",
                response.usage.input_tokens, response.usage.output_tokens,
            )
            return regime

        except asyncio.TimeoutError:
            self._consecutive_errors += 1
            logger.error("Claude regime call timed out after %.1fs", API_TIMEOUT_S)
        except json.JSONDecodeError as exc:
            self._consecutive_errors += 1
            logger.error("Claude returned invalid JSON: %s | raw: %s", exc, raw_text[:200])
        except ValidationError as exc:
            self._consecutive_errors += 1
            logger.error("Claude response failed schema validation: %s", exc)
        except Exception as exc:
            self._consecutive_errors += 1
            logger.error("Claude regime call failed: %s", exc)

        if self._consecutive_errors >= 3:
            logger.warning(
                "Claude: %d consecutive errors — regime will stay on fallback until recovery.",
                self._consecutive_errors,
            )

        return MarketRegime(**REGIME_FALLBACK.model_dump())
