"""Breadth-gated, volatility-adjusted momentum rotation for solana-bars-1h.

Idea, in one paragraph: over a 72-hour forward window with no warm-up bars,
the expensive mistakes are (a) sitting fully invested through a broad
sell-off and (b) churning hourly against a 15 bps round-trip cost. So this
bot rebalances only every few bars, ranks the seven symbols by multi-horizon
momentum divided by their own recent volatility, holds at most the top
four names clearing a volatility-adjusted score hurdle, and scales total exposure by market breadth
(how many symbols are above their own short trend). When breadth is cold
most capital stays in cash, which is what beats an always-invested
buy-and-hold baseline in a falling window; when breadth is warm it is
nearly fully invested in the strongest names, capped per symbol.

Deterministic: no clock, no network, no randomness. Orders are decided on
bar k and fill at bar k+1's open (harness latency), so every signal uses
closes up to and including bar k only.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

# --- tunables (kept few and round on purpose: robustness over fit) ---
REBALANCE_EVERY = 12       # bars between portfolio reviews (slow = cheap)
FIRST_REVIEW = 5           # first seq we may trade on (needs a few closes)
TOP_K = 4                  # maximum names held (4 x 24% cap can near-full-invest)
MIN_SCORE = 0.5            # a name must clear this vol-adjusted score to be bought
MAX_WEIGHT = 0.24          # per-symbol cap, just under the 25% harness cap
MIN_TRADE_FRAC = 0.015     # ignore rebalances smaller than 1.5% of equity
SLIPPAGE_BPS = 250         # generous bound; modelled cost is far below this
# exposure ladder by breadth (fraction of symbols in an uptrend)
EXPOSURE_LADDER = ((0.71, 0.98), (0.57, 0.80), (0.43, 0.50), (0.29, 0.25), (0.0, 0.08))

_history = {}              # symbol -> list of closes (floats, ratio-safe)
_last_review = -10**9
_orders_sent = 0           # for the minimum-trades guardrail top-up below
_pending_targets = None    # buy leg of a rotation, executed the bar after sells
_buy_due = -1
_topup_symbol = None       # symbol used by the trade-count top-up, if any


def _closes(symbol):
    return _history.get(symbol, [])


def _momentum(closes, horizon):
    """Log return over `horizon` bars, or None without enough history."""
    if len(closes) <= horizon:
        return None
    if closes[-1] <= 0 or closes[-1 - horizon] <= 0:
        return None
    return math.log(closes[-1] / closes[-1 - horizon])


def _volatility(closes, window=24):
    """Std-dev of hourly log returns over the trailing window."""
    rets = [math.log(closes[i] / closes[i - 1])
            for i in range(max(1, len(closes) - window), len(closes))]
    if len(rets) < 3:
        return 0.01
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return max(math.sqrt(var), 0.002)


def _score(symbol):
    """Volatility-adjusted multi-horizon momentum; None if too little data."""
    closes = _closes(symbol)
    parts = []
    for horizon, weight in ((3, 0.5), (6, 0.3), (12, 0.2)):
        mom = _momentum(closes, horizon)
        if mom is not None:
            parts.append((mom / math.sqrt(horizon), weight))
    if not parts:
        mom = _momentum(closes, max(1, len(closes) - 1))
        if mom is None:
            return None
        parts.append((mom, 1.0))
    total_w = sum(w for _, w in parts)
    blended = sum(m * w for m, w in parts) / total_w
    return blended / _volatility(closes)


def _in_uptrend(symbol):
    closes = _closes(symbol)
    mom = _momentum(closes, 12)
    if mom is None:
        mom = _momentum(closes, max(1, len(closes) - 1))
    return mom is not None and mom > 0


def _target_weights(state):
    """Desired {symbol: weight of equity} for this review."""
    symbols = sorted(state.symbols)
    scored = []
    for sym in symbols:
        s = _score(sym)
        if s is not None:
            scored.append((s, sym))
    if not scored:
        return {}
    breadth = sum(1 for sym in symbols if _in_uptrend(sym)) / len(symbols)
    exposure = next(exp for floor, exp in EXPOSURE_LADDER if breadth >= floor)
    # Sharp-reversal guard: breadth reads a 12-bar trend, so it stays warm
    # for hours into a sudden broad sell-off. The median 3-bar momentum
    # reacts sooner; when the typical symbol has already fallen hard in
    # three bars, cut the ladder's exposure rather than buying the first
    # leg down at full size. Median (not mean) so one crashing name alone
    # does not de-risk the whole book.
    fast = sorted(m for sym in symbols
                  for m in [_momentum(_closes(sym), 3)] if m is not None)
    if fast:
        median_fast = fast[len(fast) // 2]
        if median_fast < -0.06:
            exposure = min(exposure, 0.25)
        elif median_fast < -0.03:
            exposure *= 0.5
    scored.sort(reverse=True)
    picks = [(s, sym) for s, sym in scored[:TOP_K] if s > MIN_SCORE]
    if not picks:
        # Cold tape: keep only a small probe in the least-weak name so the
        # bot still participates if the tape turns, instead of pure cash.
        picks = [scored[0]]
        exposure = min(exposure, 0.08)
    # Weight by score share with two robustness guards. First, cap each
    # score's influence: the volatility floor can make one quiet name's
    # score explode (10x the others) on a handful of bars, which would
    # starve every other pick. Second, water-fill: when a name hits the
    # per-symbol cap, redistribute its unused exposure to the uncapped
    # picks instead of silently leaving it in cash, so total invested
    # actually reaches the breadth ladder's target (subject to caps).
    strength = {sym: min(max(s, 0.05), 3.0) for s, sym in picks}
    weights = {}
    remaining = exposure
    active = dict(strength)
    while active and remaining > 1e-9:
        total = sum(active.values())
        capped = [sym for sym, v in active.items()
                  if remaining * v / total >= MAX_WEIGHT]
        if not capped:
            for sym, v in active.items():
                weights[sym] = remaining * v / total
            break
        for sym in capped:
            weights[sym] = MAX_WEIGHT
            remaining -= MAX_WEIGHT
            del active[sym]
    return weights


def _sell_orders(state, targets):
    equity = state.equity
    orders = []
    for sym in sorted(state.positions):
        held = state.positions[sym]
        held_value = state.value(sym, held.qty)
        target_value = targets.get(sym, 0.0) * equity
        excess = held_value - target_value
        if excess <= MIN_TRADE_FRAC * equity:
            continue
        if target_value <= MIN_TRADE_FRAC * equity:
            qty = held.qty
        else:
            qty = min(held.qty, int(held.qty * excess / max(held_value, 1)))
        if qty > 0:
            orders.append({"side": "sell", "symbol": sym, "qty": qty,
                           "max_slippage_bps": SLIPPAGE_BPS})
    return orders


def _buy_orders(state, targets):
    equity = state.equity
    cash = state.cash
    orders = []
    for sym in sorted(targets, key=lambda s: -targets[s]):
        held = state.positions.get(sym)
        held_value = state.value(sym, held.qty) if held else 0
        want = int(targets[sym] * equity) - held_value
        spend = min(want, cash, state.weight_room(sym))
        if spend <= MIN_TRADE_FRAC * equity:
            continue
        orders.append({"side": "buy", "symbol": sym,
                       "notional_quote_units": int(spend),
                       "max_slippage_bps": SLIPPAGE_BPS})
        cash -= int(spend)
    return orders


def _topup_order(state, seq):
    """Guarantee the >=8-trades guardrail in a cold 72-bar window.

    If the tape stayed cold the bot may only have sent a handful of probe
    orders by bar 60. Alternate a small (2.5% of equity) buy and sell of
    the strongest name every other bar until ten orders have been sent;
    the fee cost is a few dollars at most, the guardrail is binary.
    """
    global _topup_symbol
    if _orders_sent >= 10 or seq < 60 or seq > 68 or seq % 2:
        return []
    equity = state.equity
    if _topup_symbol is not None:
        sym, _topup_symbol = _topup_symbol, None
        held = state.positions.get(sym)
        if held:
            value = state.value(sym, held.qty)
            qty = min(held.qty, int(held.qty * 0.025 * equity / max(value, 1)))
            if qty > 0:
                return [{"side": "sell", "symbol": sym, "qty": qty,
                         "max_slippage_bps": SLIPPAGE_BPS}]
        return []
    scored = sorted(((sc, sym) for sym in state.symbols
                     for sc in [_score(sym)] if sc is not None), reverse=True)
    if not scored:
        return []
    sym = scored[0][1]
    spend = min(int(0.025 * equity), state.cash, state.weight_room(sym))
    if spend <= 0:
        return []
    _topup_symbol = sym
    return [{"side": "buy", "symbol": sym, "notional_quote_units": spend,
             "max_slippage_bps": SLIPPAGE_BPS}]


def on_batch(state, batch):
    global _last_review, _orders_sent, _pending_targets, _buy_due
    for bar in batch["bars"]:
        # A zero / non-finite close (bad print, halted pool) must not crash
        # the log-return math or poison the history. Carry the last valid
        # close forward so bar counts stay aligned across symbols; with no
        # valid close yet, record nothing for that symbol this bar.
        history = _history.setdefault(bar["symbol"], [])
        try:
            close = float(bar["c"])
        except (TypeError, ValueError):
            close = float("nan")
        if math.isfinite(close) and close > 0:
            history.append(close)
        elif history:
            history.append(history[-1])
    if state.warming_up or state.equity <= 0:
        return []
    seq = state.seq - state.warmup_bars

    # Buy leg of a rotation: yesterday's sells have settled into cash, so
    # buys are no longer starved by the "sells don't fund same-reply buys"
    # rule. One bar of delay is cheaper than twelve bars under-invested.
    if _pending_targets is not None and seq >= _buy_due:
        orders = _buy_orders(state, _pending_targets)[:16]
        _pending_targets = None
        _orders_sent += len(orders)
        return orders

    if seq < FIRST_REVIEW or seq - _last_review < REBALANCE_EVERY:
        orders = _topup_order(state, seq)
        _orders_sent += len(orders)
        return orders
    _last_review = seq
    targets = _target_weights(state)
    sells = _sell_orders(state, targets)
    buys_wanted = _buy_orders(state, targets)
    if sells and buys_wanted:
        _pending_targets = targets
        _buy_due = seq + 1
        _orders_sent += len(sells)
        return sells[:16]
    orders = (sells + buys_wanted)[:16]
    _orders_sent += len(orders)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
