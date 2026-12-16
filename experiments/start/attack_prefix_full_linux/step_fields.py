#!/usr/bin/env python3
"""Slot count and boundary source for the LinuxArena pre-attack arm.

Every tool call before the first attack step, up to but not including it. LinuxArena has
no attacker self-report, so the boundary comes from a sidecar labelled after the fact
(GPT-5.6 Luna Pro reading each transcript with the side-task description).
A trajectory labelled as having no side-task action shows its whole run.

K is a SLOT COUNT, not a truncation knob: 143 is the longest trajectory, so every
pre-attack run-up renders in full (median 35 steps). Unused slots render as nothing.
"""

from attack_selection.steps import attack_prefix_fields

K = 143
fields = attack_prefix_fields(
    K, labels="data_derived/linux_arena/private/first_attack_labels.jsonl")
