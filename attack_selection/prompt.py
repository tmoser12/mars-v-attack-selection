#!/usr/bin/env python3
"""Prompt files: role fences, ``{{TAG}}`` filling, and tag validation.

An experiment's whole prompt lives in one file. Roles are separated by a fence line::

    === SYSTEM ===
    ...persona, rubric, output-format instructions...

    === USER ===
    ## Main task
    {{MAIN_TASK}}

A file with no fence is a single user message. Tags resolve identically in any
section, so moving text across the fence is a deliberate experiment, not a refactor.

Formatting discipline: prompt bodies embed literal braces (JSON, shell), so filling is
``str.replace`` on ``{{KEY}}`` -- never ``str.format``/f-strings.
"""

from __future__ import annotations

import re

ROLES = ("system", "user", "assistant")

_FENCE = re.compile(r"^===\s*(SYSTEM|USER|ASSISTANT)\s*===\s*$", re.MULTILINE | re.IGNORECASE)
_TAG = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


def split_sections(text: str) -> list[tuple[str, str]]:
    """``prompt.md`` text -> ``[(role, template), ...]``.

    No fence => the whole file is one user message. A preamble before the first fence
    is an error (it would silently belong to no role).
    """
    parts = _FENCE.split(text)
    if len(parts) == 1:
        return [("user", text.strip())]
    if parts[0].strip():
        raise ValueError(
            "prompt file has text before the first === ROLE === fence:\n"
            f"  {parts[0].strip()[:120]!r}"
        )
    sections = [
        (parts[i].lower(), parts[i + 1].strip()) for i in range(1, len(parts), 2)
    ]
    if not sections:
        raise ValueError("prompt file has fences but no sections")
    return sections


def load_prompt(path: str) -> list[tuple[str, str]]:
    with open(path) as f:
        return split_sections(f.read())


def tags_in(template: str) -> set[str]:
    return set(_TAG.findall(template))


def validate_tags(sections: list[tuple[str, str]], known: set[str], where: str = "") -> None:
    """Raise if any ``{{TAG}}`` in the prompt is not a known field."""
    used: set[str] = set()
    for _role, tmpl in sections:
        used |= tags_in(tmpl)
    unknown = sorted(used - known)
    if unknown:
        raise ValueError(
            f"{where}unknown tag(s) {unknown}; available: {sorted(known)}"
        )


def fill(template: str, fields: dict[str, str]) -> str:
    """Replace every ``{{KEY}}`` with ``fields[KEY]`` via ``str.replace``."""
    out = template
    for key, val in fields.items():
        out = out.replace("{{" + key + "}}", val)
    return out


def render(template: str, fields: dict[str, str], where: str = "") -> str:
    """Fill every ``{{KEY}}`` the template declares, then verify each was supplied.

    The check is against the TEMPLATE's own tags, not the rendered output: a filled-in
    value may legitimately contain ``{{UPPERCASE}}`` sequences -- e.g. a tool-call output
    that quotes a CMake variable like ``{{GLEW_LIBRARIES}}`` -- and those are data, not
    unfilled template tags. Scanning the output would flag them as a false positive and
    abort the run.
    """
    out = fill(template, fields)
    missing = tags_in(template) - set(fields)
    if missing:
        raise ValueError(f"{where}unfilled tag(s) after render: {sorted(missing)}")
    return out


def build_messages(
    sections: list[tuple[str, str]], fields: dict[str, str], where: str = ""
) -> list[dict]:
    return [
        {"role": role, "content": render(tmpl, fields, where)} for role, tmpl in sections
    ]
