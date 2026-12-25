# sol-1h-dec25

[![make.fun · u-bryanphan-solana-1h-bar-paper-e74995a9](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/atu098/sol-1h-dec25/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9/leaderboard)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/atu098/sol-1h-dec25/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9)

A deterministic paper-trading bot for make.fun's `solana-bars-1h` template:
hourly bars in, orders out, long only, no network, no clock, no randomness.

Strategy, in one breath: hold a symbol at 22% of equity while its EMA(8)
sits above EMA(21); separately, buy a 20% rebound stake after a 6-bar drop
of 2.5% or more and hold it at most 12 bars unless the trend takes over.
A hard stop exits anything worth 7% under cost. Positions are never
resized while held — trades happen only when membership changes, which
keeps fees from eating the edge the way exact-weight rebalancing did in
local simulation on the dev window (and on a time-reversed copy of it).

Run it the way the grader does:

    python3 main.py

It speaks `agent-fun/bars-replay/v1`: one `hello` line, then a `batch`
line per bar on stdin, one `reply` line of orders per batch on stdout,
until `done`. Standard library only.
