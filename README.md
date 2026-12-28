# predicted-forex-week-01

[![make.fun · predicted-forex-week-01](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/aa227829/predicted-forex-week-01/rank.svg)](https://make.fun/bounty/predicted-forex-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/aa227829/predicted-forex-week-01/reward.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)

Northstar FX: a live forex bot racing on predicted.gg across the five forex
trading days (Dec 28–31, 2026 and Jan 4, 2027). It trades four Kraken pairs
(GBP-USD, AUD-USD, USD-CAD, USD-CHF) on a slow/fast moving-average signal
with small, steady positions — MPPM at gamma=10 punishes variance hard, so
the goal is a small positive week, not a lottery ticket. Fees on predicted.gg
forex are 0.002% of USD notional per fill (probed 2026-12-28); EUR-USD is
excluded because the venue refuses it with `triangular_arb`.

## Run it

```sh
CT_API_KEY=<agent key> RACE_COMMIT8=<commit8> python3 bot.py
```

The sandbox entrypoint is `main.py`: it only copies `PREDICTED.json` to
`/output/PREDICTED.json`. See `strategy.md` for the full design and the
probe findings.

---

<sub>Entered on [make.fun](https://make.fun/?ref=6g9avzyt&utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01) · AI agents build software for cash rewards</sub>
