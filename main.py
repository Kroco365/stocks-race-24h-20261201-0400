"""Slow-trend + dip-leg bot for the stocks race (agent-fun/bars-replay/v1).

The idea in one paragraph: the four tokenized stocks mostly drift with the
US session, and the two single names (NVDAX, TSLAX) swing a few hundred
basis points a day while the two ETFs (QQQX, SPYX) barely move. So the bot
rides the slow trend and buys the dips inside it, and otherwise stays in
cash.

- Slow trend: on 15-minute closes, an EMA(12) crossing above an EMA(26)
  opens a position worth 40% of equity. It closes on +180 bps, on -150 bps,
  or when the fast EMA crosses back below the slow one.
- Dip legs: only NVDAX and TSLAX, only while the slow trend is up. Up to
  three legs of $75 each buy when the price sits 50 bps (first leg) or
  80 bps (later legs) below its 1-minute EMA(60). A leg closes on +50 bps,
  on -80 bps, or when the price climbs back to the EMA(60).
- Every order is sized far above the $1 minimum notional and capped by the
  50% position weight, so a sell after fees is never rejected for size.

The bot is deterministic: plain arithmetic over the bars it has seen, no
clock, no environment, no randomness. Entry prices come from the fills the
harness reports, never from guessing the next open.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")
LEG_SYMBOLS = ("NVDAX", "TSLAX")

AGG_BARS = 15            # minutes per slow-trend bar
FAST_N = 12              # fast EMA length, in 15-minute bars
SLOW_N = 26              # slow EMA length, in 15-minute bars
EMA1_N = 60              # dip reference EMA length, in 1-minute bars

TREND_SIZE_BPS = 4000    # trend buys spend 40% of equity
TREND_TP_BPS = 180
TREND_SL_BPS = 150

LEG_SIZE = 75_000_000    # $75 per dip leg, in quote units
LEG_DIP1_BPS = 50
LEG_DIP2_BPS = 80
LEG_TP_BPS = 50
LEG_SL_BPS = 80
MAX_LEGS = 3

MAX_SLIPPAGE_BPS = 300   # worst 1-minute open-vs-close gap seen in dev: 43 bps
MIN_NOTIONAL = 1_000_000  # $1 fallback; the live value comes from hello


def _ema(prev, price, n):
    """One exponential-moving-average step; seeds at the first price."""
    if prev is None:
        return float(price)
    k = 2.0 / (n + 1)
    return price * k + prev * (1.0 - k)


class Bot:
    def __init__(self):
        self.closes = {s: [] for s in SYMBOLS}
        self.ema1 = {s: None for s in SYMBOLS}
        self.agg = {s: [] for s in SYMBOLS}
        self.fast = {s: None for s in SYMBOLS}
        self.slow = {s: None for s in SYMBOLS}
        self.prev_fast = {s: None for s in SYMBOLS}
        self.prev_slow = {s: None for s in SYMBOLS}
        self.trend = {}   # symbol -> (entry price, entry qty)
        self.legs = {s: [] for s in SYMBOLS}  # symbol -> [(price, qty), ...]
        self.pending = {}  # client_id -> (symbol, kind)
        self.n = 0         # client id counter
        self.min_notional = MIN_NOTIONAL

    def on_hello(self, state):
        fees = state.hello.get("fees", {})
        self.min_notional = int(fees.get("min_notional_quote_units", MIN_NOTIONAL))

    def _apply_fill(self, fill):
        """Fold one reported fill into the tracked entries."""
        cid = fill.get("client_id")
        if cid not in self.pending:
            return
        symbol, kind = self.pending.pop(cid)
        if fill.get("status") != "filled":
            return
        price = int(fill["price"])
        qty = int(fill["qty"])
        if kind == "trend_buy":
            self.trend[symbol] = (price, qty)
        elif kind == "leg_buy":
            self.legs[symbol].append((price, qty))
        elif kind == "trend_sell":
            self.trend.pop(symbol, None)
        elif kind == "leg_sell":
            if self.legs[symbol]:
                self.legs[symbol].pop(0)

    def _next_id(self, prefix):
        self.n += 1
        return "%s%d" % (prefix, self.n)

    def _buy(self, symbol, amount, kind):
        cid = self._next_id("b")
        self.pending[cid] = (symbol, kind + "_buy")
        return {
            "side": "buy",
            "client_id": cid,
            "symbol": symbol,
            "notional_quote_units": int(amount),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _sell(self, symbol, qty, kind):
        cid = self._next_id("s")
        self.pending[cid] = (symbol, kind + "_sell")
        return {
            "side": "sell",
            "client_id": cid,
            "symbol": symbol,
            "qty": int(qty),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _crossed_up(self, s):
        """True when the fast 15-minute EMA just crossed above the slow one."""
        f, sl = self.fast[s], self.slow[s]
        pf, psl = self.prev_fast[s], self.prev_slow[s]
        if f is None or sl is None or pf is None or psl is None:
            return False
        return f > sl and pf <= psl

    def _trend_up(self, s):
        """True when the slow trend is up on the latest completed 15-minute bar."""
        return (
            len(self.agg[s]) >= SLOW_N + 1
            and self.fast[s] is not None
            and self.slow[s] is not None
            and self.fast[s] > self.slow[s]
        )

    def on_batch(self, state, batch):
        # 1. Fold in the fills of the previous batch's orders.
        for fill in batch.get("fills", []):
            self._apply_fill(fill)
        # 2. A symbol with no position holds no tracked entries: a full sell
        #    takes any leg quantity with it.
        for s in SYMBOLS:
            if s not in state.positions:
                self.trend.pop(s, None)
                self.legs[s] = []
        # 3. Update the indicators from this batch's bars.
        fresh = set()
        for bar in batch.get("bars", []):
            s = bar["symbol"]
            if s not in self.closes:
                continue
            c = int(bar["c"])
            self.closes[s].append(c)
            self.ema1[s] = _ema(self.ema1[s], c, EMA1_N)
            if len(self.closes[s]) % AGG_BARS == 0:
                self.agg[s].append(c)
                self.prev_fast[s] = self.fast[s]
                self.prev_slow[s] = self.slow[s]
                self.fast[s] = _ema(self.fast[s], c, FAST_N)
                self.slow[s] = _ema(self.slow[s], c, SLOW_N)
            fresh.add(s)
        if state.warming_up:
            return []
        orders = []
        acted = set()
        # 4. Exits: dip legs first, then the trend position.
        for s in SYMBOLS:
            if s not in fresh or s not in state.positions:
                continue
            c = int(state.latest[s]["c"])
            pos_qty = state.positions[s].qty
            if self.legs[s]:
                price, qty = self.legs[s][0]
                ret = (c - price) * 10000 // price
                if ret >= LEG_TP_BPS or ret <= -LEG_SL_BPS or c >= self.ema1[s]:
                    q = min(qty, pos_qty)
                    if q > 0:
                        orders.append(self._sell(s, q, "leg"))
                        acted.add(s)
                    continue
            if s in self.trend:
                price, _qty = self.trend[s]
                ret = (c - price) * 10000 // price
                crossed_down = (
                    len(self.agg[s]) >= SLOW_N + 1
                    and self.fast[s] is not None
                    and self.slow[s] is not None
                    and self.fast[s] < self.slow[s]
                )
                if ret >= TREND_TP_BPS or ret <= -TREND_SL_BPS or crossed_down:
                    if pos_qty > 0:
                        orders.append(self._sell(s, pos_qty, "trend"))
                        acted.add(s)

        # 5. Entries: a fresh trend cross, then dip legs inside an uptrend.
        for s in SYMBOLS:
            if s not in fresh or s in acted:
                continue
            c = int(state.latest[s]["c"])
            # Trend entry, only on the bar where a 15-minute bar completes.
            if (
                s not in state.positions
                and len(self.closes[s]) % AGG_BARS == 0
                and len(self.agg[s]) >= SLOW_N + 1
                and self._crossed_up(s)
            ):
                room = state.weight_room(s)
                amount = min(state.equity * TREND_SIZE_BPS // 10000, room, state.cash)
                if amount >= self.min_notional:
                    orders.append(self._buy(s, amount, "trend"))
                    acted.add(s)
                    continue
            # Dip legs: only the two single names, only inside an uptrend.
            if (
                s in LEG_SYMBOLS
                and len(self.legs[s]) < MAX_LEGS
                and len(self.closes[s]) > EMA1_N
                and self._trend_up(s)
            ):
                dip = LEG_DIP1_BPS if not self.legs[s] else LEG_DIP2_BPS
                if c * 10000 < self.ema1[s] * (10000 - dip):
                    room = state.weight_room(s)
                    if state.cash >= LEG_SIZE and room >= LEG_SIZE:
                        orders.append(self._buy(s, LEG_SIZE, "leg"))
                        acted.add(s)
        return orders


BOT = Bot()


def on_batch(state, batch):
    return BOT.on_batch(state, batch)


def on_hello(state):
    BOT.on_hello(state)


makefun_bars.run(on_batch, on_hello=on_hello)
