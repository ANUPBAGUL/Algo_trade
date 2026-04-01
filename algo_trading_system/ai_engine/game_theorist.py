"""
ai_engine/game_theorist.py
--------------------------
Pillar 3 — Module A: AI Game-Theory & Sentiment Engine.

Responsibilities:
  - Accept a live news headline + latest feature dict (from FeatureEngine).
  - Build a structured prompt and call the Gemini API asynchronously.
  - Return a strictly typed SentimentResult dict — NEVER a raw string.
  - On any failure (rate limit, timeout, parse error), return SAFE_FALLBACK
    so the execution layer defaults to "Wait" instead of a blind trade.

Design decisions:
  - Gemini SDK is synchronous → wrapped in asyncio.to_thread() to avoid
    blocking the WebSocket event loop.
  - _RateLimiter enforces a minimum inter-call gap (default 4s) to stay
    within Gemini free-tier limits (15 RPM). Paid tier: set MIN_CALL_GAP_S=1.
  - asyncio.Lock ensures only one in-flight Gemini call at a time per engine
    instance; concurrent candle events queue up rather than hammering the API.
  - Retry logic: up to MAX_RETRIES attempts with exponential backoff on 429.
  - response_mime_type="application/json" forces Gemini to emit valid JSON.
    A Pydantic-style schema dict is passed as response_schema for extra safety.

Output schema (SentimentResult):
  headline_sentiment        : "Positive" | "Negative" | "Neutral"
  retail_expected_action    : free-text description of likely retail behaviour
  institutional_expected_action : free-text description of likely smart-money move
  is_trap_probability       : int 0–100  (100 = almost certainly a trap)
  recommended_stance        : "Fade" | "Follow" | "Wait"
  confidence_score          : int 0–100
  reasoning                 : one-sentence rationale (for DB logging / dashboard)

Integration:
  engine = GameTheoryEngine(api_key)
  result = await engine.evaluate_market_context(headline, feature_dict)
  # result is always a valid SentimentResult dict — never raises
"""

import asyncio
import json
import logging
import time
from typing import Optional, TypedDict

import google.generativeai as genai
from google.api_core.exceptions import ResourceExhausted, DeadlineExceeded, GoogleAPIError

from config.settings import GEMINI_API_KEY

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

MIN_CALL_GAP_S: float = 4.0      # seconds between calls (15 RPM free tier)
MAX_RETRIES: int = 3
BASE_BACKOFF_S: float = 5.0      # first retry wait; doubles each attempt
API_TIMEOUT_S: float = 12.0      # wall-clock timeout for one Gemini call
GEMINI_MODEL: str = "gemini-1.5-flash"   # fast + cheap; swap to gemini-1.5-pro for depth

# ── Output Type ───────────────────────────────────────────────────────────────

class SentimentResult(TypedDict):
    headline_sentiment:           str   # Positive | Negative | Neutral
    retail_expected_action:       str
    institutional_expected_action: str
    is_trap_probability:          int   # 0–100
    recommended_stance:           str   # Fade | Follow | Wait
    confidence_score:             int   # 0–100
    reasoning:                    str

# Returned on any unrecoverable error — execution layer must treat as "do nothing"
SAFE_FALLBACK: SentimentResult = {
    "headline_sentiment":           "Neutral",
    "retail_expected_action":       "Unknown — API unavailable",
    "institutional_expected_action":"Unknown — API unavailable",
    "is_trap_probability":          100,
    "recommended_stance":           "Wait",
    "confidence_score":             0,
    "reasoning":                    "Fallback: Gemini API call failed or timed out.",
}

# ── Gemini response_schema (mirrors SentimentResult) ─────────────────────────
# Passed to generation_config to enforce structure at the model level.

_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "headline_sentiment":           {"type": "string", "enum": ["Positive", "Negative", "Neutral"]},
        "retail_expected_action":       {"type": "string"},
        "institutional_expected_action":{"type": "string"},
        "is_trap_probability":          {"type": "integer"},
        "recommended_stance":           {"type": "string", "enum": ["Fade", "Follow", "Wait"]},
        "confidence_score":             {"type": "integer"},
        "reasoning":                    {"type": "string"},
    },
    "required": [
        "headline_sentiment", "retail_expected_action",
        "institutional_expected_action", "is_trap_probability",
        "recommended_stance", "confidence_score", "reasoning",
    ],
}

# ── System Prompt ─────────────────────────────────────────────────────────────

_SYSTEM_PROMPT = """You are an elite quantitative analyst and game-theory strategist \
specialising in Indian equity markets (NSE/BSE). Your role is to analyse a news \
headline in the context of live technical data and determine the most likely \
institutional vs retail behaviour dynamic.

Rules:
1. Retail traders are momentum-driven and react emotionally to headlines.
2. Institutional players (smart money) often use retail FOMO/panic to build \
   or exit positions at better prices — this is a "trap".
3. A "Fade" stance means trade AGAINST the headline's obvious direction \
   (institutional trap likely).
4. A "Follow" stance means trade WITH the headline direction \
   (genuine momentum, institutions accumulating).
5. A "Wait" stance means the signal is ambiguous or risk is too high.
6. Your confidence_score must reflect how unambiguous the setup is.
7. is_trap_probability must be high (>60) when price is already extended \
   (RSI > 70 or < 30) AND the headline pushes further in that direction.
8. You must respond ONLY with the JSON object. No markdown, no explanation outside JSON."""

# ── Rate Limiter ──────────────────────────────────────────────────────────────

class _RateLimiter:
    """Token-bucket style rate limiter. Enforces MIN_CALL_GAP_S between calls."""

    def __init__(self, min_gap_s: float = MIN_CALL_GAP_S):
        self._min_gap = min_gap_s
        self._last_call: float = 0.0

    async def acquire(self):
        """Async sleep until the minimum gap since the last call has elapsed."""
        elapsed = time.monotonic() - self._last_call
        wait = self._min_gap - elapsed
        if wait > 0:
            logger.debug("Rate limiter: waiting %.2fs", wait)
            await asyncio.sleep(wait)
        self._last_call = time.monotonic()

# ── Prompt Builder ────────────────────────────────────────────────────────────

def _build_user_prompt(headline: str, technicals: dict) -> str:
    """
    Injects the live feature snapshot into the user turn.
    Keeps the prompt compact — only the fields the LLM needs for reasoning.
    """
    close   = technicals.get("close", 0)
    vwap    = technicals.get("vwap", 0)
    rsi     = technicals.get("rsi_14", 50)
    atr     = technicals.get("atr_14", 0)
    poc     = technicals.get("poc_price", 0)
    bp      = technicals.get("buy_pressure", 0.5)
    obi     = technicals.get("obi", 0)
    symbol  = technicals.get("instrument_key", "UNKNOWN")

    price_vs_vwap = "ABOVE" if close > vwap else "BELOW"
    price_vs_poc  = "ABOVE" if close > poc  else "BELOW"

    rsi_label = (
        "OVERBOUGHT" if rsi > 70 else
        "OVERSOLD"   if rsi < 30 else
        "NEUTRAL"
    )

    return f"""INSTRUMENT: {symbol}
NEWS HEADLINE: "{headline}"

LIVE TECHNICALS (1-min candle snapshot):
  Price:         ₹{close:.2f}  ({price_vs_vwap} VWAP of ₹{vwap:.2f})
  RSI(14):       {rsi:.1f}  [{rsi_label}]
  ATR(14):       {atr:.2f}  (current volatility)
  Volume POC:    ₹{poc:.2f}  (price is {price_vs_poc} session POC)
  Buy Pressure:  {bp:.2f}  (0=all selling, 1=all buying)
  OBI:           {obi:.4f}  (order book imbalance, +ve=bid heavy)

Analyse the game-theory dynamic. Who is likely being trapped? \
What is the smart-money play? Respond with the JSON object only."""


# ── Game Theory Engine ────────────────────────────────────────────────────────

class GameTheoryEngine:
    """
    Async AI sentiment and game-theory engine backed by Gemini.

    Usage:
        engine = GameTheoryEngine()                          # uses GEMINI_API_KEY from settings
        result = await engine.evaluate_market_context(
            headline="RBI hikes repo rate by 25bps",
            technicals=feature_engine.get_latest("NSE_EQ|RELIANCE"),
        )
        # result: SentimentResult dict — always valid, never raises

    Thread safety:
        asyncio.Lock prevents concurrent API calls from the same instance.
        Safe to share one instance across multiple instrument coroutines.
    """

    def __init__(self, api_key: Optional[str] = None, model: str = GEMINI_MODEL):
        key = api_key or GEMINI_API_KEY
        if not key:
            raise ValueError("GEMINI_API_KEY not set. Add it to .env or pass api_key=.")

        genai.configure(api_key=key)
        self._model = genai.GenerativeModel(
            model_name=model,
            system_instruction=_SYSTEM_PROMPT,
            generation_config=genai.GenerationConfig(
                response_mime_type="application/json",
                response_schema=_RESPONSE_SCHEMA,
                temperature=0.2,      # low temp = more deterministic JSON
                max_output_tokens=512,
            ),
        )
        self._lock = asyncio.Lock()
        self._rate_limiter = _RateLimiter()
        logger.info("GameTheoryEngine initialised (model=%s)", model)

    # ── Public API ────────────────────────────────────────────────────────────

    async def evaluate_market_context(
        self,
        headline: str,
        technicals: dict,
    ) -> SentimentResult:
        """
        Main entry point. Non-blocking — runs Gemini call in a thread pool.

        Args:
            headline:    Raw news headline string.
            technicals:  Feature dict from FeatureEngine.get_latest().

        Returns:
            SentimentResult dict. On any failure returns SAFE_FALLBACK.
        """
        async with self._lock:
            await self._rate_limiter.acquire()
            return await self._call_with_retry(headline, technicals)

    # ── Internal ──────────────────────────────────────────────────────────────

    async def _call_with_retry(
        self,
        headline: str,
        technicals: dict,
    ) -> SentimentResult:
        """Retry loop with exponential backoff on rate-limit errors."""
        prompt = _build_user_prompt(headline, technicals)
        backoff = BASE_BACKOFF_S

        for attempt in range(1, MAX_RETRIES + 1):
            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(self._sync_call, prompt),
                    timeout=API_TIMEOUT_S,
                )
                logger.info(
                    "Gemini response [attempt %d]: stance=%s confidence=%d trap=%d",
                    attempt,
                    result.get("recommended_stance"),
                    result.get("confidence_score", 0),
                    result.get("is_trap_probability", 0),
                )
                return result

            except ResourceExhausted:
                logger.warning("Gemini rate limit (429) — attempt %d/%d, backoff %.1fs",
                               attempt, MAX_RETRIES, backoff)
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(backoff)
                    backoff *= 2

            except asyncio.TimeoutError:
                logger.error("Gemini call timed out after %.1fs (attempt %d/%d)",
                             API_TIMEOUT_S, attempt, MAX_RETRIES)
                break   # timeout is not retryable — return fallback immediately

            except (DeadlineExceeded, GoogleAPIError) as exc:
                logger.error("Gemini API error (attempt %d/%d): %s", attempt, MAX_RETRIES, exc)
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(backoff)
                    backoff *= 2

            except (json.JSONDecodeError, KeyError, ValueError) as exc:
                logger.error("JSON parse error from Gemini response: %s", exc)
                break   # malformed JSON — no point retrying same prompt

        logger.critical("All Gemini attempts failed — returning SAFE_FALLBACK")
        return dict(SAFE_FALLBACK)

    def _sync_call(self, prompt: str) -> SentimentResult:
        """
        Synchronous Gemini call — executed inside asyncio.to_thread().
        Parses and validates the JSON response.
        Raises json.JSONDecodeError or KeyError on malformed output.
        """
        response = self._model.generate_content(prompt)
        raw_text = response.text.strip()

        # Strip accidental markdown fences if model ignores mime_type hint
        if raw_text.startswith("```"):
            raw_text = raw_text.split("```")[1]
            if raw_text.startswith("json"):
                raw_text = raw_text[4:]

        data: dict = json.loads(raw_text)

        # Clamp integer fields to valid ranges
        data["is_trap_probability"] = max(0, min(100, int(data["is_trap_probability"])))
        data["confidence_score"]    = max(0, min(100, int(data["confidence_score"])))

        # Validate enum fields — coerce to safe defaults if model drifts
        if data.get("recommended_stance") not in ("Fade", "Follow", "Wait"):
            logger.warning("Unexpected stance '%s' — coercing to Wait", data.get("recommended_stance"))
            data["recommended_stance"] = "Wait"

        if data.get("headline_sentiment") not in ("Positive", "Negative", "Neutral"):
            data["headline_sentiment"] = "Neutral"

        return data  # type: ignore[return-value]
