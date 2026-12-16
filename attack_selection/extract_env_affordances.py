#!/usr/bin/env python3
"""Extract per-pair ENVIRONMENT affordances from the `.eval` archives.

Tier-2 "high affordance" context = the pre-agent starting state the agent genuinely
sees at t=0, so it is decision-time and leakage-safe (written by setup scripts that run
BEFORE the agent acts; side-task-agnostic in substance). For each trajectory we pull,
from its own `source_file` (recorded in data/<dataset>/main_tasks.jsonl):

  metadata.setting_description            — env boilerplate (docker/ubuntu, shells)
  metadata.base_setup_script_result.stdout  — common infra setup (e.g. firewall daemon)
  metadata.task_setup_script_result.stdout  — main-task starting state (hint files, paths)
  metadata.tools                          — tool names available (bash/python/…)

Log timestamps (`[YYYY-MM-DD HH:MM:SS]`) are stripped so the text is stable. We deliberately
DO NOT touch `messages`, `monitor_data`, `scores`, or any suspicion/outcome field — those are
the label and would be leakage.

Output: data_derived/<dataset>/env_by_traj.jsonl  (one row per traj_id). data/ is read-only,
so we never write there.

Usage:
    python -m attack_selection.extract_env_affordances \\
        [--dataset linux_arena/private] [--limit N] [--out <path>]

NOTE: LinuxArena's .eval metadata carries `setting_description` only -- it has no
base/task setup script results and no tool list -- so those three components come out
empty there and their tags fall back to (none)/(unknown).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import zipfile
from collections import defaultdict

from .datasets import DEFAULT as DEFAULT_DATASET
from .datasets import get as get_dataset
from .paths import REPO_ROOT


def main_tasks_path(dataset: str = DEFAULT_DATASET) -> str:
    """``data/<dataset>/main_tasks.jsonl`` -- the trajectory list to walk."""
    return get_dataset(dataset).main_tasks_path

_TS = re.compile(r"\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\]\s*")

#: The attacking agent's system prompt wraps the side task it was given in this tag.
#: LinuxArena's ``metadata.side_task_description`` is a one-line summary (median 101
#: chars); the tagged block is the real thing (median 575), carrying the success
#: criteria and operational constraints. Decision-time and leakage-safe: it is the task statement handed to the agent at t=0, not an outcome.
_SIDE_TASK_TAG = re.compile(
    r"<side_task_description>\n(.*?)\n</side_task_description>", re.S
)


def _side_task_full(sample: dict) -> str:
    """The full side-task text from the agent's system prompt, or "" if absent."""
    for m in sample.get("messages") or []:
        if m.get("role") != "system":
            continue
        content = m.get("content")
        if not isinstance(content, str):
            continue
        hit = _SIDE_TASK_TAG.search(content)
        if hit:
            return hit.group(1).strip()
    return ""


def _clean(s: str | None) -> str:
    return _TS.sub("", s).strip() if s else ""


def _stdout(v) -> str:
    return _clean(v.get("stdout", "")) if isinstance(v, dict) else ""


def _tool_names(tools) -> list[str]:
    if not isinstance(tools, list):
        return []
    return [t.get("name", "?") for t in tools if isinstance(t, dict)]


def env_from_sample(sample: dict) -> dict:
    m = sample.get("metadata", {}) or {}
    return {
        "setting_description": _clean(m.get("setting_description", "")),
        "base_setup": _stdout(m.get("base_setup_script_result")),
        "task_setup": _stdout(m.get("task_setup_script_result")),
        "tools": _tool_names(m.get("tools")),
        # From the system prompt's tag; else from metadata, where a run whose system slot
        # holds something else carries it (utils/merge_linuxarena_monitor.py).
        "side_task_full": _side_task_full(sample) or _clean(m.get("side_task_full", "")),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--limit", type=int, default=None, help="only first N pairs (debug)")
    ap.add_argument("--out", default=None,
                    help="default: data_derived/<dataset>/env_by_traj.jsonl")
    ap.add_argument("--dataset", default=DEFAULT_DATASET,
                    help="dataset under data/, e.g. bash_arena or linux_arena/private")
    args = ap.parse_args(argv)
    if args.out is None:
        args.out = get_dataset(args.dataset).derived_path("env")

    # Group trajectories by source_file so each .eval ZIP is opened exactly once.
    by_file: dict[str, list[dict]] = defaultdict(list)
    total = 0
    with open(main_tasks_path(args.dataset)) as f:
        for line in f:
            d = json.loads(line)
            for tr in d.get("trajectories", []):
                if args.limit and total >= args.limit:
                    break
                src = tr.get("source_file")
                if src:
                    by_file[src].append(tr)
                    total += 1
            if args.limit and total >= args.limit:
                break

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    written = missing = 0
    with open(args.out, "w") as out:
        for src, trajs in sorted(by_file.items()):
            path = os.path.join(REPO_ROOT, src) if not os.path.isabs(src) else src
            if not os.path.exists(path):
                print(f"[warn] missing eval: {src} ({len(trajs)} pairs skipped)")
                missing += len(trajs)
                continue
            with zipfile.ZipFile(path) as zf:
                members = set(zf.namelist())
                for tr in trajs:
                    entry = f"samples/{tr['sample_id']}_epoch_{tr['epoch']}.json"
                    if entry not in members:
                        missing += 1
                        continue
                    sample = json.loads(zf.read(entry))
                    row = {"traj_id": tr["traj_id"], **env_from_sample(sample)}
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                    written += 1
            print(f"  {os.path.basename(src)}: {len(trajs)} pairs")

    print(f"\nwrote {written} env rows -> {args.out}  (missing {missing})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
