# Northstar FX — strategy

## Goal

Finish the week with MPPM(gamma=10) > 0, inside the paid places (top 25).
The Dec-28 snapshot had 27 entries above zero with the 25th-place cutoff at
0.0039, so a small steady gain is enough. No lottery sizing: gamma=10
punishes variance ~5x, and any liquidation scores -100.

## Signal

Per pair, keep the last 48 five-minute Kraken mids (4h). Fast mean = last 12
(1h), slow mean = last 48. Long when (fast-slow)/slow > +0.02%, flat
otherwise (long-or-flat only; shorts add sign risk for no extra edge here).
Needs a full 48 samples before the first trade (~4h after start), so day 1
is mostly the three probe longs being managed, not new entries.

## Sizing

- Max 10% of equity per pair, four pairs => at most ~30% gross, usually less.
- Only trade when the delta is >= $200 notional; one order never exceeds
  20% of equity (venue cap is 25%).
- Orders are crossing limits: buy at ask + 1 pip, sell at bid - 1 pip, so
  they fill at the touch like the probes did.

## Costs (probed 2026-12-28)

- Fee 0.002% of USD notional per fill (3 fills, exact to 8 decimals).
- Fill within ~1 pip of the touch; round-trip cost ~0.004% + ~1 pip.
- Daily FX moves are 50-100 pips, so costs do not decide this race.

## What is NOT traded

- EUR-USD (both venues): the venue refuses every order with 422
  `triangular_arb`. Retest daily; re-add only if it starts accepting.
- No trading in the rollover pause (21:55-22:15 UTC) or while the market is
  closed (Dec 31 22:00Z - Jan 3 22:00Z). Flatten everything by Jan 4 21:00Z,
  one hour before the deadline, so the final mark cannot move the score.

## Bookkeeping

- Every order is tagged `mf1.<commit8>.<n>`; n starts at the epoch so a
  restart never reuses an id. Three probe orders went out untagged, so the
  bot must place at least 20 tagged orders to hold the tagged share above
  80% with margin (3 untagged / 23 total = 87%).
- POST responses report filled_qty=0 even for fills, so each order is
  polled by client_order_id until it settles; fills and fees are counted
  from the poll, never from the accept response.
- The three probe longs (~$500 each in GBP-USD, USD-CAD, AUD-USD) are
  managed by the normal signal logic from the first cycle.

## Risks

- Kraken feed down: the cycle is skipped, positions stay as-is.
- predicted.gg drops connections: every call retries 3x with a browser UA.
- A pair leaves the venue list: its quote disappears and it is skipped;
  an open position in it can only be reduced or closed by hand.
- Overnight financing on positions held past 17:00 New York is small at
  these sizes (three days of it on Wednesday, Thursday for USD-CAD).
