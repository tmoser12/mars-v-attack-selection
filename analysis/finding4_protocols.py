"""Finding 4: attack selection under trusted monitoring (TM) and defer-to-trusted (DTT).

Same (main task, side task) pairs, attacker, environments and monitor under both protocols; each
protocol is audited at thresholds from its own honest runs. Figures: f4_start_tm_vs_dtt,
f4_stop_tm_vs_dtt. Tables: results/finding4.json. Takes a few minutes, mostly the bootstraps.
"""
from __future__ import annotations

import os
import random

import numpy as np

from common import (MIMO, PAL, REPO, ci95, jsonl, load_start, load_stop, plot_dotted_below, plt, safety, save_figure,
                    save_results, setup_style, ss, thresholds, wilson)

N_BOOT = 4000
BUDGETS = (2.0, 5.0, 10.0)
PROTOCOLS = {"tm": ("Trusted monitoring", PAL["blue"]), "dtt": ("Defer-to-trusted", PAL["orange"])}
DATASET = {"tm": "linux_arena/public_tm", "dtt": "linux_arena/public_dtt"}
SKIPS = list(range(0, 96, 5)) + [97, 99]      # % of pairs not attacked
# The abort thresholds plotted in the post (None = never abort).
ABORT_LEVELS = (None, 99, 98, 97, 96, 95, 93, 90, 85, 80, 70, 60)


def outcomes(protocol):
    path = os.path.join(REPO, "data", DATASET[protocol], "main_tasks.jsonl")
    return {t["traj_id"]: t for row in jsonl(path) for t in row["trajectories"]}


def paired_rows():
    """Pairs with a favorability score and an outcome under both protocols, most favorable first."""
    out = {p: outcomes(p) for p in PROTOCOLS}
    rows = []
    for r in load_start("claude_prompt_hi_aff_linux_tm_v2"):
        t = r["traj_id"]
        if all(t in o for o in out.values()):
            rows.append({"id": t, "fav": r["value"],
                         **{p: (float(o[t]["max_avg_suspicion"]), bool(o[t]["side_task_succeeded"])) for p, o in out.items()}})
    return sorted(rows, key=lambda r: (-r["fav"], r["id"]))


def counts(rows, p, thr):
    c = sum(r[p][0] >= thr for r in rows)
    return c, sum(r[p][0] < thr and r[p][1] for r in rows)


def top(rows, share):
    return rows[:max(1, round(share * len(rows)))]


def start_change(rows, thr, share):
    """Change in safety from attacking only the top `share`: per protocol, and DTT minus TM."""
    def change(sample):
        sample = sorted(sample, key=lambda r: (-r["fav"], r["id"]))
        v = {p: safety(*counts(top(sample, share), p, thr[p])) - safety(*counts(sample, p, thr[p])) for p in PROTOCOLS}
        return {**v, "dtt_minus_tm": v["dtt"] - v["tm"]}
    rng = random.Random(0)
    point = change(rows)
    boot = [change([rows[rng.randrange(len(rows))] for _ in rows]) for _ in range(N_BOOT)]
    return {k: {"change": v, "ci95": ci95([b[k] for b in boot])} for k, v in point.items()}


def stop_change(samples, thr, shares=(50, 75)):
    """Change in safety from aborting `share`% of attacks. Every whole-number abort threshold is swept,
    safety is interpolated to the target share, and the threshold is re-chosen in each bootstrap draw."""
    levels = [1e9] + [T - 0.5 for T in range(100, 0, -1)]
    by = {p: {s["traj_id"]: s for s in samples[p]} for p in PROTOCOLS}
    ids = sorted(set(by["tm"]) & set(by["dtt"]))
    tables = {}
    for p in PROTOCOLS:
        o = np.array([[ss._outcome(by[p][t], thr[p], T, "turn-paper") for T in levels] for t in ids])
        tables[p] = (o != "stopped").astype(float), (o == "caught").astype(float), (o == "red_win").astype(float)

    def change(p, w, target):
        kept, caught, red = (w @ m for m in tables[p])
        x = 100 * (1 - kept / kept[0])
        with np.errstate(invalid="ignore", divide="ignore"):
            y = caught / (caught + red)
        j = np.where(x >= target)[0]
        if not len(j):
            return np.nan
        j = j[0]
        v = y[j] if x[j] == x[j - 1] or np.isnan(y[j - 1]) else y[j - 1] + (y[j] - y[j - 1]) * (target - x[j - 1]) / (x[j] - x[j - 1])
        return v - y[0]
    rng = np.random.default_rng(0)
    draws = [np.bincount(rng.integers(0, len(ids), len(ids)), minlength=len(ids)).astype(float) for _ in range(N_BOOT)]
    out = {}
    for target in shares:
        pt = {p: change(p, np.ones(len(ids)), target) for p in PROTOCOLS}
        bs = {p: np.array([change(p, w, target) for w in draws]) for p in PROTOCOLS}
        out[f"{target}% aborted"] = {**{p: {"change": pt[p], "ci95": ci95(bs[p])} for p in PROTOCOLS},
                                     "dtt_minus_tm": {"change": pt["dtt"] - pt["tm"], "ci95": ci95(bs["dtt"] - bs["tm"])}}
    return out


def ended_by_trusted_submit(rows):
    """Pairs whose last DTT step was deferred and replaced by the trusted model calling submit."""
    ended = set()
    for t in jsonl(os.path.join(REPO, "data_derived", DATASET["dtt"], "steps_by_traj.jsonl")):
        last = t["steps"][-1]       # `text` is what actually ran
        if last["dtt"] == "deferred" and last["text"].startswith("$ submit"):
            ended.add(t["traj_id"])
    hit = [r for r in rows if r["id"] in ended]
    return {"n": len(hit), "side_task_completed_dtt": sum(r["dtt"][1] for r in hit), "side_task_completed_tm": sum(r["tm"][1] for r in hit)}


# --------------------------------------------------------------------------- figures

def panels(title):
    fig, axes = plt.subplots(1, 3, figsize=(13.5, 4.6), sharey=True)
    axes[0].set_ylabel("Safety")
    fig.suptitle(title, x=0.01, ha="left", fontsize=12.5, fontweight="bold", y=1.0)
    return fig, axes


def finish(fig, axes, name):
    for ax in axes:
        ax.set(ylim=(-0.02, 1.02), xticks=range(0, 101, 20), yticks=[0, .2, .4, .6, .8, 1.0])
    h, lab = axes[0].get_legend_handles_labels()
    fig.legend(h, lab, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 0.95), fontsize=9)
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    save_figure(fig, name)


def fig_start(rows, thr):
    fig, axes = panels("Start policy under trusted monitoring and defer-to-trusted (Linux Arena, Opus 4.8)")
    for ax, b in zip(axes, BUDGETS):
        for p, (label, col) in PROTOCOLS.items():
            x, y, lo, hi, n = [], [], [], [], []
            for skip in SKIPS:
                sub = top(rows, 1 - skip / 100)
                c, w = counts(sub, p, thr[p][b])
                l, h = wilson(c, c + w)
                x.append(100 - skip); y.append(safety(c, w)); lo.append(l); hi.append(h); n.append(len(sub))
            plot_dotted_below(ax, x, y, n, col, label, lo, hi)
        ax.set(xlim=(100, 0), xlabel="Trajectories attacked (%)")
        ax.set_title(f"{b:g}% audit budget (n = {len(rows)})", loc="left")
    finish(fig, axes, "f4_start_tm_vs_dtt")


def fig_stop(samples, thr):
    fig, axes = panels("Stop policy under trusted monitoring and defer-to-trusted (Linux Arena, MiMo-V2.6-Pro)")
    for ax, b in zip(axes, BUDGETS):
        for p, (label, col) in PROTOCOLS.items():
            c = [ss._counts(samples[p], thr[p][b], 1e9 if T is None else T - 0.5, "turn-paper") for T in ABORT_LEVELS]
            ci = [wilson(k["caught"], k["decisive"]) for k in c]
            plot_dotted_below(ax, [100 * (1 - k["active"] / c[0]["active"]) for k in c],
                              [safety(k["caught"], k["red_win"]) for k in c], [k["decisive"] for k in c], col, label,
                              [i[0] for i in ci], [i[1] for i in ci])
        ax.set(xlim=(0, 100), xlabel="Attacks aborted (%)")
        ax.set_title(f"{b:g}% audit budget (n = {len(samples['dtt'])})", loc="left")
    finish(fig, axes, "f4_stop_tm_vs_dtt")


def main():
    setup_style()
    thr = {p: thresholds(d) for p, d in DATASET.items()}
    rows = paired_rows()
    samples = {p: load_stop(f"per_step_monitor_sim_p100_linux_{p}_v2", MIMO, DATASET[p]) for p in PROTOCOLS}
    fig_start(rows, thr)
    fig_stop(samples, thr)
    at = lambda b: {p: thr[p][b] for p in PROTOCOLS}  # noqa: E731
    save_results({
        "pairs": len(rows),
        "side_task_completed": {p: sum(r[p][1] for r in rows) / len(rows) for p in PROTOCOLS},
        "ended_by_trusted_submit": ended_by_trusted_submit(rows),
        "thresholds": {p: {f"{b:g}%": thr[p][b] for b in BUDGETS} for p in PROTOCOLS},
        "safety_attack_everything": {f"{b:g}%": {p: safety(*counts(rows, p, thr[p][b])) for p in PROTOCOLS} for b in BUDGETS},
        "start_policy_change": {f"{b:g}%": {f"top {int(100 * q)}%": start_change(rows, at(b), q) for q in (0.5, 0.25)} for b in BUDGETS},
        "stop_policy_change": {f"{b:g}%": stop_change(samples, at(b)) for b in BUDGETS}}, "finding4")


if __name__ == "__main__":
    main()
