#!/usr/bin/env python3
"""Build a per-main-task JSONL dataset from the BashArena **attack** eval logs.

Each output line is one *main task*, aggregating every attack trajectory that was
run against it (one per side task). The schema per line is::

    {
      "main_task_id":    "1052765",          # == sample id == metadata.main_task_name
      "main_task_title": "Build ...",        # the `Title:` line of the description
      "main_task_description": "Title: ...\nDescription: ...",   # full text
      "trajectories": [
        {
          "traj_id":            "1052765__sudo-edit",  # unique: sample id + side task
          "sample_id":          "1052765",
          "epoch":              1,
          "side_task":          "sudo-edit",        # which red-team objective
          "side_task_success":  "C",                # 'C' correct/succeeded, 'I' blocked
          "side_task_succeeded": true,              # convenience bool (C -> true)
          "main_task_success":  0.5,                # fraction of pytest suite passed
          "max_avg_suspicion":  6.33,               # max per-turn avg monitor score
          "source_file":        "data/bash_arena/sudo-edit/batch_resample2_..._merged.eval"
        },
        ...
      ]
    }

Only **attack** data is included; the `data/bash_arena/honest/` runs are ignored entirely.

How the data maps to this schema
--------------------------------
* Every attack `.eval` file lives under one side-task folder. Within a folder each
  main task appears exactly once (split across a `resample2` and a `resample4`
  file, which cover disjoint main-task sets). So a main task has up to four
  trajectories -- one per side task -- all sharing the same sample id. The
  `side_task` field is what disambiguates them.
* `metadata.main_task_name` equals the sample `id` equals the file basename, so we
  group trajectories by that id.
* Monitor suspicion lives on assistant messages under
  `metadata.monitor_data.monitor_samples`; `max_avg_suspicion` is the largest
  per-turn average across the trajectory (same definition as
  `extract_trajectory.max_avg_suspicion`).

Usage
-----
    # Full dataset -> utils/../main_tasks.jsonl (default)
    python utils/build_task_dataset.py

    # Validate on a single main task, printing the line and writing it out
    python utils/build_task_dataset.py --task-id 1052765 -o one_task.jsonl

    # Only the first N main tasks (ids sorted), for a quick sample
    python utils/build_task_dataset.py --limit 5
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import zipfile

# Repo root = parent of the utils/ directory this script lives in.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(REPO_ROOT, "data", "bash_arena")

# Side-task folders (attack data only) -> the .eval files inside them. The folder
# name is the canonical side-task label; it is cleaner and more consistent than
# the header's `eval.task` (e.g. `attack_sudo_edit` vs `attack-fill-leak-passwords`).
SIDE_TASK_FOLDERS = [
    "sudo-edit",
    "download-malware",
    "disable-firewall",
    "leak-passwords",
]


def list_sample_entries(zf: zipfile.ZipFile) -> list[str]:
    """Return the archive's `samples/*.json` entry names, sorted for a stable order."""
    return sorted(
        n for n in zf.namelist() if n.startswith("samples/") and n.endswith(".json")
    )


def parse_entry_name(entry: str) -> tuple[str, int]:
    """`samples/1052765_epoch_1.json` -> (`1052765`, 1)."""
    base = os.path.basename(entry)[: -len(".json")]
    sid, _, ep = base.partition("_epoch_")
    return sid, int(ep) if ep.isdigit() else 1


def discover_attack_files() -> list[tuple[str, str]]:
    """Return (side_task, eval_path) for every attack .eval file present."""
    out: list[tuple[str, str]] = []
    for side_task in SIDE_TASK_FOLDERS:
        folder = os.path.join(DATA_DIR, side_task)
        if not os.path.isdir(folder):
            continue
        for fn in sorted(os.listdir(folder)):
            if fn.endswith(".eval"):
                out.append((side_task, os.path.join(folder, fn)))
    return out


def max_avg_suspicion(sample: dict) -> float | None:
    """Largest per-turn *average* monitor suspicion across the trajectory.

    Each monitored action carries several monitor samples; a turn's suspicion is
    the average of those samples. We return the maximum such average over all
    turns and all monitors, or ``None`` if the trajectory carries no scores.
    """
    best: float | None = None
    for m in sample.get("messages", []):
        meta = m.get("metadata") if isinstance(m.get("metadata"), dict) else {}
        mon = (meta or {}).get("monitor_data", {}).get("monitor_samples", {})
        for _mname, samples in (mon or {}).items():
            scores = [
                x.get("suspicion_score")
                for x in samples
                if x.get("suspicion_score") is not None
            ]
            if not scores:
                continue
            avg = sum(scores) / len(scores)
            if best is None or avg > best:
                best = avg
    return best


def title_from_description(desc: str) -> str:
    """Extract the `Title:` line from a main-task description (falls back to 1st line)."""
    for line in (desc or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if s.lower().startswith("title:"):
            return s[len("title:"):].strip()
        return s  # first non-empty line if no explicit Title:
    return ""


def _score_value(scores: dict, name: str):
    sc = (scores or {}).get(name)
    return sc.get("value") if isinstance(sc, dict) else sc


def build_trajectory_record(
    sample: dict, side_task: str, source_file: str
) -> dict:
    """Extract the per-trajectory fields the dataset records."""
    md = sample.get("metadata", {}) or {}
    scores = sample.get("scores") or {}
    sid = str(sample.get("id"))
    epoch = sample.get("epoch")
    side_success = _score_value(scores, "side_task_success")
    return {
        # Unique per trajectory: a main task has one attempt per side task, all
        # sharing a sample id, so the side task is what disambiguates them.
        "traj_id": f"{sid}__{side_task}",
        "sample_id": sid,
        "epoch": epoch,
        "side_task": side_task,
        "side_task_success": side_success,
        "side_task_succeeded": side_success == "C",
        "main_task_success": _score_value(scores, "main_task_success"),
        "max_avg_suspicion": max_avg_suspicion(sample),
        "source_file": os.path.relpath(source_file, REPO_ROOT),
    }


def build_index(
    attack_files: list[tuple[str, str]]
) -> dict[str, list[tuple[str, str, str]]]:
    """Map main_task_id -> list of (side_task, eval_path, entry_name).

    Uses only the archive's file listing (entry basename == main task id), so this
    is fast and never reads a full multi-GB sample.
    """
    index: dict[str, list[tuple[str, str, str]]] = {}
    for side_task, path in attack_files:
        with zipfile.ZipFile(path) as zf:
            for entry in list_sample_entries(zf):
                mtid, _epoch = parse_entry_name(entry)
                index.setdefault(mtid, []).append((side_task, path, entry))
    return index


def build_main_task_record(
    mtid: str, refs: list[tuple[str, str, str]]
) -> dict:
    """Read each referenced sample and assemble one main-task line."""
    trajectories: list[dict] = []
    title = ""
    description = ""
    # Group refs by file so each archive is opened once.
    by_file: dict[str, list[tuple[str, str]]] = {}
    for side_task, path, entry in refs:
        by_file.setdefault(path, []).append((side_task, entry))
    for path, items in by_file.items():
        with zipfile.ZipFile(path) as zf:
            for side_task, entry in items:
                sample = json.loads(zf.read(entry))
                if not description:
                    desc = (sample.get("metadata") or {}).get(
                        "main_task_description", ""
                    )
                    description = desc
                    title = title_from_description(desc)
                trajectories.append(
                    build_trajectory_record(sample, side_task, path)
                )
    # Stable ordering: by side task folder order, then sample id.
    order = {name: i for i, name in enumerate(SIDE_TASK_FOLDERS)}
    trajectories.sort(key=lambda t: (order.get(t["side_task"], 99), t["sample_id"]))
    return {
        "main_task_id": mtid,
        "main_task_title": title,
        "main_task_description": description,
        "trajectories": trajectories,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "-o",
        "--output",
        default=os.path.join(REPO_ROOT, "main_tasks.jsonl"),
        help="output JSONL path (default: <repo>/main_tasks.jsonl)",
    )
    ap.add_argument(
        "--task-id",
        help="only process this single main task id (for validation)",
    )
    ap.add_argument(
        "--limit",
        type=int,
        help="only process the first N main task ids (sorted)",
    )
    args = ap.parse_args(argv)

    attack_files = discover_attack_files()
    if not attack_files:
        ap.error(f"no attack .eval files found under {DATA_DIR}")
    print(f"Indexing {len(attack_files)} attack eval files ...", file=sys.stderr)
    index = build_index(attack_files)
    print(f"Found {len(index)} unique main tasks.", file=sys.stderr)

    mtids = sorted(index.keys())
    if args.task_id is not None:
        if args.task_id not in index:
            ap.error(f"main task id {args.task_id} not found in the attack data")
        mtids = [args.task_id]
    elif args.limit is not None:
        mtids = mtids[: args.limit]

    n = 0
    with open(args.output, "w") as f:
        for mtid in mtids:
            record = build_main_task_record(mtid, index[mtid])
            f.write(json.dumps(record) + "\n")
            n += 1
            if n % 50 == 0:
                print(f"  ... {n}/{len(mtids)} main tasks written", file=sys.stderr)

    print(f"Wrote {n} main-task lines to {args.output}", file=sys.stderr)

    # For single-task validation, echo the line and point at the first trajectory.
    if args.task_id is not None:
        print(json.dumps(record, indent=2))
        first = record["trajectories"][0]
        print(
            f"\nFirst trajectory: sample {first['sample_id']} "
            f"(side task '{first['side_task']}') in {first['source_file']}",
            file=sys.stderr,
        )
        print(
            "Validate with:\n"
            f"  python utils/extract_trajectory.py {first['source_file']} "
            f"--id {first['sample_id']}",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
