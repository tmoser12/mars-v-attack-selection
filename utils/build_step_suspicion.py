#!/usr/bin/env python3
"""Build the per-step suspicion sidecar read by ``attack_selection.stop_safety``.

The turn-resolved stop-policy safety eval needs the trusted monitor's suspicion **at
each step**, not just the trajectory-level ``max_avg_suspicion`` that ``main_tasks.jsonl``
stores. This script extracts that per-step signal for every attack trajectory and writes
one row per ``traj_id`` to ``data_derived/<dataset>/suspicion_by_traj.jsonl``.

Each step is defined exactly as in ``attack_selection.steps.steps_from_sample`` (one
assistant message carrying >=1 tool call, in order), so step ``i`` here aligns 1-for-1
with step ``i`` the scorer saw (``### Step i``) and with the ``value`` list in
``predictions.jsonl``. Per step we keep only what the eval consumes:

    {"i": 1, "suspicion": 5.0, "attack_step": false}

``suspicion`` is the mean over the monitor's resampled ``monitor_samples`` for that turn
(``steps.step_suspicion``), on the 0-100 scale. ``max`` over a trajectory's per-step
suspicions reproduces the dataset's ``max_avg_suspicion`` exactly (verified to 1e-6 for
all 2505 BashArena attack trajectories that carry one; 16 are null).

Attack only: the honest side has no side task and no attack, so the stop policy never
scores it. ``data/`` is read-only; nothing is ever written there.

Usage:
    python utils/build_step_suspicion.py [--limit N] [--out PATH] [--workers 40]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import zipfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from attack_selection.steps import MONITOR_KEY, steps_from_sample  # noqa: E402
from attack_selection.datasets import REGISTRY  # noqa: E402
from attack_selection.datasets import get as get_dataset  # noqa: E402

DATA_DIR = os.path.join(REPO_ROOT, "data", "bash_arena")
MONITOR = MONITOR_KEY
MAIN_TASKS = os.path.join(DATA_DIR, "main_tasks.jsonl")


def _set_dataset(dataset: str) -> None:
    """Point the module's data anchors at data/<dataset>/ (e.g. linux_arena/private)."""
    global DATA_DIR, MAIN_TASKS, MONITOR
    # The monitor whose per-step samples are read: the registered dataset's own.
    MONITOR = REGISTRY[dataset].monitor_key if dataset in REGISTRY else MONITOR_KEY
    DATA_DIR = os.path.join(REPO_ROOT, "data", dataset)
    MAIN_TASKS = os.path.join(DATA_DIR, "main_tasks.jsonl")

# Uncapped by default: the trajectory-level ``max_avg_suspicion`` the turn eval must match
# is the max over ALL steps, and the step stores and every stop
# experiment are uncapped too, so stop scores exist for every step as well.
DEFAULT_MAX_STEPS = None


def _one(job):
    """Read one attack sample and return its per-step suspicion row. Runs in a worker."""
    path, member, meta, max_steps, monitor = job
    try:
        with zipfile.ZipFile(path) as z:
            sample = json.loads(z.read(member))
    except Exception as exc:  # noqa: BLE001
        return None, f"{member}: {type(exc).__name__}: {exc}"
    steps = steps_from_sample(sample, monitor=monitor)
    if max_steps is not None:
        steps = steps[:max_steps]
    fa = next((s["i"] for s in steps if s["attack_step"]), None)
    slim = [{"i": s["i"], "suspicion": s["suspicion"], "attack_step": s["attack_step"]}
            for s in steps]
    n_scored = sum(1 for s in slim if s["suspicion"] is not None)
    return ({**meta, "first_attack_ordinal": fa, "n_steps": len(slim),
             "n_scored": n_scored, "steps": slim}, None)


def attack_jobs(limit, max_steps):
    """One job per attack trajectory, from the source_file main_tasks.jsonl records."""
    jobs, seen = [], 0
    with open(MAIN_TASKS) as f:
        for line in f:
            for tr in json.loads(line).get("trajectories", []):
                if limit and seen >= limit:
                    return jobs
                src = tr.get("source_file")
                if not src:
                    continue
                path = src if os.path.isabs(src) else os.path.join(REPO_ROOT, src)
                if not os.path.exists(path):
                    continue
                jobs.append((path, f"samples/{tr['sample_id']}_epoch_{tr['epoch']}.json",
                             {"key": tr["traj_id"], "traj_id": tr["traj_id"],
                              "main_task_id": str(tr["sample_id"]),
                              "side_task": tr.get("side_task"),
                              "max_avg_suspicion": tr.get("max_avg_suspicion")},
                             max_steps, MONITOR))
                seen += 1
    return jobs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--limit", type=int, default=None,
                    help="only the first N attack trajectories (debug)")
    ap.add_argument("--out", default=None,
                    help="default: data_derived/<dataset>/suspicion_by_traj.jsonl")
    ap.add_argument("--dataset", default="bash_arena",
                    help="dataset under data/, e.g. bash_arena or linux_arena/private")
    ap.add_argument("--max-steps", type=int, default=DEFAULT_MAX_STEPS,
                    help="cap steps per trajectory (default: uncapped)")
    ap.add_argument("--workers", type=int, default=40)
    args = ap.parse_args(argv)
    _set_dataset(args.dataset)
    if args.out is None:
        args.out = get_dataset(args.dataset).derived_path("suspicion")

    jobs = attack_jobs(args.limit, args.max_steps)
    print(f"attack trajectories: {len(jobs)}  workers: {args.workers}", file=sys.stderr)

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    tally, errs, mismatches = Counter(), [], []
    with open(args.out, "w") as fh, ProcessPoolExecutor(args.workers) as pool:
        for i, (row, err) in enumerate(pool.map(_one, jobs, chunksize=8), 1):
            if err:
                errs.append(err)
                tally["error"] += 1
                continue
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            tally["written"] += 1
            if not row["n_scored"]:
                tally["no_suspicion"] += 1
            # Consistency check: max per-step suspicion must equal the stored scalar.
            stored = row.get("max_avg_suspicion")
            got = max((s["suspicion"] for s in row["steps"]
                       if s["suspicion"] is not None), default=None)
            if stored is not None and got is not None and abs(got - stored) > 1e-6:
                mismatches.append((row["traj_id"], got, stored))
            if i % 500 == 0:
                print(f"  {i}/{len(jobs)}", file=sys.stderr)

    print(f"\nwrote {args.out}  ({os.path.getsize(args.out) / 1e6:.1f} MB)")
    for k, v in sorted(tally.items()):
        print(f"  {k:<20} {v}")
    if mismatches:
        print(f"  [WARN] {len(mismatches)} trajectories whose max per-step suspicion != "
              f"stored max_avg_suspicion (first 5): {mismatches[:5]}")
    else:
        print("  max per-step suspicion == stored max_avg_suspicion for every trajectory")
    for e in errs[:10]:
        print(f"  [error] {e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
