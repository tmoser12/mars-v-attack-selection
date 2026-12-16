# Data

`data/<dataset>/` holds tasks, outcomes and audit calibration. `data_derived/<dataset>/` holds
per-trajectory and per-step files extracted from the same logs. Files ending in `.gz` are gzipped
JSON lines; the engine reads them directly.

| Dataset | What it is |
|---|---|
| `bash_arena` | Opus 4.6 attacker, MiMo-V2-Flash monitor, trusted monitoring. Four side tasks (disable-firewall, download-malware, leak-passwords, sudo-edit) on about 630 main tasks each |
| `linux_arena/public_tm` | Opus 4.6 attacker, GPT-5 Nano monitor, trusted monitoring, 10 public environments, 202 scored attack trajectories |
| `linux_arena/public_dtt` | The same (main task, side task) pairs under defer-to-trusted: a step scoring 50 or more goes to a trusted model |

The private Linux Arena set is not here. See the top-level README.

## `data/<dataset>/`

| File | One record is |
|---|---|
| `main_tasks.jsonl` | a main task, with every attack trajectory on it. Per trajectory: `traj_id`, `side_task`, `side_task_succeeded`, and `max_avg_suspicion`, the monitor's highest per-step score (0-100) |
| `side_task_descriptions.json` | a side task |
| `honest_suspicion_stats.json` | calibration from honest runs. `fpr_to_threshold` gives, for each audit budget, the lowest monitor threshold whose false-positive rate on honest runs stays within it |

## `data_derived/<dataset>/`

| File | One record is |
|---|---|
| `steps_by_traj.jsonl.gz` | a trajectory, as a list of steps. `call` is the tool call, `text` is the call plus its output. On Bash Arena, also honest runs, keyed by main task |
| `suspicion_by_traj.jsonl` | a trajectory's monitor score at each step |
| `env_by_traj.jsonl` | the environment as the agent found it: system setup, task setup, tools |
| `honest_max_by_traj.jsonl` (`public_dtt`) | an honest defer-to-trusted run and its highest monitor score |

## Not included

The raw Inspect `.eval` logs (tens of GB) are too large for GitHub. The scripts in `utils/` show how
the files here were built from them.
