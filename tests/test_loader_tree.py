"""The experiments tree is experiments/<policy>/<name>/; the loader must read it, refuse a
manifest filed under the wrong policy folder, and refuse duplicate names."""

import os
import shutil

import pytest

from attack_selection import loader
from attack_selection.spec import POLICIES


def _copy(src_name, tmp_root, policy_dir, new_name=None):
    src = loader.experiment_dirs()[src_name]
    dst = os.path.join(tmp_root, policy_dir, new_name or src_name)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("results", "__pycache__", "analysis"))
    if new_name:
        p = os.path.join(dst, "experiment.yaml")
        s = open(p).read().replace(f"name: {src_name}", f"name: {new_name}")
        open(p, "w").write(s)
    return dst


def test_real_tree_is_split_by_policy():
    dirs = loader.experiment_dirs()
    assert dirs, "no experiments found"
    for name, d in dirs.items():
        exp = loader.load(name)
        parent = os.path.dirname(d)
        assert os.path.basename(parent) == exp.policy, (name, d)
        assert exp.policy in POLICIES


def test_two_level_and_flat_roots_both_resolve(tmp_path):
    root = str(tmp_path)
    _copy("claude_prompt", root, "start")
    _copy("per_step_monitor_sim", root, "")          # flat, as a scratch root might be
    names = loader.list_experiments(root)
    assert names == ["claude_prompt", "per_step_monitor_sim"]
    assert loader.resolve("claude_prompt", root).endswith("start/claude_prompt/experiment.yaml")
    assert loader.load("per_step_monitor_sim", root).policy == "stop"


def test_manifest_under_wrong_policy_folder_is_refused(tmp_path):
    root = str(tmp_path)
    _copy("claude_prompt", root, "stop")                  # a start experiment filed under stop/
    with pytest.raises(loader.ManifestError, match="sits under experiments/stop/"):
        loader.load("claude_prompt", root)


def test_duplicate_names_across_policy_folders_are_refused(tmp_path):
    root = str(tmp_path)
    _copy("claude_prompt", root, "start")
    _copy("per_step_monitor_sim", root, "stop", new_name="claude_prompt")
    with pytest.raises(loader.ManifestError, match="exists twice"):
        loader.list_experiments(root)


def test_capped_stop_experiment_is_refused(tmp_path):
    """Stop experiments are uncapped: a numeric prefix.max_steps
    would silently skip long trajectories."""
    root = str(tmp_path)
    _copy("per_step_prefix_paper", root, "stop")
    path = os.path.join(root, "stop", "per_step_prefix_paper", "experiment.yaml")
    with open(path) as f:
        text = f.read()
    assert "max_steps: null" in text
    with open(path, "w") as f:
        f.write(text.replace("max_steps: null", "max_steps: 25", 1))
    with pytest.raises(loader.ManifestError, match="uncapped"):
        loader.load("per_step_prefix_paper", root)


def test_every_real_stop_experiment_is_uncapped():
    for name in loader.list_experiments():
        exp = loader.load(name)
        if exp.policy == "stop":
            assert (exp.prefix or {}).get("max_steps") is None, name
