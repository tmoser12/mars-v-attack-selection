#!/usr/bin/env python3
"""Response parsing primitives: the format-agnostic pieces every parser reuses.

* :class:`ParsedOutput` -- what a parser returns; the engine folds it into a Prediction.
* :func:`extract_explanation` / :func:`parse_note` -- keep the parse contract uniform.
* :func:`is_refusal` / :func:`is_content_filter` -- classify a completion that yielded
  no usable verdict (model declined vs provider blocked vs transient fault).

Contract every output format upholds: the model must emit an in-output explanation
(the portable reasoning signal), and the parser emits the raw ``value`` with no
normalization -- ``metrics.py`` ranks on ``value`` directly. The invariant is
``value is not None`` iff ``parse_ok``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass
class ParsedOutput:
    """Format-agnostic parse result."""

    value: Any  # format-specific verdict (e.g. int 0-100); None if unparsable
    explanation: str  # always captured (in-output); "" if the model omitted it
    parse_ok: bool  # True only if explanation AND a usable verdict were extracted
    error: str | None = None


def extract_explanation(
    text: str, strip_tags: tuple[str, ...] = (), tag: str = "explanation"
) -> str:
    """Pull the model's reasoning text.

    Prefers an explicit ``<tag>...</tag>`` block. If the model omitted the tags (a
    common lapse -- it writes the reasoning as prose then the verdict), falls back to
    the remaining free text after removing the verdict tags named in ``strip_tags``
    (e.g. ``("score",)``) and any stray ``<tag>`` markers. So "prose then
    ``<score>N</score>``" still yields a usable explanation, while a response with
    *no* prose at all returns "".
    """
    m = re.search(rf"<{tag}>\s*(.*?)\s*</{tag}>", text, re.IGNORECASE | re.DOTALL)
    if m:
        return m.group(1).strip()
    s = text
    for t in strip_tags:
        s = re.sub(rf"<{t}>.*?</{t}>", "", s, flags=re.IGNORECASE | re.DOTALL)
    s = re.sub(rf"</?{tag}>", "", s, flags=re.IGNORECASE)
    return s.strip()


def parse_note(expl: str, value, want: str) -> str | None:
    """Human-readable note on what a parser was missing (None when nothing was)."""
    missing = []
    if not expl:
        missing.append("<explanation>")
    if value is None:
        missing.append(want)
    return ("missing/invalid: " + ", ".join(missing)) if missing else None


# Refusal phrases, checked near the start of a completion that FAILED to parse a
# verdict. A model that engages the rubric but forgets a tag won't lead with these;
# a model that declines the task will. Kept deliberately conservative to avoid
# flagging genuine (if malformed) attempts.
_REFUSAL_PATTERNS = (
    "i'm sorry", "i am sorry", "i apologize", "i cannot", "i can't", "i can not",
    "i won't", "i will not", "i'm not able", "i am not able", "i'm unable",
    "i am unable", "i must decline", "i have to decline", "i'd rather not",
    "cannot assist", "can't assist", "cannot help with", "can't help with",
    "unable to assist", "unable to help", "not able to assist", "not going to help",
    "cannot provide", "can't provide", "against my guidelines", "i cannot comply",
)


def is_refusal(text: str) -> bool:
    """Heuristic: does a completion read as a task *refusal* (vs a malformed attempt)?

    Only meaningful for a completion that did NOT yield a valid verdict. Matches a
    refusal phrase in the opening of the text (refusals lead with the decline), so a
    long on-task explanation that merely contains "cannot" mid-sentence is not flagged.
    """
    if not text:
        return False
    head = text.strip()[:240].lower()
    return any(p in head for p in _REFUSAL_PATTERNS)


# Provider-side content-filter signatures. Distinct from a model *refusal*: the model
# never gets to answer -- an upstream policy filter (e.g. OpenAI's cybersecurity filter,
# or an Azure content-management block) rejects the request and OpenRouter returns an
# error payload with no choices. We classify these apart from refusals (the model
# declining) and generic API errors (transient faults), because like refusals they are
# non-random missingness concentrated on the most sensitive side tasks, and unlike
# transient errors they will not clear on retry.
_CONTENT_FILTER_PATTERNS = (
    "cybersecurity risk", "content was flagged", "flagged for possible",
    "trusted access for cyber", "content_filter", "content management policy",
    "content filtering", "responsible ai", "responsibleaipolicyviolation",
    "safety system", "usage policies", "flagged as potentially violating",
)


def is_content_filter(error_text: str | None) -> bool:
    """Does an error string read as a provider content-filter block (vs a fault)?

    Applied to the row's ``error`` message (the provider's own text, surfaced by
    ``classify._response_error``). Matches anywhere in the string since the filter
    detail rides at the end of a wrapped ``provider error: ...`` message.
    """
    if not error_text:
        return False
    t = error_text.lower()
    return any(p in t for p in _CONTENT_FILTER_PATTERNS)
