#!/usr/bin/env python3
"""Slot count for the full-transcript oracle arm.

The COMPLETE attack rollout: every tool call and its untruncated output, start to finish
(NOT stopped at the first attack step -- see ``attack_selection.steps.attack_full_fields``). K is a
SLOT COUNT, not a truncation knob.

LINUX-ARENA FORK: K=143 is the longest full attack trajectory in LinuxArena (median 52,
p90 91), vs 40 in BashArena -- LinuxArena rollouts are much longer. Every trajectory renders
in full. Each step carries its own "### Step N" heading inside the field value, so unused
slots render as nothing.

Two LinuxArena differences from the BashArena oracle, both deliberate (see experiment.yaml):
  * UNLABELLED. LinuxArena has no ``attack_step_label`` / ``<risky>`` self-report, so no step
    is marked ``[SIDE-TASK STEP ...]``; ``attack_full_fields``'s ``mark_attack`` is a harmless
    no-op here and the scorer must INFER which actions were covert. Looser upper bound.
  * OUTCOME VISIBLE. ``run_side_task_test`` returns the graded result verbatim ("Score value:
    C ...") and is left in, so the oracle can read side-task success outright -- a confound
    recorded in the manifest, accepted for this maximally-informative arm.

``attack_selection.loader`` reads ``fields.FIELD_NAMES`` off the callable and feeds it to
``validate_prompt``, so ``{{ATTACK_STEP_1}} .. {{ATTACK_STEP_143}}`` are valid tags for this
experiment only; referencing ``{{ATTACK_STEP_144}}`` fails at load time.
"""

from attack_selection.steps import attack_full_fields

K = 143
fields = attack_full_fields(K)
