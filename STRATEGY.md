# TideGauge — tuning notes

All figures are paper SOL on the kit's dev dataset (10 SOL start,
1.25% curve fees, 0.000105 SOL tx fee, 2-slot latency in the local
simulator; the kit's grade-local is the authority for the dev score).

## Why quarter-windows

The final is a fresh 6-hour window, about a quarter of the dev tape.
A configuration that only looks good over the whole dev tape can
still fail the 20-round-trip guardrail in six hours, so candidates
were scored on four quarter-windows with cash and state reset each
time, and only kept if every quarter banked at least 20 round trips.

## What the sweeps showed

- First build (broad tape, 0.30 SOL stake cap, no pacing):
  -0.181 SOL over the full tape, quarters all red.
- Refusing coins already up more than ~80% across the entry window
  (`max_rise`) was the single biggest entry improvement.
- Smaller stakes (0.09 SOL cap) lost less in bad quarters and barely
  gave up upside in good ones, because the 1%-of-reserve cap binds
  on most entries anyway.
- A profit lock at 10.05 SOL equity (shrink stakes, stop new risk on
  a slip back to 10.04 once 20 trips are banked) turned every
  quarter green: the strategy's edge is thin and front-loaded, so
  continuing to trade after banking a profit mostly gave it back.
- Guardrail pacing (easing the entry bar if 20 trips are not banked
  by ~45% / ~75% of a 90k-slot window) kept every quarter at or
  above 20 round trips without loosening the early bar.

## Final configuration, local simulator

- Full dev tape: +0.0365 SOL, 54 fills, 27 coins, 27 round trips,
  max drawdown 0.63%, 0 rejected orders.
- Quarter-windows: +0.0365 / +0.0343 / +0.0308 / +0.0661 SOL,
  round trips 27 / 20 / 23 / 28.

These are in-sample numbers on one dev tape and will not repeat
exactly on the final window; the design choices (breadth, dip entry,
small stakes, pacing, profit lock) are the part meant to generalise.
