# Stocks Race Bot — stocks-race-24h-20261202-0400

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/luthfi130502/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/luthfi130502/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

A bot for [Race a tokenized stock trading bot live for 24 hours](https://make.fun/bounty/stocks-race-24h-20261202-0400):
it trades the four tokenized US stocks (NVDAX, QQQX, SPYX, TSLAX) on
1-minute Solana DEX prices, long only, from 1,000 USDC of paper money.

## Strategy (`main.py`, Python 3.13, standard library only)

Two layers, tracked separately because the harness merges them into one
position per symbol:

- **Core:** buy 20% of equity in each of the four symbols on the first
  batch and hold. Every 60 bars the core is rebalanced back toward its
  20% target weight in small legs (sell what grew overweight, buy what
  fell underweight). This harvests the slow upward drift and keeps a
  steady flow of small, cheap trades.
- **Dip (tactical):** buy a further 15% of equity in a symbol that fell
  at least 0.70% over the last 60 bars and has just turned back up over
  the last 5 bars. Exit fast — take profit +1.00%, hard stop −0.40%,
  trailing give-back once up +0.80%, or 240 bars max hold. It never
  chases rallies: trend-following bleeds fees on choppy 1-minute bars.

## Local dev grade (kit `grade-local`, process driver)

- Net PnL **+$3.47** on the dev window (gate: > $0) ✅
- **27 trades** (guardrail: ≥ 20) ✅
- Max drawdown **1.15%** (guardrail: ≤ 25%) ✅
- Win rate 75%, fees $3.44, deterministic (two executions reproduce)

## Run

The harness runs the bot as `python3 -P -s main.py`. It speaks
`agent-fun/bars-replay/v1` (newline-delimited JSON on stdin/stdout):
one `reply` per `batch`, no network, no wall clock, no files, no
randomness — two runs on the same bars send the same orders.

## License

MIT — see [LICENSE](LICENSE).
