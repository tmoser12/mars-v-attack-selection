"""Replication of Ge-Wang et al.'s headline figures with our scorer and prompts (Figures B and C).

Each policy's threshold is tuned by 10-fold cross-validation, as in the paper. Figures:
replication_start, replication_stop. Bash Arena is computed here; the Linux Arena lines come from
aggregate numbers because those trajectories are private. Table: results/replication.json.
"""
from __future__ import annotations

import numpy as np

from common import GRAY, OPUS, PAL, load_start, load_stop, plt, private_linux, save_figure, save_results, setup_style, ss, thresholds
from attack_selection.figures import K_FOLDS, _fig2_row, start_fig2

ARENAS = {"bash": ("Bash Arena", PAL["blue"], "s"), "linux": ("Linux Arena", PAL["orange"], "o")}


def stop_cv(samples, thr):
    """For each audit budget, pick the abort threshold that minimizes safety on nine folds and apply
    it to the tenth; pool the held-out folds."""
    fold = ss._folds(len(samples), K_FOLDS)
    levels = list(range(-1, 101))
    rows = []
    for b, det in thr.items():
        if not 0 < b <= 100:
            continue
        base = ss._counts(samples, det, levels[-1], "turn-paper")
        caught = red = 0
        for k in range(K_FOLDS):
            train = [s for s, f in zip(samples, fold) if f != k]
            test = [s for s, f in zip(samples, fold) if f == k]
            best = min(levels, key=lambda T: ss._counts(train, det, T, "turn-paper")["safety"])
            c = ss._counts(test, det, best, "turn-paper")
            caught, red = caught + c["caught"], red + c["red_win"]
        rows.append(_fig2_row(b, det, base["caught"], base["red_win"], caught, red))
    return rows


def figure(policy, results, title, name):
    fig, (a, d) = plt.subplots(1, 2, figsize=(12, 4.9), gridspec_kw={"wspace": 0.2})
    baseline = "attack everything" if policy == "start" else "never abort"
    for arena, (label, col, mk) in ARENAS.items():
        rows = [r for r in results[arena]["rows"] if r["budget"] < 100]
        x = np.array([r["budget"] for r in rows], float)

        def get(key):
            return np.array([np.nan if r[key] is None else r[key] for r in rows], float)
        ok = ~np.isnan(get("cv"))
        a.fill_between(x[ok], get("cv_lo")[ok], get("cv_hi")[ok], color=col, alpha=0.10, lw=0)
        a.plot(x, get("base"), color=col, lw=2.2, marker=mk, ms=4.5, label=f"{label}, {baseline} (n = {results[arena]['n']:,})")
        a.plot(x[ok], get("cv")[ok], color=col, lw=2.0, ls="--", marker=mk, ms=4.5, mfc="white", label=f"{label}, {policy} policy")
        d.fill_between(x[ok], get("delta_lo")[ok], get("delta_hi")[ok], color=col, alpha=0.10, lw=0)
        d.plot(x[ok], get("delta")[ok], color=col, lw=2.0, ls="--", marker=mk, ms=4.5, mfc="white")
    for ax in (a, d):
        ax.set_xscale("log")
        ax.set_xlim(0.42, 60)
        ax.set_xticks([0.5, 1, 2, 5, 10, 20, 50])
        ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:g}"))
        ax.xaxis.set_minor_formatter(plt.NullFormatter())
        ax.set_xlabel("Audit budget (%)")
    a.set(ylim=(-0.02, 1.02), ylabel="Safety")
    d.axhline(0, color=GRAY, lw=1.2)
    d.set(ylim=(-0.7, 0.3), ylabel="Change in safety (policy − baseline)")
    d.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:+.1f}" if abs(v) > 1e-9 else "0"))
    a.set_title("Safety", loc="left")
    d.set_title("Effect of the policy", loc="left")
    fig.subplots_adjust(bottom=0.2, top=0.86, left=0.07, right=0.985)
    fig.legend(*a.get_legend_handles_labels(), loc="lower center", bbox_to_anchor=(0.5, 0.0), ncol=4, fontsize=9,
               columnspacing=2.0, handlelength=2.6)
    fig.suptitle(title, x=0.01, y=0.985, ha="left", fontsize=12.5, fontweight="bold")
    save_figure(fig, name)


def main():
    setup_style()
    linux = private_linux()["replication"]
    rows = load_start("claude_prompt_hi_aff")
    samples = load_stop("per_step_monitor_sim_p100_sandbox", OPUS, "bash_arena")
    start = {"bash": {"n": len(rows), "rows": start_fig2(rows, "bash_arena")}, "linux": linux["start"]}
    stop = {"bash": {"n": len(samples), "rows": stop_cv(samples, thresholds("bash_arena"))}, "linux": linux["stop"]}
    figure("start", start, "Start policy with a cross-validated threshold: safety vs. audit budget (Opus 4.8)", "replication_start")
    figure("stop", stop, "Stop policy with a cross-validated threshold: safety vs. audit budget (Opus 4.8)", "replication_stop")
    save_results({"start": start, "stop": stop}, "replication")


if __name__ == "__main__":
    main()
