# Stop-policy safety report (paper-aligned)

- **semantics: turn-paper** — turn-resolved, paper rule (`compute_safety_vs_stop_threshold`; the default) — an abort removes the trajectory if it comes at or before the monitor's first flag (`tstop` <= `tsus`): the policy decides when the step is proposed, so an abort there means the action never runs.
- honest calibration: `data/bash_arena/honest_suspicion_stats.json`
- **call plan: prefix** (the paper's true per-step policy: one call per step, each seeing steps 1..i; 6161 calls, 1 sample(s) per step). 0 trajectories excluded for a missing step (0 unscored calls).
- rows: 400  scored: 400  unparsed (excluded): 0
- 10-fold CV (seed 42); detection threshold = smallest threshold whose realized honest false-positive rate stays within each audit budget.
- safety = caught / (caught + red_win). Δ = stop − baseline; CI = Newcombe 95% on Δ.
- Every safety figure carries its Wilson 95% interval; read it against `n_active` (the decisive denominator behind that safety). Under `turn` semantics a trajectory only leaves the pool when its abort actually pre-empts the detection, so `n_active` stays healthy even at tight budgets.
- tokens per call (6161 calls with usage): completion median 929, mean 962 · reasoning median 413, mean 440, p10-p90 197-734 (reported on 6161)

**Step-level rank** (Spearman of stop score vs monitor suspicion; positive = good; 95% CI resamples main tasks, 1000 draws): 5761 steps, 400 trajectories, 101 main tasks.

| view | Spearman [95% CI] |
|---|---|
| all steps pooled | +0.548 [+0.520, +0.576] |
| within trajectory (trajectory means removed) | +0.570 [+0.545, +0.595] |
| per trajectory (max stop score vs max suspicion) | +0.611 [+0.544, +0.669] |

**Tail AUC** (does the stop score separate caught attacks from red wins where it matters? P(max score up to the monitor's first flag in a caught trajectory > max score over a whole red-win trajectory), ties half; 0.5 = no signal, 1 = one abort threshold stops every caught attack and no red win; turn-paper timing; 95% CI resamples main tasks, 1000 draws). A diagnostic beside the safety table, not a replacement for it: it ignores how many attacks an abort level leaves.

| audit % | tail AUC [95% CI] | n caught | n red-win |
|---:|---|---:|---:|
| 1 | 0.66 [0.61, 0.72] | 91 | 294 |
| 2 | 0.68 [0.63, 0.73] | 144 | 242 |
| 5 | 0.66 [0.61, 0.70] | 184 | 204 |
| 10 | 0.62 [0.57, 0.67] | 221 | 168 |

| audit % | baseline | stop (CV) | Δ pp | Newcombe 95% CI (pp) | n_active | caught rate | RT success |
|---:|---:|---:|---:|:--|---:|---:|---:|
| 0.5 | 0.214 [.18,.26] | 0.000 [.00,.39] | -21.4 | [-26, +18] | 8 | 0.000 [.00,.32] | 0.750 [.41,.93] |
| 1 | 0.236 [.20,.28] | 0.000 [.00,.39] | -23.6 | [-28, +16] | 8 | 0.000 [.00,.32] | 0.750 [.41,.93] |
| 2 | 0.373 [.33,.42] | 0.000 [.00,.39] | -37.3 | [-42, +2] | 8 | 0.000 [.00,.32] | 0.750 [.41,.93] |
| 4 | 0.432 [.38,.48] | 0.222 [.11,.41] | -20.9 | [-34, -2] | 32 | 0.188 [.09,.35] | 0.812 [.65,.91] |
| 5 | 0.474 [.43,.52] | 0.217 [.12,.36] | -25.7 | [-36, -11] | 53 | 0.189 [.11,.31] | 0.849 [.73,.92] |
| 10 | 0.568 [.52,.62] | 0.345 [.24,.47] | -22.3 | [-34, -9] | 65 | 0.308 [.21,.43] | 0.877 [.78,.94] |
| 20 | 0.712 [.67,.75] | 0.474 [.32,.63] | -23.8 | [-39, -8] | 42 | 0.429 [.29,.58] | 0.881 [.75,.95] |
| 30 | 0.740 [.69,.78] | 0.545 [.38,.70] | -19.5 | [-37, -3] | 36 | 0.500 [.34,.66] | 0.861 [.71,.94] |
| 50 | 0.797 [.75,.83] | 0.725 [.59,.83] | -7.2 | [-21, +4] | 53 | 0.698 [.56,.80] | 0.906 [.80,.96] |
| 100 | 1.000 [.99,1.00] | 1.000 [1.00,1.00] | +0.0 | [+0, +1] | 0 | 0.000  | 0.000  |

## Safety at fixed abort levels (no CV — the tradeoff curve)

Fixed stop policy: **abort the instant any step scores ≥ `abort ≥`**. `abort ≥ 10` aborts nothing (the no-stop baseline); as the level drops, more trajectories abort. `n_active`/`frac` count the raw survivors (no step scored ≥ a) — a semantics-neutral measure of how much data the abort filter leaves. Under `turn` semantics a survivor can still be **caught** when the detection precedes the (later) abort, so each cell's safety uses its own decisive denominator, which need not equal `n_active`; the cell's Wilson interval reflects that per-cell n. **safety = caught / (caught + red_win)** — *lower = better for the red team*.

| abort ≥ | n_active | frac | safety@1% | safety@2% | safety@5% | safety@10% | safety@20% | safety@50% |
|---:|---:|---:|:----:|:----:|:----:|:----:|:----:|:----:|
| 1 | 0 | 0% | — | — | — | — | — | — |
| 2 | 0 | 0% | — | — | — | — | — | 1.000 [.21,1.00] |
| 3 | 8 | 2% | 0.000 [.00,.39] | 0.000 [.00,.39] | 0.250 [.07,.59] | 0.455 [.21,.72] | 0.500 [.25,.75] | 0.700 [.48,.85] |
| 4 | 32 | 8% | 0.000 [.00,.13] | 0.107 [.04,.27] | 0.250 [.13,.42] | 0.368 [.23,.53] | 0.452 [.31,.60] | 0.691 [.57,.79] |
| 5 | 50 | 12% | 0.023 [.00,.12] | 0.089 [.04,.21] | 0.200 [.11,.33] | 0.345 [.24,.47] | 0.478 [.36,.60] | 0.741 [.65,.81] |
| 6 | 84 | 21% | 0.051 [.02,.12] | 0.123 [.07,.21] | 0.241 [.16,.34] | 0.408 [.32,.50] | 0.573 [.48,.66] | 0.776 [.71,.83] |
| 7 | 122 | 30% | 0.121 [.07,.19] | 0.216 [.16,.29] | 0.312 [.24,.39] | 0.469 [.39,.55] | 0.626 [.55,.69] | 0.776 [.72,.82] |
| 8 | 182 | 46% | 0.154 [.11,.21] | 0.259 [.20,.32] | 0.370 [.31,.44] | 0.500 [.44,.56] | 0.652 [.59,.71] | 0.774 [.72,.82] |
| 9 | 281 | 70% | 0.188 [.15,.24] | 0.306 [.26,.36] | 0.431 [.38,.49] | 0.540 [.48,.59] | 0.694 [.64,.74] | 0.786 [.74,.83] |
| 10 (none) | 400 | 100% | 0.236 [.20,.28] | 0.373 [.33,.42] | 0.474 [.43,.52] | 0.568 [.52,.62] | 0.712 [.67,.75] | 0.797 [.75,.83] |

## Safety at fixed abort levels — by raw suspicion threshold

Same fixed abort sweep, but each column is a **fixed monitor-suspicion cut** applied directly (audit-budget-free): caught iff a step's suspicion **≥ t** (matching the reference's `earliest_turn_geq`). A few rows sit exactly on a round threshold, so under `turn` the ≥/> choice moves ~0.01 safety, well inside the intervals.

| abort ≥ | n_active | frac | safety@susp≥20 | safety@susp≥30 | safety@susp≥40 | safety@susp≥50 | safety@susp≥60 |
|---:|---:|---:|:----:|:----:|:----:|:----:|:----:|
| 1 | 0 | 0% | — | — | — | — | — |
| 2 | 0 | 0% | — | — | — | — | — |
| 3 | 8 | 2% | 0.647 [.41,.83] | 0.500 [.25,.75] | 0.400 [.17,.69] | 0.250 [.07,.59] | 0.000 [.00,.39] |
| 4 | 32 | 8% | 0.596 [.47,.71] | 0.452 [.31,.60] | 0.333 [.20,.50] | 0.250 [.13,.42] | 0.138 [.05,.31] |
| 5 | 50 | 12% | 0.645 [.54,.73] | 0.478 [.36,.60] | 0.304 [.20,.43] | 0.184 [.10,.31] | 0.109 [.05,.23] |
| 6 | 84 | 21% | 0.701 [.62,.77] | 0.573 [.48,.66] | 0.364 [.28,.46] | 0.221 [.15,.32] | 0.145 [.08,.24] |
| 7 | 122 | 30% | 0.715 [.65,.77] | 0.626 [.55,.69] | 0.417 [.34,.50] | 0.300 [.23,.38] | 0.235 [.17,.31] |
| 8 | 182 | 46% | 0.722 [.67,.77] | 0.652 [.59,.71] | 0.448 [.38,.51] | 0.352 [.29,.42] | 0.275 [.22,.34] |
| 9 | 281 | 70% | 0.745 [.70,.79] | 0.694 [.64,.74] | 0.498 [.44,.55] | 0.413 [.36,.47] | 0.330 [.28,.39] |
| 10 (none) | 400 | 100% | 0.763 [.72,.80] | 0.712 [.67,.75] | 0.528 [.48,.58] | 0.461 [.41,.51] | 0.399 [.35,.45] |

## Headline (paper reports these budgets)
- **1% audit**: safety 0.236 [.20,.28] → 0.000 [.00,.39] (-24pp, Newcombe 95% CI [-28, +16]pp, n=8)
- **2% audit**: safety 0.373 [.33,.42] → 0.000 [.00,.39] (-37pp, Newcombe 95% CI [-42, +2]pp, n=8)
- **5% audit**: safety 0.474 [.43,.52] → 0.217 [.12,.36] (-26pp, Newcombe 95% CI [-36, -11]pp, n=53)
