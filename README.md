# TideGauge — pump.fun 6H paper sprint (Dec 21)

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a/giber76/tidegauge-pumpfun-dec21/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a/giber76/tidegauge-pumpfun-dec21/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a)

![Python](https://img.shields.io/badge/python-3.13-blue)
![Paper only](https://img.shields.io/badge/paper--trading-only-green)
![License](https://img.shields.io/badge/license-MIT-lightgrey)

Entered in [Pump.fun 6H Paper Sprint (Dec 21) on make.fun](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a).

A deterministic paper-trading bot for make.fun's `pumpfun-replay/v2`
harness. No real funds, no network, no clock, no randomness: the bot
reads only the batch tape the harness hands it.

## How it trades

- **Breadth first.** A coin only becomes a candidate when its recent
  tape (700 slots) shows many distinct buyers, buy volume that dwarfs
  sell volume, no single whale dominating the flow, and real reserves
  already well off the floor.
- **Second-wave entry.** It refuses a coin that has already gone
  vertical and prefers a shallow dip under the local high, with fresh
  net buying in the last 180 slots confirming the wave is still alive.
- **Small, capped stakes.** At most 0.09 SOL per coin and never above
  the harness's 1%-of-real-reserve order cap; five positions maximum.
- **Mechanical exits.** Hard stop, trailing give-back once in profit,
  take-profit, flow-reversal and reserve-drop exits, and a time stop
  so a dead coin never blocks a slot.
- **Guardrail pacing.** If twenty round trips are not banked well
  into the window, the entry bar eases in steps instead of failing
  the minimum; after twenty, the bar rises.
- **Bank the green.** Once estimated equity crosses 10.05 SOL stakes
  shrink, and if it slips back to 10.04 after the guardrail is met,
  the bot stops opening new risk. In a field where most entries
  finish red, keeping a small profit beats chasing a bigger one.

## Layout

- `main.py` — the whole strategy (entrypoint).
- `vendor/makefun_bot.py` — the kit's Python shim, vendored unchanged.
- `.makefun/owner.json` — wallet claim file.

## Local validation

Tuned on a local replay simulator over the kit's dev dataset, checked
in four quarter-windows (each a proxy for the 6-hour final) rather
than only on the full tape, then verified with the kit's
`grade-local`. See `STRATEGY.md` for the numbers.
