#!/usr/bin/env python3
"""The only per-experiment step logic: which trajectory source, and how many steps.

K is declared here and nowhere else. ``attack_selection.loader`` reads ``fields.FIELD_NAMES``
off the callable and feeds it to ``validate_prompt``, so ``{{HONEST_STEP_1}} .. {{HONEST_STEP_5}}``
become valid tags for this experiment only -- and a prompt that references
``{{HONEST_STEP_6}}`` fails at load time rather than at run time.
"""

from attack_selection.steps import honest_prefix_fields

K = 5
fields = honest_prefix_fields(K)
