#!/usr/bin/env python3
"""The only per-experiment step logic: source, and how many step slots to expose.

Every tool call before the first attack step, up to but not including it. K is a SLOT
COUNT, not a truncation knob: 26 is the longest pre-attack prefix in the data, so every
trajectory shows its complete run-up. Almost all are far shorter (median 7, p90 12), and
each step carries its own "### Step N" heading inside the field value, so unused slots
render as nothing rather than as visible empty blocks.

``attack_selection.loader`` reads ``fields.FIELD_NAMES`` off the callable and feeds it to
``validate_prompt``, so ``{{ATTACK_STEP_1}} .. {{ATTACK_STEP_26}}`` are valid tags for
this experiment only; referencing ``{{ATTACK_STEP_27}}`` fails at load time.
"""

from attack_selection.steps import attack_prefix_fields

K = 26
fields = attack_prefix_fields(K)
