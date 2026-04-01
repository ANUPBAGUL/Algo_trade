"""
config/settings.py
------------------
Central configuration for the trading system.
All constants, API keys, and tunable parameters live here.
Load secrets from environment variables; never hardcode credentials.
"""

import os
from dotenv import load_dotenv

load_dotenv()  # reads .env file in project root

# ── Upstox Credentials ────────────────────────────────────────────────────────
UPSTOX_ACCESS_TOKEN: str = os.getenv("UPSTOX_ACCESS_TOKEN", "")
UPSTOX_WS_URL: str = "wss://api.upstox.com/v3/feed/market-data-feed"

# ── LLM Credentials ───────────────────────────────────────────────────────────
GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
GROK_API_KEY: str = os.getenv("GROK_API_KEY", "")  # xAI Grok API key

# ── AI Provider Selection ─────────────────────────────────────────────────────
AI_PROVIDER: str = os.getenv("AI_PROVIDER", "gemini").lower()  # gemini | grok | anthropic

# ── Risk Parameters ───────────────────────────────────────────────────────────
ACCOUNT_SIZE_INR: float = 100_000.0       # ₹1 Lakh
RISK_PER_TRADE_PCT: float = 0.02          # 2% max risk per trade
SLIPPAGE_BUFFER_PCT: float = 0.001        # 0.1% slippage buffer
STT_PCT: float = 0.00025                  # Securities Transaction Tax (intraday sell)
BROKERAGE_PER_ORDER: float = 20.0         # Flat ₹20 per order (Upstox)

# ── Kill Switch Thresholds ────────────────────────────────────────────────────
MAX_API_LATENCY_MS: int = 999999  # Disabled for testing
MAX_CONSECUTIVE_WS_ERRORS: int = 3

# ── Candle Aggregation ────────────────────────────────────────────────────────
CANDLE_INTERVALS_MIN: list[int] = [1, 5]  # rolling candle windows in minutes

# ── Paper Trading ────────────────────────────────────────────────────────────
PAPER_TRADING_MODE: bool = os.getenv("PAPER_TRADING_MODE", "True").lower() == "true"
PAPER_STARTING_BALANCE: float = float(os.getenv("PAPER_STARTING_BALANCE", "50000"))
PAPER_SLIPPAGE_PCT: float = 0.0005   # 0.05% slippage on every paper fill
GST_PCT: float = 0.18                # 18% GST on brokerage

# ── Database ──────────────────────────────────────────────────────────────────
DB_PATH: str = os.getenv("DB_PATH", "algo_trading_system/database/trading.db")

# ── Instruments to track (NSE instrument keys) ────────────────────────────────
# Format: "NSE_EQ|<ISIN>" or "NSE_FO|<symbol>"
WATCHLIST: list[str] = [
    "NSE_EQ|INE002A01018",  # RELIANCE  ~Rs.1370
    "NSE_EQ|INE040A01034",  # HDFCBANK  ~Rs.742
    "NSE_EQ|INE467B01029",  # TCS       ~Rs.2408
    "NSE_EQ|INE009A01021",  # INFY      ~Rs.1276
    "NSE_EQ|INE090A01021",  # ICICIBANK ~Rs.1213
    "NSE_EQ|INE062A01020",  # SBIN      ~Rs.1018
    "NSE_EQ|INE238A01034",  # AXISBANK  ~Rs.1193
    "NSE_EQ|INE018A01030",  # LT        ~Rs.3608
    "NSE_INDEX|Nifty 50",   # Nifty 50 index (continuous data flow, no trades)
]

# ── Phase 8: Institutional Safety Net ─────────────────────────────────────────
BOT_TAG: str = "AI_BOT_V1"  # Tag for all bot orders (filters manual trades)
RECONCILE_INTERVAL_S: int = 60  # State reconciliation interval
DATA_STALE_THRESHOLD_S: float = 5.0  # Data gap healing threshold
