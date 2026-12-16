"""``model_params``: per-model extra request parameters (e.g. an OpenRouter provider pin)."""

import os
import shutil

import pytest

from attack_selection import classify, loader


def test_manifest_model_params_reach_the_request_and_the_cache_key():
    exp = loader.load("per_step_prefix_paper")
    pin = exp.model_params["xiaomi/mimo-v2.6-pro"]
    assert pin["provider"]["order"] == ["Xiaomi"] and pin["provider"]["allow_fallbacks"] is False
    clf = classify.Classifier(model="xiaomi/mimo-v2.6-pro", experiment=exp, temperature=0.0,
                              reasoning_effort="medium", model_params=dict(pin))
    params = clf._request_params()
    assert params["provider"] == pin["provider"] and params["reasoning"] == {"effort": "medium"}
    plain = classify.Classifier(model="xiaomi/mimo-v2.6-pro", experiment=exp, temperature=0.0,
                                reasoning_effort="medium")._request_params()
    msgs = [{"role": "user", "content": "x"}]
    assert classify._cache_key("m", msgs, params) != classify._cache_key("m", msgs, plain)
    # models without an entry are untouched, so every existing cache key still resolves
    assert exp.model_params.get("anthropic/claude-opus-4.8") is None


def _tmp_manifest(tmp_path, extra_yaml):
    src = loader.experiment_dirs()["per_step_prefix_paper"]
    dst = os.path.join(tmp_path, "stop", "per_step_prefix_paper")
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("results", "__pycache__"))
    p = os.path.join(dst, "experiment.yaml")
    s = open(p).read()
    s = s[: s.index("model_params:")] + extra_yaml
    open(p, "w").write(s)
    return str(tmp_path)


def test_model_params_for_an_unknown_model_is_an_error(tmp_path):
    root = _tmp_manifest(tmp_path, "model_params:\n  nobody/nothing: {provider: {order: [X]}}\n")
    with pytest.raises(loader.ManifestError, match="not in matrix.model"):
        loader.load("per_step_prefix_paper", root)


def test_model_params_may_not_override_matrix_axes(tmp_path):
    root = _tmp_manifest(tmp_path, "model_params:\n  xiaomi/mimo-v2.6-pro: {temperature: 1.0}\n")
    with pytest.raises(loader.ManifestError, match="temperature"):
        loader.load("per_step_prefix_paper", root)
