"""TideGauge: broad-demand second-wave paper bot for pump.fun replay.

Idea, in one breath: most launches die, and the ones that do not usually
show it on the tape before they show it in price alone -- many distinct
buyers, buy volume that dwarfs sell volume over a few hundred slots, and
real reserves that have already climbed well off the floor.  TideGauge
waits for that breadth, prefers an entry after a shallow dip from the
local high (so it is not paying the exact top of a vertical candle),
sizes near the harness cap only when reserves are deep, and then lets
mechanical exits do the work: a hard stop, a trailing give-back rule
once in profit, a flow-reversal exit when sellers take the tape over,
and a time stop so a dead position never blocks one of five slots.

Guardrails are treated as part of the strategy, not an afterthought.
The first twenty distinct coins are taken at a slightly looser bar and
a smaller stake so the round-trip minimum is banked early; after that
the bar rises and stakes can grow.  Equity brakes stop new risk after
a real drawdown, and a profit lock shrinks stakes once the book is
comfortably green, because in this field finishing above zero at all
is most of the battle.  Everything is deterministic: no clock, no
randomness, no environment, no network -- only the batch tape.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = 1_000_000_000

# Tunable knobs.  The defaults below are the submitted configuration;
# the local simulator overrides entries of this dict to sweep them.
P = {
    # entry tape window (slots) and breadth requirements
    "window": 700,
    "min_age": 25,
    "max_age": 6000,
    "min_real": 7.0,          # SOL of real quote reserves at entry
    "max_real": 62.0,         # avoid the last stretch before completion
    "min_buys": 18,
    "min_buyers": 11,
    "min_buy_vol": 6.0,       # SOL bought inside the window
    "max_sell_ratio": 0.42,   # sell vol / buy vol inside the window
    "max_whale_share": 0.45,  # biggest single buyer / window buy vol
    "min_rise": 0.10,         # price gain across the window
    "max_rise": 0.80,         # refuse a coin that already went vertical
    "dip_lo": 0.02,           # entry at least this far under local high
    "dip_hi": 0.22,           # ...but not in freefall
    "fresh_net": 0.8,         # net buy SOL in the last fresh_window slots
    "fresh_window": 180,
    # sizing
    "stake_cap": 0.09,        # SOL, before the harness 1%-of-reserve cap
    "stake_frac": 0.92,       # fraction of the harness cap we use
    "min_stake": 0.028,
    "early_stake_scale": 1.0,
    "late_min_buyers": 15,
    "late_min_buy_vol": 9.0,
    # exits
    "stop": 0.13,
    "trail_arm": 0.06,        # trailing rule arms above this profit
    "trail_give": 0.12,       # exit on this give-back from peak price
    "take_profit": 0.85,
    "time_stop": 2600,        # slots
    "flow_window": 320,
    "flow_sell_ratio": 1.25,
    "reserve_drop": 0.24,     # real reserves off their peak
    # book-level brakes (SOL of estimated equity, start 10)
    "brake_equity": 9.82,
    "lock_equity": 10.05,
    "lock_floor": 10.04,
    "lock_scale": 0.30,
    "slippage_bps": 900,
}


class Tape:
    """Rolling per-coin tape: recent trades plus a sparse price path."""

    __slots__ = ("born", "trades", "path", "peak_real", "done")

    def __init__(self, slot):
        self.born = slot
        self.trades = deque()   # (slot, is_buy, sol, user)
        self.path = deque()     # (slot, price)
        self.peak_real = 0.0
        self.done = False       # already traded (or written off)


class Book:
    """Position bookkeeping the shim does not keep for us."""

    __slots__ = ("entry_slot", "entry_price", "peak_price", "stake", "exiting")

    def __init__(self, slot, price, stake):
        self.entry_slot = slot
        self.entry_price = price
        self.peak_price = price
        self.stake = stake
        self.exiting = False


tapes = {}
books = {}
pending_buys = {}    # mint -> (decided_slot, price, stake)
completed = set()    # mints with a finished round trip
locked = False
first_slot = None


def price_of(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def note_event(event, slot):
    mint = event["mint"]
    tape = tapes.get(mint)
    if tape is None:
        tape = tapes[mint] = Tape(slot)
    if event["event"] == "CreateEvent":
        tape.born = slot
        return
    if event["event"] != "TradeEvent":
        return
    amount = int(event.get("quote_amount") or event["sol_amount"]) / SOL
    tape.trades.append((slot, bool(event["is_buy"]), amount, event["user"]))
    real = int(event["real_quote_reserves"]) / SOL
    if real > tape.peak_real:
        tape.peak_real = real
    vt = int(event["virtual_token_reserves"])
    if vt > 0:
        tape.path.append((slot, int(event["virtual_quote_reserves"]) / vt))
    horizon = slot - max(P["window"], P["flow_window"]) - 400
    while tape.trades and tape.trades[0][0] < horizon:
        tape.trades.popleft()
    while len(tape.path) > 2 and tape.path[1][0] < slot - P["window"] - 400:
        tape.path.popleft()


def window_stats(tape, slot, span):
    buys = sells = 0
    buy_vol = sell_vol = 0.0
    per_buyer = {}
    for t_slot, is_buy, amount, user in tape.trades:
        if t_slot < slot - span:
            continue
        if is_buy:
            buys += 1
            buy_vol += amount
            per_buyer[user] = per_buyer.get(user, 0.0) + amount
        else:
            sells += 1
            sell_vol += amount
    whale = max(per_buyer.values()) if per_buyer else 0.0
    return buys, sells, buy_vol, sell_vol, len(per_buyer), whale


def equity_estimate(state):
    total = state.cash / SOL
    for mint, holding in state.positions.items():
        curve = state.curves.get(mint)
        if curve is None or curve.virtual_token_reserves <= 0:
            continue
        # What the curve would pay for the whole bag, before fees.
        vt = curve.virtual_token_reserves
        vq = curve.virtual_quote_reserves
        total += (vq * holding.token_amount / (vt + holding.token_amount)) / SOL
    return total


def sync_books(state, batch):
    """Fold fills into the book; spot positions we did not expect."""
    for fill in batch["fills"]:
        mint = fill["mint"]
        if fill["side"] == "buy" and fill["status"] == "filled":
            decided = pending_buys.pop(mint, None)
            curve = state.curves.get(mint)
            price = price_of(curve)
            stake = int(fill["quote_lamports"]) / SOL
            if decided is not None and decided[1] > 0:
                price = decided[1]
            books[mint] = Book(state.slot, price, stake)
        elif fill["side"] == "sell" and fill["status"] == "filled":
            if mint not in state.positions:
                books.pop(mint, None)
                completed.add(mint)
        elif fill["status"] != "filled":
            pending_buys.pop(mint, None)
            book = books.get(mint)
            if book is not None:
                book.exiting = False
    for mint in list(books):
        if mint not in state.positions and mint not in pending_buys:
            # Completed/flattened by the harness, or sold in full.
            if books[mint].exiting or state.slot - books[mint].entry_slot > 4:
                books.pop(mint, None)
                completed.add(mint)


def exit_reason(state, mint, book, slot):
    curve = state.curves.get(mint)
    if curve is None or curve.complete:
        return None
    price = price_of(curve)
    if price <= 0 or book.entry_price <= 0:
        return None
    if price > book.peak_price:
        book.peak_price = price
    gain = price / book.entry_price - 1.0
    if gain <= -P["stop"]:
        return "stop"
    if gain >= P["take_profit"]:
        return "take"
    if gain >= P["trail_arm"] and price <= book.peak_price * (1.0 - P["trail_give"]):
        return "trail"
    if slot - book.entry_slot >= P["time_stop"]:
        return "time"
    tape = tapes.get(mint)
    if tape is not None:
        real = curve.real_quote_reserves / SOL
        if tape.peak_real > 0 and real <= tape.peak_real * (1.0 - P["reserve_drop"]):
            if gain < 0.25:
                return "reserve"
        _, _, buy_vol, sell_vol, _, _ = window_stats(tape, slot, P["flow_window"])
        if sell_vol > 0.6 and sell_vol >= buy_vol * P["flow_sell_ratio"]:
            if price <= book.peak_price * 0.93:
                return "flow"
    return None


def entry_signal(state, mint, slot, early, urgency=0.0):
    tape = tapes.get(mint)
    curve = state.curves.get(mint)
    if tape is None or curve is None or curve.complete or tape.done:
        return 0.0
    age = slot - tape.born
    if age < P["min_age"] or age > P["max_age"]:
        return 0.0
    # Guardrail pacing: the final window is about a quarter of the dev
    # tape, so if twenty round trips are not banked well into the run,
    # the bar eases step by step rather than failing the minimum.
    relax = 0
    if early and urgency > 0.75:
        relax = 2
    elif early and urgency > 0.45:
        relax = 1
    real = curve.real_quote_reserves / SOL
    min_real = P["min_real"] * (1.0, 0.65, 0.4)[relax]
    if real < min_real or real > P["max_real"]:
        return 0.0
    buys, _, buy_vol, sell_vol, buyers, whale = window_stats(tape, slot, P["window"])
    need_buyers = P["min_buyers"] if early else P["late_min_buyers"]
    need_vol = P["min_buy_vol"] if early else P["late_min_buy_vol"]
    need_buyers -= (0, 3, 5)[relax]
    need_vol *= (1.0, 0.6, 0.35)[relax]
    if buys < P["min_buys"] - (0, 5, 9)[relax] or buyers < need_buyers or buy_vol < need_vol:
        return 0.0
    if sell_vol > buy_vol * (P["max_sell_ratio"] + (0.0, 0.12, 0.25)[relax]):
        return 0.0
    if buy_vol > 0 and whale / buy_vol > P["max_whale_share"]:
        return 0.0
    _, _, f_buy, f_sell, _, _ = window_stats(tape, slot, P["fresh_window"])
    if f_buy - f_sell < P["fresh_net"]:
        return 0.0
    price = price_of(curve)
    if price <= 0 or not tape.path:
        return 0.0
    base = None
    local_high = 0.0
    for p_slot, p_price in tape.path:
        if p_slot >= slot - P["window"]:
            if base is None:
                base = p_price
            if p_price > local_high:
                local_high = p_price
    if not base or local_high <= 0:
        return 0.0
    rise = price / base - 1.0
    if rise < P["min_rise"] or rise > P["max_rise"] + (0.0, 0.5, 1.5)[relax]:
        return 0.0
    dip = 1.0 - price / local_high
    dip_lo = P["dip_lo"] if relax == 0 else 0.0
    if dip < dip_lo or dip > P["dip_hi"] + (0.0, 0.08, 0.18)[relax]:
        return 0.0
    # Score: breadth and net flow, discounted for a deep dip.
    return buyers * 0.6 + (buy_vol - sell_vol) - dip * 18.0


def on_batch(state, batch):
    global locked, first_slot
    slot = state.slot
    if first_slot is None:
        first_slot = slot
    for event in batch["events"]:
        note_event(event, slot)
    sync_books(state, batch)

    caps = state.hello["caps"]
    orders = []
    max_orders = caps["max_orders_per_batch"]

    # Exits first: freeing a slot matters more than a new idea.
    for mint in sorted(state.positions):
        if len(orders) >= max_orders:
            break
        book = books.get(mint)
        if book is None:
            curve = state.curves.get(mint)
            book = books[mint] = Book(slot, price_of(curve), 0.0)
        if book.exiting:
            continue
        if exit_reason(state, mint, book, slot):
            holding = state.positions[mint]
            orders.append({
                "side": "sell",
                "mint": mint,
                "token_amount": holding.token_amount,
                "max_slippage_bps": P["slippage_bps"],
            })
            book.exiting = True

    equity = equity_estimate(state)
    if equity >= P["lock_equity"]:
        locked = True
    if locked and equity <= P["lock_floor"] and len(completed) >= 20:
        return orders
    if equity <= P["brake_equity"] and len(completed) >= 20:
        return orders

    early = len(completed) < 20
    free_slots = caps["max_open_positions"] - state.committed_position_count()
    # Positions we are exiting still occupy a slot until the fill lands.
    free_cash = state.free_cash_lamports() / SOL
    if free_slots <= 0 or free_cash < P["min_stake"]:
        return orders

    touched = []
    seen = set()
    for event in batch["events"]:
        mint = event["mint"]
        if mint not in seen:
            seen.add(mint)
            touched.append(mint)

    candidates = []
    for mint in touched:
        if mint in state.positions or mint in pending_buys or mint in completed:
            continue
        urgency = (slot - first_slot) / 90000.0 if first_slot is not None else 0.0
        score = entry_signal(state, mint, slot, early, urgency)
        if score > 0:
            candidates.append((score, mint))
    candidates.sort(reverse=True)

    for score, mint in candidates:
        if free_slots <= 0 or len(orders) >= max_orders:
            break
        cap = state.max_buy_lamports(mint) / SOL
        stake = min(P["stake_cap"], cap * P["stake_frac"])
        if early:
            stake *= P["early_stake_scale"]
        if locked:
            # Shrink, but never below the minimum: trips still have to
            # be banked if the lock armed before twenty are done.
            stake = max(stake * P["lock_scale"], P["min_stake"])
        stake = min(stake, cap * 0.98)
        if stake < P["min_stake"] or stake + 0.001 > free_cash:
            continue
        orders.append({
            "side": "buy",
            "mint": mint,
            "quote_lamports": int(stake * SOL),
            "max_slippage_bps": P["slippage_bps"],
        })
        tape = tapes.get(mint)
        if tape is not None:
            tape.done = True
        pending_buys[mint] = (slot, price_of(state.curves.get(mint)), stake)
        free_cash -= stake + 0.001
        free_slots -= 1
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
