#!/usr/bin/env python3
"""Approximate local backtest of main.py on the kit's dev bars.

Usage:
    python3 backtest.py <kit-dir>/dataset/bars [start_bar] [length_bars]

This is a sanity check, not the house grader: orders decided on a bar fill
at the next bar's open, each fill pays 15 bps (10 fee + 5 slippage), pool
impact is ignored (under a basis point at this size), and positions are
flattened at the final close paying another 15 bps.  Paper money only.
"""

import gzip
import json
import os
import sys

import main as bot_module

SYMBOLS = ["FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF"]
# (price_scale, qty_scale) per symbol, as the kit manifest lists them.
SCALES = {
    "FARTCOIN": (10, 6), "JITOSOL": (7, 9), "POPCAT": (11, 9),
    "RAY": (9, 6), "SOL": (7, 9), "WETH": (6, 8), "WIF": (10, 6),
}
COST = 0.0015
START_CASH = 10_000.0


def load_bars(bars_dir):
    data = {}
    for symbol in SYMBOLS:
        path = os.path.join(bars_dir, f"{symbol}.ndjson.gz")
        with gzip.open(path, "rt") as handle:
            data[symbol] = [json.loads(line) for line in handle]
    return data


def hello():
    return {
        "type": "hello",
        "protocol": "agent-fun/bars-replay/v1",
        "seed": "1",
        "capital": {"quote": "USDC", "quote_scale": 6,
                    "quote_units": "10000000000"},
        "symbols": [
            {"symbol": s, "mint": "x", "price_scale": SCALES[s][0],
             "qty_scale": SCALES[s][1]}
            for s in SYMBOLS
        ],
        "caps": {"max_open_positions": 10, "max_orders_per_bar": 16,
                 "max_weight_bps": 2500, "shorts": False, "leverage": False},
        "fees": {"fee_bps": 10, "slippage_bps": 5,
                 "min_notional_quote_units": "1000000"},
        "warmup_bars": 0,
    }


def run(bars_dir, start=0, length=None):
    data = load_bars(bars_dir)
    total = min(len(rows) for rows in data.values())
    end = total if length is None else min(total, start + length)
    bot = bot_module.Bot(hello())
    cash = START_CASH
    qty = {s: 0.0 for s in SYMBOLS}  # coin units: value = qty * price
    pending = []
    trades = 0
    peak = START_CASH
    max_drawdown = 0.0

    def price(symbol, index, key):
        return int(data[symbol][index][key]) / 10 ** SCALES[symbol][0]

    for index in range(start, end):
        # Fills at this bar's open; buys only from cash held before sells.
        cash_before = cash
        for order in pending:
            symbol = order["symbol"]
            if order["side"] == "buy":
                spend = min(int(order["notional_quote_units"]) / 1e6, cash_before)
                if spend > 0:
                    qty[symbol] += spend * (1 - COST) / price(symbol, index, "o")
                    cash -= spend
                    cash_before -= spend
                    trades += 1
        for order in pending:
            symbol = order["symbol"]
            if order["side"] == "sell":
                sold = min(qty[symbol],
                           int(order["qty"]) / 10 ** SCALES[symbol][1])
                cash += sold * price(symbol, index, "o") * (1 - COST)
                qty[symbol] -= sold
                trades += 1
        pending = []

        equity = cash + sum(qty[s] * price(s, index, "c") for s in SYMBOLS)
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, 1 - equity / peak)
        if index == end - 1:
            break

        positions = [
            {"symbol": s, "qty": str(int(qty[s] * 10 ** SCALES[s][1])),
             "cost_quote_units": str(int(qty[s] * price(s, index, "c") * 1e6))}
            for s in SYMBOLS if qty[s] > 1e-9
        ]
        batch = {
            "type": "batch",
            "seq": index - start,
            "t": int(data["SOL"][index]["t"]),
            "bars": [
                {"symbol": s, "o": data[s][index]["o"], "h": data[s][index]["h"],
                 "l": data[s][index]["l"], "c": data[s][index]["c"],
                 "o_depth": data[s][index]["o_depth"],
                 "c_depth": data[s][index]["c_depth"]}
                for s in SYMBOLS
            ],
            "fills": [],
            "account": {
                "cash_quote_units": str(int(cash * 1e6)),
                "positions": positions,
                "equity_quote_units": str(int(equity * 1e6)),
            },
        }
        pending = bot.on_batch(batch)

    final = cash + sum(
        qty[s] * price(s, end - 1, "c") * (1 - COST) for s in SYMBOLS)
    return {
        "bars": end - start,
        "net_pnl_usd": round(final - START_CASH, 2),
        "trades": trades,
        "max_drawdown_pct": round(100 * max_drawdown, 2),
        "final_equity_usd": round(final, 2),
    }


if __name__ == "__main__":
    bars_dir = sys.argv[1]
    start = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    length = int(sys.argv[3]) if len(sys.argv) > 3 else None
    print(json.dumps(run(bars_dir, start, length), indent=2))
