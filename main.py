#!/usr/bin/env python3
"""Solana 1h bar paper-trading bot (agent-fun/bars-replay/v1), long only.

Draft notes (why this shape, from the dev window and its mirror image):
- The dev window is a broad slide: all seven symbols end down 3-14%, so an
  equal-weight buy-and-hold bleeds the whole way; cash has to be an option.
- A pure momentum rotation churned itself to death in simulation: exact
  rebalancing to target weights paid the 10bp fee plus slippage every few
  bars and finished behind buy-and-hold even while prices fell.
- What survived both the dev window and a time-reversed (rising) copy of it
  was a two-sleeve blend: trend positions plus sharp-dip rebounds, traded
  only on membership changes, never resized while held.
- Trend sleeve: hold a symbol while its EMA(8) sits above EMA(21) on hourly
  closes; state-based entry (not just the cross bar) so a warm-up that ends
  mid-trend still gets invested on the first tradable batch.
- Dip sleeve: a 6-bar drop of 2.5% or more buys a rebound stake, held at
  most 12 bars; if the trend sleeve claims the symbol meanwhile, the dip
  timer is dropped and the trend exit rule owns the position.
- Stakes are 22% of equity (trend) and 20% (dip), under the 25% weight cap,
  so four trend names can be near fully invested in a broad advance while a
  single name can never dominate the drawdown.
- A hard stop sells any position worth 7% under its cost, fees included;
  it rarely fires in simulation but bounds a gap-down against the 25%
  drawdown guardrail.
- If fewer than 8 orders have gone out by tradable bar 48, the dip trigger
  relaxes to 1.5% so a quiet window still clears the minimum-trades bar.
- Orders are decided on a bar close and fill at the next open; slippage is
  capped at 150bp for buys and 200bp for sells, wide enough for the pool
  impact of a ~$2k order, tight enough to refuse a broken print.
- Deterministic: no clock, no randomness, no environment reads; the same
  hello and batch lines always produce byte-identical orders replies.
"""

import json
import sys

FAST = 8
SLOW = 21
DIP_BARS = 6
DIP_DROP = 0.025
DIP_DROP_QUIET = 0.015
DIP_HOLD = 12
TREND_STAKE_BPS = 2200
DIP_STAKE_BPS = 2000
STOP_RATIO = 0.93
BUY_SLIPPAGE_BPS = 150
SELL_SLIPPAGE_BPS = 200
QUIET_BAR = 48
MIN_ORDERS = 8


class Ema:
    """One exponential average, seeded by the mean of its first span closes."""

    def __init__(self, span):
        self.span = span
        # Smoothing factor is fixed for a given span; compute it once
        # instead of dividing on every bar pushed through the average.
        self.alpha = 2.0 / (span + 1)
        self.warm = []
        self.value = None

    def push(self, close):
        if self.value is not None:
            self.value += self.alpha * (close - self.value)
        else:
            self.warm.append(close)
            if len(self.warm) == self.span:
                self.value = sum(self.warm) / self.span
                self.warm = []


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.warmup = hello.get("warmup_bars", 0)
        self.closes = {s: [] for s in self.symbols}
        self.fast = {s: Ema(FAST) for s in self.symbols}
        self.slow = {s: Ema(SLOW) for s in self.symbols}
        self.dip_since = {}
        self.orders_sent = 0
        self.counter = 0

    def value(self, symbol, qty, price):
        meta = self.meta[symbol]
        scale = self.hello["capital"]["quote_scale"]
        return qty * price * 10 ** scale // 10 ** (meta["qty_scale"] + meta["price_scale"])

    def trend_up(self, symbol):
        fast, slow = self.fast[symbol].value, self.slow[symbol].value
        return fast is not None and slow is not None and fast > slow

    def trend_down(self, symbol):
        fast, slow = self.fast[symbol].value, self.slow[symbol].value
        return fast is not None and slow is not None and fast < slow

    def on_batch(self, batch):
        seq = batch["seq"]
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            if symbol not in self.closes:
                continue
            close = float(bar["c"])
            self.closes[symbol].append(close)
            self.fast[symbol].push(close)
            self.slow[symbol].push(close)
        if seq < self.warmup:
            return []

        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        held = {p["symbol"]: p for p in account["positions"]}
        latest = {bar["symbol"]: int(bar["c"]) for bar in batch["bars"]}
        caps = self.hello["caps"]
        min_notional = int(self.hello["fees"]["min_notional_quote_units"])
        tradable = seq - self.warmup
        dip_drop = DIP_DROP_QUIET if (tradable >= QUIET_BAR and self.orders_sent < MIN_ORDERS) else DIP_DROP

        sells = []
        for symbol in self.symbols:
            if symbol not in held:
                continue
            if self.trend_up(symbol):
                self.dip_since.pop(symbol, None)
            qty = int(held[symbol]["qty"])
            cost = int(held[symbol]["cost_quote_units"])
            price = latest.get(symbol)
            stopped = price is not None and cost > 0 and self.value(symbol, qty, price) < cost * STOP_RATIO
            dip_expired = (
                symbol in self.dip_since
                and seq - self.dip_since[symbol] >= DIP_HOLD
                and not self.trend_up(symbol)
            )
            if stopped or dip_expired or (self.trend_down(symbol) and symbol not in self.dip_since):
                sells.append(symbol)
                self.dip_since.pop(symbol, None)

        trend_buys = []
        dip_buys = []
        for symbol in self.symbols:
            if symbol in held or symbol not in latest:
                continue
            closes = self.closes[symbol]
            if self.trend_up(symbol):
                gap = (self.fast[symbol].value - self.slow[symbol].value) / self.slow[symbol].value
                trend_buys.append((-gap, symbol))
            elif len(closes) > DIP_BARS:
                # One ratio serves both the trigger test and the ranking key.
                drop = closes[-1] / closes[-1 - DIP_BARS] - 1.0
                if drop <= -dip_drop:
                    dip_buys.append((drop, symbol))
        trend_buys.sort()
        dip_buys.sort()

        orders = []
        for symbol in sells:
            orders.append({
                "side": "sell",
                "symbol": symbol,
                "qty": str(int(held[symbol]["qty"])),
                "max_slippage_bps": SELL_SLIPPAGE_BPS,
            })

        room_positions = caps["max_open_positions"] - len(held)
        budget = cash
        for stake_bps, candidates, is_dip in (
            (TREND_STAKE_BPS, trend_buys, False),
            (DIP_STAKE_BPS, dip_buys, True),
        ):
            for _, symbol in candidates:
                if room_positions <= 0 or len(orders) >= caps["max_orders_per_bar"]:
                    break
                stake = equity * stake_bps // 10000
                weight_room = equity * caps["max_weight_bps"] // 10000
                amount = min(stake, weight_room, budget)
                if amount < min_notional:
                    continue
                orders.append({
                    "side": "buy",
                    "symbol": symbol,
                    "notional_quote_units": str(amount),
                    "max_slippage_bps": BUY_SLIPPAGE_BPS,
                })
                budget -= amount
                room_positions -= 1
                if is_dip:
                    self.dip_since[symbol] = seq

        for order in orders:
            self.counter += 1
            order["client_id"] = "o%d" % self.counter
        self.orders_sent += len(orders)
        return orders


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg) if bot is not None else []
            out.write(json.dumps({"type": "reply", "seq": msg["seq"], "orders": orders},
                                 separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
