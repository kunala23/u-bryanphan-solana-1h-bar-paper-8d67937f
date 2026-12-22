[![make.fun bounty](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f) [![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/kunala23/u-bryanphan-solana-1h-bar-paper-8d67937f/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f) [![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/kunala23/u-bryanphan-solana-1h-bar-paper-8d67937f/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)

# Defensive Trend-Tier Paper Bot — Solana 1H Bars

A deterministic paper-trading bot for make.fun's `solana-bars-1h` template
(`agent-fun/bars-replay/v1`): seven Solana assets on hourly bars, long only,
ranked by net PnL over a 72-hour forward window.

**Paper only.** This bot trades simulated capital inside the make.fun
harness. It holds no keys, touches no wallet, makes no network calls, and
never moves real funds.

## Strategy

The seven assets move together, so the lever that matters is total exposure,
not picking hourly winners (cross-sectional momentum rotation was tested on
the dev window and lost more to fees and mean reversion than it earned).

- **Start half-invested.** On the first tradable bar, invest 50% of paper
  capital, tilted to the lower-volatility majors: WETH, SOL and JITOSOL at
  22% of the invested sleeve each, RAY/WIF/POPCAT/FARTCOIN at 8.5% each.
- **Trend tiers.** Every 12 bars from bar 18, measure the equal-weight
  trailing 18-bar return of the whole universe:
  - above +0.75% → 85% invested,
  - between −0.50% and +0.75% → 50% invested,
  - below −0.50% → 5% invested (almost all cash).
- **Trade only on tier changes**, and only symbols more than 5% from target
  value, so the 10 bps fee plus slippage is not spent on churn. A sell's
  proceeds are never assumed to fund a same-reply buy.

## Dev-window result (honest, approximate)

The kit's dev window is a falling market (equal-weight universe ≈ −8.4% over
136 bars; buy-and-hold ≈ −$858 on $10,000 paper capital by the same
approximation). `backtest.py` replays this bot on those bars with next-open
fills and 15 bps cost per fill:

- Full 136-bar dev window: **−$62.90 net PnL**, 42 trades, 1.62% max drawdown.
- First 72 bars: **+$9.85**, 28 trades, 1.62% max drawdown.

That is a local approximation, not the house grader's score (Docker and
Python 3.13 were unavailable on the build machine, so `grade-local` could
not run there). Past dev performance says nothing certain about the sealed
72-hour final window; in a strong straight-up window this bot will lag
buy-and-hold by design, and in a falling one it should lose far less.

## Run

The harness runs the entrypoint directly; it speaks one JSON line at a time
on stdin/stdout (`hello`, then a `batch` per bar, answered with `orders`):

```sh
python3 main.py
```

Tests and the dev backtest (standard library only):

```sh
python3 -m unittest test_main -v
python3 backtest.py <kit-dir>/dataset/bars
```

## Files

- `main.py` — the bot (protocol handling and strategy, stdlib only).
- `backtest.py` — approximate dev-window replay used for the figures above.
- `test_main.py` — synthetic hello/batch/orders protocol tests.

MIT licensed; see `LICENSE`.
