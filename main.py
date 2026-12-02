#!/usr/bin/env python3
"""Core-plus-dip bot for the stocks race (agent-fun/bars-replay/v1).

Trades the four tokenized stocks (NVDAX, QQQX, SPYX, TSLAX) on 1-minute
bars, long only, from 1,000 USDC of paper money. Two layers, kept apart
in the bookkeeping because the harness merges them into one position per
symbol:

* CORE: on the first batch, buy 20% of equity in each of the four
  symbols and hold them. Stocks drift up slowly on average, and a
  diversified core harvests that drift instead of sitting in cash.
  Every 120 bars the core is rebalanced back toward its 20% target
  weight: sell the part that grew overweight, buy the part that fell
  underweight. Rebalancing sells relative winners and buys relative
  losers, and because each adjustment is only the few dollars of drift,
  it costs almost nothing while keeping the book honest.
* DIP (tactical): on top of the core, buy a further 15% of equity in a
  symbol that fell hard over the last 60 bars and has just turned back
  up over the last 5 bars. Exit fast: take profit at +1.00%, hard stop
  at -0.40%, a trailing give-back once the trade has run up, or a
  maximum hold of 240 bars. The dip layer never chases a rally -- the
  kit's trend baselines lose heavily doing exactly that on choppy
  1-minute bars, paying about 42 bps a round trip for every wiggle.

Why this shape: on the dev window the four stocks end the day up a
little with one big mid-window rally and long choppy sideways stretches.
Trend-following bleeds fees there, and dip-scalping alone fires only
about six times a day, all in the most volatile symbol -- too few
trades for the 20-trade guardrail. The core guarantees the drift and
the rebalance guarantees a steady flow of small, cheap trades, while
the dip layer adds the larger mean-reversion wins.

Everything is integer math on the raw price units the protocol sends
(price_scale 7), no wall clock, no network, no files, no randomness:
two runs on the same bars send the same orders.
"""

import json
import sys

SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")

# --- core layer ---
CORE_WEIGHT_BPS = 2000       # 20% of equity per symbol at inception
REBALANCE_EVERY_BARS = 60    # rebalance at most this often
REBALANCE_THRESHOLD_BPS = 15  # act only when core weight is off by 0.15%
REBALANCE_MIN_NOTIONAL = 1500000  # smallest rebalance leg, 1.50 USDC

# --- dip layer (basis points unless noted) ---
LOOKBACK_BARS = 120          # closes of history needed before dip entries
DIP_DROP_BPS = 70            # dip entry: 60-bar return at or below -0.70%
DIP_BOUNCE_BPS = 5           # ... and 5-bar return above +0.05%
TAKE_PROFIT_BPS = 100        # exit: +1.00% over the fill price
STOP_BPS = 40                # exit: -0.40% under the fill price
MAX_HOLD_BARS = 240          # exit: held this many bars, whatever the price
TRAIL_TRIGGER_BPS = 80       # trailing exit arms once up +0.80% from entry
TRAIL_GIVEBACK_BPS = 40      # ... then exit if it gives back 0.40% from peak
COOLDOWN_BARS = 30           # bars to wait after a dip exit before re-entering
ENTRY_WEIGHT_BPS = 1500      # each dip entry risks 15% of equity
LAST_ENTRY_BAR = 1320        # no new dip entries in the final two hours
MAX_SLIPPAGE_BPS = 200       # fills may move at most 2% from the last close
MIN_NOTIONAL = 1000000       # 1 USDC, the protocol minimum, in micro-USDC

# Protocol scales (price_scale 7, qty_scale 8, quote_scale 6).
PRICE_SCALE = 7
QTY_SCALE = 8
QUOTE_SCALE = 6


def value_of(qty, price):
    """Micro-USDC value of qty raw units at price (raw price units)."""
    return (qty * price * 10 ** QUOTE_SCALE) // 10 ** (QTY_SCALE + PRICE_SCALE)


def qty_for(notional, price):
    """Raw units worth notional micro-USDC at price (raw price units)."""
    return (notional * 10 ** (QTY_SCALE + PRICE_SCALE)) // (price * 10 ** QUOTE_SCALE)


def main():
    closes = {s: [] for s in SYMBOLS}
    core_qty = {s: 0 for s in SYMBOLS}
    tact = {}  # symbol -> {"qty", "entry", "peak", "bar"}
    cooldown_until = {s: -1 for s in SYMBOLS}
    warmup_bars = 0
    cash = 0
    equity = 0
    core_bought = False
    last_rebalance = -REBALANCE_EVERY_BARS
    out = sys.stdout

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            warmup_bars = int(msg.get("warmup_bars", 0) or 0)
            cash = int(msg["capital"]["quote_units"])
            equity = cash
            continue
        if kind == "done":
            break
        if kind != "batch":
            continue
        seq = int(msg["seq"])

        account = msg.get("account", {})
        cash = int(account.get("cash_quote_units", cash))
        equity = int(account.get("equity_quote_units", equity))

        for fill in msg.get("fills", []):
            if fill.get("status") != "filled":
                continue
            sym = fill["symbol"]
            cid = fill.get("client_id", "")
            if fill["side"] == "buy":
                if cid.startswith("d"):
                    prev = tact.get(sym)
                    if prev is None:
                        tact[sym] = {"qty": int(fill["qty"]),
                                     "entry": int(fill["price"]),
                                     "peak": int(fill["price"]),
                                     "bar": seq}
                    else:
                        prev["qty"] += int(fill["qty"])
                else:
                    core_qty[sym] += int(fill["qty"])
            else:
                if cid.startswith("x"):
                    prev = tact.get(sym)
                    if prev is not None:
                        prev["qty"] -= int(fill["qty"])
                        if prev["qty"] <= 0:
                            tact.pop(sym, None)
                            cooldown_until[sym] = seq + COOLDOWN_BARS
                else:
                    core_qty[sym] -= int(fill["qty"])
                    if core_qty[sym] < 0:
                        core_qty[sym] = 0

        for bar in msg.get("bars", []):
            sym = bar["symbol"]
            if sym in closes:
                closes[sym].append(int(bar["c"]))

        # The account is authoritative: forget anything it no longer holds.
        held = {p["symbol"]: int(p["qty"])
                for p in account.get("positions", [])}
        for sym in list(tact):
            if sym not in held:
                tact.pop(sym, None)
            elif tact[sym]["qty"] > held[sym]:
                tact[sym]["qty"] = held[sym]
        for sym in SYMBOLS:
            if sym not in held:
                core_qty[sym] = 0
            elif core_qty[sym] + tact.get(sym, {}).get("qty", 0) > held[sym]:
                core_qty[sym] = max(0, held[sym] - tact.get(sym, {}).get("qty", 0))

        state = {
            "closes": closes, "core_qty": core_qty, "tact": tact,
            "cooldown_until": cooldown_until, "warmup_bars": warmup_bars,
            "cash": cash, "equity": equity, "core_bought": core_bought,
            "last_rebalance": last_rebalance,
        }
        orders, core_bought, last_rebalance = decide(seq, state)
        out.write(json.dumps({"type": "reply", "seq": seq,
                              "orders": orders}) + "\n")
        out.flush()


def decide(seq, st):
    """One reply's orders. Core buys first, then dip exits, then dip
    entries, then the rebalance. A symbol never carries two live
    decisions in the same reply."""
    closes = st["closes"]
    core_qty = st["core_qty"]
    tact = st["tact"]
    cooldown_until = st["cooldown_until"]
    cash = st["cash"]
    equity = st["equity"]
    core_bought = st["core_bought"]
    last_rebalance = st["last_rebalance"]
    orders = []
    planned_spend = 0

    # --- core inception: 20% of equity in each symbol, once ---
    if not core_bought and seq >= st["warmup_bars"]:
        for sym in SYMBOLS:
            notional = equity * CORE_WEIGHT_BPS // 10000
            if planned_spend + notional > cash or notional < MIN_NOTIONAL:
                continue
            planned_spend += notional
            orders.append({
                "side": "buy",
                "client_id": "c%d-%s" % (seq, sym),
                "symbol": sym,
                "notional_quote_units": str(notional),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
        core_bought = True
        return orders, core_bought, last_rebalance

    for sym in SYMBOLS:
        hist = closes[sym]
        if not hist:
            continue
        price = hist[-1]
        pos = tact.get(sym)

        # --- dip exit: take profit, stop, trailing give-back, max hold ---
        if pos is not None:
            if price > pos["peak"]:
                pos["peak"] = price
            entry = pos["entry"]
            gain_bps = (price - entry) * 10000 // entry
            peak_gain_bps = (pos["peak"] - entry) * 10000 // entry
            giveback_bps = ((pos["peak"] - price) * 10000 // pos["peak"]
                            if pos["peak"] else 0)
            held_bars = seq - pos["bar"]
            sell = (
                gain_bps >= TAKE_PROFIT_BPS
                or gain_bps <= -STOP_BPS
                or held_bars >= MAX_HOLD_BARS
                or (peak_gain_bps >= TRAIL_TRIGGER_BPS
                    and giveback_bps >= TRAIL_GIVEBACK_BPS)
            )
            if sell and pos["qty"] > 0:
                orders.append({
                    "side": "sell",
                    "client_id": "x%d-%s" % (seq, sym),
                    "symbol": sym,
                    "qty": str(pos["qty"]),
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })
            continue

        # --- dip entry: hard 60-bar fall that just turned back up ---
        if (len(hist) > LOOKBACK_BARS
                and seq >= st["warmup_bars"]
                and seq < LAST_ENTRY_BAR
                and seq >= cooldown_until[sym]):
            ret60 = (price - hist[-61]) * 10000 // hist[-61]
            ret5 = (price - hist[-6]) * 10000 // hist[-6]
            if ret60 <= -DIP_DROP_BPS and ret5 > DIP_BOUNCE_BPS:
                notional = equity * ENTRY_WEIGHT_BPS // 10000
                if planned_spend + notional > cash:
                    notional = cash - planned_spend
                if notional >= MIN_NOTIONAL:
                    planned_spend += notional
                    orders.append({
                        "side": "buy",
                        "client_id": "d%d-%s" % (seq, sym),
                        "symbol": sym,
                        "notional_quote_units": str(notional),
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })

    # --- core rebalance: drift the 20% target back, in small legs ---
    # Runs as its own pass so a dip exit or entry on the same bar never
    # blocks it: it only ever touches the core quantity of a symbol.
    if seq - last_rebalance >= REBALANCE_EVERY_BARS:
        for sym in SYMBOLS:
            hist = closes[sym]
            if not hist or core_qty[sym] <= 0:
                continue
            price = hist[-1]
            target = equity * CORE_WEIGHT_BPS // 10000
            current = value_of(core_qty[sym], price)
            threshold = equity * REBALANCE_THRESHOLD_BPS // 10000
            if current > target + threshold:
                excess = current - target
                qty = min(qty_for(excess, price), core_qty[sym])
                if (qty > 0
                        and value_of(qty, price) >= REBALANCE_MIN_NOTIONAL):
                    orders.append({
                        "side": "sell",
                        "client_id": "r%d-%s" % (seq, sym),
                        "symbol": sym,
                        "qty": str(qty),
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
            elif current < target - threshold:
                deficit = target - current
                notional = deficit
                if planned_spend + notional > cash:
                    notional = cash - planned_spend
                if notional >= REBALANCE_MIN_NOTIONAL:
                    planned_spend += notional
                    orders.append({
                        "side": "buy",
                        "client_id": "r%d-%s" % (seq, sym),
                        "symbol": sym,
                        "notional_quote_units": str(notional),
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
        if any(o["client_id"].startswith("r") for o in orders):
            last_rebalance = seq
    return orders, core_bought, last_rebalance


if __name__ == "__main__":
    main()
