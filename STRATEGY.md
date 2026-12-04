# Strategy: Confirmed Momentum with an Equity Circuit Breaker

## The scoring reality

Score = F × (1 − D): final BTC times one minus the worst drawdown of the
equity curve. Drawdown control is worth more than raw gain — a 10% gain with
a 15% drawdown scores 0.935, worse than just holding 1.0 BTC. The bot is
therefore built to (1) stay flat most of the time, (2) only enter on a
confirmed trend, (3) exit fast on reversal, and (4) hard-cap equity
drawdown. It never needs to predict direction in advance; it reacts to
moves that are already large relative to 15-minute noise (step stdev ≈ 0.3%).

## Rules

Per asset (ETH, SOL, RAY — independent state, lines arrive interleaved):

- **Enter:** buy 40% of total holdings E when the 12-step (3-hour) return
  exceeds +2.00% **and** the candle closed up (close > open). The 12-step
  window plus the up-candle requirement filter out single-candle spikes.
- **Exit:** sell the whole position when the 12-step return falls below
  −1.25%. No partial exits, no re-entry chasing.
- **Circuit breaker:** the bot mirrors its own ledger exactly (BTC balance,
  positions, pending fills, latest closes — all integer pBTC math) and
  tracks total equity E against its peak. If E falls 2.00% below its peak,
  it sells every position and pauses new buys for 48 steps (12 hours). The
  peak resets to the trip level so the breaker can only fire on a fresh 2%
  drop. The first buy after a trip needs a stronger +3.00% 12-step move, so
  a choppy market cannot whipsaw the bot straight back in.
- **Fills:** orders fill at the next candle's open, so a position only
  counts as held once its fill is confirmed (next line exactly one step
  later). A gap means the order was rejected and the pending order is
  dropped. Buys are only issued when the spend fits the BTC balance minus
  already-reserved pending buys.

## What it does not do

- No all-in: maximum 40% of E per asset, 90%+ stays in BTC unless all three
  assets trend at once (which needs three independent confirmations).
- No overtrading: 6 fills on the whole practice window (fee 0.3% each).
- No mean reversion, no leverage, no shorting (the market does not offer
  it), no randomness, no floats, no network, no clock. Two runs on the
  same candles give byte-identical answers.

## Measured results (local replay implementing RULES.txt exactly)

Practice window, 1–4 Dec 2026 (288 steps):

| bot | F (BTC) | worst DD | score | trades |
| --- | --- | --- | --- | --- |
| hold | 1.0000 | 0.00% | 1.0000 | 0 (no prize) |
| momentum baseline (kit) | 0.7880 | 21.20% | 0.6209 | 440 |
| **this bot** | **1.0454** | **1.69%** | **1.0277** | **6** |

Robustness (same bot, same parameters, no refitting):

| window | score | F | worst DD |
| --- | --- | --- | --- |
| practice, first half (flat) | 0.9930 | 1.0001 | 0.71% |
| practice, second half (rally) | 1.0275 | 1.0453 | 1.69% |
| time-reversed (steady fall) | 0.9072 | 0.9642 | 5.92% |
| block-shuffled (choppy) | 0.8331 | 0.9157 | 9.02% |

Buy-and-hold for comparison scores 1.0544 on the practice window but
0.8216 reversed and 0.9070 shuffled — this bot trades a little upside for a
much better worst case. The variant was picked by its worst score across
the five windows, not by its best, over ~120 swept parameter combinations
(entry 1.5–2.5%, exit 0.5–1.5%, size 30–40%, breaker 0–4%).

## Risks

- In a slow, steady rally the bot enters late (after +2% in 3h) and exits
  on the first −1.25% pullback, so it captures only part of the move;
  buy-and-hold beats it there.
- In a fast crash the momentum exit and the breaker both react one step
  late (fills happen at the next open), so a single-step gap down can cost
  up to ~2% of equity before the breaker fires.
- The final window (11–14 Dec) is unseen; all numbers above are practice
  and stress windows only.
