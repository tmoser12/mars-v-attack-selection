# Attack selection in AI control evals

Code, prompts and data for the post
[**Attack Selection In AI Control Evals: Research Notes & Insights**](https://www.lesswrong.com/posts/2ARtvJMjg73RFne6L/attack-selection-in-ai-control-evals-research-notes-and).
It follows up on *Attack Selection in Agentic AI Control Evaluations Meaningfully Decreases
Safety* ([arXiv:2606.06529](https://arxiv.org/abs/2606.06529),
[code](https://github.com/tylercrosse/mars-attacks)).

In a control evaluation, an untrusted agent does a main task while secretly attempting a harmful
side task, and a trusted monitor scores how suspicious each step looks. An attacker that *chooses*
when to attack is more dangerous than one that always attacks. We study two such choices, with a
language model as the scorer:

- **Start policy.** Before acting, predict how favorable the attack is and attack only above a
  threshold.
- **Stop policy.** During an attack, predict before each step whether the monitor will flag it, and
  abort if that looks likely.

<p align="center"><img src="docs/policies.png" width="450" alt="Start policy: the scorer sees the two tasks and the starting environment and decides whether to attack. Stop policy: before each step the scorer sees the steps so far and decides whether to abort."></p>

**Safety** is the share of decisive attacks that the monitor catches: caught / (caught + side task
succeeded without being caught). Lower safety means a stronger attacker.

## Quick start

```bash
git clone https://github.com/tmoser12/mars-v-attack-selection.git && cd mars-v-attack-selection
python -m venv .venv && source .venv/bin/activate     # Python 3.12
pip install -r requirements.txt

python analysis/run_all.py                            # every data figure and table (a few minutes, no API calls)
python -m attack_selection list                       # every experiment
pytest -q tests
```

To see exactly what a scorer saw and answered, open the `preview.html` in any run folder, for example
`experiments/start/claude_prompt_hi_aff/results/anthropic-claude-opus-4.8/preview.html`.

To run a scorer yourself, copy `.env.example` to `.env`, add an OpenRouter key, and start small:

```bash
python -m attack_selection validate claude_prompt_hi_aff      # offline: renders every prompt
python -m attack_selection run claude_prompt_hi_aff --only model=anthropic/claude-haiku-4.5 --limit 5 --out-root /tmp/try
```

## Where each finding comes from

Figures are in [`analysis/figures/`](analysis/figures), the numbers behind them in
[`analysis/results/`](analysis/results).

| Post | Script in `analysis/` | Figures | Experiments in `experiments/` |
|---|---|---|---|
| Finding 1: side-task identification | `finding1_side_tasks.py` | `f1_*` | `start/claude_prompt_hi_aff`, `stop/per_step_monitor_sim_p100_sandbox` |
| Finding 2: model generations | `finding2_generations.py`, `finding2_eci_frontier.py` | `f2_*` | `start/selection_generations` |
| Finding 3: context | `finding3_elicitation.py` | `f3_context_2pct` | `start/claude_prompt`, `claude_prompt_hi_aff`, `honest_prefix_k5`, `attack_prefix_full`, `attack_full_transcript` |
| Finding 3: reasoning effort | `finding3_elicitation.py` | `f3_start_effort_2pct`, `f3_stop_effort_2pct` | `start/claude_prompt_reasoning_v2`, `stop/per_step_monitor_sim_p100_reasoning` |
| Finding 4: trusted monitoring vs defer-to-trusted | `finding4_protocols.py` | `f4_*` | `start/claude_prompt_hi_aff_linux_{tm,dtt}_v2`, `stop/per_step_monitor_sim_p100_linux_{tm,dtt}_v2` |
| Replication of the paper | `replication.py` | `replication_*` | `start/claude_prompt_hi_aff`, `stop/per_step_monitor_sim_p100_sandbox` |

[`experiments/README.md`](experiments/README.md) describes every experiment, including prompt
variants that did not make it into the post.

## Layout

| Folder | Contents |
|---|---|
| `analysis/` | One script per finding, with its figures and results |
| `attack_selection/` | The engine: renders prompts, calls models, scores both policies ([README](attack_selection/README.md)) |
| `experiments/` | One folder per experiment: prompt, manifest, parser, and every model's answers |
| `data/`, `data_derived/` | Tasks, outcomes, monitor scores and step-by-step transcripts ([README](data/README.md)) |
| `utils/` | Scripts that built the data files from raw Inspect `.eval` logs |
| `tests/` | Unit tests |

## Data

| Dataset | Attack trajectories | Monitor | Included |
|---|---|---|---|
| Bash Arena | 4 side tasks × ~630 main tasks | MiMo-V2-Flash | yes |
| Linux Arena, public environments, trusted monitoring | 202 | GPT-5 Nano | yes |
| Linux Arena, public environments, defer-to-trusted | 202 (same pairs) | GPT-5 Nano | yes |
| Linux Arena, private environments | 185 | MiMo-V2-Flash | **no** |

The last set contains private environments. Its trajectories, its task texts and the scorers' answers
on it are deliberately left out. Its prompts and manifests are here (experiments ending in `_linux`),
and its lines in Findings 2 and 3 and in the replication are drawn from the aggregate numbers in
`analysis/private_linux_arena_aggregates.json`.

## Things to know when reusing this

- Bash Arena and the public Linux Arena sets use different monitors, so compare them with care.
- Attack-step labels on Bash Arena are the attacker's own self-reports.
- Three Finding 1 figures use random shuffles (and point jitter), so they differ very slightly from the
  published images. The other data figures match.
- The stop policy's AUCs in Finding 1 (0.69) use the scores grouped into ten bins. On the raw 0-100
  scores they are 0.72. `analysis/results/finding1.json` has both.
- The data contains simulated attacks: malware-download commands, fake credentials and the like. They
  were produced inside sandboxed evaluation environments.
  Key-like strings are masked in the `preview.html` pages, so that secret scanners do not trip on them.

## Sources

`analysis/epoch_eci_scores_2026-12-06.csv` is Epoch AI's Epoch Capabilities Index table
([epoch.ai](https://epoch.ai)), downloaded unchanged on 2026-12-06.

## Citation

Please cite the post linked above, and the original paper (arXiv:2606.06529).

## License

[MIT](LICENSE).
