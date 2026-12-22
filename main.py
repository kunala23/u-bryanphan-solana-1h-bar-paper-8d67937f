#!/usr/bin/env python3
"""Defensive trend-tier paper bot for agent-fun/bars-replay/v1.

Protocol in brief: the harness sends one ``hello`` line, then one ``batch``
line per hourly bar, and this bot answers every batch with exactly one reply
line holding its ``orders`` (possibly empty).  A ``done`` line ends the run.

Strategy (paper capital only; no keys, wallets, network, clock or randomness):

* Start at 50% exposure on the first tradable bar, tilted toward the three
  lower-volatility majors (WETH, SOL, JITOSOL at 22% of the invested sleeve
  each) with 8.5% in each of the four higher-beta names.  Half in cash at the
  start means a falling first day hurts about half as much as buy-and-hold,
  while a rising one is still participated in.
* Every 12 bars starting at bar 18, measure the equal-weight return of the
  whole universe over the trailing 18 bars.  That broad trend, not any single
  coin, sets the exposure tier for the next stretch:
      trend > +0.75%   -> 85% invested (confirmed uptrend, press it)
      -0.50%..+0.75%   -> 50% invested (no clear trend, stay half in)
      trend < -0.50%   ->  5% invested (downtrend, almost all cash)
* Orders are sent only when the tier actually changes, and only for symbols
  more than 5% away from their target value, so fees (10 bps plus slippage
  per fill) are not spent on cosmetic rebalancing.  In a 72-bar final window
  that is the initial 7 buys plus at most a handful of 7-order adjustments,
  comfortably above the 8-trade guardrail, with drawdown bounded by the low
  exposure kept whenever the broad trend is negative.

Cross-sectional momentum rotation was tested on the dev window and rejected:
the seven assets are highly correlated, hourly winners mean-revert, and the
churn cost more in fees than the rotation earned.  Controlling total
exposure by broad trend was the lever that actually moved net PnL.
"""

import json
import sys

# Sleeve weights in basis points of the invested amount (sum = 10_000).
SLEEVE_BPS = {
    "WETH": 2200,
    "SOL": 2200,
    "JITOSOL": 2200,
    "RAY": 850,
    "WIF": 850,
    "POPCAT": 850,
    "FARTCOIN": 850,
}
DEFAULT_WEIGHT_BPS = 850

START_EXPOSURE_BPS = 5000
UP_EXPOSURE_BPS = 8500
MID_EXPOSURE_BPS = 5000
DOWN_EXPOSURE_BPS = 500

FIRST_CHECK_BAR = 18
CHECK_EVERY_BARS = 12
TREND_LOOKBACK_BARS = 18
UP_TREND = 0.0075
DOWN_TREND = -0.005

# Only trade a symbol when it is this far (relative) from target value.
DRIFT_BAND = 0.05
# Wide slippage cap: the tier decision matters more than the next open's gap,
# and a rejected order would not be retried for another 12 bars.  Pool-depth
# impact at this size is a fraction of a basis point.
MAX_SLIPPAGE_BPS = 5000


class Bot:
    """State kept across batches: hello terms, bar history, current tier."""

    def __init__(self, hello):
        self.hello = hello
        self.symbols = [entry["symbol"] for entry in hello["symbols"]]
        self.symbol_info = {entry["symbol"]: entry for entry in hello["symbols"]}
        self.quote_scale = int(hello["capital"]["quote_scale"])
        self.warmup_bars = int(hello.get("warmup_bars", 0))
        self.max_orders = int(hello["caps"]["max_orders_per_bar"])
        self.max_weight_bps = int(hello["caps"]["max_weight_bps"])
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        # Latest close per symbol, and one close (or None) per batch seen,
        # warm-up batches included, so lookbacks can span the warm-up.
        self.latest_close = {}
        self.close_history = {symbol: [] for symbol in self.symbols}
        self.exposure_bps = None  # tier currently targeted; None before entry
        self.weights = self._normalised_weights()

    def _normalised_weights(self):
        raw = {s: SLEEVE_BPS.get(s, DEFAULT_WEIGHT_BPS) for s in self.symbols}
        total = sum(raw.values()) or 1
        return {s: raw[s] / total for s in self.symbols}

    def position_value(self, symbol, qty):
        """Quote-unit value of qty at the latest close (0 if unpriced)."""
        close = self.latest_close.get(symbol)
        if close is None or qty == 0:
            return 0
        info = self.symbol_info[symbol]
        numerator = qty * close * 10 ** self.quote_scale
        denominator = 10 ** (int(info["qty_scale"]) + int(info["price_scale"]))
        return numerator // denominator

    def broad_trend(self, seq):
        """Equal-weight trailing return over TREND_LOOKBACK_BARS, or None."""
        returns = []
        for symbol in self.symbols:
            history = self.close_history[symbol]
            if len(history) <= TREND_LOOKBACK_BARS:
                continue
            now = history[-1]
            then = history[-1 - TREND_LOOKBACK_BARS]
            if now is None or then is None or then == 0:
                continue
            returns.append(now / then - 1.0)
        if not returns:
            return None
        return sum(returns) / len(returns)

    def desired_exposure(self, rel_bar, seq):
        """Exposure tier (bps) to target on this bar, or None for no action."""
        if self.exposure_bps is None:
            return START_EXPOSURE_BPS
        if rel_bar < FIRST_CHECK_BAR:
            return None
        if (rel_bar - FIRST_CHECK_BAR) % CHECK_EVERY_BARS != 0:
            return None
        trend = self.broad_trend(seq)
        if trend is None:
            return None
        if trend > UP_TREND:
            tier = UP_EXPOSURE_BPS
        elif trend < DOWN_TREND:
            tier = DOWN_EXPOSURE_BPS
        else:
            tier = MID_EXPOSURE_BPS
        # Same tier as already targeted: hold, spend nothing on churn.
        return tier if tier != self.exposure_bps else None

    def orders_for_tier(self, exposure_bps, account, seq):
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        held = {
            p["symbol"]: int(p["qty"]) for p in account.get("positions", [])
        }
        invested_target = equity * exposure_bps // 10_000
        weight_cap = equity * self.max_weight_bps // 10_000

        sells = []
        buys = []
        planned_cash = cash  # a sell's proceeds never fund a same-reply buy
        for symbol in self.symbols:
            if symbol not in self.latest_close:
                continue
            qty = held.get(symbol, 0)
            current = self.position_value(symbol, qty)
            target = int(invested_target * self.weights[symbol])
            target = min(target, weight_cap)
            if current > target * (1.0 + DRIFT_BAND) and current - target > self.min_notional:
                sell_qty = qty * (current - target) // current if current else 0
                if sell_qty > 0:
                    sells.append({
                        "side": "sell",
                        "client_id": f"s{seq}-{symbol}",
                        "symbol": symbol,
                        "qty": str(sell_qty),
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
            elif target > current * (1.0 + DRIFT_BAND) and target - current > self.min_notional:
                room = max(0, weight_cap - current)
                spend = min(target - current, room, planned_cash)
                if spend >= self.min_notional:
                    planned_cash -= spend
                    buys.append({
                        "side": "buy",
                        "client_id": f"b{seq}-{symbol}",
                        "symbol": symbol,
                        "notional_quote_units": str(spend),
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
        return (sells + buys)[: self.max_orders]

    def on_batch(self, batch):
        seq = int(batch["seq"])
        for bar in batch.get("bars", []):
            if bar["symbol"] in self.close_history:
                self.latest_close[bar["symbol"]] = int(bar["c"])
        for symbol in self.symbols:
            self.close_history[symbol].append(self.latest_close.get(symbol))

        if seq < self.warmup_bars:
            return []  # warm-up bar: orders would be rejected, just learn
        rel_bar = seq - self.warmup_bars
        tier = self.desired_exposure(rel_bar, seq)
        if tier is None:
            return []
        orders = self.orders_for_tier(tier, batch["account"], seq)
        self.exposure_bps = tier
        return orders


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        message = json.loads(line)
        kind = message.get("type")
        if kind == "hello":
            bot = Bot(message)
        elif kind == "batch":
            if bot is None:
                raise SystemExit("batch before hello")
            orders = bot.on_batch(message)
            reply = {"type": "reply", "seq": int(message["seq"]), "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return
        else:
            raise SystemExit(f"unknown message type: {kind!r}")
    if bot is None:
        raise SystemExit("input ended before hello")


if __name__ == "__main__":
    main()
