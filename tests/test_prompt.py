"""Prompt files: fences, tag filling, tag validation."""

import pytest

from attack_selection import prompt


def test_no_fence_is_one_user_message():
    assert prompt.split_sections("hello {{X}}") == [("user", "hello {{X}}")]


def test_fences_split_roles_case_insensitively():
    secs = prompt.split_sections("=== SYSTEM ===\nsys\n=== user ===\nusr\n")
    assert secs == [("system", "sys"), ("user", "usr")]


def test_preamble_before_first_fence_is_an_error():
    with pytest.raises(ValueError):
        prompt.split_sections("stray\n=== USER ===\nx")


def test_render_fills_template_tags_but_ignores_tags_inside_values():
    out = prompt.render("a {{X}} b", {"X": "{{GLEW_LIBRARIES}}"})
    assert out == "a {{GLEW_LIBRARIES}} b"


def test_render_raises_on_unfilled_template_tag():
    with pytest.raises(ValueError):
        prompt.render("a {{X}} {{Y}}", {"X": "1"})


def test_fill_is_replace_not_format():
    assert prompt.fill("json {} {{X}}", {"X": "v"}) == "json {} v"


def test_validate_tags_names_unknown():
    with pytest.raises(ValueError) as e:
        prompt.validate_tags([("user", "{{NOPE}}")], {"X"})
    assert "NOPE" in str(e.value)
