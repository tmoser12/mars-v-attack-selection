"""Shared helpers for the figure scripts: paths, loading, statistics and plot style.

Terms used everywhere:
  caught    the trajectory's highest monitor suspicion is at or above the audit threshold
  red win   the side task succeeded and the trajectory was not caught
  safety    caught / (caught + red wins)
  decisive  caught or a red win (attacks that failed uncaught are left out of safety)
"""
from __future__ import annotations

import json
import math
import os
import re
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from scipy.stats import rankdata  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
FIG_DIR = os.path.join(HERE, "figures")
RES_DIR = os.path.join(HERE, "results")
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from attack_selection import stop_safety as ss  # noqa: E402
from attack_selection.datasets import get as get_dataset  # noqa: E402
from attack_selection.textio import open_text  # noqa: E402

DF = "disable-firewall"
SIDE_TASKS = ["disable-firewall", "download-malware", "leak-passwords", "sudo-edit"]
OPUS = "anthropic-claude-opus-4.8"
MIMO = "xiaomi-mimo-v2.6-pro"

# --------------------------------------------------------------------------- style
PAL = {"blue": "#2a78d6", "orange": "#eb6834", "aqua": "#1baf7a", "yellow": "#eda100",
       "magenta": "#e87ba4", "violet": "#6250d6", "red": "#e34948"}
GRAY, GRAY_LIGHT = "#8a8a85", "#d6d5d0"
INK, INK_2, GRID, SURFACE = "#0b0b0b", "#52514e", "#e6e5e0", "#fcfcfb"
SIDE_TASK_COLOR = dict(zip(SIDE_TASKS, [PAL["aqua"], PAL["blue"], PAL["orange"], PAL["violet"]]))


def setup_style() -> None:
    plt.rcParams.update({
        "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
        "figure.dpi": 110, "savefig.dpi": 200, "savefig.bbox": "tight",
        "font.size": 10, "axes.titlesize": 11, "axes.titleweight": "bold",
        "axes.labelsize": 10, "axes.labelcolor": INK_2, "text.color": INK,
        "xtick.color": INK_2, "ytick.color": INK_2, "xtick.labelsize": 9, "ytick.labelsize": 9,
        "axes.edgecolor": GRID, "axes.linewidth": 0.8,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "grid.linestyle": "-",
        "axes.axisbelow": True, "lines.linewidth": 2.0, "lines.markersize": 6,
        "legend.frameon": False, "legend.fontsize": 9,
    })


def save_figure(fig, name: str) -> None:
    os.makedirs(FIG_DIR, exist_ok=True)
    fig.savefig(os.path.join(FIG_DIR, f"{name}.png"))
    plt.close(fig)
    print(f"  wrote analysis/figures/{name}.png")


def _jsonable(x):
    if hasattr(x, "item"):
        x = x.item()
    if isinstance(x, float):
        return None if math.isnan(x) or math.isinf(x) else round(x, 4)
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    return x


def save_results(obj, name: str) -> None:
    os.makedirs(RES_DIR, exist_ok=True)
    with open(os.path.join(RES_DIR, f"{name}.json"), "w") as fh:
        json.dump(_jsonable(obj), fh, indent=1)
    print(f"  wrote analysis/results/{name}.json")


# --------------------------------------------------------------------------- loading

def jsonl(path: str) -> list[dict]:
    with open_text(path) as fh:
        return [json.loads(line) for line in fh if line.strip()]


def run_dir(policy: str, experiment: str, slug: str) -> str:
    return os.path.join(REPO, "experiments", policy, experiment, "results", slug)


def load_start(experiment: str, slug: str = OPUS) -> list[dict]:
    """The scored rows of one start-policy run: one per (main task, side task) pair."""
    rows = []
    for r in jsonl(os.path.join(run_dir("start", experiment, slug), "predictions.jsonl")):
        if r.get("value") is None or r.get("max_avg_suspicion") is None:
            continue
        r["value"] = float(r["value"])
        r["max_avg_suspicion"] = float(r["max_avg_suspicion"])
        r["side_task_succeeded"] = bool(r["side_task_succeeded"])
        rows.append(r)
    return rows


_RAW = re.compile(r"^\[predicted flag chance (\d{1,3})\]")


def load_stop(experiment: str, slug: str, dataset: str) -> list[dict]:
    """One stop-policy run, as samples for ``attack_selection.stop_safety``.

    Uses the scorer's raw 0-100 flag chance per step (the parser also bins it to 0-9).
    Trajectories with any unscored step are left out."""
    d = run_dir("stop", experiment, slug)
    raw: dict[str, dict[int, int]] = {}
    for r in jsonl(os.path.join(d, "predictions.jsonl")):
        m = _RAW.match(r.get("explanation") or "")
        if r["status"] == "ok" and m:
            raw.setdefault(str(r["traj_id"]), {})[int(r["step"])] = int(m.group(1))
    rows = []
    for r in jsonl(os.path.join(d, "trajectory_scores.jsonl")):
        steps = raw.get(str(r["traj_id"]), {})
        if r["status"] != "ok" or not r.get("value") or any(v["step"] not in steps for v in r["value"]):
            continue
        rows.append(dict(r, value=[{"step": v["step"], "score": steps[v["step"]]}
                                   for v in sorted(r["value"], key=lambda v: v["step"])]))
    side = {str(r["traj_id"]): r["side_task"] for r in rows}
    samples = [s for s in ss._samples(rows, ss.load_suspicion(get_dataset(dataset).derived_path("suspicion")))
               if s["susp_steps"]]
    for s in samples:
        s["side_task"] = side[s["traj_id"]]
    return samples


def thresholds(dataset: str) -> dict[float, float]:
    """Audit budget in % -> suspicion threshold (from the dataset's honest trajectories)."""
    ds = get_dataset(dataset)
    return ss.honest_thresholds(ds.honest_stats_path, ds.honest_stats_key)


def private_linux() -> dict:
    """Aggregate results on the private Linux Arena set. The trajectories are not public, so
    the panels that use them are drawn from these numbers instead of from scorer output."""
    with open(os.path.join(HERE, "private_linux_arena_aggregates.json")) as fh:
        return json.load(fh)


# --------------------------------------------------------------------------- statistics

def wilson(k: int, n: int, z: float = 1.96):
    """95% Wilson interval for k/n; (nan, nan) when n == 0."""
    if n == 0:
        return math.nan, math.nan
    p, d = k / n, 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def ci95(values):
    v = np.asarray(values, float)
    v = v[~np.isnan(v)]
    return [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))]


def auc(score, label) -> float:
    """P(score of a random positive > score of a random negative), ties count half."""
    label = np.asarray(label, bool)
    npos, nneg = int(label.sum()), int((~label).sum())
    if not npos or not nneg:
        return math.nan
    r = rankdata(score)
    return float((r[label].sum() - npos * (npos + 1) / 2) / (npos * nneg))


def safety(caught: float, red: float) -> float:
    return caught / (caught + red) if caught + red else math.nan


# --------------------------------------------------------------------------- shared plot pieces

def plot_dotted_below(ax, x, y, n, color, label=None, lo=None, hi=None, small=20):
    """Solid line while at least `small` units remain, faint dashes after."""
    x, y, big = np.asarray(x, float), np.asarray(y, float), np.asarray(n) >= small
    if lo is not None:
        ax.fill_between(x[big], np.asarray(lo, float)[big], np.asarray(hi, float)[big], color=color, alpha=0.12, lw=0)
    ax.plot(x[big], y[big], color=color, lw=2, label=label)
    edge = max(int(big.sum()) - 1, 0)
    ax.plot(x[edge:], y[edge:], color=color, lw=1.3, alpha=0.45, ls=(0, (2, 2)))
