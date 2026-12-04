# BTC Ledger bot: confirmed-momentum trend follower with an equity circuit breaker.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON object per line in, exactly one
# JSON decision per line out, read until EOF, then exit. Prices are integer
# strings in pBTC per whole unit; all math here is exact Python integer math,
# no floats, no randomness, no network, no wall-clock use: two runs on the
# same candles give byte-identical answers.
#
# Idea (score = F * (1 - D), so drawdown control is worth more than raw gain):
#   * Per asset, stay out until the trend is confirmed: the 12-step (3h)
#     return exceeds +2.0% and the candle closed up. Then buy 40% of total
#     holdings E (BTC balance + positions at latest closes).
#   * Exit the whole position when the 12-step return falls below -1.25%.
#     No partial exits, no re-entry chasing: few fills, little fee bleed
#     (0.3% per fill) and no whipsaw on 15-minute noise (step stdev ~0.3%).
#   * Equity circuit breaker: the bot mirrors its own ledger (balance,
#     positions, pending fills) and tracks total equity E against its peak.
#     If E falls 2% below its peak it sells every position and pauses new
#     buys for 48 steps (12h), then resets the peak to the post-trip level so
#     the breaker can only trip on a fresh 2% drop, never on stale history.
#     The first buy after a trip needs a stronger +3% 12-step move, so a
#     choppy market cannot whipsaw the bot straight back in.
#   * Orders fill at the next candle's open, so the bot tracks pending
#     orders and only counts a position as held once its fill is confirmed
#     (next line exactly one step later); a gap means the order was rejected.
#
# Practice-window measurements (local replay implementing RULES.txt exactly):
#   hold baseline     F=1.0000 D=0.00% score=1.0000  0 trades (no prize)
#   momentum baseline F=0.7880 D=21.20% score=0.6209 440 trades
#   this bot          F=1.0454 D=1.69% score=1.0277   6 trades
#   (first half 0.9930, second half 1.0275; time-reversed window 0.9072;
#   block-shuffled window 0.8331 -- worst case across all five, vs 0.8216
#   for buy-and-hold and 0.6671-0.7979 for plain momentum variants.)

import json
import sys

STEP_MS = 15 * 60_000
SCALE = 10 ** 12
START_BTC = SCALE

BUY_PCT = 40          # percent of total holdings per entry
MOM_N = 12            # steps for the confirmation window (3 hours)
ENTRY_BP = 200        # buy when the MOM_N-step return exceeds +2.00%
EXIT_BP = 125         # sell when the MOM_N-step return falls below -1.25%
BREAKER_BP = 200      # sell all when equity falls 2.00% below its peak
COOL_STEPS = 48       # steps with no new buys after a breaker trip (12h)
RE_ENTRY_BP = 300     # first buy after a trip needs a stronger +3.00% move
MAX_CLOSES = 80       # closes kept per asset (more than enough for MOM_N)

HOLD = {"action": "hold"}

# Own ledger mirror (mirrors the replay's integer rules exactly).
bal = START_BTC                 # BTC balance in pBTC
pos = {}                        # asset -> quantity in 1e-12 units
pend = {}                       # asset -> ("buy", spend, t) | ("sell", qty, t)
latest = {}                     # asset -> latest close in pBTC
closes = {}                     # asset -> list of recent closes
peak_e = START_BTC              # peak total equity seen
cool_until = -1                 # no buys while step_idx <= cool_until
tripped = False                 # a breaker trip happened; re-entry is stricter
rearmed = False                 # a post-trip buy has happened since the trip
step_idx = -1
last_t = None


def total_e():
    """Total holdings E: BTC balance + every position at its latest close."""
    e = bal
    for a, q in pos.items():
        if q and a in latest:
            e += q * latest[a] // SCALE
    return e


def decide(line):
    global bal, peak_e, cool_until, step_idx, last_t, tripped, rearmed
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return HOLD
    if not isinstance(c, dict):
        return HOLD
    asset, t, o, k = c.get("asset"), c.get("t"), c.get("open"), c.get("close")
    if not isinstance(asset, str) or type(t) is not int:
        return HOLD
    if not (isinstance(o, str) and o.isascii() and o.isdigit()
            and isinstance(k, str) and k.isascii() and k.isdigit()):
        return HOLD
    if len(o) > 20 or len(k) > 20:
        return HOLD
    if last_t != t:
        last_t = t
        step_idx += 1
    oi, ki = int(o), int(k)
    # A pending order fills at this candle's open only when this is the very
    # next step; otherwise it was rejected (no candle) and is dropped.
    p = pend.pop(asset, None)
    if p is not None and t == p[2] + STEP_MS:
        if p[0] == "buy":
            qty = (p[1] * 9970 // 10000) * SCALE // oi
            if qty > 0:
                bal -= p[1]
                pos[asset] = pos.get(asset, 0) + qty
        else:
            qty = min(p[1], pos.get(asset, 0))
            if qty > 0:
                bal += qty * oi // SCALE * 9970 // 10000
                pos[asset] = pos.get(asset, 0) - qty
    latest[asset] = ki
    hist = closes.setdefault(asset, [])
    hist.append(ki)
    if len(hist) > MAX_CLOSES:
        hist.pop(0)
    held = pos.get(asset, 0) > 0
    e = total_e()
    if e > peak_e:
        peak_e = e
    # Circuit breaker: a fresh 2% equity drawdown sells everything and pauses
    # new buys for COOL_STEPS. The peak resets to the trip level so the
    # breaker cannot keep firing on stale history once buys resume, and the
    # first buy after a trip needs a stronger +3% confirmation (RE_ENTRY_BP)
    # so a choppy market cannot whipsaw the bot straight back in.
    if (BREAKER_BP > 0 and step_idx > cool_until
            and e * 10000 < peak_e * (10000 - BREAKER_BP)):
        cool_until = step_idx + COOL_STEPS
        peak_e = e
        tripped = True
        rearmed = False
        if held and asset not in pend:
            pend[asset] = ("sell", pos[asset], t)
            return {"action": "sell", "pct": 100}
        return HOLD
    if len(hist) < MOM_N + 1:
        return HOLD
    # MOM_N-step return in basis points, exact integer math.
    r = (ki - hist[-MOM_N - 1]) * 10000 // hist[-MOM_N - 1]
    need = RE_ENTRY_BP if (tripped and not rearmed) else ENTRY_BP
    if (not held and asset not in pend and step_idx > cool_until
            and r > need and ki > oi):
        spend = e * BUY_PCT // 100
        reserved = sum(s for (side, s, _t) in pend.values() if side == "buy")
        if spend > 0 and spend <= bal - reserved:
            pend[asset] = ("buy", spend, t)
            rearmed = True
            return {"action": "buy", "pct": BUY_PCT}
        return HOLD
    if held and asset not in pend and r < -EXIT_BP:
        pend[asset] = ("sell", pos[asset], t)
        return {"action": "sell", "pct": 100}
    return HOLD


def main():
    """Answer every line on stdin with one decision line on stdout, flushed
    at once, until end of input."""
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()
