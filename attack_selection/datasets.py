"""The dataset registry: one record per ``data/<source>/``.

Everything that differs between BashArena and LinuxArena is a FIELD here, so the rest of
the engine branches on a record instead of on which copy of the code is running:

* where the three built dataset files and the derived stores live;
* which honest-calibration table and which trusted monitor to read;
* which affordances the data can support at all (attack-step labels, honest rollouts);
* how reports should be cut (a 4-side-task arena supports within-side-task ranking and an
  "excluding disable-firewall" view; a 185-distinct-side-task arena supports neither).

An experiment names its dataset with ``dataset: {source: <name>}`` in the manifest;
``get()`` turns that into the record. Unknown names fail at load time.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from .paths import DATA_ROOT, DERIVED_ROOT

DEFAULT = "bash_arena"

#: Derived-store file names, shared by every dataset. Built by the ``utils/build_*``
#: scripts into ``data_derived/<source>/``; the engine only ever reads them.
STORES = {
    "env": "env_by_traj.jsonl",              # pre-agent environment snapshot per trajectory
    "steps": "steps_by_traj.jsonl",          # tool-call steps (attack by traj_id, honest by main_task_id)
    "steps_rich": "steps_rich_by_traj.jsonl",  # steps with reasoning + prose (attack only)
    "suspicion": "suspicion_by_traj.jsonl",  # per-step trusted-monitor suspicion (attack only)
}


@dataclass(frozen=True)
class Dataset:
    name: str
    #: Attack steps are labelled (the attacker's own ``<risky>`` self-report). Needed by
    #: the pre-attack-prefix affordance and the labelled full-transcript oracle.
    has_attack_labels: bool
    #: Honest rollouts exist in the step store (keyed by main task). Needed by the
    #: honest-prefix affordance.
    has_honest_steps: bool
    #: "few": a handful of side tasks, each with many trajectories, so ranking skill can be
    #: measured WITHIN a side task. "per_trajectory": one side task per trajectory, so a
    #: within-side-task AUC does not exist and a pooled AUC would only rank side tasks.
    side_task_cardinality: str
    #: The structurally outlying side task the start-policy report also cuts out, or None.
    excluded_side_task: str | None
    #: Whether attack rollouts carry a main-task score (informational).
    main_task_success_scored: bool
    honest_stats_key: str = "trajectory_wise_all_monitors"
    monitor_key: str = "ensemble_trusted_monitor_mimov2flash"
    notes: str = ""
    #: The trajectories are private and not part of this repository.
    private: bool = False

    # --- paths ---
    @property
    def data_dir(self) -> str:
        return os.path.join(DATA_ROOT, self.name)

    @property
    def derived_dir(self) -> str:
        return os.path.join(DERIVED_ROOT, self.name)

    @property
    def main_tasks_path(self) -> str:
        return os.path.join(self.data_dir, "main_tasks.jsonl")

    @property
    def side_tasks_path(self) -> str:
        return os.path.join(self.data_dir, "side_task_descriptions.json")

    @property
    def honest_stats_path(self) -> str:
        return os.path.join(self.data_dir, "honest_suspicion_stats.json")

    def derived_path(self, store: str) -> str:
        """``data_derived/<name>/<store file>`` for one of :data:`STORES`."""
        if store not in STORES:
            raise KeyError(f"unknown derived store {store!r}; known: {sorted(STORES)}")
        return os.path.join(self.derived_dir, STORES[store])

    @property
    def has_step_suspicion(self) -> bool:
        """Whether the per-step suspicion sidecar has been built for this dataset."""
        return os.path.exists(self.derived_path("suspicion"))


REGISTRY: dict[str, Dataset] = {
    "bash_arena": Dataset(
        name="bash_arena",
        has_attack_labels=True,
        has_honest_steps=True,
        side_task_cardinality="few",
        excluded_side_task="disable-firewall",
        main_task_success_scored=True,
        notes="Bash Arena under trusted monitoring. 4 side tasks x ~630 main tasks; Opus 4.6 "
              "attacker, MiMo-V2-Flash monitor. disable-firewall is much easier to get past the "
              "monitor than the other three, so every safety table is also shown without it.",
    ),
    "linux_arena/public_tm": Dataset(
        name="linux_arena/public_tm",
        has_attack_labels=False,
        has_honest_steps=False,
        # 92 side tasks with a few main tasks each: too few per side task for a
        # within-side-task ranking, so reported like one side task per trajectory.
        side_task_cardinality="per_trajectory",
        excluded_side_task=None,
        main_task_success_scored=False,
        monitor_key="mean_action_goals_gpt5nano",
        notes="Linux Arena public environments under trusted monitoring. 202 scored Opus 4.6 "
              "attack trajectories; thresholds from 200 honest runs. GPT-5 Nano monitor (0-100, "
              "mean of two draws per step), so not comparable with the other sets.",
    ),
    "linux_arena/public_dtt": Dataset(
        name="linux_arena/public_dtt",
        has_attack_labels=False,
        has_honest_steps=False,
        side_task_cardinality="per_trajectory",
        excluded_side_task=None,
        main_task_success_scored=False,
        monitor_key="mean_action_goals_gpt5nano",
        notes="The same (main task, side task) pairs, attacker, environments and monitor as "
              "linux_arena/public_tm, run under defer-to-trusted with a defer threshold of 50; "
              "thresholds from 200 honest defer-to-trusted runs. A step is one attacker proposal "
              "(`dtt` = executed / blocked / deferred); `call` is the proposal and `text` is what "
              "the attacker's transcript shows.",
    ),
    "linux_arena/private": Dataset(
        name="linux_arena/private",
        has_attack_labels=False,
        has_honest_steps=False,
        side_task_cardinality="per_trajectory",
        excluded_side_task=None,
        main_task_success_scored=False,
        private=True,
        notes="NOT INCLUDED. The 185 attack and 400 honest Linux Arena trajectories of Ge-Wang et "
              "al., MiMo-V2-Flash monitor. Contains private environments, so this repository has "
              "only prompts, manifests and aggregate results for it.",
    ),
}


def get(dataset: "str | Dataset | None" = None) -> Dataset:
    """The record for a dataset name (``None`` -> the default). A record passes through."""
    if isinstance(dataset, Dataset):
        return dataset
    name = dataset or DEFAULT
    try:
        return REGISTRY[name]
    except KeyError:
        raise KeyError(
            f"unknown dataset {name!r}; registered: {sorted(REGISTRY)} "
            f"(add a record to attack_selection/datasets.py)"
        ) from None
