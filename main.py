#!/usr/bin/env python3
"""Solana 1h paper sprint bot: Donchian breakouts with a trailing exit.

agent-fun/bars-replay/v1 over stdin/stdout. A symbol is bought when its close
breaks the prior 48-bar high while the 12-bar average sits above the 48-bar
average; the position is sold on a close under the prior 24-bar low or 8%
below its entry close. At most three names, equal slices, 10% cash reserve.
"""
import json
import sys

BREAKOUT, EXIT_LOW, FAST, SLOW = 48, 24, 12, 48
STOP = 0.92
MAX_NAMES, RESERVE, SLIP = 3, 0.10, 300


class BreakoutBot:
    def __init__(self):
        self.series = {}
        self.entry_close = {}
        self.warmup = 0
        self.max_orders = 8
        self.min_notional = 1
        self.seq = -1

    def hello(self, msg):
        for s in msg.get("symbols", []):
            self.series[s["symbol"]] = []
        self.warmup = int(msg.get("warmup_bars", 0) or 0)
        self.max_orders = int((msg.get("caps") or {}).get("max_orders_per_bar", 8) or 8)
        self.min_notional = max(1, int((msg.get("fees") or {}).get(
            "min_notional_quote_units", 0) or 0))

    def ingest(self, bars):
        for bar in bars or []:
            sym, close = bar.get("symbol"), int(bar.get("c", 0) or 0)
            if sym and close > 0:
                data = self.series.setdefault(sym, [])
                data.append(close)
                del data[:-500]

    @staticmethod
    def mean(values):
        return sum(values) / len(values) if values else 0.0

    def breakout(self, data):
        if len(data) <= BREAKOUT:
            return False
        prior_high = max(data[-BREAKOUT - 1:-1])
        aligned = self.mean(data[-FAST:]) > self.mean(data[-SLOW:])
        return data[-1] > prior_high and aligned

    def exit_signal(self, sym, data):
        if len(data) <= EXIT_LOW:
            return False
        prior_low = min(data[-EXIT_LOW - 1:-1])
        entry = self.entry_close.get(sym, 0)
        return data[-1] < prior_low or (entry > 0 and data[-1] < entry * STOP)

    def decide(self, batch):
        if self.seq < self.warmup:
            return []
        account = batch.get("account", {}) or {}
        cash = int(account.get("cash_quote_units", 0) or 0)
        held = {p["symbol"]: int(p.get("qty", 0) or 0)
                for p in account.get("positions", []) or [] if int(p.get("qty", 0) or 0) > 0}
        orders = []
        for sym, qty in sorted(held.items()):
            if len(orders) < self.max_orders and self.exit_signal(sym, self.series.get(sym, [])):
                orders.append({"side": "sell", "client_id": f"x{self.seq}-{sym}",
                               "symbol": sym, "qty": str(qty), "max_slippage_bps": SLIP})
                self.entry_close.pop(sym, None)
        room = MAX_NAMES - (len(held) - len(orders))
        fresh = [sym for sym, data in sorted(self.series.items())
                 if sym not in held and self.breakout(data)]
        # Strongest breakout first: close versus its prior high.
        fresh.sort(key=lambda s: self.series[s][-1] / max(self.series[s][-BREAKOUT - 1:-1]),
                   reverse=True)
        picks = fresh[:max(0, room)]
        if picks and cash > 0:
            slice_ = int(cash * (1.0 - RESERVE)) // len(picks)
            for sym in picks:
                if len(orders) < self.max_orders and slice_ >= self.min_notional:
                    orders.append({"side": "buy", "client_id": f"b{self.seq}-{sym}",
                                   "symbol": sym, "notional_quote_units": str(slice_),
                                   "max_slippage_bps": SLIP})
                    self.entry_close[sym] = self.series[sym][-1]
        return orders

    def serve(self):
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            kind = msg.get("type")
            if kind == "hello":
                self.hello(msg)
            elif kind == "batch":
                self.seq = int(msg.get("seq", self.seq + 1))
                self.ingest(msg.get("bars"))
                sys.stdout.write(json.dumps(
                    {"type": "reply", "seq": self.seq, "orders": self.decide(msg)},
                    separators=(",", ":")) + "\n")
                sys.stdout.flush()
            elif kind == "done":
                return


if __name__ == "__main__":
    BreakoutBot().serve()
