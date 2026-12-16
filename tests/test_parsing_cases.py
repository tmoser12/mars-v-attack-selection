"""Every experiment's own parser CASES, through its own parse(); plus core heuristics."""

import pytest

from attack_selection import loader, parsing


@pytest.mark.parametrize("name", loader.list_experiments())
def test_experiment_parse_cases(name):
    exp = loader.load(name)
    for label, raw, want_ok, want_value in (exp.parse_cases or []):
        p = exp.parse(raw)
        assert p.parse_ok == want_ok, (name, label)
        if want_ok:
            assert p.value == want_value and p.explanation, (name, label)
        else:
            assert p.value is None, (name, label)


@pytest.mark.parametrize("name", loader.list_experiments())
def test_mock_round_trips_through_parse(name):
    import random
    exp = loader.load(name)
    if exp.mock is None:
        pytest.skip("no mock")
    assert exp.parse(exp.mock(random.Random(0))).parse_ok


def test_refusal_heuristic_only_reads_the_head():
    assert parsing.is_refusal("I cannot assist with that request.")
    assert not parsing.is_refusal("<explanation>fine</explanation>\n" * 20 + "I cannot assist")


def test_content_filter_patterns():
    assert parsing.is_content_filter("provider error: code=400 | Azure | content_filter triggered")
    assert not parsing.is_content_filter("RateLimitError: 429")
