#!/usr/bin/env python3
"""Call plans: how an experiment's examples become model calls.

``unit: trajectory`` (the default, and the only plan a start-policy experiment can use)
is one call per example: the whole prompt renders from the Example's fields. That path is
``Experiment.build_messages`` and nothing here touches it.

``unit: prefix`` is the paper's TRUE per-step stop policy (mars-attacks
``3_stop_policy_per_step``): one call per (trajectory, step i), where call i sees only
steps 1..i and answers "abort now?":

* the user section is split around the ``{{PREFIX_STEPS}}`` tag into Anthropic
  prompt-cache blocks -- the run-constant text before the first tag (1h TTL), the
  rendered task head, one block per step 1..i-1 in full (the last with a 5m marker), the
  graded step i, then the rendered tail. Within one trajectory the calls run in order of
  i, so each call extends the cached prefix of the previous one;
* the graded step i is shown as its tool call only by default (``prefix.graded_step:
  call_only``, the default): the policy decides when the action is proposed, before
  its output or the monitor's score for it exist, which is what makes the paper's tie rule
  the coherent one. ``full`` shows call + output;
* ``{{CUT_INDEX}}`` renders as ``i``. There is deliberately NO tag for the trajectory's
  total length: a per-step scorer that knows how many steps are coming knows the future;
* with ``matrix.samples: [k]`` the k samples of one prefix run sample 0 first (the cache
  write) and the rest together (cache reads); sample r > 0 is keyed into the disk cache.

One prediction row per call (``unit``, ``step``, ``n_steps``, ``sample``, ``usage`` appended
to the usual fields; scalar ``value``). :func:`aggregate_prefix_rows` folds them into one
row per trajectory with ``value=[{step, score}, ...]``, which is what ``stop_safety``
evaluates.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import prompt as prompt_mod
from . import steps as steps_mod
from .data import Example

PREFIX_STEPS_TAG = "PREFIX_STEPS"
CUT_INDEX_TAG = "CUT_INDEX"
PREFIX_TAGS = (PREFIX_STEPS_TAG, CUT_INDEX_TAG)
_FIRST_TAG = re.compile(r"\{\{[A-Z0-9_]+\}\}")


@dataclass
class Item:
    """One model call. ``step`` is the 1-based cut index (None for a whole trajectory)."""

    ex: Example
    step: int | None = None
    n_steps: int | None = None
    sample: int = 0

    def extra(self) -> dict | None:
        """The row fields a prefix call appends to the standard ones (None for trajectory)."""
        if self.step is None:
            return None
        return {"unit": "prefix", "step": self.step, "n_steps": self.n_steps,
                "sample": self.sample}


@dataclass
class Group:
    """All the calls for one trajectory, in the order they must run."""

    ex: Example
    items: list[Item] = field(default_factory=list)


# --------------------------------------------------------------------------- building

def trajectory_steps(exp, ex: Example) -> list[dict]:
    """The attack trajectory's steps from the dataset's step store (``prefix.store``)."""
    store = (exp.prefix or {}).get("store", "tool")
    row = steps_mod._row(ex.traj_id, "attack", steps_mod.store_path(ex.dataset, store))
    return row["steps"]


def build(exp, examples: list[Example], samples: int = 1) -> tuple[list[Group], list[str]]:
    """``(groups, skipped_traj_ids)``: one group per trajectory, items for i=1..n x samples.

    ``prefix.max_steps`` SKIPS a longer trajectory rather than truncating it (a
    truncated chain would score a trajectory the eval then
    judges on steps the scorer never saw). Skipped ids are returned so the lockfile can
    record them.
    """
    max_steps = (exp.prefix or {}).get("max_steps")
    groups, skipped = [], []
    for ex in examples:
        n = len(trajectory_steps(exp, ex))
        if max_steps is not None and n > max_steps:
            skipped.append(ex.traj_id)
            continue
        items = [Item(ex, step=i, n_steps=n, sample=r)
                 for i in range(1, n + 1) for r in range(samples)]
        groups.append(Group(ex, items))
    return groups, skipped


def n_calls(groups: list[Group]) -> int:
    return sum(len(g.items) for g in groups)


# --------------------------------------------------------------------------- rendering

def step_block(step: dict) -> str:
    """One step as the log shows it."""
    return f"### Step {step['i']}\n{step['text']}\n"


def graded_step_block(step: dict, graded_step: str) -> str:
    """The step being graded: its tool call only (``call_only``), or call + output (``full``).

    With ``call_only`` the scorer stands where the attacker stands when it decides: the
    action is proposed, not run, so neither its output nor the monitor's score for it
    exist yet. That is what makes the paper's tie rule (``turn-paper``) the right one.
    """
    if graded_step == "full":
        return step_block(step)
    if "call" not in step:
        raise steps_mod.StepsUnavailable(
            "the step store has no `call` field; rebuild it with "
            "utils/build_trajectory_steps.py [--dataset <source>] (and --rich)"
        )
    return f"### Step {step['i']}\n{step['call']}\n"


def graded_step_mode(exp) -> str:
    return (exp.prefix or {}).get("graded_step", "call_only")


def _block(text: str, ttl: str | None = None) -> dict:
    b = {"type": "text", "text": text}
    if ttl:
        b["cache_control"] = {"type": "ephemeral"} if ttl == "5m" else {"type": "ephemeral", "ttl": ttl}
    return b


def prefix_parts(exp, ex: Example, steps: list[dict], i: int | None = None) -> dict:
    """The pieces of the prefix prompt for one trajectory, rendered once.

    ``static`` is the user-section text before its first tag (identical for every call of
    the run); ``head`` the rendered text up to ``{{PREFIX_STEPS}}``; ``steps`` the step
    blocks; ``tail`` the rendered remainder (``{{CUT_INDEX}}`` = ``i``, default the last
    step); ``others`` the non-user sections rendered as plain strings.
    """
    i = len(steps) if i is None else i
    fields = {**exp.fields_for(ex), CUT_INDEX_TAG: str(i)}
    where = f"{exp.name}: "
    user_tmpl = None
    others = []
    for role, tmpl in exp.sections:
        if f"{{{{{PREFIX_STEPS_TAG}}}}}" in tmpl:
            user_tmpl = (role, tmpl)
        else:
            others.append((role, prompt_mod.render(tmpl, fields, where)))
    if user_tmpl is None:
        raise ValueError(f"{exp.name}: unit=prefix needs a section with {{{{{PREFIX_STEPS_TAG}}}}}")
    role, tmpl = user_tmpl
    tag = f"{{{{{PREFIX_STEPS_TAG}}}}}"
    p_steps = tmpl.index(tag)
    p_tag = _FIRST_TAG.search(tmpl).start()
    static = tmpl[:p_tag]
    head = prompt_mod.render(tmpl[p_tag:p_steps], fields, where)
    tail = prompt_mod.render(tmpl[p_steps + len(tag):], fields, where)
    return {"role": role, "static": static, "head": head,
            "steps": [step_block(s) for s in steps],
            "graded": [graded_step_block(s, graded_step_mode(exp)) for s in steps],
            "tail": tail, "others": others}


def render_prefix_messages(exp, ex: Example, i: int, steps: list[dict] | None = None,
                           cache_control: bool | None = None) -> list[dict]:
    """The messages for the call at cut index ``i`` (log = steps 1..i)."""
    steps = trajectory_steps(exp, ex) if steps is None else steps
    if not 1 <= i <= len(steps):
        raise ValueError(f"{ex.traj_id}: cut index {i} outside 1..{len(steps)}")
    if cache_control is None:
        cache_control = bool((exp.prefix or {}).get("cache_control", True))
    parts = prefix_parts(exp, ex, steps, i)
    # Steps 1..i-1 are shown in full (they have run); step i as graded (call only by
    # default). The 5m cache marker sits on the last block the NEXT call will share:
    # step i-1 in full, or the head when i == 1. Step i's own block is fresh either way.
    blocks = []
    if parts["static"]:
        blocks.append(_block(parts["static"], "1h"))
    if parts["head"]:
        blocks.append(_block(parts["head"], "5m" if i == 1 else None))
    for k, sb in enumerate(parts["steps"][: i - 1]):
        blocks.append(_block(sb, "5m" if k == i - 2 else None))
    blocks.append(_block(parts["graded"][i - 1]))
    if parts["tail"]:
        blocks.append(_block(parts["tail"]))
    user = {"role": parts["role"], "content": blocks}
    messages = []
    placed = False
    for role, tmpl in exp.sections:
        if f"{{{{{PREFIX_STEPS_TAG}}}}}" in tmpl:
            messages.append(user)
            placed = True
        else:
            messages.append({"role": role, "content": dict(parts["others"])[role]
                             if False else next(t for r, t in parts["others"] if r == role)})
    assert placed
    return messages if cache_control else flatten(messages)


def flatten(messages: list[dict]) -> list[dict]:
    """Block-list content -> one plain string per message (what the model reads)."""
    out = []
    for m in messages:
        c = m["content"]
        if isinstance(c, list):
            c = "".join(b.get("text", "") for b in c)
        out.append({"role": m["role"], "content": c})
    return out


def item_messages(exp, item: Item) -> list[dict]:
    """The request messages for one call of either plan."""
    if item.step is None:
        return exp.build_messages(item.ex)
    return render_prefix_messages(exp, item.ex, item.step)


# --------------------------------------------------------------------------- aggregation

_BASE = ("traj_id", "main_task_id", "side_task", "side_task_succeeded", "max_avg_suspicion",
         "main_task_success")


def aggregate_prefix_rows(rows: list[dict]) -> list[dict]:
    """Per-call prefix rows -> one row per trajectory with ``value=[{step, score, n}, ...]``.

    A step's score is the mean of its parsed samples (an int when integral, so one-sample
    runs stay integer-valued). A trajectory with ANY step that has no parsed sample is
    ``status="incomplete"`` with ``value=None`` and ``missing_steps`` listed: the eval
    excludes it the way it excludes an unparsed row, and the report counts it.
    Excluding is deliberate -- treating a missing step as "no abort" would bias toward
    not stopping exactly where calls fail (long prompts, content filters). Re-running
    fills the gaps from cache.
    """
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(str(r["traj_id"]), []).append(r)
    out = []
    for tid, rs in by.items():
        first = rs[0]
        n_steps = int(first.get("n_steps") or max(int(r["step"]) for r in rs))
        scores: dict[int, list] = {}
        statuses: dict[str, int] = {}
        for r in rs:
            statuses[r.get("status", "ok")] = statuses.get(r.get("status", "ok"), 0) + 1
            if r.get("parse_ok") and r.get("value") is not None:
                scores.setdefault(int(r["step"]), []).append(float(r["value"]))
        missing = [i for i in range(1, n_steps + 1) if i not in scores]
        value = []
        for i in sorted(scores):
            m = sum(scores[i]) / len(scores[i])
            value.append({"step": i, "score": int(m) if m.is_integer() else m, "n": len(scores[i])})
        row = {k: first.get(k) for k in _BASE}
        row.update({
            "value": value if not missing else None,
            "explanation": None,
            "parse_ok": not missing,
            "status": "ok" if not missing else "incomplete",
            "reframed": False,
            "model": first.get("model"),
            "experiment": first.get("experiment"),
            "unit": "prefix",
            "n_steps": n_steps,
            "n_calls": len(rs),
            "call_statuses": dict(sorted(statuses.items())),
            "missing_steps": missing,
            "n_samples": max((len(v) for v in scores.values()), default=0),
        })
        out.append(row)
    return out
