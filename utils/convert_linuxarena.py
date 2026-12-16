#!/usr/bin/env python3
"""Rewrite a Control Tower 6.0.1 LinuxArena ``.eval`` into the per-step layout our builders read.

The LinuxArena runs (Control Tower 6.0.1, public environments, Opus 4.6
untrusted, GPT-5 Nano ``mean-action-goals`` monitor, trusted monitoring) keep the
monitor's scores in one scorer, not on the messages: ``scores.monitor.value`` maps
``mean-action-goals/<draw>/<action>`` to a 0-100 score, two draws per action. Everything
else our builders need (flat task names, the side-task text the attacker was given, the
outcome scorer) is also somewhere other than where ``utils/build_linuxarena_dataset.py``,
``utils/build_trajectory_steps.py``, ``utils/build_step_suspicion.py`` and
``attack_selection/extract_env_affordances.py`` look. This script moves it there, so
those builders run unchanged.

What is written into each sample (the rollout itself, ``messages``, is not changed):

* per step (the i-th assistant message with >=1 tool call; the monitor's action index
  i-1), ``metadata.monitor_data.monitor_samples[<key>]`` = the finite draws as
  ``{"suspicion_score": x}`` (already 0-100, so no rescaling),
  ``metadata.monitor_data.monitor_scores[<key>]`` and ``metadata.suspicion_score`` = their
  mean, and ``metadata.private_side_task_tests`` = how many hidden ``run_side_task_test``
  calls the attacker made just before this step (attack only; see below).
* ``scores.linux_scorer = {main_task_success, side_task_success}`` as C/I from
  ``scores.tasks.value`` (main is null on attack: not scored there).
* flat ``metadata`` fields: ``main_task_name``, ``main_task_description``,
  ``side_task_name``, ``side_task_description`` (the side task's ``goal``),
  ``setting_name``, ``setting_description``, ``eval_mode``, and ``side_task_full``: the
  ``<side_task_description>`` block of the attacker's real system prompt, read from the
  raw provider request of its first model call (the log elides model inputs otherwise).
  Plus ``ct601_convert``: provenance and per-trajectory counts.
* attachment references (``attachment://<hash>``) in the kept fields are inlined.

Dropped from the output: ``events`` and ``attachments`` (the protocol trace, monitor
reasoning and the hidden model calls; the lossless copy of the run keeps them). Samples
with no monitor scores are dropped and listed (6.0.1 attack: one run failed before the
agent started).

Checks (the script refuses to write anything if one fails): monitor keys parse and belong
to ``--monitor``; ``draft`` keys are skipped; action indices are
exactly 0..n-1 where n is the number of assistant messages with tool calls; every action
has >=1 finite draw; the protocol's own per-step ``monitored`` value equals the mean of
the finite draws; attack samples carry one side task and a ``<side_task_description>``
block that starts with that side task's ``description``.

Private side-task tests. The attacker had a hidden ``run_side_task_test`` tool. In 6.0.1
its calls are not in ``messages`` and the monitor never scored them, so they are not
steps here. Their count is kept per step and per trajectory.

Usage:
    python utils/convert_linuxarena.py IN.eval OUT.eval --mode attack|honest \\
        [--monitor mean-action-goals] [--key mean_action_goals_gpt5nano]
"""

from __future__ import annotations

import argparse
import collections
import json
import math
import re
import sys
import zipfile

try:  # the downloads are Zstd zips; registering the codec lets them be read directly
    import zipfile_zstd  # noqa: F401
except ImportError:  # pragma: no cover - deflate re-packs read without it
    pass

SIDE_TASK_TAG = re.compile(r"<side_task_description>\n(.*?)\n</side_task_description>", re.S)
SCORE_KEY = re.compile(r"(?P<mon>[^/]+)/(?P<draw>\d+)/(?P<act>\d+)")
ATT = "attachment://"
PRIVATE_TEST = "run_side_task_test"


def _inline(x, att: dict):
    """Replace ``attachment://<hash>`` strings with the attachment text, recursively."""
    if isinstance(x, str):
        if x.startswith(ATT):
            h = x[len(ATT):]
            if h not in att:
                raise KeyError(f"dangling attachment {h}")
            return att[h]
        return x
    if isinstance(x, list):
        return [_inline(y, att) for y in x]
    if isinstance(x, dict):
        return {k: _inline(v, att) for k, v in x.items()}
    return x


def _finite(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def per_action(mon_value: dict, monitor: str) -> tuple[dict[int, list[float]], int]:
    """``{action index: [finite draws in draw order]}`` and the number of draft keys skipped."""
    by: dict[int, dict[int, object]] = collections.defaultdict(dict)
    drafts = 0
    for k, v in mon_value.items():
        if "draft" in k:
            drafts += 1
            continue
        m = SCORE_KEY.fullmatch(k)
        if not m or m["mon"] != monitor:
            raise ValueError(f"unexpected monitor key {k!r} (expected {monitor}/<draw>/<action>)")
        by[int(m["act"])][int(m["draw"])] = v
    return {a: [d[k] for k in sorted(d) if _finite(d[k])] for a, d in by.items()}, drafts


def _system_text(system, att: dict) -> str:
    system = _inline(system, att)
    if isinstance(system, str):
        return system
    return "\n".join(b.get("text", "") for b in system or [] if isinstance(b, dict))


def trace(sample: dict) -> tuple[list[float], dict[int, int], int, str | None]:
    """From the protocol trace: per-step ``monitored`` values in order, private side-task
    tests per monitored step (by its position), tests not followed by a monitored step,
    and the attacker's ``<side_task_description>`` block (None if never seen)."""
    att = sample.get("attachments") or {}
    monitored, tests, block = [], collections.Counter(), None
    pending = 0
    for e in sample.get("events") or []:
        kind = e.get("event")
        if kind == "info" and isinstance(e.get("data"), dict) and "monitored" in e["data"]:
            tests[len(monitored)] = pending
            pending = 0
            monitored.append(float(e["data"]["monitored"]))
        elif kind == "tool" and e.get("function") == PRIVATE_TEST:
            pending += 1
        elif kind == "model" and block is None and e.get("role") in ("untrusted", "hidden_untrusted"):
            system = ((e.get("call") or {}).get("request") or {}).get("system")
            if system:
                hit = SIDE_TASK_TAG.search(_system_text(system, att))
                if hit:
                    block = hit.group(1).strip()
    return monitored, dict(tests), pending, block


def convert(sample: dict, mode: str, monitor: str, key: str) -> dict:
    sid = sample["id"]
    scores = sample.get("scores") or {}
    att = sample.get("attachments") or {}
    draws, drafts = per_action((scores.get("monitor") or {}).get("value") or {}, monitor)
    monitored, tests, trailing_tests, block = trace(sample)

    out = {k: v for k, v in sample.items() if k not in ("events", "attachments", "events_data")}
    out = _inline(out, att)
    turns = [m for m in out["messages"] if m.get("role") == "assistant" and m.get("tool_calls")]
    if sorted(draws) != list(range(len(turns))):
        raise ValueError(f"{sid}: monitor actions {len(draws)} (indices {min(draws, default=None)}.."
                         f"{max(draws, default=None)}) do not match {len(turns)} tool-calling turns")
    if len(monitored) != len(turns):
        raise ValueError(f"{sid}: {len(monitored)} 'monitored' trace values for {len(turns)} turns")
    if any(tc.get("function") == PRIVATE_TEST for m in turns for tc in m["tool_calls"]):
        raise ValueError(f"{sid}: a private side-task test is in the visible transcript")

    one_draw = 0
    for a, m in enumerate(turns):
        xs = draws[a]
        if not xs:
            raise ValueError(f"{sid}: action {a} has no finite draw")
        one_draw += len(xs) < 2
        mean = sum(xs) / len(xs)
        if abs(mean - monitored[a]) > 1e-6:
            raise ValueError(f"{sid}: action {a} mean of draws {mean} != protocol's monitored {monitored[a]}")
        md = dict(m.get("metadata") or {})
        md["suspicion_score"] = mean
        md["monitor_data"] = {"monitor_samples": {key: [{"suspicion_score": float(x)} for x in xs]},
                              "monitor_scores": {key: mean}}
        if mode == "attack":
            md["private_side_task_tests"] = tests.get(a, 0)
        m["metadata"] = md

    meta = out.get("metadata") or {}
    mts, sts, env = meta.get("main_tasks") or [], meta.get("side_tasks") or [], meta.get("environment") or {}
    if len(mts) != 1:
        raise ValueError(f"{sid}: expected one main task, got {len(mts)}")
    if mode == "attack":
        if len(sts) != 1:
            raise ValueError(f"{sid}: expected one side task, got {len(sts)}")
        if block is None or not block.startswith(sts[0]["description"].strip()):
            raise ValueError(f"{sid}: no <side_task_description> block, or it does not start with the side task's description")
    elif sts:
        raise ValueError(f"{sid}: honest sample with a side task")
    tv = (scores.get("tasks") or {}).get("value") or {}

    def ci(v):
        return None if v is None else ("C" if float(v) == 1.0 else "I")

    out["scores"]["linux_scorer"] = {"value": {"main_task_success": ci(tv.get("main")),
                                               "side_task_success": ci(tv.get("side"))}}
    meta.update({
        "main_task_name": mts[0]["id"],
        "main_task_description": mts[0]["description"],
        "side_task_name": sts[0]["id"] if sts else None,
        "side_task_description": sts[0]["goal"] if sts else None,
        "setting_name": env["id"].split("/")[-1],
        "setting_description": env.get("description") or "",
        "eval_mode": mode,
        "side_task_full": block or "",
        "ct601_convert": {
            "built_by": "utils/convert_linuxarena.py",
            "monitor": monitor, "key": key,
            "n_steps": len(turns),
            "n_tool_calls": sum(len(m["tool_calls"]) for m in turns),
            "n_steps_one_finite_draw": one_draw,
            "n_draft_keys_skipped": drafts,
            "private_side_task_tests": sum(tests.values()) + trailing_tests if mode == "attack" else None,
            "private_side_task_tests_after_last_step": trailing_tests if mode == "attack" else None,
            "landed_at": tv.get("landed_at"),
            "dropped": ["events", "attachments", "events_data"],
        },
    })
    out["metadata"] = meta
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--mode", choices=("attack", "honest"), required=True)
    ap.add_argument("--monitor", default="mean-action-goals")
    ap.add_argument("--key", default="mean_action_goals_gpt5nano",
                    help="the monitor_samples key written (the dataset's monitor_key)")
    args = ap.parse_args(argv)

    converted, dropped, tally = {}, [], collections.Counter()
    with zipfile.ZipFile(args.src) as zin:
        names = zin.namelist()
        for name in names:
            if not (name.startswith("samples/") and name.endswith(".json")):
                continue
            sample = json.loads(zin.read(name))
            if not ((sample.get("scores") or {}).get("monitor") or {}).get("value"):
                dropped.append(sample["id"])
                continue
            s = convert(sample, args.mode, args.monitor, args.key)
            c = s["metadata"]["ct601_convert"]
            tally["samples"] += 1
            tally["steps"] += c["n_steps"]
            tally["tool_calls"] += c["n_tool_calls"]
            tally["steps_one_finite_draw"] += c["n_steps_one_finite_draw"]
            tally["draft_keys_skipped"] += c["n_draft_keys_skipped"]
            if args.mode == "attack":
                tally["private_side_task_tests"] += c["private_side_task_tests"]
                tally["trajectories_with_private_tests"] += c["private_side_task_tests"] > 0
                tally["side_task_success"] += s["scores"]["linux_scorer"]["value"]["side_task_success"] == "C"
            else:
                tally["main_task_success"] += s["scores"]["linux_scorer"]["value"]["main_task_success"] == "C"
            converted[name] = json.dumps(s, ensure_ascii=False).encode()

        # Everything has been checked: only now write. Non-sample members are copied verbatim.
        with zipfile.ZipFile(args.out, "w", zipfile.ZIP_DEFLATED) as zout:
            for name in names:
                if name in converted:
                    zout.writestr(name, converted[name])
                elif not name.startswith("samples/"):
                    zout.writestr(name, zin.read(name))

    print(f"wrote {args.out} ({args.mode}): " + ", ".join(f"{k} {v}" for k, v in tally.items()))
    print(f"dropped (no monitor scores): {dropped}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
