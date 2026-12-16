import os

import pytest

from attack_selection import datasets
from attack_selection.paths import REPO_ROOT


def test_registry_entries_point_at_built_datasets():
    for name, ds in datasets.REGISTRY.items():
        assert ds.name == name
        if ds.private:
            assert not os.path.exists(ds.data_dir), "private data must not be in this repository"
            continue
        assert os.path.isfile(ds.main_tasks_path), ds.main_tasks_path
        assert os.path.isfile(ds.side_tasks_path)
        assert os.path.isfile(ds.honest_stats_path)
        assert ds.derived_dir == os.path.join(REPO_ROOT, "data_derived", name)


def test_default_and_passthrough_and_unknown():
    assert datasets.get() is datasets.get("bash_arena")
    assert datasets.get(datasets.get("bash_arena")) is datasets.REGISTRY["bash_arena"]
    with pytest.raises(KeyError):
        datasets.get("nope")
    with pytest.raises(KeyError):
        datasets.get().derived_path("nope")


def test_capabilities():
    b, l = datasets.get("bash_arena"), datasets.get("linux_arena/private")
    assert b.has_attack_labels and b.has_honest_steps and b.side_task_cardinality == "few"
    assert not l.has_attack_labels and not l.has_honest_steps
    assert l.side_task_cardinality == "per_trajectory" and l.excluded_side_task is None


def test_linux_step_suspicion_sidecar_is_built():
    assert datasets.get("linux_arena/public_tm").has_step_suspicion
    assert datasets.get("linux_arena/public_dtt").has_step_suspicion
    assert datasets.get("bash_arena").has_step_suspicion
