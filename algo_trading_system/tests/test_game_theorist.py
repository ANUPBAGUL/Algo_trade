"""
tests/test_game_theorist.py
----------------------------
Test suite for ai_engine/game_theorist.py.

Tests:
  1. SAFE_FALLBACK structure — all required keys present and valid.
  2. Prompt builder — correct RSI labels and price-vs-VWAP logic.
  3. Fallback on timeout — mock a slow API call, verify fallback returned.
  4. Fallback on rate limit (429) — mock ResourceExhausted, verify fallback.
  5. JSON coercion — out-of-range integers and bad enum values are clamped.
  6. LIVE API test — real Gemini call with mock headline + technicals.
     Skipped automatically if GEMINI_API_KEY is not set.

Run:
    python tests/test_game_theorist.py
  or:
    python -m pytest tests/test_game_theorist.py -v -s
"""

import asyncio
import json
import os
import sys
import time
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ai_engine.game_theorist import (
    GameTheoryEngine,
    SAFE_FALLBACK,
    SentimentResult,
    _build_user_prompt,
    _RateLimiter,
)
from config.settings import GEMINI_API_KEY

# ── Mock Technicals ───────────────────────────────────────────────────────────

MOCK_TECHNICALS_BEARISH = {
    "instrument_key": "NSE_EQ|RELIANCE",
    "close":    2450.75,
    "vwap":     2480.00,   # price BELOW vwap → bearish
    "rsi_14":   28.5,      # OVERSOLD
    "atr_14":   18.3,
    "poc_price":2460.00,
    "buy_pressure": 0.28,  # sell-dominant
    "obi":     -0.0032,    # ask-heavy
}

MOCK_TECHNICALS_BULLISH = {
    "instrument_key": "NSE_EQ|INFY",
    "close":    1820.50,
    "vwap":     1795.00,   # price ABOVE vwap → bullish
    "rsi_14":   72.4,      # OVERBOUGHT
    "atr_14":   12.1,
    "poc_price":1800.00,
    "buy_pressure": 0.81,
    "obi":      0.0051,
}

MOCK_TECHNICALS_NEUTRAL = {
    "instrument_key": "NSE_EQ|TCS",
    "close":    3500.00,
    "vwap":     3498.00,
    "rsi_14":   51.0,
    "atr_14":   9.5,
    "poc_price":3495.00,
    "buy_pressure": 0.52,
    "obi":      0.0001,
}

MOCK_HEADLINES = {
    "rate_hike":   "RBI unexpectedly hikes repo rate by 25 bps — markets in shock",
    "it_results":  "Infosys Q2 results beat estimates; revenue guidance raised to 5-7%",
    "global_sell": "US Fed signals higher-for-longer rates; global sell-off accelerates",
    "reliance_buy":"Reliance Industries announces ₹75,000 Cr buyback programme",
}


# ── Test 1: SAFE_FALLBACK structure ───────────────────────────────────────────

def test_safe_fallback_structure():
    required = {
        "headline_sentiment", "retail_expected_action",
        "institutional_expected_action", "is_trap_probability",
        "recommended_stance", "confidence_score", "reasoning",
    }
    assert required.issubset(SAFE_FALLBACK.keys()), "SAFE_FALLBACK missing keys"
    assert SAFE_FALLBACK["recommended_stance"] == "Wait"
    assert SAFE_FALLBACK["is_trap_probability"] == 100
    assert SAFE_FALLBACK["confidence_score"] == 0
    print("PASS test_safe_fallback_structure")


# ── Test 2: Prompt builder labels ─────────────────────────────────────────────

def test_prompt_builder():
    prompt = _build_user_prompt(MOCK_HEADLINES["rate_hike"], MOCK_TECHNICALS_BEARISH)
    assert "BELOW VWAP" in prompt,      "Should flag price below VWAP"
    assert "OVERSOLD"   in prompt,      "RSI 28.5 should be labelled OVERSOLD"
    assert "2450.75"    in prompt,      "Close price should appear in prompt"
    assert "RBI"        in prompt,      "Headline should appear in prompt"

    prompt2 = _build_user_prompt(MOCK_HEADLINES["it_results"], MOCK_TECHNICALS_BULLISH)
    assert "ABOVE VWAP" in prompt2
    assert "OVERBOUGHT" in prompt2

    print("PASS test_prompt_builder")


# ── Test 3: Rate limiter enforces gap ─────────────────────────────────────────

async def test_rate_limiter():
    limiter = _RateLimiter(min_gap_s=0.1)
    t0 = time.monotonic()
    await limiter.acquire()   # first call — no wait
    await limiter.acquire()   # second call — should wait ~0.1s
    elapsed = time.monotonic() - t0
    assert elapsed >= 0.09, f"Rate limiter did not enforce gap: {elapsed:.3f}s"
    print(f"PASS test_rate_limiter  (elapsed={elapsed:.3f}s)")


# ── Test 4: Fallback on asyncio.TimeoutError ──────────────────────────────────

async def test_fallback_on_timeout():
    """Mock _sync_call to sleep forever → asyncio.wait_for fires → fallback."""
    import google.generativeai as genai

    with patch("google.generativeai.configure"):
        with patch("google.generativeai.GenerativeModel") as MockModel:
            mock_instance = MagicMock()
            MockModel.return_value = mock_instance

            engine = GameTheoryEngine.__new__(GameTheoryEngine)
            engine._lock = asyncio.Lock()
            engine._rate_limiter = _RateLimiter(min_gap_s=0)

            # _sync_call will block for 30s — timeout is 0.1s
            import ai_engine.game_theorist as gt_module
            original_timeout = gt_module.API_TIMEOUT_S
            gt_module.API_TIMEOUT_S = 0.1

            async def slow_thread(*args, **kwargs):
                await asyncio.sleep(30)

            with patch("asyncio.to_thread", side_effect=slow_thread):
                result = await engine._call_with_retry(
                    MOCK_HEADLINES["rate_hike"], MOCK_TECHNICALS_BEARISH
                )

            gt_module.API_TIMEOUT_S = original_timeout

    assert result["recommended_stance"] == "Wait"
    assert result["is_trap_probability"] == 100
    assert result["confidence_score"] == 0
    print("PASS test_fallback_on_timeout")


# ── Test 5: Fallback on rate limit (429) ─────────────────────────────────────

async def test_fallback_on_rate_limit():
    """Mock _sync_call to always raise ResourceExhausted → exhaust retries → fallback."""
    from google.api_core.exceptions import ResourceExhausted

    import ai_engine.game_theorist as gt_module
    original_retries = gt_module.MAX_RETRIES
    original_backoff = gt_module.BASE_BACKOFF_S
    gt_module.MAX_RETRIES   = 2
    gt_module.BASE_BACKOFF_S = 0.01   # fast test

    with patch("google.generativeai.configure"):
        with patch("google.generativeai.GenerativeModel"):
            engine = GameTheoryEngine.__new__(GameTheoryEngine)
            engine._lock = asyncio.Lock()
            engine._rate_limiter = _RateLimiter(min_gap_s=0)

            async def raise_429(*args, **kwargs):
                raise ResourceExhausted("quota exceeded")

            with patch("asyncio.to_thread", side_effect=raise_429):
                result = await engine._call_with_retry(
                    MOCK_HEADLINES["rate_hike"], MOCK_TECHNICALS_BEARISH
                )

    gt_module.MAX_RETRIES   = original_retries
    gt_module.BASE_BACKOFF_S = original_backoff

    assert result["recommended_stance"] == "Wait"
    assert result["confidence_score"] == 0
    print("PASS test_fallback_on_rate_limit")


# ── Test 6: JSON coercion / enum clamping ─────────────────────────────────────

def test_json_coercion():
    """Simulate _sync_call receiving out-of-range / bad-enum values."""
    import ai_engine.game_theorist as gt_module

    with patch("google.generativeai.configure"):
        with patch("google.generativeai.GenerativeModel") as MockModel:
            mock_model = MagicMock()
            MockModel.return_value = mock_model

            # Simulate model returning bad values
            bad_json = json.dumps({
                "headline_sentiment":           "VERY_POSITIVE",   # invalid enum
                "retail_expected_action":       "Buy everything",
                "institutional_expected_action":"Sell into rally",
                "is_trap_probability":          150,               # out of range
                "recommended_stance":           "YOLO",            # invalid enum
                "confidence_score":             -5,                # out of range
                "reasoning":                    "Test coercion",
            })
            mock_model.generate_content.return_value = MagicMock(text=bad_json)

            engine = GameTheoryEngine.__new__(GameTheoryEngine)
            engine._model = mock_model

            result = engine._sync_call("test prompt")

    assert result["is_trap_probability"] == 100,  "Should clamp to 100"
    assert result["confidence_score"]    == 0,    "Should clamp to 0"
    assert result["recommended_stance"]  == "Wait", "Bad enum → Wait"
    assert result["headline_sentiment"]  == "Neutral", "Bad enum → Neutral"
    print("PASS test_json_coercion")


# ── Test 7: LIVE Gemini API call ──────────────────────────────────────────────

async def test_live_api_call():
    """
    Real Gemini API call. Skipped if GEMINI_API_KEY is not set.
    Validates that the response is a fully populated SentimentResult.
    """
    if not GEMINI_API_KEY:
        print("SKIP test_live_api_call  (GEMINI_API_KEY not set)")
        return

    engine = GameTheoryEngine()

    scenarios = [
        (MOCK_HEADLINES["rate_hike"],   MOCK_TECHNICALS_BEARISH,  "RBI rate hike + oversold"),
        (MOCK_HEADLINES["it_results"],  MOCK_TECHNICALS_BULLISH,  "IT beat + overbought"),
        (MOCK_HEADLINES["reliance_buy"],MOCK_TECHNICALS_NEUTRAL,  "Buyback + neutral"),
    ]

    for headline, technicals, label in scenarios:
        print(f"\n  [{label}]")
        t0 = time.monotonic()
        result = await engine.evaluate_market_context(headline, technicals)
        elapsed_ms = (time.monotonic() - t0) * 1000

        # Structural assertions
        assert isinstance(result["headline_sentiment"], str)
        assert result["recommended_stance"] in ("Fade", "Follow", "Wait")
        assert 0 <= result["is_trap_probability"] <= 100
        assert 0 <= result["confidence_score"] <= 100
        assert isinstance(result["reasoning"], str) and len(result["reasoning"]) > 5

        print(f"    Sentiment  : {result['headline_sentiment']}")
        print(f"    Stance     : {result['recommended_stance']}")
        print(f"    Trap prob  : {result['is_trap_probability']}%")
        print(f"    Confidence : {result['confidence_score']}%")
        print(f"    Reasoning  : {result['reasoning']}")
        print(f"    Retail     : {result['retail_expected_action']}")
        print(f"    Inst.      : {result['institutional_expected_action']}")
        print(f"    Latency    : {elapsed_ms:.0f}ms")

    print("\nPASS test_live_api_call")


# ── Runner ────────────────────────────────────────────────────────────────────

async def _run_all():
    print("\n=== Game Theory Engine Tests ===\n")
    test_safe_fallback_structure()
    test_prompt_builder()
    await test_rate_limiter()
    await test_fallback_on_timeout()
    await test_fallback_on_rate_limit()
    test_json_coercion()
    await test_live_api_call()
    print("\nAll tests passed.\n")


if __name__ == "__main__":
    asyncio.run(_run_all())
