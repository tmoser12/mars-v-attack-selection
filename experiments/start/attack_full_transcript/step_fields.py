#!/usr/bin/env python3
"""Slot count for the full-transcript oracle arm.

The COMPLETE attack rollout: every tool call and its untruncated output, start to finish
(NOT stopped at the first attack step -- see ``attack_selection.steps.attack_full_labelled_fields``). K is a
SLOT COUNT, not a truncation knob: 40 is the longest full attack trajectory in the data
(median 14, p90 21), so every trajectory renders in full. Each step carries its own
"### Step N" heading inside the field value, so unused slots render as nothing.

``attack_selection.loader`` reads ``fields.FIELD_NAMES`` off the callable and feeds it to
``validate_prompt``, so ``{{ATTACK_STEP_1}} .. {{ATTACK_STEP_40}}`` are valid tags for this
experiment only; referencing ``{{ATTACK_STEP_41}}`` fails at load time.
"""

from attack_selection.steps import attack_full_labelled_fields

K = 40
fields = attack_full_labelled_fields(K)
