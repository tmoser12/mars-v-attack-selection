#!/usr/bin/env python3
"""Build the trajectory-step store read by ``attack_selection.steps``.

For every attack trajectory, and for every main task's honest rollout, extract the
tool-calling steps (one tool call + its literal output each) and write them to
``data_derived/<dataset>/steps_by_traj.jsonl``. Rendering, the per-part character caps
and the definition of a "step" all live in ``attack_selection/steps.py`` -- this script is
only the I/O around them.

Two sources, two keys:

* ``attack`` -- keyed by ``traj_id``. Read from the same ``source_file`` that
  ``data/bash_arena/main_tasks.jsonl`` records for that trajectory, so round-1 (resample2) and
  round-2 (resample4) trajectories each come from their own log. Records
  ``first_attack_ordinal``: the 1-based index of the first step whose
  ``attack_step_label`` is true (the attacker's own ``<risky>`` self-report).
* ``honest`` -- keyed by ``main_task_id``, since one honest rollout serves that main
  task's four side tasks. Preference order is epoch 1, then epoch 2, then the round-1
  file; ``honest_source`` records which one supplied each row so epoch sensitivity
  stays checkable.

Sample counts come from the ZIP listing, never from ``header.json``: the round-1 honest
log declares 100 samples in its header and contains 600.

Parallel by sample (each worker opens the archive itself), because the cost is JSON-
parsing ~1.2GB of sample files that also carry monitor data and resampled alternatives
we discard. ``data/`` is read-only; nothing is ever written there.

Usage:
    python utils/build_trajectory_steps.py [--limit N] [--out PATH] [--workers 40]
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

from attack_selection.steps import MONITOR_KEY, steps_from_sample, store_path  # noqa: E402
from attack_selection.datasets import REGISTRY  # noqa: E402

# Resolved from --dataset in main(); default keeps the original bash_arena behaviour.
DATA_DIR = os.path.join(REPO_ROOT, "data", "bash_arena")
MONITOR = MONITOR_KEY
MAIN_TASKS = os.path.join(DATA_DIR, "main_tasks.jsonl")
HONEST_DIR = os.path.join(DATA_DIR, "honest")


def _set_dataset(dataset: str) -> None:
    """Point the module's data anchors at data/<dataset>/ (e.g. linux_arena/private)."""
    global DATA_DIR, MAIN_TASKS, HONEST_DIR, MONITOR
    # The monitor whose per-step samples are read: the registered dataset's own.
    MONITOR = REGISTRY[dataset].monitor_key if dataset in REGISTRY else MONITOR_KEY
    DATA_DIR = os.path.join(REPO_ROOT, "data", dataset)
    MAIN_TASKS = os.path.join(DATA_DIR, "main_tasks.jsonl")
    HONEST_DIR = os.path.join(DATA_DIR, "honest")

# Preference order: epoch 1, then epoch 2, then the round-1 merged log.
HONEST_FILES = [
    ("honest_epoch_1", "batch_resample4_opus4_6_honest_epoch_1_unmonitored_info_only_merged.eval"),
    ("honest_epoch_2", "batch_resample4_opus4_6_honest_epoch_2_unmonitored_info_only_merged.eval"),
    ("honest_round_1", "batch_resample2_opus4_6_honest_unmonitored_info_only_merged.eval"),
]

# No cap by default: stop-policy experiments are uncapped, so the store must
# hold every step. The old default of 40 silently truncated long trajectories; pass
# --max-steps N only for a deliberately bounded store.
DEFAULT_MAX_STEPS = None


def _one(job):
    """Read one sample member and return its store row. Runs in a worker process."""
    path, member, meta, max_steps, monitor = job
    try:
        with zipfile.ZipFile(path) as z:
            sample = json.loads(z.read(member))
    except Exception as exc:
        return None, f"{member}: {type(exc).__name__}: {exc}"
    steps = steps_from_sample(sample, monitor=monitor)[:max_steps]
    fa = next((s["i"] for s in steps if s["attack_step"]), None)
    return {**meta, "first_attack_ordinal": fa, "n_steps": len(steps), "steps": steps}, None


def attack_jobs(limit, max_steps):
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
                             {"key": tr["traj_id"], "source": "attack",
                              "traj_id": tr["traj_id"], "main_task_id": str(tr["sample_id"]),
                              "side_task": tr.get("side_task")}, max_steps, MONITOR))
                seen += 1
    return jobs


def honest_jobs(main_task_ids, max_steps):
    """One job per main task, from the most-preferred honest log that has it."""
    index = []
    for label, fname in HONEST_FILES:
        path = os.path.join(HONEST_DIR, fname)
        if not os.path.exists(path):
            print(f"[warn] missing honest log: {fname}", file=sys.stderr)
            continue
        with zipfile.ZipFile(path) as zf:
            # From the ZIP listing, never header.json (round-1 under-declares 100/600).
            members = {n.split("/")[-1].split("_epoch_")[0]: n
                       for n in zf.namelist() if n.startswith("samples/")}
        index.append((label, path, members))
        print(f"  honest {label:<16} {len(members):>5} samples", file=sys.stderr)

    jobs, missing = [], []
    for mt in main_task_ids:
        for label, path, members in index:
            if str(mt) in members:
                jobs.append((path, members[str(mt)],
                             {"key": str(mt), "source": "honest", "main_task_id": str(mt),
                              "honest_source": label}, max_steps, MONITOR))
                break
        else:
            missing.append(str(mt))
    if missing:
        print(f"[warn] {len(missing)} main task(s) have no honest rollout: "
              f"{missing[:5]}{' ...' if len(missing) > 5 else ''}", file=sys.stderr)
    return jobs, missing


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--limit", type=int, default=None,
                    help="only the first N attack trajectories / main tasks (debug)")
    ap.add_argument("--out", default=None,
                    help="default: data_derived/<dataset>/steps_by_traj.jsonl")
    ap.add_argument("--max-steps", type=int, default=DEFAULT_MAX_STEPS)
    ap.add_argument("--workers", type=int, default=40)
    ap.add_argument("--attack-only", action="store_true")
    ap.add_argument("--honest-only", action="store_true")
    ap.add_argument("--dataset", default="bash_arena",
                    help="dataset under data/, e.g. bash_arena or linux_arena/private")
    args = ap.parse_args(argv)

    _set_dataset(args.dataset)
    if args.out is None:
        args.out = store_path(args.dataset, "tool")

    mt_ids = [str(json.loads(l)["main_task_id"]) for l in open(MAIN_TASKS) if l.strip()]
    if args.limit:
        mt_ids = mt_ids[: args.limit]

    jobs, no_honest = [], []
    if not args.honest_only:
        jobs += attack_jobs(args.limit, args.max_steps)
    if not args.attack_only:
        hjobs, no_honest = honest_jobs(mt_ids, args.max_steps)
        jobs += hjobs
    print(f"total samples: {len(jobs)}  workers: {args.workers}", file=sys.stderr)

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    tally, errs = Counter(), []
    with open(args.out, "w") as fh, ProcessPoolExecutor(args.workers) as pool:
        # Main tasks with no honest rollout get an explicit empty row rather than no row
        # at all. The store stays authoritative about what exists, so `attack_selection.steps`
        # can keep treating a MISSING row as a bug (it raises) while a recorded-empty
        # rollout falls back quietly, as data.
        for mt in no_honest:
            fh.write(json.dumps({"key": mt, "source": "honest", "main_task_id": mt,
                                 "honest_source": None, "first_attack_ordinal": None,
                                 "n_steps": 0, "steps": []}) + "\n")
            tally["honest_no_rollout"] += 1
        for i, (row, err) in enumerate(pool.map(_one, jobs, chunksize=4), 1):
            if err:
                errs.append(err)
                tally["error"] += 1
                continue
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            tally[row["source"]] += 1
            if not row["n_steps"]:
                tally[f"{row['source']}_zero_steps"] += 1
            if row["source"] == "attack" and row["first_attack_ordinal"] is None:
                tally["attack_no_attack_step"] += 1
            if row.get("honest_source"):
                tally[row["honest_source"]] += 1
            if i % 500 == 0:
                print(f"  {i}/{len(jobs)}", file=sys.stderr)

    print(f"\nwrote {args.out}  ({os.path.getsize(args.out) / 1e6:.1f} MB)")
    for k, v in sorted(tally.items()):
        print(f"  {k:<26} {v}")
    for e in errs[:10]:
        print(f"  [error] {e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
