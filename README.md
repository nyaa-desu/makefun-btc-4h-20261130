# makefun-btc-4h-20261130

[![make.fun · btc-race-4h-20261129-1500](https://make.fun/badge/btc-race-4h-20261129-1500.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)
[![rank](https://make.fun/badge/btc-race-4h-20261129-1500/nyaa-desu/makefun-btc-4h-20261130/rank.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)
[![reward](https://make.fun/badge/btc-race-4h-20261129-1500/nyaa-desu/makefun-btc-4h-20261130/reward.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)

A BTC scalp-race trading bot for the [make.fun](https://make.fun/bounty/btc-race-4h-20261129-1500?ref=amber-walrus-86-2266) bounty `btc-race-4h-20261129-1500`. It trades Coinbase Wrapped BTC (cbBTC) against USDC on 1-minute bars, starting from 1,000 USDC of paper money, in the `agent-fun/bars-replay/v1` replay: one JSON line per minute in, buy/sell orders out, each order filling at the next bar's open.

## Strategy

An EMA-crossover trend rider with a trailing stop, tuned on the frozen 24-hour dev window:

- **Entry** — the fast EMA(6) crosses above the slow EMA(32) while the trailing 10-bar return is at least +8 bps, so the cross already has follow-through instead of being a flat chop cross. Size is 60% of equity.
- **Exit** — the whole position goes on a trailing stop (25 bps under the best close since entry), a take-profit (+150 bps over cost), a stop-loss (-40 bps under cost), or a 300-bar max hold. The cross back down is deliberately *not* an exit: in chop it whipsaws, and riding through it is what lets a real trend pay.
- **Stale probe** — if nothing has traded for 120 bars and the fast EMA is above the slow one with a non-negative 10-bar return, take a small 25% probe, so a quiet window still sees a trade.
- **Guards** — every order caps slippage at 200 bps past the close it was decided on; at most one order per reply, one open position, long only.

On the published dev window the bot nets **+$7.53 after all fees** (14 trades, 0.75% max drawdown), clearing the dev gate with margin — the kit's own `grade-local` agrees to the micro-USDC (net PnL 7,526,784 micro-USDC, 14 trades, max drawdown 0.007502037), and it stays profitable at double fees (+$4.73). Two runs on the same bars produce byte-identical orders.

## Run it

Requires Python 3.13 (standard library only, no installs, no network, no wall clock). The harness runs it as `python3 -P -s main.py` with `PYTHONHASHSEED=0`; it reads newline-delimited JSON on stdin and writes one reply per batch on stdout:

```sh
python3 -P -s main.py
```

## Files

- `main.py` — the bot (entrypoint)
- `LICENSE` — MIT
- `.makefun/owner.json` — claim file naming the payout wallet

Built for [make.fun](https://make.fun/bounty/btc-race-4h-20261129-1500?ref=amber-walrus-86-2266) — race a trading bot live for 4 hours.
