"""Manifest expansion: slugs, matrix axes, key validation."""

import pytest

from attack_selection import datasets
from attack_selection.spec import Experiment, ManifestError, check_keys, TOP_KEYS


def _exp(matrix, defaults=None):
    return Experiment(
        name="x", dir="/tmp/x", meta={}, policy="start", sections=[("user", "hi")],
        parse=lambda t: None, mock=None, output_spec={"parse": "parse.py:parse"},
        parse_cases=None, dataset={}, dataset_rec=datasets.get(), matrix=matrix,
        defaults=defaults or {},
    )


def test_single_cell_slug_is_model_only():
    runs = _exp({"model": ["anthropic/claude-opus-4.8"], "reasoning": ["medium"]},
                {"temperature": 0.0}).runs()
    assert [r.slug for r in runs] == ["anthropic-claude-opus-4.8"]
    assert runs[0].reasoning == "medium" and runs[0].temperature == 0.0


def test_varying_reasoning_adds_suffix_only_for_that_axis():
    runs = _exp({"model": ["a/m"], "reasoning": ["low", "high"]}).runs()
    assert [r.slug for r in runs] == ["a-m__r-low", "a-m__r-high"]


def test_varying_temperature_suffix_and_sorted_axis_order():
    runs = _exp({"model": ["a/m"], "reasoning": ["low", "high"], "temperature": [0.0, 1.0]}).runs()
    assert runs[0].slug == "a-m__r-low__t-0.0"
    assert len(runs) == 4


def test_missing_temperature_defaults_to_zero():
    runs = _exp({"model": ["a/m"]}).runs()
    assert runs[0].temperature == 0.0 and runs[0].reasoning is None


def test_empty_model_axis_is_an_error():
    with pytest.raises(ManifestError):
        _exp({"model": []}).runs()


def test_check_keys_rejects_unknown():
    with pytest.raises(ManifestError):
        check_keys({"name": 1, "bogus": 2}, TOP_KEYS, "m")
    assert "policy" in TOP_KEYS
