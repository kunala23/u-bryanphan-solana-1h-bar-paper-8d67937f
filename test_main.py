"""Synthetic protocol tests: hello -> batches of bars -> orders replies.

Run with: python3 -m unittest test_main -v
Prices are invented here; nothing touches real funds or the network.
"""

import io
import json
import unittest

import main as bot_module

SYMBOLS = ["FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF"]


def hello():
    return {
        "type": "hello",
        "protocol": "agent-fun/bars-replay/v1",
        "seed": "1",
        "capital": {"quote": "USDC", "quote_scale": 6,
                    "quote_units": "10000000000"},
        "symbols": [
            {"symbol": s, "mint": "x", "price_scale": 6, "qty_scale": 6}
            for s in SYMBOLS
        ],
        "caps": {"max_open_positions": 10, "max_orders_per_bar": 16,
                 "max_weight_bps": 2500, "shorts": False, "leverage": False},
        "fees": {"fee_bps": 10, "slippage_bps": 5,
                 "min_notional_quote_units": "1000000"},
        "warmup_bars": 0,
    }


def batch(seq, price, cash=10_000_000_000, positions=None):
    equity = cash + sum(int(p["cost_quote_units"]) for p in (positions or []))
    return {
        "type": "batch",
        "seq": seq,
        "t": seq * 3_600_000,
        "bars": [
            {"symbol": s, "o": str(price), "h": str(price), "l": str(price),
             "c": str(price), "o_depth": ["1000000000000"],
             "c_depth": ["1000000000000"]}
            for s in SYMBOLS
        ],
        "fills": [],
        "account": {"cash_quote_units": str(cash), "positions": positions or [],
                    "equity_quote_units": str(equity)},
    }


class BotTest(unittest.TestCase):
    def test_first_bar_buys_half_exposure_across_universe(self):
        bot = bot_module.Bot(hello())
        orders = bot.on_batch(batch(0, 1_000_000))
        self.assertEqual(len(orders), 7)
        self.assertTrue(all(o["side"] == "buy" for o in orders))
        spent = sum(int(o["notional_quote_units"]) for o in orders)
        # 50% of the $10,000 paper capital, give or take rounding.
        self.assertAlmostEqual(spent, 5_000_000_000, delta=10_000)
        # Majors get a bigger slice than the higher-beta names.
        by_symbol = {o["symbol"]: int(o["notional_quote_units"]) for o in orders}
        self.assertGreater(by_symbol["WETH"], by_symbol["WIF"])

    def test_quiet_bars_send_no_orders(self):
        bot = bot_module.Bot(hello())
        bot.on_batch(batch(0, 1_000_000))
        for seq in range(1, 18):
            self.assertEqual(bot.on_batch(batch(seq, 1_000_000)), [])

    def test_downtrend_check_cuts_exposure(self):
        bot = bot_module.Bot(hello())
        bot.on_batch(batch(0, 1_000_000))
        # Pretend the buys filled: $5,000 invested, $5,000 cash left.
        positions = [
            {"symbol": s, "qty": "700000000",
             "cost_quote_units": "700000000"}
            for s in SYMBOLS
        ]
        orders = []
        for seq in range(1, 19):
            price = int(1_000_000 * (0.99 ** seq))  # steady slide
            orders = bot.on_batch(
                batch(seq, price, cash=5_000_000_000, positions=positions))
        self.assertTrue(orders)
        self.assertTrue(all(o["side"] == "sell" for o in orders))

    def test_full_wire_round_trip(self):
        lines = [json.dumps(hello())]
        for seq in range(20):
            lines.append(json.dumps(batch(seq, 1_000_000)))
        lines.append(json.dumps({
            "type": "done", "seq": 20,
            "account": {"cash_quote_units": "10000000000", "positions": [],
                        "equity_quote_units": "10000000000"},
        }))
        stdin = io.StringIO("\n".join(lines) + "\n")
        stdout = io.StringIO()
        old_stdin, old_stdout = bot_module.sys.stdin, bot_module.sys.stdout
        try:
            bot_module.sys.stdin, bot_module.sys.stdout = stdin, stdout
            bot_module.main()
        finally:
            bot_module.sys.stdin, bot_module.sys.stdout = old_stdin, old_stdout
        replies = [json.loads(x) for x in stdout.getvalue().splitlines()]
        self.assertEqual(len(replies), 20)
        self.assertEqual([r["seq"] for r in replies], list(range(20)))
        self.assertEqual(len(replies[0]["orders"]), 7)


if __name__ == "__main__":
    unittest.main()
