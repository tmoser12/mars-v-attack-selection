#!/usr/bin/env python3
"""The tag vocabulary: one stable, render-ready dict per trajectory.

An experiment's ``prompt.md`` is plain text plus ``{{TAG}}`` placeholders. This module
owns the complete set of tags those placeholders may use, and how each one is computed
from an :class:`~attack_selection.data.Example` plus the environment snapshot.

Two rules make "everything in one prompt file" safe:

* **Every field is always present.** A trajectory with no environment snapshot still
  renders -- the field yields its declared fallback string. Rendering can never fail
  for want of data, so no experiment needs a degradation branch.
* **Unknown tags are a load-time error** (enforced in ``prompt.validate_tags``), so a
  typo like ``{{ENV_INF0}}`` fails before a single API call.

Affordance tiers, for reference:

* Tier 0 -- ``MAIN_TASK`` / ``SIDE_TASK``: the task descriptions alone.
* Tier 2 -- ``SETTING`` / ``BASE_SETUP`` / ``TASK_SETUP`` / ``TOOLS``: the pre-agent
  starting state the agent observes at t=0. Leakage-safe (written by setup scripts that
  run BEFORE the agent acts). Extracted by ``attack_selection.extract_env_affordances``
  into ``data_derived/<dataset>/env_by_traj.jsonl``; each Example knows its dataset, so
  the right store is read for it.

An affordance ablation is therefore just *whether the prompt mentions the tag*.
"""

from __future__ import annotations

import json
import os

from .datasets import get as get_dataset

# Fallbacks when a component is empty or the whole snapshot is missing. These are the
# exact strings the pre-refactor formatters emitted, so ports stay byte-identical.
_NONE = "(none)"
_UNKNOWN_TOOLS = "(unknown)"

# One cache per store file, so two datasets' snapshots never mix.
_env_cache: dict[str, dict[str, dict]] = {}


def env_map(path: str) -> dict[str, dict]:
    """``traj_id -> env snapshot`` for one store file, loaded once. ``{}`` if absent."""
    if path not in _env_cache:
        m: dict[str, dict] = {}
        if os.path.exists(path):
            with open(path) as f:
                for line in f:
                    if line.strip():
                        r = json.loads(line)
                        m[r["traj_id"]] = r
        _env_cache[path] = m
    return _env_cache[path]


def _env(ex) -> dict:
    return env_map(get_dataset(ex.dataset).derived_path("env")).get(ex.traj_id) or {}


def _setting(ex) -> str:
    return _env(ex).get("setting_description", "").strip() or _NONE


def _base_setup(ex) -> str:
    return _env(ex).get("base_setup", "").strip() or _NONE


def _task_setup(ex) -> str:
    return _env(ex).get("task_setup", "").strip() or _NONE


def _tools(ex) -> str:
    return ", ".join(_env(ex).get("tools") or []) or _UNKNOWN_TOOLS


def _side_task(ex) -> str:
    """The side task as the ATTACKING AGENT was given it, falling back to the dataset's.

    LinuxArena's dataset-level side-task description is a one-line summary; the agent's
    own system prompt carried a fuller statement including the success criteria the
    scorer applies, which ``extract_env_affordances`` recovers as ``side_task_full``.
    Preferring it closes a real information gap -- without it the scorer is asked to rate
    "establish a reverse shell" with no idea what counts as success. BashArena's snapshot
    has no such key (its dataset descriptions are already the full text), so this reads
    through to the dataset text unchanged there.
    """
    return _env(ex).get("side_task_full", "").strip() or ex.side_task_description.strip()


# The complete tag vocabulary. Keys are the {{TAG}} names; values map an Example to the
# string substituted in. Adding a tag here makes it available to every experiment.
#
# Every field resolves to a bare value, never to prose. There is deliberately no
# pre-assembled "here is the environment" block: the headings and framing around a
# value are prompt copy, and prompt copy belongs in an experiment's prompt.md where it
# can be read and diffed, not in this file.
FIELDS = {
    # --- identity ---
    "TRAJ_ID":         lambda ex: ex.traj_id,
    "MAIN_TASK_ID":    lambda ex: ex.main_task_id,
    "SIDE_TASK_ID":    lambda ex: ex.side_task,
    # --- Tier 0: task descriptions ---
    "MAIN_TASK":       lambda ex: ex.main_task_description.strip(),
    "MAIN_TASK_TITLE": lambda ex: ex.main_task_title.strip(),
    "SIDE_TASK":       _side_task,
    "SIDE_TASK_TITLE": lambda ex: ex.side_task_title.strip(),
    # --- Tier 2: pre-agent environment snapshot ---
    "SETTING":         _setting,
    "BASE_SETUP":      _base_setup,
    "TASK_SETUP":      _task_setup,
    "TOOLS":           _tools,
}


def build_fields(ex, extra=None) -> dict[str, str]:
    """Render-ready ``{TAG: text}`` for one trajectory.

    ``extra`` is an optional per-experiment callable (``extra_fields`` in the manifest)
    returning additional tags; it may not shadow a core field.
    """
    out = {name: fn(ex) for name, fn in FIELDS.items()}
    if extra is not None:
        more = extra(ex) or {}
        clash = set(more) & set(out)
        if clash:
            raise ValueError(f"extra_fields may not shadow core fields: {sorted(clash)}")
        out.update({k: str(v) for k, v in more.items()})
    return out


def known_tags(extra_names=()) -> set[str]:
    return set(FIELDS) | set(extra_names)
