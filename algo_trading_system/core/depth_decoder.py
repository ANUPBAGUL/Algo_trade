"""
core/depth_decoder.py
---------------------
Fix 2: Correct Upstox V3 Protobuf Market Depth Decoder.

The original _decode_proto() used OHLC close price for both bid and ask,
making OBI always 0. This module correctly parses the MarketDepth packet.

Upstox V3 Protobuf structure (FullFeed):
  FeedResponse
    feeds: {instrument_key: Feed}
      Feed.ff (FullFeed):
        marketFF.marketLevel.bidAskQuote[]  ← Level 2 depth
          .bp  = bid price
          .bq  = bid quantity
          .ap  = ask price
          .aq  = ask quantity
        marketFF.ltpc.ltp   ← last traded price
        marketFF.ltpc.cp    ← cumulative volume (total traded today)
        marketFF.feedTimestamp

OBI formula (top-5 depth):
  total_bid_qty = sum of top 5 bid quantities
  total_ask_qty = sum of top 5 ask quantities
  OBI = (total_bid_qty - total_ask_qty) / (total_bid_qty + total_ask_qty)

  OBI > 0  → more buy orders queued → bullish pressure
  OBI < 0  → more sell orders queued → bearish pressure
  OBI = 0  → balanced book (or no depth data)

Alpha signal:
  If OBI > +0.3 AND price is breaking above VWAP → breakout is real (volume-backed)
  If OBI < -0.1 AND price is rising → low-volume fakeout (institutional distribution)
"""

import logging
import time
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

DEPTH_LEVELS = 5   # use top 5 bid/ask levels for OBI

# Exponential decay weights for distance-weighted OBI.
# Level 1 (best bid/ask) = 100%, Level 5 = 6.25%.
# Discounts spoofable far-from-spread liquidity.
_W_OBI_WEIGHTS = [1.0, 0.5, 0.25, 0.125, 0.0625]


def calculate_w_obi(levels: list[dict]) -> float:
    """
    Distance-Weighted Order Book Imbalance from Top 5 depth levels.

    Standard OBI only uses Level 1 (easily spoofed). W-OBI applies
    exponential decay weighting across all visible depth.

    Returns float in [-1.0, +1.0].
      +1.0 = massive bid wall (institutional accumulation)
      -1.0 = massive ask wall (institutional distribution)
       0.0 = balanced book or no depth data
    """
    n = min(DEPTH_LEVELS, len(levels))
    if n == 0:
        return 0.0
    wb = sum(int(levels[i].get("bq", levels[i].get("bidQ", 0))) * _W_OBI_WEIGHTS[i] for i in range(n))
    wa = sum(int(levels[i].get("aq", levels[i].get("askQ", 0))) * _W_OBI_WEIGHTS[i] for i in range(n))
    total = wb + wa
    return round((wb - wa) / total, 6) if total > 0 else 0.0


def decode_protobuf_tick(feed_response, instrument_key: str) -> Optional[dict]:
    """
    Decode one instrument's feed from a parsed FeedResponse protobuf object.

    Args:
        feed_response: Parsed pb.FeedResponse object.
        instrument_key: The instrument key to extract.

    Returns:
        Normalised tick dict with correct bid/ask depth OBI, or None.
    """
    try:
        feed = feed_response.feeds.get(instrument_key)
        if not feed:
            return None

        ff = feed.ff.marketFF

        # ── LTP and volume ────────────────────────────────────────────────────
        ltp    = float(ff.ltpc.ltp)
        volume = int(ff.ltpc.cp)    # cumulative traded volume today
        ts     = datetime.fromtimestamp(ff.feedTimestamp / 1000, tz=timezone.utc)

        # ── Market depth (Level 2) ────────────────────────────────────────────
        depth_quotes = list(ff.marketLevel.bidAskQuote)

        best_bid = 0.0
        best_ask = 0.0
        obi      = 0.0

        if depth_quotes:
            # Top-N bid/ask quantities for OBI
            top_n = depth_quotes[:DEPTH_LEVELS]

            total_bid_qty = sum(int(q.bq) for q in top_n if q.bq > 0)
            total_ask_qty = sum(int(q.aq) for q in top_n if q.aq > 0)
            total_qty     = total_bid_qty + total_ask_qty

            if total_qty > 0:
                obi = (total_bid_qty - total_ask_qty) / total_qty

            # Best bid/ask prices (first level)
            best_bid = float(depth_quotes[0].bp) if depth_quotes[0].bp > 0 else ltp
            best_ask = float(depth_quotes[0].ap) if depth_quotes[0].ap > 0 else ltp

        return {
            "instrument_key": instrument_key,
            "timestamp":      ts,
            "ltp":            ltp,
            "volume":         volume,
            "best_bid":       best_bid,
            "best_ask":       best_ask,
            "obi":            round(obi, 6),
            # Extra depth fields for advanced strategies
            "depth": {
                "total_bid_qty": sum(int(q.bq) for q in depth_quotes[:DEPTH_LEVELS]),
                "total_ask_qty": sum(int(q.aq) for q in depth_quotes[:DEPTH_LEVELS]),
                "levels": [
                    {"bp": float(q.bp), "bq": int(q.bq), "ap": float(q.ap), "aq": int(q.aq)}
                    for q in depth_quotes[:DEPTH_LEVELS]
                ],
            },
        }

    except Exception as exc:
        logger.debug("Protobuf depth decode error for %s: %s", instrument_key, exc)
        return None


def decode_json_tick(feed_data: dict, instrument_key: str) -> Optional[dict]:
    """
    Decode one instrument's feed from the V3 protobuf-to-dict or JSON format.
    Handles both equity (marketFF) and index (indexFF) instruments.

    V3 structure (from protobuf MessageToDict):
      feeds[key].fullFeed.marketFF.ltpc.{ltp, cp, ltt, ltq}
      feeds[key].fullFeed.marketFF.marketLevel.bidAskQuote[{bidP, bidQ, askP, askQ}]
      feeds[key].fullFeed.indexFF.ltpc.{ltp, cp, ltt}

    Also supports legacy V2 JSON structure:
      feeds[key].ff.marketFF.ltpc.{ltp, cp}
    """
    try:
        # V3 protobuf dict: fullFeed.marketFF or fullFeed.indexFF
        full_feed = feed_data.get("fullFeed", {})
        # Legacy V2 JSON: ff.marketFF
        legacy_ff = feed_data.get("ff", {})

        ff = full_feed.get("marketFF") or legacy_ff.get("marketFF", {})
        index_ff = full_feed.get("indexFF") or legacy_ff.get("indexFF", {})

        if index_ff and not ff:
            # Index instrument (no depth data)
            ltpc = index_ff.get("ltpc", {})
            ltp = float(ltpc.get("ltp", 0))
            cp = float(ltpc.get("cp", 0))
            ltt = ltpc.get("ltt", str(int(time.time() * 1000)))
            ts = datetime.fromtimestamp(int(ltt) / 1000, tz=timezone.utc)
            return {
                "instrument_key": instrument_key,
                "timestamp": ts,
                "ltp": ltp,
                "volume": 0,  # Indices don't have volume
                "best_bid": ltp,
                "best_ask": ltp,
                "obi": 0.0,
                "w_obi": 0.0,
                "depth": {"total_bid_qty": 0, "total_ask_qty": 0, "levels": []},
            }

        if not ff:
            return None

        ltpc = ff.get("ltpc", {})
        ltp = float(ltpc.get("ltp", 0))
        vol = int(ltpc.get("cp", 0))
        ltt = ltpc.get("ltt", str(int(time.time() * 1000)))
        ts = datetime.fromtimestamp(int(ltt) / 1000, tz=timezone.utc)

        # Parse depth
        quotes = ff.get("marketLevel", {}).get("bidAskQuote", [])
        top_n = quotes[:DEPTH_LEVELS]

        best_bid = float(top_n[0].get("bidP", 0)) if top_n else ltp
        best_ask = float(top_n[0].get("askP", 0)) if top_n else ltp

        # V3 uses bidQ/askQ (camelCase), V2 uses bq/aq
        total_bid = sum(int(q.get("bidQ", q.get("bq", 0))) for q in top_n)
        total_ask = sum(int(q.get("askQ", q.get("aq", 0))) for q in top_n)
        total_qty = total_bid + total_ask
        obi = (total_bid - total_ask) / total_qty if total_qty > 0 else 0.0

        return {
            "instrument_key": instrument_key,
            "timestamp": ts,
            "ltp": ltp,
            "volume": vol,
            "best_bid": best_bid if best_bid > 0 else ltp,
            "best_ask": best_ask if best_ask > 0 else ltp,
            "obi": round(obi, 6),
            "w_obi": calculate_w_obi(top_n),
            "depth": {
                "total_bid_qty": total_bid,
                "total_ask_qty": total_ask,
                "levels": [
                    {
                        "bp": float(q.get("bidP", q.get("bp", 0))),
                        "bq": int(q.get("bidQ", q.get("bq", 0))),
                        "ap": float(q.get("askP", q.get("ap", 0))),
                        "aq": int(q.get("askQ", q.get("aq", 0))),
                    }
                    for q in top_n
                ],
            },
        }

    except Exception as exc:
        logger.debug("JSON depth decode error for %s: %s", instrument_key, exc)
        return None
