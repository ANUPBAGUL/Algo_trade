"""
backtester/vectorized_backtester.py
-------------------------------------
Fix 4: Vectorized Polars Backtester — The Reality Check.

Runs the full strategy logic across historical 1-min OHLCV data using
pure Polars expressions. Zero Python for-loops in the signal generation path.

Performance metrics:
  total_trades, win_rate, avg_win, avg_loss, expectancy,
  sharpe_ratio (annualised), max_drawdown_pct, total_net_pnl, profit_factor

Data format expected:
  Polars DataFrame with columns:
  timestamp (Datetime UTC), open, high, low, close, volume

Usage:
  bt = VectorizedBacktester(starting_balance=100_000)
  df = pl.read_csv("nifty50_1min.csv", try_parse_dates=True)
  results = bt.run(df)
  bt.print_report(results)
"""

import logging
import sys
import os
from datetime import timedelta
from typing import Optional

import polars as pl

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from execution.virtual_portfolio import calculate_real_world_pnl

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────
IST_OFFSET_H    = 5.5
SESSION_START_H = 9.25      # 9:15 IST
SESSION_END_H   = 15.25     # 15:15 IST
RISK_FREE_RATE  = 0.065     # India 10Y bond
TRADING_DAYS    = 250
WILDER_ALPHA    = 1.0 / 14

# Strategy thresholds — mirrors strategy_router.py
RSI_OB         = 68.0
RSI_OS         = 32.0
RSI_TREND_LOW  = 45.0
RSI_TREND_HIGH = 65.0
BP_BUY_MIN     = 0.55
BP_SELL_MAX    = 0.45
ATR_SL_MULT    = 1.5
ATR_TGT_MULT   = 3.0


class VectorizedBacktester:
    """
    Pure Polars vectorized backtester.
    Signal generation: pl.when().then().otherwise() — no Python loops.
    PnL: canonical calculate_real_world_pnl() cost function.
    Trade simulation: forward-scan loop (unavoidable for path-dependent SL/target).
    """

    def __init__(self, starting_balance: float = 100_000.0, risk_pct: float = 0.02):
        self.starting_balance = starting_balance
        self.risk_pct         = risk_pct

    # ── Public API ────────────────────────────────────────────────────────────

    def run(self, df: pl.DataFrame) -> dict:
        """
        Run full backtest. Returns metrics dict + trade_log DataFrame.
        """
        logger.info("Backtester: %d candles", len(df))
        df = self._prepare(df)
        df = self._add_features(df)
        df = self._generate_signals(df)
        trades  = self._simulate_trades(df)
        metrics = self._compute_metrics(trades)
        logger.info(
            "Done: %d trades | Sharpe=%.2f | MaxDD=%.1f%% | Net=Rs.%.0f",
            metrics["total_trades"], metrics["sharpe_ratio"],
            metrics["max_drawdown_pct"], metrics["total_net_pnl"],
        )
        return {**metrics, "trade_log": trades, "candle_df": df}

    def print_report(self, results: dict):
        m = results
        w = 52
        print(f"\n{'='*w}")
        print(f"  VECTORIZED BACKTEST REPORT")
        print(f"{'='*w}")
        print(f"  Starting balance : Rs.{self.starting_balance:,.0f}")
        print(f"  Total trades     : {m['total_trades']}")
        print(f"  Win rate         : {m['win_rate']:.1f}%")
        print(f"  Avg win          : Rs.{m['avg_win']:.2f}")
        print(f"  Avg loss         : Rs.{m['avg_loss']:.2f}")
        print(f"  Expectancy       : Rs.{m['expectancy']:.2f} per trade")
        print(f"  Profit factor    : {m['profit_factor']:.2f}")
        print(f"  {'─'*48}")
        print(f"  Sharpe ratio     : {m['sharpe_ratio']:.3f}")
        print(f"  Max drawdown     : {m['max_drawdown_pct']:.2f}%")
        print(f"  Total net PnL    : Rs.{m['total_net_pnl']:,.2f}")
        print(f"  Final balance    : Rs.{self.starting_balance + m['total_net_pnl']:,.2f}")
        print(f"{'='*w}\n")

    # ── Step 1: Prepare ───────────────────────────────────────────────────────

    def _prepare(self, df: pl.DataFrame) -> pl.DataFrame:
        df = df.sort("timestamp")
        df = df.with_columns([
            (pl.col("timestamp").dt.hour()
             + pl.col("timestamp").dt.minute() / 60.0
             + IST_OFFSET_H
            ).alias("ist_hour"),
            (pl.col("timestamp") + pl.duration(hours=5, minutes=30))
             .dt.date()
             .alias("session_date"),
        ])
        return df.filter(
            (pl.col("ist_hour") >= SESSION_START_H) &
            (pl.col("ist_hour") <  SESSION_END_H)
        )

    # ── Step 2: Features ──────────────────────────────────────────────────────

    def _add_features(self, df: pl.DataFrame) -> pl.DataFrame:
        # Typical price + VWAP
        df = df.with_columns([
            ((pl.col("high") + pl.col("low") + pl.col("close")) / 3.0).alias("tp"),
        ])
        df = df.with_columns([
            (pl.col("tp") * pl.col("volume")).alias("tpv"),
        ])
        df = df.with_columns([
            (pl.col("tpv").cum_sum().over("session_date") /
             pl.col("volume").cum_sum().over("session_date"))
            .alias("vwap"),
        ])

        # RSI via Wilder EWM
        df = df.with_columns([
            pl.col("close").diff().over("session_date").alias("delta"),
        ])
        df = df.with_columns([
            pl.when(pl.col("delta") > 0).then(pl.col("delta")).otherwise(0.0).alias("gain"),
            pl.when(pl.col("delta") < 0).then(-pl.col("delta")).otherwise(0.0).alias("loss"),
        ])
        df = df.with_columns([
            pl.col("gain").ewm_mean(alpha=WILDER_ALPHA, adjust=False).over("session_date").alias("avg_gain"),
            pl.col("loss").ewm_mean(alpha=WILDER_ALPHA, adjust=False).over("session_date").alias("avg_loss"),
        ])
        df = df.with_columns([
            pl.when(pl.col("avg_loss") == 0)
              .then(100.0)
              .otherwise(100.0 - (100.0 / (1.0 + pl.col("avg_gain") / pl.col("avg_loss"))))
              .alias("rsi_14"),
        ])

        # ATR via Wilder EWM
        df = df.with_columns([
            pl.col("close").shift(1).over("session_date").alias("prev_close"),
        ])
        df = df.with_columns([
            pl.max_horizontal(
                pl.col("high") - pl.col("low"),
                (pl.col("high") - pl.col("prev_close")).abs(),
                (pl.col("low")  - pl.col("prev_close")).abs(),
            ).alias("tr"),
        ])
        df = df.with_columns([
            pl.col("tr").ewm_mean(alpha=WILDER_ALPHA, adjust=False)
              .over("session_date").alias("atr_14"),
        ])

        # Buy pressure rolling 14
        df = df.with_columns([
            pl.when(pl.col("close") > pl.col("open")).then(pl.col("volume")).otherwise(0).alias("bvol"),
            pl.when(pl.col("close") < pl.col("open")).then(pl.col("volume")).otherwise(0).alias("svol"),
        ])
        df = df.with_columns([
            (pl.col("bvol").rolling_sum(14) /
             (pl.col("bvol").rolling_sum(14) + pl.col("svol").rolling_sum(14) + 1e-9))
            .alias("buy_pressure"),
        ])

        return df.drop(["tp", "tpv", "delta", "gain", "loss",
                        "avg_gain", "avg_loss", "prev_close", "tr", "bvol", "svol"])

    # ── Step 3: Signals ───────────────────────────────────────────────────────

    def _generate_signals(self, df: pl.DataFrame) -> pl.DataFrame:
        return df.with_columns([
            pl.when(
                (pl.col("rsi_14") > RSI_OB) &
                (pl.col("close")  > pl.col("vwap")) &
                (pl.col("buy_pressure") > BP_BUY_MIN)
            ).then(pl.lit("SELL"))
            .when(
                (pl.col("rsi_14") < RSI_OS) &
                (pl.col("close")  < pl.col("vwap")) &
                (pl.col("buy_pressure") < BP_SELL_MAX)
            ).then(pl.lit("BUY"))
            .when(
                (pl.col("rsi_14") >= RSI_TREND_LOW) &
                (pl.col("rsi_14") <= RSI_TREND_HIGH) &
                (pl.col("close")  >  pl.col("vwap")) &
                (pl.col("buy_pressure") > BP_BUY_MIN)
            ).then(pl.lit("BUY"))
            .when(
                (pl.col("rsi_14") >= RSI_TREND_LOW) &
                (pl.col("rsi_14") <= RSI_TREND_HIGH) &
                (pl.col("close")  <  pl.col("vwap")) &
                (pl.col("buy_pressure") < BP_SELL_MAX)
            ).then(pl.lit("SELL"))
            .otherwise(pl.lit("PASS"))
            .alias("signal"),
        ])

    # ── Step 4: Trade simulation ──────────────────────────────────────────────

    def _simulate_trades(self, df: pl.DataFrame) -> pl.DataFrame:
        rows    = df.to_dicts()
        trades  = []
        balance = self.starting_balance
        i       = 0

        while i < len(rows):
            row = rows[i]
            if row["signal"] == "PASS" or not row.get("atr_14") or row["atr_14"] == 0:
                i += 1
                continue

            side  = row["signal"]
            entry = float(row["close"])
            atr   = float(row["atr_14"])
            sl    = round(entry - atr * ATR_SL_MULT, 2) if side == "BUY" else round(entry + atr * ATR_SL_MULT, 2)
            tgt   = round(entry + atr * ATR_TGT_MULT, 2) if side == "BUY" else round(entry - atr * ATR_TGT_MULT, 2)
            sl_pts = abs(entry - sl)

            if sl_pts <= 0:
                i += 1
                continue

            qty = max(1, min(int(balance * self.risk_pct / sl_pts), int(balance / entry)))
            if qty == 0:
                i += 1
                continue

            # Forward scan for exit
            exit_price  = entry
            exit_reason = "SESSION_END"
            exit_i      = i + 1

            for j in range(i + 1, min(i + 376, len(rows))):
                f = rows[j]
                if f["session_date"] != row["session_date"]:
                    exit_price  = float(f["open"])
                    exit_reason = "SESSION_END"
                    exit_i      = j
                    break
                fh, fl = float(f["high"]), float(f["low"])
                if side == "BUY":
                    if fl <= sl:
                        exit_price, exit_reason, exit_i = sl, "STOP_LOSS", j; break
                    if fh >= tgt:
                        exit_price, exit_reason, exit_i = tgt, "TARGET", j; break
                else:
                    if fh >= sl:
                        exit_price, exit_reason, exit_i = sl, "STOP_LOSS", j; break
                    if fl <= tgt:
                        exit_price, exit_reason, exit_i = tgt, "TARGET", j; break

            cost    = calculate_real_world_pnl(entry, exit_price, qty) if side == "BUY" \
                      else calculate_real_world_pnl(exit_price, entry, qty)
            net_pnl = cost["net_pnl"]
            balance += net_pnl

            trades.append({
                "timestamp":    row["timestamp"],
                "session_date": str(row["session_date"]),
                "side":         side,
                "entry":        entry,
                "exit":         exit_price,
                "quantity":     qty,
                "gross_pnl":    round((exit_price - entry) * qty if side == "BUY"
                                      else (entry - exit_price) * qty, 4),
                "fees":         cost["fees"],
                "net_pnl":      net_pnl,
                "exit_reason":  exit_reason,
                "balance":      round(balance, 2),
                "rsi_entry":    row.get("rsi_14", 0),
            })
            i = exit_i  # skip to after exit candle — no overlapping trades

        return pl.DataFrame(trades) if trades else pl.DataFrame()

    # ── Step 5: Metrics ───────────────────────────────────────────────────────

    def _compute_metrics(self, trades: pl.DataFrame) -> dict:
        empty = {
            "total_trades": 0, "win_rate": 0.0, "avg_win": 0.0, "avg_loss": 0.0,
            "expectancy": 0.0, "profit_factor": 0.0, "sharpe_ratio": 0.0,
            "max_drawdown_pct": 0.0, "total_net_pnl": 0.0,
        }
        if trades.is_empty():
            return empty

        total   = len(trades)
        winners = trades.filter(pl.col("net_pnl") > 0)
        losers  = trades.filter(pl.col("net_pnl") <= 0)

        win_rate      = len(winners) / total * 100
        avg_win       = float(winners["net_pnl"].mean()) if len(winners) > 0 else 0.0
        avg_loss      = float(losers["net_pnl"].mean())  if len(losers)  > 0 else 0.0
        expectancy    = (win_rate / 100 * avg_win) + ((1 - win_rate / 100) * avg_loss)
        gross_wins    = float(winners["net_pnl"].sum()) if len(winners) > 0 else 0.0
        gross_losses  = abs(float(losers["net_pnl"].sum())) if len(losers) > 0 else 1e-9
        profit_factor = gross_wins / gross_losses

        # Annualised Sharpe
        pnl_s     = trades["net_pnl"]
        mean_r    = float(pnl_s.mean()) / self.starting_balance
        std_r     = float(pnl_s.std())  / self.starting_balance if total > 1 else 1e-9
        daily_rf  = RISK_FREE_RATE / TRADING_DAYS
        sharpe    = (mean_r - daily_rf) / std_r * (TRADING_DAYS ** 0.5) if std_r > 0 else 0.0

        # Max drawdown
        equity = trades["balance"].to_list()
        peak, max_dd = self.starting_balance, 0.0
        for bal in equity:
            peak  = max(peak, bal)
            max_dd = max(max_dd, (peak - bal) / peak * 100)

        return {
            "total_trades":     total,
            "win_rate":         round(win_rate, 2),
            "avg_win":          round(avg_win, 2),
            "avg_loss":         round(avg_loss, 2),
            "expectancy":       round(expectancy, 2),
            "profit_factor":    round(profit_factor, 3),
            "sharpe_ratio":     round(sharpe, 3),
            "max_drawdown_pct": round(max_dd, 2),
            "total_net_pnl":    round(float(pnl_s.sum()), 2),
        }


# ── Walk-Forward Optimization ─────────────────────────────────────────────────

class WalkForwardOptimizer:
    """
    Rolling walk-forward optimization for W-OBI entry threshold.

    Splits data into rolling windows:
      [train_days=40 | test_days=20] → roll forward by test_days → repeat

    For each window:
      1. Sweep W-OBI entry thresholds on train set
      2. Pick threshold with best net expectancy after friction
      3. Run that threshold on the unseen test set
      4. Record in-sample vs out-of-sample performance

    This prevents curve-fitting: you always validate on data the
    optimizer has never seen.

    Usage:
        wfo = WalkForwardOptimizer()
        df = fetch_historical_data(...)  # 1-min OHLCV Polars DataFrame
        wfo.run(df)
    """

    def __init__(
        self,
        starting_balance: float = 100_000.0,
        risk_pct: float = 0.02,
        train_days: int = 40,
        test_days: int = 20,
    ):
        self.starting_balance = starting_balance
        self.risk_pct = risk_pct
        self.train_days = train_days
        self.test_days = test_days

        # Parameter grid — kept small to avoid overfitting
        self.obi_entry_thresholds = [0.15, 0.20, 0.25, 0.30, 0.35, 0.40]
        self.rsi_pct_thresholds = [0.85, 0.90, 0.95]  # adaptive RSI percentile for fade

    def run(self, df: pl.DataFrame) -> dict:
        """
        Run walk-forward optimization.

        Args:
            df: Polars DataFrame with columns:
                timestamp (Datetime), open, high, low, close, volume

        Returns:
            dict with window_results list and summary
        """
        bt = VectorizedBacktester(self.starting_balance, self.risk_pct)
        df = bt._prepare(df)
        df = bt._add_features(df)

        # Add RSI percentile (rolling rank over 60 candles)
        df = df.with_columns([
            (pl.col("rsi_14").rolling_rank(window_size=60) / 60.0)
            .fill_null(0.5)
            .alias("rsi_percentile"),
        ])

        # Get unique session dates
        dates = df.select("session_date").unique().sort("session_date")["session_date"].to_list()
        total_days = len(dates)

        if total_days < self.train_days + self.test_days:
            logger.error(
                "Not enough data: %d days, need %d (train=%d + test=%d)",
                total_days, self.train_days + self.test_days,
                self.train_days, self.test_days,
            )
            return {"error": "Insufficient data", "window_results": []}

        window_results = []
        window_num = 0

        start = 0
        while start + self.train_days + self.test_days <= total_days:
            window_num += 1
            train_dates = dates[start : start + self.train_days]
            test_dates = dates[start + self.train_days : start + self.train_days + self.test_days]

            train_df = df.filter(pl.col("session_date").is_in(train_dates))
            test_df = df.filter(pl.col("session_date").is_in(test_dates))

            # Sweep parameters on train set
            best_expectancy = -999999.0
            best_params = {"obi_thresh": 0.25, "rsi_pct_thresh": 0.90}

            for obi_t in self.obi_entry_thresholds:
                for rsi_t in self.rsi_pct_thresholds:
                    signals_df = self._generate_adaptive_signals(train_df, obi_t, rsi_t)
                    trades = self._simulate(signals_df)
                    metrics = bt._compute_metrics(trades)
                    exp = metrics["expectancy"]

                    if exp > best_expectancy:
                        best_expectancy = exp
                        best_params = {"obi_thresh": obi_t, "rsi_pct_thresh": rsi_t}

            # Run best params on unseen test set
            test_signals = self._generate_adaptive_signals(
                test_df, best_params["obi_thresh"], best_params["rsi_pct_thresh"]
            )
            test_trades = self._simulate(test_signals)
            test_metrics = bt._compute_metrics(test_trades)

            # Also get in-sample metrics with best params
            train_signals = self._generate_adaptive_signals(
                train_df, best_params["obi_thresh"], best_params["rsi_pct_thresh"]
            )
            train_trades = self._simulate(train_signals)
            train_metrics = bt._compute_metrics(train_trades)

            result = {
                "window": window_num,
                "train_period": f"{train_dates[0]} to {train_dates[-1]}",
                "test_period": f"{test_dates[0]} to {test_dates[-1]}",
                "best_params": best_params,
                "in_sample": {
                    "trades": train_metrics["total_trades"],
                    "win_rate": train_metrics["win_rate"],
                    "expectancy": train_metrics["expectancy"],
                    "net_pnl": train_metrics["total_net_pnl"],
                    "sharpe": train_metrics["sharpe_ratio"],
                },
                "out_of_sample": {
                    "trades": test_metrics["total_trades"],
                    "win_rate": test_metrics["win_rate"],
                    "expectancy": test_metrics["expectancy"],
                    "net_pnl": test_metrics["total_net_pnl"],
                    "sharpe": test_metrics["sharpe_ratio"],
                },
            }
            window_results.append(result)

            # Roll forward
            start += self.test_days

        # Print report
        self._print_report(window_results)

        # Summary
        oos_expectancies = [w["out_of_sample"]["expectancy"] for w in window_results]
        oos_pnls = [w["out_of_sample"]["net_pnl"] for w in window_results]

        return {
            "window_results": window_results,
            "total_windows": len(window_results),
            "avg_oos_expectancy": round(sum(oos_expectancies) / len(oos_expectancies), 2) if oos_expectancies else 0,
            "total_oos_pnl": round(sum(oos_pnls), 2),
            "profitable_windows": sum(1 for e in oos_expectancies if e > 0),
        }

    def _generate_adaptive_signals(
        self, df: pl.DataFrame, obi_thresh: float, rsi_pct_thresh: float,
    ) -> pl.DataFrame:
        """
        Generate signals using adaptive W-OBI + RSI percentile logic.
        Mirrors the live strategy_router.py signal hierarchy.
        """
        # We don't have tick-level W-OBI in historical data,
        # so we approximate using buy_pressure as a proxy for order flow.
        # buy_pressure > threshold ≈ bid-heavy book (W-OBI > 0)
        # This is an imperfect proxy but the best we can do without depth history.
        bp_buy_proxy = 0.5 + obi_thresh  # e.g., obi_thresh=0.25 → bp > 0.75
        bp_sell_proxy = 0.5 - obi_thresh  # e.g., obi_thresh=0.25 → bp < 0.25

        # Clamp to valid range
        bp_buy_proxy = min(bp_buy_proxy, 0.85)
        bp_sell_proxy = max(bp_sell_proxy, 0.15)

        return df.with_columns([
            # PRIMARY: Order flow proxy signals
            pl.when(
                (pl.col("buy_pressure") > bp_buy_proxy) &
                (pl.col("rsi_percentile") < 0.80) &
                (pl.col("close") > pl.col("vwap"))
            ).then(pl.lit("BUY"))
            .when(
                (pl.col("buy_pressure") < bp_sell_proxy) &
                (pl.col("rsi_percentile") > 0.20) &
                (pl.col("close") < pl.col("vwap"))
            ).then(pl.lit("SELL"))
            # SECONDARY: Adaptive RSI fade
            .when(
                (pl.col("rsi_percentile") > rsi_pct_thresh) &
                (pl.col("close") > pl.col("vwap")) &
                (pl.col("buy_pressure") > BP_BUY_MIN)
            ).then(pl.lit("SELL"))
            .when(
                (pl.col("rsi_percentile") < (1.0 - rsi_pct_thresh)) &
                (pl.col("close") < pl.col("vwap")) &
                (pl.col("buy_pressure") < BP_SELL_MAX)
            ).then(pl.lit("BUY"))
            # TERTIARY: Original RSI threshold signals
            .when(
                (pl.col("rsi_14") > RSI_OB) &
                (pl.col("close") > pl.col("vwap")) &
                (pl.col("buy_pressure") > BP_BUY_MIN)
            ).then(pl.lit("SELL"))
            .when(
                (pl.col("rsi_14") < RSI_OS) &
                (pl.col("close") < pl.col("vwap")) &
                (pl.col("buy_pressure") < BP_SELL_MAX)
            ).then(pl.lit("BUY"))
            .otherwise(pl.lit("PASS"))
            .alias("signal"),
        ])

    def _simulate(self, df: pl.DataFrame) -> pl.DataFrame:
        """Reuse VectorizedBacktester's trade simulation."""
        bt = VectorizedBacktester(self.starting_balance, self.risk_pct)
        return bt._simulate_trades(df)

    def _print_report(self, results: list[dict]):
        w = 80
        print(f"\n{'='*w}")
        print(f"  WALK-FORWARD OPTIMIZATION REPORT")
        print(f"  Train: {self.train_days} days | Test: {self.test_days} days")
        print(f"  OBI thresholds tested: {self.obi_entry_thresholds}")
        print(f"  RSI pct thresholds tested: {self.rsi_pct_thresholds}")
        print(f"{'='*w}")

        for r in results:
            is_ = r["in_sample"]
            oos = r["out_of_sample"]
            p = r["best_params"]
            degradation = ""
            if is_["expectancy"] != 0:
                deg_pct = ((oos["expectancy"] - is_["expectancy"]) / abs(is_["expectancy"])) * 100
                degradation = f" ({deg_pct:+.0f}%)"

            oos_verdict = "PROFIT" if oos["expectancy"] > 0 else "LOSS"

            print(f"\n  Window {r['window']}:")
            print(f"    Train: {r['train_period']}")
            print(f"    Test:  {r['test_period']}")
            print(f"    Best params: OBI={p['obi_thresh']:.2f}  RSI_pct={p['rsi_pct_thresh']:.2f}")
            print(f"    {'-'*60}")
            print(f"    {'':20s} {'IN-SAMPLE':>12s}  {'OUT-OF-SAMPLE':>14s}")
            print(f"    {'Trades':20s} {is_['trades']:>12d}  {oos['trades']:>14d}")
            print(f"    {'Win Rate':20s} {is_['win_rate']:>11.1f}%  {oos['win_rate']:>13.1f}%")
            print(f"    {'Expectancy (Rs)':20s} {is_['expectancy']:>12.2f}  {oos['expectancy']:>14.2f}{degradation}")
            print(f"    {'Net PnL (Rs)':20s} {is_['net_pnl']:>12.2f}  {oos['net_pnl']:>14.2f}")
            print(f"    {'Sharpe':20s} {is_['sharpe']:>12.3f}  {oos['sharpe']:>14.3f}")
            print(f"    Verdict: {oos_verdict}")

        # Summary
        oos_exps = [r["out_of_sample"]["expectancy"] for r in results]
        oos_pnls = [r["out_of_sample"]["net_pnl"] for r in results]
        profitable = sum(1 for e in oos_exps if e > 0)

        print(f"\n{'='*w}")
        print(f"  SUMMARY")
        print(f"{'='*w}")
        print(f"  Windows tested:        {len(results)}")
        print(f"  Profitable OOS:        {profitable}/{len(results)}")
        print(f"  Avg OOS expectancy:    Rs.{sum(oos_exps)/len(oos_exps):.2f}" if oos_exps else "  N/A")
        print(f"  Total OOS PnL:         Rs.{sum(oos_pnls):,.2f}")

        if profitable >= len(results) * 0.6:
            print(f"  VERDICT: STRATEGY HAS EDGE (>{profitable}/{len(results)} windows profitable OOS)")
        elif profitable >= len(results) * 0.4:
            print(f"  VERDICT: MARGINAL — needs more data or parameter refinement")
        else:
            print(f"  VERDICT: NO EDGE — strategy is curve-fit or broken")
        print(f"{'='*w}\n")


# ── Data Fetcher ──────────────────────────────────────────────────────────────

def fetch_historical_data(
    instrument_key: str,
    months_back: int = 3,
    access_token: Optional[str] = None,
) -> pl.DataFrame:
    """
    Fetch historical 1-minute candles from Upstox REST API.

    Args:
        instrument_key: e.g. "NSE_EQ|INE002A01018" (RELIANCE)
        months_back: how many months of data to fetch
        access_token: Upstox OAuth token (reads from .env if None)

    Returns:
        Polars DataFrame with columns: timestamp, open, high, low, close, volume
    """
    import requests
    from datetime import datetime, timezone
    from dateutil.relativedelta import relativedelta

    if access_token is None:
        from config.settings import UPSTOX_ACCESS_TOKEN
        access_token = UPSTOX_ACCESS_TOKEN

    headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
    all_candles = []

    now = datetime.now(timezone.utc)
    for m in range(months_back):
        to_date = now - relativedelta(months=m)
        from_date = now - relativedelta(months=m + 1)
        url = (
            f"https://api.upstox.com/v2/historical-candle/{instrument_key}/1minute/"
            f"{to_date.strftime('%Y-%m-%d')}/{from_date.strftime('%Y-%m-%d')}"
        )
        try:
            r = requests.get(url, headers=headers, timeout=15)
            if r.status_code == 200:
                candles = r.json().get("data", {}).get("candles", [])
                all_candles.extend(candles)
                logger.info("Fetched %d candles for %s (%s to %s)",
                            len(candles), instrument_key,
                            from_date.strftime('%Y-%m-%d'), to_date.strftime('%Y-%m-%d'))
            else:
                logger.warning("API error %d for %s: %s", r.status_code, instrument_key, r.text[:100])
        except Exception as exc:
            logger.error("Fetch failed for %s: %s", instrument_key, exc)

    if not all_candles:
        return pl.DataFrame()

    # Convert to Polars DataFrame
    rows = []
    for c in all_candles:
        if len(c) < 6:
            continue
        rows.append({
            "timestamp": datetime.fromisoformat(c[0].replace("+05:30", "+05:30")),
            "open": float(c[1]),
            "high": float(c[2]),
            "low": float(c[3]),
            "close": float(c[4]),
            "volume": int(c[5]),
        })

    df = pl.DataFrame(rows)
    df = df.sort("timestamp").unique(subset=["timestamp"], keep="first")
    logger.info("Total: %d unique candles for %s", len(df), instrument_key)
    return df
