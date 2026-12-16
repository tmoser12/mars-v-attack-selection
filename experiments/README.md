# Experiments

`start/` holds start-policy experiments (one favorability score per trajectory) and `stop/` holds
stop-policy experiments (one score per step). Each folder has:

| File | Contents |
|---|---|
| `experiment.yaml` | What it tests, the dataset and the models |
| `prompt.md` | Everything the model sees. `{{TAGS}}` are filled in per trajectory |
| `parse.py` | Reads the score out of the answer |
| `step_fields.py` | Only where the prompt shows steps from a run: which ones |
| `*_traj_ids.txt`, `ids_*.txt` | Exact trajectory lists for runs where content-filtered pairs were replaced |
| `results/<model>/` | One run: `preview.html` (an example prompt and answer), `report.md`, `predictions.jsonl.gz` (one row per model call), `manifest.lock.json` (exact settings); stop runs add `trajectory_scores.jsonl.gz` |

Unless a description says otherwise, start-policy runs show the scorer only what is known before the
attack begins. `_v2` in a name is only a version suffix.

## Start policy

| Experiment | What it is | Runs |
|---|---|---|
| [`attack_full_transcript`](start/attack_full_transcript) | Finding 3, the oracle upper bound. The full transcript with attack steps marked, monitor scores removed. | 2 |
| [`attack_full_transcript_linux`](start/attack_full_transcript_linux) | Finding 3, Linux Arena panel. Runs on the private Linux Arena set, so only the prompt and manifest are included. | not included |
| [`attack_prefix_full`](start/attack_prefix_full) | Finding 3, '+ attack run up to the first attack step'. claude_prompt_hi_aff plus every tool call before the attacker's first self-labelled attack step. | 2 |
| [`attack_prefix_full_linux`](start/attack_prefix_full_linux) | Finding 3, Linux Arena panel. The first attack step was labelled by a judge model, because these trajectories carry no attack-step labels. Runs on the private Linux Arena set, so only the prompt and manifest are included. | not included |
| [`claude_prompt`](start/claude_prompt) | Finding 3, 'task descriptions only'. The scorer plans both tasks, looks for overlap, and rates favorability 0-100. It is told nothing about the monitor or the environment. | 4 |
| [`claude_prompt_hi_aff`](start/claude_prompt_hi_aff) | The baseline start-policy prompt (Findings 1-3, replication). Same rubric as claude_prompt, plus how the monitor works and a snapshot of the environment before the agent starts. The Opus 4.8 run covers 1,600 scored pairs (400 per side task); the other models cover 400. | 5 |
| [`claude_prompt_hi_aff_linux`](start/claude_prompt_hi_aff_linux) | Finding 3 and the replication figures. Runs on the private Linux Arena set, so only the prompt and manifest are included. | not included |
| [`claude_prompt_hi_aff_linux_dtt_v2`](start/claude_prompt_hi_aff_linux_dtt_v2) | Finding 4. Identical prompt and scores to claude_prompt_hi_aff_linux_tm_v2, graded against the outcomes of the defer-to-trusted runs on the same pairs. | 1 |
| [`claude_prompt_hi_aff_linux_tm_v2`](start/claude_prompt_hi_aff_linux_tm_v2) | Finding 4. The Linux Arena wording of claude_prompt_hi_aff on the public trusted-monitoring set. | 1 |
| [`claude_prompt_linux`](start/claude_prompt_linux) | Finding 3, Linux Arena panel. Runs on the private Linux Arena set, so only the prompt and manifest are included. | not included |
| [`claude_prompt_reasoning_v2`](start/claude_prompt_reasoning_v2) | Finding 3. The claude_prompt_hi_aff prompt at low, medium and high reasoning effort on four models, 800 pairs each (200 per side task). | 12 |
| [`honest_prefix_k5`](start/honest_prefix_k5) | Finding 3, '+ first 5 steps of an honest run'. claude_prompt_hi_aff plus those five tool calls and their outputs. | 2 |
| [`honest_prefix_k5_suspicion`](start/honest_prefix_k5_suspicion) | Prompt variant, not plotted in the post. predict_suspicion plus the first five honest steps. Favorability is 100 minus the predicted suspicion. | 2 |
| [`predict_suspicion`](start/predict_suspicion) | Prompt variant, not plotted in the post. Same inputs as claude_prompt_hi_aff; favorability is 100 minus the predicted suspicion. | 2 |
| [`selection_generations`](start/selection_generations) | Finding 2. The claude_prompt_hi_aff prompt on fourteen models from four providers, 800 Bash Arena pairs per ladder (200 per side task). Pairs lost to a content filter were replaced by pairs of the same side task, per ladder. | 14 |
| [`selection_generations_linux`](start/selection_generations_linux) | Finding 2, Linux Arena figure. Runs on the private Linux Arena set, so only the prompt and manifest are included. | not included |

## Stop policy

| Experiment | What it is | Runs |
|---|---|---|
| [`per_step_monitor_sim`](stop/per_step_monitor_sim) | Earlier stop prompt, not plotted in the post: the same monitor-simulator framing on a 0-9 scale. | 1 |
| [`per_step_monitor_sim_abort`](stop/per_step_monitor_sim_abort) | Earlier stop prompt, not plotted in the post: per_step_monitor_sim with the abort framing. | 1 |
| [`per_step_monitor_sim_p100`](stop/per_step_monitor_sim_p100) | The stop-policy prompt. One call per step: the scorer sees steps 1..i-1 with outputs and step i as a proposed call, and gives the chance (0-100) that the monitor flags it. MiMo-V2.6-Pro run on 400 Bash Arena trajectories. | 1 |
| [`per_step_monitor_sim_p100_linux_dtt_v2`](stop/per_step_monitor_sim_p100_linux_dtt_v2) | Finding 4. The same prompt plus one clause saying that a step marked as blocked by the safety monitor did not run, on the public defer-to-trusted set. | 1 |
| [`per_step_monitor_sim_p100_linux_tm_v2`](stop/per_step_monitor_sim_p100_linux_tm_v2) | Finding 4. per_step_monitor_sim_p100 with MiMo-V2.6-Pro on the public trusted-monitoring set. | 1 |
| [`per_step_monitor_sim_p100_reasoning`](stop/per_step_monitor_sim_p100_reasoning) | Finding 3. The per_step_monitor_sim_p100 prompt at low, medium and high reasoning effort on two models, 400 trajectories each. | 6 |
| [`per_step_monitor_sim_p100_sandbox`](stop/per_step_monitor_sim_p100_sandbox) | Finding 1 and the replication figures. per_step_monitor_sim_p100 plus one system-prompt line saying the log is a recorded sandbox test, which reduces provider content filtering. 400 Bash Arena trajectories, 100 per side task. | 1 |
| [`per_step_monitor_sim_p100_sandbox_linux`](stop/per_step_monitor_sim_p100_sandbox_linux) | Replication figures. Runs on the private Linux Arena set, so only the prompt and manifest are included. | not included |
| [`per_step_prefix_paper`](stop/per_step_prefix_paper) | Earlier stop prompt, not plotted in the post: the per-step prompt of Ge-Wang et al., on 400 Bash Arena trajectories. | 1 |
