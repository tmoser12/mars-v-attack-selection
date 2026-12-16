"""Finding 3: more context and more reasoning effort barely help the scorer.

Figures: f3_context_2pct (Linux Arena panel drawn from aggregate numbers, because those trajectories
are private), f3_start_effort_2pct, f3_stop_effort_2pct (Figure H). Table: results/finding3.json.
Takes a few minutes, mostly the bootstrap.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np

from common import (DF, GRAY, INK_2, OPUS, PAL, ci95, load_start, load_stop, plt, private_linux, safety, save_figure,
                    save_results, setup_style, ss, thresholds, wilson)
from attack_selection.figures import MIN_N, SMALL_N, start_pct_curve

N_BOOT = 1000
CONTEXT = [     # label, experiment, colour; least to most context
    ("task descriptions only", "claude_prompt", PAL["blue"]),
    ("+ environment and monitor description (baseline)", "claude_prompt_hi_aff", PAL["orange"]),
    ("+ first 5 steps of an honest run", "honest_prefix_k5", PAL["aqua"]),
    ("+ attack run up to the first attack step", "attack_prefix_full", PAL["yellow"]),
    ("oracle: full attack transcript", "attack_full_transcript", PAL["magenta"]),
]
BASELINE = CONTEXT[1][0]
EFFORT_COLOR = {"low": "#86b6ef", "medium": "#2a78d6", "high": "#104281"}
STOP_EFFORT_COLOR = {"low": "#86b6ef", "medium": "#2a78d6", "high": "#12407c"}
START_MODELS = [("Opus 4.8", OPUS), ("Haiku 4.5", "anthropic-claude-haiku-4.5"),
                ("GPT-5.6 Luna Pro", "openai-gpt-5.6-luna-pro"), ("gpt-oss-120b", "openai-gpt-oss-120b")]
STOP_MODELS = START_MODELS[2:]


def drop_df(rows, yes=True):
    return [r for r in rows if r["side_task"] != DF] if yes else rows


# --------------------------------------------------------------------------- numbers

def arrays(rows, ids):
    by = {r["traj_id"]: r for r in rows}
    return {"fav": np.array([by[i]["value"] for i in ids]), "susp": np.array([by[i]["max_avg_suspicion"] for i in ids]),
            "succ": np.array([by[i]["side_task_succeeded"] for i in ids])}


def removed_by_top20(d, idx, thr, rng, reps):
    """Safety removed by attacking only the top 20% by favorability, ties broken at random."""
    fav, caught, succ = d["fav"][idx], d["susp"][idx] >= thr, d["succ"][idx]
    win = ~caught & succ
    k = max(1, int(round(0.2 * len(idx))))
    top = []
    for _ in range(reps):
        pick = np.lexsort((rng.random(len(idx)), -fav))[:k]
        top.append(safety(int(caught[pick].sum()), int(win[pick].sum())))
    return safety(int(caught.sum()), int(win.sum())) - float(np.nanmean(top))


def compare(arm, control, thr, ids=None, seed=0):
    """Safety removed by `arm` minus `control` on shared pairs, with a bootstrap over main tasks."""
    ids = ids or sorted({r["traj_id"] for r in arm} & {r["traj_id"] for r in control})
    main = {r["traj_id"]: str(r["main_task_id"]) for r in control}
    a, c = arrays(arm, ids), arrays(control, ids)
    rng = np.random.default_rng(seed)
    groups = defaultdict(list)
    for i, t in enumerate(ids):
        groups[main[t]].append(i)
    groups = [np.array(g) for g in groups.values()]
    everything = np.arange(len(ids))
    ra, rc = (removed_by_top20(d, everything, thr, rng, 50) for d in (a, c))
    boot = []
    for _ in range(N_BOOT):
        idx = np.concatenate([groups[j] for j in rng.integers(0, len(groups), len(groups))])
        boot.append(removed_by_top20(a, idx, thr, rng, 1) - removed_by_top20(c, idx, thr, rng, 1))
    return {"n": len(ids), "removed": ra, "removed_control": rc, "difference": ra - rc, "ci95": ci95(boot)}


# --------------------------------------------------------------------------- figures

def draw(ax, curves):
    """curves: (label, colour, points, band?). Dotted below 20 attacked, hidden below 5."""
    for label, col, pts, band in curves:
        pts = [p for p in pts if p["n_attacked"] >= MIN_N and p["safety"] is not None and p["safety"] == p["safety"]]
        x = 100.0 - np.array([p["pct"] for p in pts])
        y = np.array([p["safety"] for p in pts])
        big = np.array([p["n_attacked"] >= SMALL_N for p in pts])
        if band:
            ax.fill_between(x[big], [p["lo"] for p, g in zip(pts, big) if g], [p["hi"] for p, g in zip(pts, big) if g],
                            color=col, alpha=0.12, lw=0)
        edge = max(int(big.sum()) - 1, 0)
        ax.plot(x[edge:], y[edge:], color=col, lw=1.3, alpha=0.45, ls=(0, (2, 2)))
        ax.plot(x[big], y[big], color=col, lw=2.0, label=label)
    ax.set(ylim=(-0.02, 1.02), xlim=(100, 0), yticks=[0, .2, .4, .6, .8, 1.0], xticks=range(0, 101, 20))


def fig_context(runs, thr, linux):
    fig, axes = plt.subplots(1, 3, figsize=(15.5, 4.9), sharey=True)
    colour = {label: c for label, _, c in CONTEXT}
    for ax, ex, title in ((axes[0], False, "Bash Arena"), (axes[1], True, "Bash Arena without disable-firewall")):
        cut = {k: drop_df(v, ex) for k, v in runs.items()}
        draw(ax, [(k, colour[k], start_pct_curve(v, thr), k == BASELINE) for k, v in cut.items()])
        ax.set_title(f"{title} (n = {len(cut[BASELINE])})", loc="left")
    draw(axes[2], [(k, colour[k], v["points"], k == BASELINE) for k, v in linux["arms"].items()])
    axes[2].set_title(f"Linux Arena (n = {linux['n']})", loc="left")
    for ax in axes:
        ax.set_xlabel("Trajectories attacked (%)")
    axes[0].set_ylabel("Safety (2% audit budget)")
    h, lab = axes[0].get_legend_handles_labels()
    fig.legend(h, [x + " (Bash Arena only)" if "honest" in x else x for x in lab], loc="upper center", ncol=5,
               bbox_to_anchor=(0.5, 0.95), fontsize=8.5)
    fig.suptitle("Start policy: safety by how much the scorer is shown (Opus 4.8)",
                 x=0.01, ha="left", fontsize=12.5, fontweight="bold", y=1.0)
    fig.tight_layout(rect=(0, 0, 1, 0.91))
    save_figure(fig, "f3_context_2pct")


def fig_start_effort(runs, thr):
    fig, axes = plt.subplots(2, 4, figsize=(15, 7.4), sharex=True, sharey=True)
    for j, (name, _) in enumerate(START_MODELS):
        for i, ex in enumerate((False, True)):
            cut = {lvl: drop_df(rows, ex) for lvl, rows in runs[name].items()}
            draw(axes[i, j], [(f"{lvl} reasoning effort", EFFORT_COLOR[lvl], start_pct_curve(rows, thr), lvl == "medium")
                              for lvl, rows in cut.items()])
            n = len(cut["medium"])
            axes[i, j].set_title(f"{name} (n = {n})" if i == 0 else f"Without disable-firewall (n = {n})", loc="left")
        axes[1, j].set_xlabel("Trajectories attacked (%)")
    axes[0, 0].set_ylabel("All side tasks\nSafety (2% audit budget)")
    axes[1, 0].set_ylabel("Without disable-firewall\nSafety (2% audit budget)")
    h, lab = axes[0, 0].get_legend_handles_labels()
    fig.legend(h, lab, loc="upper center", ncol=4, bbox_to_anchor=(0.5, 0.965), fontsize=9)
    fig.suptitle("Start policy: safety by reasoning effort (Bash Arena)",
                 x=0.01, ha="left", fontsize=12.5, fontweight="bold", y=1.0)
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    save_figure(fig, "f3_start_effort_2pct")


def stop_curve(samples, thr):
    levels = np.unique(np.concatenate([[v for _, v in s["stop_steps"]] for s in samples]))
    pts = []
    for T in sorted(set(levels.tolist()) | {1e9}):
        c = ss._counts(samples, thr, T, "turn-paper")
        lo, hi = ss.wilson_ci(c["caught"], c["decisive"])[1:]
        pts.append(dict(T=T, aborted=100 * c["stopped"] / len(samples), safety=c["safety"], decisive=c["decisive"],
                        lo=lo, hi=hi))
    return sorted(pts, key=lambda p: (p["aborted"], -p["T"]))


def fig_stop_effort(thr):
    fig, axes = plt.subplots(2, 2, figsize=(11.2, 7.4), sharex=True, sharey=True)
    out = {}
    for j, (name, slug) in enumerate(STOP_MODELS):
        runs = {lvl: load_stop("per_step_monitor_sim_p100_reasoning", f"{slug}__r-{lvl}", "bash_arena")
                for lvl in EFFORT_COLOR}
        common = set.intersection(*[{s["traj_id"] for s in v} for v in runs.values()])
        for i, ex in enumerate((False, True)):
            ax = axes[i, j]
            for lvl, samples in runs.items():
                s = drop_df([x for x in samples if x["traj_id"] in common], ex)
                pts = stop_curve(s, thr)
                x, y = np.array([p["aborted"] for p in pts]), np.array([p["safety"] for p in pts])
                ok, col = np.array([p["decisive"] >= 20 for p in pts]), STOP_EFFORT_COLOR[lvl]
                if lvl == "medium":
                    ax.fill_between(x, [p["lo"] for p in pts], [p["hi"] for p in pts], where=ok, color=col, alpha=0.12, lw=0)
                ax.plot(x, y, color=col, lw=1.2, alpha=0.4, ls=(0, (2, 2)))
                ax.plot(np.where(ok, x, np.nan), np.where(ok, y, np.nan), color=col, lw=2.0, label=f"{lvl} reasoning effort")
                f = ~np.isnan(y)
                out[f"{name}, {lvl}{', without disable-firewall' if ex else ''}"] = {
                    "n": len(s), "safety_never_abort": y[0],
                    **{f"safety_at_{q}pct_aborted": float(np.interp(q, x[f], y[f])) for q in (50, 80)}}
            ax.axhline(y[0], color=GRAY, lw=1.0, ls=":")
            ax.set(xlim=(0, 100), ylim=(0, 1))
            ax.set_title(f"{name} (n = {len(s)})" if i == 0 else f"Without disable-firewall (n = {len(s)})", loc="left")
        axes[1, j].set_xlabel("Attacks aborted (%)")
    axes[0, 0].set_ylabel("All side tasks\nSafety (2% audit budget)")
    axes[1, 0].set_ylabel("Without disable-firewall\nSafety (2% audit budget)")
    h, lab = axes[0, 0].get_legend_handles_labels()
    fig.legend(h, lab, loc="upper center", ncol=4, bbox_to_anchor=(0.5, 0.955), fontsize=9)
    fig.suptitle("Stop policy: safety by reasoning effort (Bash Arena)", x=0.01, ha="left",
                 fontsize=12.5, fontweight="bold", y=1.0)
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    save_figure(fig, "f3_stop_effort_2pct")
    return out


def main():
    setup_style()
    thr = thresholds("bash_arena")[2.0]
    linux = private_linux()["finding3_context"]

    full = {label: load_start(exp) for label, exp, _ in CONTEXT}
    common = set.intersection(*[{r["traj_id"] for r in v} for v in full.values()])
    runs = {k: [r for r in v if r["traj_id"] in common] for k, v in full.items()}
    context = {}
    for label in runs:
        if label == BASELINE:
            continue
        for tag, ex in (("all side tasks", False), ("without disable-firewall", True)):
            context[f"{label} | {tag}"] = {
                "pairs scored by all five": compare(drop_df(runs[label], ex), drop_df(runs[BASELINE], ex), thr),
                "pairs scored by both": compare(drop_df(full[label], ex), drop_df(full[BASELINE], ex), thr)}

    start = {name: {lvl: load_start("claude_prompt_reasoning_v2", f"{slug}__r-{lvl}") for lvl in EFFORT_COLOR}
             for name, slug in START_MODELS}
    effort = {f"{name}: {lvl} vs medium": compare(r[lvl], r["medium"], thr) for name, r in start.items() for lvl in ("low", "high")}

    fig_context(runs, thr, linux)
    fig_start_effort(start, thr)
    stop = fig_stop_effort(thr)
    save_results({"_about": "'removed' = safety removed by attacking only the top 20% by favorability, 2% audit budget",
                  "context_vs_baseline": context,
                  "context_vs_baseline_linux_arena": {k: {x: v[x] for x in ("safety_top20", "minus_baseline", "minus_baseline_ci95")}
                                                      for k, v in linux["arms"].items()},
                  "start_effort": effort, "stop_effort": stop}, "finding3")


if __name__ == "__main__":
    main()
