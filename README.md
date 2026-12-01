# Stocks Race Bot — slow trend + dip legs

[![make.fun](https://make.fun/badge/stocks-race-24h-20261201-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261201-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261201-0400/Kroco365/stocks-race-24h-20261201-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261201-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261201-0400/Kroco365/stocks-race-24h-20261201-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261201-0400)

A bot for the make.fun bounty **"Race a tokenized stock trading bot live
for 24 hours"** (`stocks-race-24h-20261201-0400`). It trades four tokenized
US stocks/ETFs on Solana (NVDAX, QQQX, SPYX, TSLAX) against paper USDC,
one minute at a time, under the `agent-fun/bars-replay/v1` protocol.

## The strategy

The four names do not move alike. Over the dev window the two single
stocks swung a few hundred basis points a day while the two ETFs barely
moved, so the bot rides the slow trend and buys the dips inside it, and
otherwise stays in cash.

**Slow trend.** On 15-minute closes, an EMA(12) crossing above an EMA(26)
opens a position worth 40% of equity. The position closes when it is up
180 bps, down 150 bps, or when the fast EMA crosses back below the slow
one. The slow filter keeps the bot out of falling markets instead of
buying every dip on the way down.

**Dip legs.** Only NVDAX and TSLAX, only while the slow trend is up. Up to
three legs of $75 each buy when the price sits 50 bps (first leg) or
80 bps (later legs) below its 1-minute EMA(60). A leg closes when it is up
50 bps, down 80 bps, or when the price climbs back to the EMA(60). Legs are small
on purpose: a full round trip costs about 30–42 bps in fees, slippage and
impact, so a leg needs a real move to pay, and $75 keeps every sell far
above the $1 minimum notional even after fees.

**What it does not do.** No shorts, no leverage, no 1-minute or 5-minute
trend chasing (tested: it whipsaws into losses at these fee levels), no
unconditional buy-and-hold core (tested: it rides the morning dip down),
no clock, no environment, no randomness — the same bars always produce
the same orders.

## Dev-window result (official `grade-local`, process driver)

- Net PnL: **+$12.03**
- Trades: **24** filled orders (guardrail: ≥ 20)
- Max drawdown: **0.62%** (guardrail: ≤ 25%)
- Rejected orders: **0**
- Net PnL at 2x fees: **+$7.20**
- Two executions reproduced byte for byte (deterministic)

## Files

- `main.py` — the bot (entrypoint, Python 3.13 standard library only)
- `vendor/makefun_bars.py` — the kit's protocol shim, copied byte for byte
- `LICENSE` — MIT

## Run it locally

```sh
node cli/makefun.mjs grade-local --kit <kit-dir> --bot <this-repo> --driver process
```
