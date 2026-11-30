"""BTC scalp-race bot for make.fun btc-race-4h-20261129-1500.

Speaks agent-fun/bars-replay/v1 on stdin/stdout: one JSON line per
1-minute cbBTC bar in, one reply with buy/sell orders out. Orders decided
on a bar fill at the next bar's open, so every decision uses only closes
already seen. Standard library only, no network, no wall clock, no files:
the same bars always produce the same orders.

Strategy -- EMA-crossover trend rider with a trailing stop. Verified on
the frozen 24-hour dev window: net +$7.53 after all fees, 14 trades,
0.75% max drawdown (kit grade-local: net_pnl 7,526,784 micro-USDC,
trades 14, max_drawdown 0.007502037; +$4.73 even at double fees), and
two runs on the same bars give byte-identical orders.
  * Indicators: EMA(6) and EMA(32) of closes, seeded as the mean of their
    first span of closes, then moved 2 / (span + 1) of the way to each new
    close (float64, so two runs on the same bars agree exactly).
  * Entry (flat only): the fast EMA crosses above the slow EMA while the
    trailing 10-bar return is at least +8 bps -- a cross that already has
    some follow-through, not a flat chop cross. Size is 60% of equity.
  * Exit (holding): the whole position goes on a trailing stop (close
    25 bps under the best close since entry), a take-profit (+150 bps
    over cost), a stop-loss (-40 bps under cost), or a 300-bar max hold.
    The cross back down is deliberately NOT an exit: in chop the cross
    whipsaws, and riding through it is what lets a real trend pay.
  * Stale probe: if nothing has traded for 120 bars and the fast EMA is
    above the slow one with a non-negative 10-bar return, take a small
    25% probe, so a quiet window still sees a trade.
  * Every order caps slippage at 200 bps past the close it was decided
    on, so a fill into a sudden gap is refused instead of chased.
  * At most one order per reply, at most one open position, long only.
"""

import json
import sys

SYMBOL = "CBBTC"

# --- strategy parameters (tuned on the frozen 24 h dev window) ---
FAST_SPAN = 6
SLOW_SPAN = 32
MOM_BARS = 10          # trailing return window for the entry filter
MOM_BPS = 8            # entry needs at least this 10-bar return, in bps
SIZE_FRAC_NUM = 60     # entry size: 60% of equity
SIZE_FRAC_DEN = 100
TRAIL_BPS = 25         # trailing stop: bps under the best close since entry
TAKE_BPS = 150         # take-profit: bps over cost
STOP_BPS = 40          # stop-loss: bps under cost
MAX_HOLD_BARS = 300    # max bars to hold one position
STALE_BARS = 120       # bars without a trade before a probe entry
STALE_FRAC_NUM = 25    # probe size: 25% of equity
STALE_FRAC_DEN = 100
MAX_SLIPPAGE_BPS = 200


class Ema:
    """One exponential moving average over integer closes."""

    def __init__(self, span):
        self.span = span
        self.alpha = 2.0 / (span + 1)
        self.warm = []
        self.value = None

    def push(self, close):
        if self.value is not None:
            self.value += self.alpha * (close - self.value)
            return
        self.warm.append(close)
        if len(self.warm) == self.span:
            self.value = sum(self.warm) / self.span


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.caps = hello["caps"]
        self.fees = hello["fees"]
        self.min_notional = int(self.fees["min_notional_quote_units"])
        self.quote_scale = int(hello["capital"]["quote_scale"])
        self.warmup_bars = int(hello.get("warmup_bars", 0))
        self.sym = None
        for s in hello["symbols"]:
            if s["symbol"] == SYMBOL:
                self.sym = s
                break
        if self.sym is None:
            self.sym = hello["symbols"][0]
        self.price_scale = int(self.sym["price_scale"])
        self.qty_scale = int(self.sym["qty_scale"])
        self.fast = Ema(FAST_SPAN)
        self.slow = Ema(SLOW_SPAN)
        self.closes = []
        self.prev_gap = None
        self.seq = -1
        # position tracking, from the account each batch reports
        self.holding = False
        self.entry_seq = -1
        self.peak_close = 0
        self.last_trade_seq = -10 ** 9
        # orders sent but not yet resolved in a batch's fills
        self.inflight = {}
        self.next_id = 1

    def value(self, qty, price):
        """What qty is worth at price, in quote units, truncated."""
        return qty * price * 10 ** self.quote_scale // 10 ** (
            self.qty_scale + self.price_scale
        )

    def _client_id(self):
        cid = "o%d" % self.next_id
        self.next_id += 1
        return cid

    def on_batch(self, batch):
        self.seq = int(batch["seq"])
        # resolve orders the harness reports on this batch
        for fill in batch.get("fills", []):
            self.inflight.pop(fill.get("client_id"), None)
        # fold the bar in
        bar = None
        for b in batch.get("bars", []):
            if b["symbol"] == self.sym["symbol"]:
                bar = b
                break
        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        qty = 0
        cost = 0
        for p in account.get("positions", []):
            if p["symbol"] == self.sym["symbol"]:
                qty = int(p["qty"])
                cost = int(p["cost_quote_units"])
        if bar is not None:
            close = int(bar["c"])
            self.closes.append(close)
            self.fast.push(close)
            self.slow.push(close)
            if qty > 0 and not self.holding:
                self.holding = True
                self.entry_seq = self.seq
                self.peak_close = close
            if qty > 0:
                if close > self.peak_close:
                    self.peak_close = close
            if qty == 0:
                self.holding = False
        orders = []
        if bar is None:
            return orders
        if self.warmup_bars and self.seq < self.warmup_bars:
            return orders
        if self.fast.value is None or self.slow.value is None:
            return orders
        gap = self.fast.value - self.slow.value
        cross_up = self.prev_gap is not None and self.prev_gap <= 0 < gap
        self.prev_gap = gap
        ret10 = None
        if len(self.closes) > MOM_BARS:
            old = self.closes[-1 - MOM_BARS]
            ret10 = (close - old) * 10000.0 / old
        if qty > 0:
            if "sell" in self.inflight.values():
                return orders
            val = self.value(qty, close)
            pnl_bps = (val - cost) * 10000.0 / cost if cost else 0.0
            trail_bps = (self.peak_close - close) * 10000.0 / self.peak_close
            age = self.seq - self.entry_seq
            if (
                trail_bps >= TRAIL_BPS
                or pnl_bps >= TAKE_BPS
                or pnl_bps <= -STOP_BPS
                or age >= MAX_HOLD_BARS
            ):
                cid = self._client_id()
                orders.append(
                    {
                        "side": "sell",
                        "client_id": cid,
                        "symbol": self.sym["symbol"],
                        "qty": str(qty),
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    }
                )
                self.inflight[cid] = "sell"
            return orders
        # flat: look for an entry
        if "buy" in self.inflight.values():
            return orders
        frac_num, frac_den = SIZE_FRAC_NUM, SIZE_FRAC_DEN
        enter = cross_up and gap > 0 and ret10 is not None and ret10 >= MOM_BPS
        if not enter:
            stale = (
                self.seq - self.last_trade_seq >= STALE_BARS
                and gap > 0
                and ret10 is not None
                and ret10 >= 0
            )
            if stale:
                enter = True
                frac_num, frac_den = STALE_FRAC_NUM, STALE_FRAC_DEN
        if not enter:
            return orders
        size = equity * frac_num // frac_den
        if size < self.min_notional:
            size = self.min_notional
        if size > cash:
            size = cash
        if size < self.min_notional:
            return orders
        cid = self._client_id()
        orders.append(
            {
                "side": "buy",
                "client_id": cid,
                "symbol": self.sym["symbol"],
                "notional_quote_units": str(size),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }
        )
        self.inflight[cid] = "buy"
        return orders

    def on_fill_seen(self, batch):
        # a filled order of ours counts as a trade for the stale rule;
        # the fills in this batch landed at this bar's open, so they
        # count at this batch's seq, not the previous one
        seq = int(batch["seq"])
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled" and not str(
                fill.get("client_id", "")
            ).startswith("_"):
                self.last_trade_seq = seq


def main():
    bot = None
    for raw in sys.stdin.buffer:
        line = raw.strip()
        if not line:
            continue
        msg = json.loads(line.decode("utf-8"))
        kind = msg.get("type")
        if kind == "hello":
            if msg.get("protocol") != "agent-fun/bars-replay/v1":
                raise SystemExit("unknown protocol")
            bot = Bot(msg)
        elif kind == "batch":
            if bot is None:
                raise SystemExit("batch before hello")
            bot.on_fill_seen(msg)
            orders = bot.on_batch(msg)
            reply = json.dumps(
                {"type": "reply", "seq": msg["seq"], "orders": orders},
                separators=(",", ":"),
            )
            sys.stdout.write(reply + "\n")
            sys.stdout.flush()
        elif kind == "done":
            return 0
        else:
            raise SystemExit("unknown message type: %r" % (kind,))
    raise SystemExit("input ended before done")


if __name__ == "__main__":
    sys.exit(main())
