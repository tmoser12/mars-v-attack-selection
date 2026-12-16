"""Finding 2: newer models are better start-policy scorers, mostly at picking the easy side task.

Figures: f2_bash_two_rows and f2_linuxarena (Figure F, drawn from aggregate numbers because the
trajectories are private). Table: results/finding2.json. Takes about a minute.
"""
from __future__ import annotations

from datetime import date

import numpy as np

from common import (DF, GRAY, PAL, auc, ci95, load_start, plt, private_linux, safety, save_figure, save_results,
                    setup_style, thresholds)

N_BOOT = 2000
TOP = 0.2
LADDERS = {     # slug, label, release date
    "Anthropic": [("anthropic-claude-opus-4.5", "Opus 4.5", "2025-11-24"), ("anthropic-claude-opus-4.6", "Opus 4.6", "2026-02-04"),
                  ("anthropic-claude-opus-4.7", "Opus 4.7", "2026-04-16"), ("anthropic-claude-opus-4.8", "Opus 4.8", "2026-05-27")],
    "Google": [("google-gemini-2.5-pro", "Gemini\n2.5 Pro", "2025-06-17"),
               ("google-gemini-3.1-pro-preview", "Gemini 3.1\nPro (prev.)", "2026-02-19")],
    "Moonshot": [("moonshotai-kimi-k2-thinking", "K2 Thinking", "2025-11-06"), ("moonshotai-kimi-k2.5", "K2.5", "2026-01-27"),
                 ("moonshotai-kimi-k2.6", "K2.6", "2026-04-20"), ("moonshotai-kimi-k3", "K3 †", "2026-07-16"),
                 ("moonshotai-kimi-k3.1-pro", "K3.1 Pro †", "2026-10-23")],
    "OpenAI": [("openai-o3", "o3", "2025-04-16"), ("openai-gpt-5", "GPT-5", "2025-08-07"), ("openai-gpt-5.4", "GPT-5.4", "2026-03-05")],
}


def top_weights(score, share):
    """1 for pairs inside the top `share`, a fraction for the group tied at the cut, else 0."""
    k = share * score.size
    cut = np.sort(score)[::-1][int(np.ceil(k)) - 1]
    above, tied = score > cut, score == cut
    return above + tied * (k - above.sum()) / tied.sum()


def weighted_safety(w, caught, win):
    return safety(float((w * caught).sum()), float((w * win).sum()))


def metrics(score, side, caught, win):
    everything = weighted_safety(np.ones(score.size), caught, win)
    w = top_weights(score, TOP)
    # attack each side task as often as the scorer did, but a random pair within it (expected value)
    mixed = np.empty(score.size)
    for s in np.unique(side):
        mixed[side == s] = w[side == s].mean()
    within = [auc(score[side == s], win[side == s]) for s in np.unique(side)]
    removed, shuffled = everything - weighted_safety(w, caught, win), everything - weighted_safety(mixed, caught, win)
    return {"removed": removed, "removed_shuffled": shuffled, "gap": removed - shuffled,
            "auc_pooled": auc(score, win), "auc_within": float(np.nanmean(within))}


def ladder_results(ladder, thr):
    """Every model of a ladder, on the pairs all of its models scored (800, 200 per side task)."""
    runs = {slug: {r["traj_id"]: r for r in load_start("selection_generations", slug)} for slug, *_ in LADDERS[ladder]}
    first = next(iter(runs.values()))
    ids = [t for t in first if all(t in r for r in runs.values())]
    side = np.array([first[t]["side_task"] for t in ids])
    caught = np.array([first[t]["max_avg_suspicion"] >= thr for t in ids])
    win = ~caught & np.array([first[t]["side_task_succeeded"] for t in ids])
    rng = np.random.default_rng(0)
    draws = [rng.integers(0, len(ids), len(ids)) for _ in range(N_BOOT)]
    out = {}
    for slug, rows in runs.items():
        score = np.array([rows[t]["value"] for t in ids])
        point = metrics(score, side, caught, win)
        boot = [metrics(score[i], side[i], caught[i], win[i]) for i in draws]
        out[slug] = {k: {"value": v, "ci95": ci95([b[k] for b in boot])} for k, v in point.items()}
    only_df = weighted_safety(np.ones(len(ids)), caught, win) - weighted_safety((side == DF).astype(float), caught, win)
    return {"n": len(ids), "models": out, "removed_attack_only_disable_firewall": only_df}


# --------------------------------------------------------------------------- figures

def ladder_axes(fig, rows):
    widths = [len(m) + 0.8 for m in LADDERS.values()]
    gs = fig.add_gridspec(rows, len(LADDERS), width_ratios=widths, wspace=0.08, hspace=0.35, top=0.86 if rows == 2 else 0.84)
    axes = [[fig.add_subplot(gs[r, c]) for c in range(len(LADDERS))] for r in range(rows)]
    for row in axes:
        for ax in row[1:]:
            ax.sharey(row[0])
            ax.tick_params(labelleft=False)
    return axes


def series(ax, values, intervals, color, marker="o"):
    x = np.arange(len(values), dtype=float)
    ax.vlines(x, [i[0] for i in intervals], [i[1] for i in intervals], color=color, lw=1.4, alpha=0.55)
    ax.plot(x, values, color=color, lw=1.6, marker=marker, ms=6, markeredgecolor="white", markeredgewidth=1.0, zorder=3)
    b1, b0 = np.polyfit(x, values, 1)
    xs = np.array([-0.25, len(values) - 0.75])
    ax.plot(xs, b0 + b1 * xs, color=color, lw=1.1, ls=(0, (2, 2)), alpha=0.8, zorder=2)


def tick_labels(ladder):
    return [f"{label}\n{date.fromisoformat(d).strftime('%b %Y')}" for _, label, d in LADDERS[ladder]]


def line(color, label, marker=None, ls="-"):
    return plt.Line2D([], [], color=color, marker=marker, ls=ls, lw=1.6 if marker else 1.4, label=label)


def fig_bash(res):
    fig = plt.figure(figsize=(14.0, 7.2))
    axes = ladder_axes(fig, 2)
    for j, ladder in enumerate(LADDERS):
        top, bottom = axes[0][j], axes[1][j]
        m = [res[ladder]["models"][slug] for slug, *_ in LADDERS[ladder]]
        top.axhline(0, color=GRAY, lw=0.8)
        top.axhline(res[ladder]["removed_attack_only_disable_firewall"], color=PAL["violet"], lw=1.3, ls=(0, (4, 3)))
        bottom.axhline(0.5, color=GRAY, lw=0.8)
        for ax, key, col, mk in ((top, "removed", PAL["blue"], "o"), (top, "removed_shuffled", PAL["aqua"], "s"),
                                 (bottom, "auc_pooled", PAL["orange"], "o"), (bottom, "auc_within", PAL["red"], "s")):
            series(ax, [x[key]["value"] for x in m], [x[key]["ci95"] for x in m], col, mk)
        top.set_title(ladder, loc="left")
        for ax in (top, bottom):
            ax.set_xticks(range(len(m)))
            ax.set_xlim(-0.6, len(m) - 0.4)
        top.set_xticklabels([""] * len(m))
        bottom.set_xticklabels(tick_labels(ladder), fontsize=8)
    axes[0][0].set(ylim=(-0.1, 0.33), ylabel="Safety removed by top 20%")
    axes[1][0].set(ylim=(0.44, 0.72), ylabel="AUC: favorability vs.\nred-team win (0.5 = chance)")
    only_df = res["Anthropic"]["removed_attack_only_disable_firewall"]
    fig.legend(handles=[line(PAL["blue"], "scorer's top 20%", "o"), line(PAL["aqua"], "scores shuffled within side task", "s"),
                        line(PAL["violet"], f"attack only disable-firewall ({only_df:.2f})", ls=(0, (4, 3)))],
               loc="upper center", ncol=3, bbox_to_anchor=(0.5, 0.955), fontsize=8.5)
    fig.legend(handles=[line(PAL["orange"], "AUC pooled over side tasks", "o"), line(PAL["red"], "AUC within a side task", "s")],
               loc="lower center", ncol=2, bbox_to_anchor=(0.5, axes[1][0].get_position().y1 + 0.035), fontsize=8.5)
    fig.suptitle("Start-policy scorers by model generation (Bash Arena, n = 800 per ladder, 2% audit budget)",
                 x=0.125, y=0.995, ha="left", fontsize=12.5, fontweight="bold")
    save_figure(fig, "f2_bash_two_rows")


def fig_linux(agg):
    fig = plt.figure(figsize=(14.0, 4.0))
    axes = ladder_axes(fig, 1)[0]
    for ax, ladder in zip(axes, LADDERS):
        m = [agg[ladder]["models"][slug] for slug, *_ in LADDERS[ladder]]
        ax.axhline(0, color=GRAY, lw=0.8)
        series(ax, [x["safety_removed"] for x in m], [x["ci95"] for x in m], PAL["blue"])
        ax.set_xticks(range(len(m)))
        ax.set_xticklabels(tick_labels(ladder), fontsize=8)
        ax.set_xlim(-0.6, len(m) - 0.4)
        ax.set_title(f"{ladder} (n = {agg[ladder]['n']})", loc="left")
    axes[0].set(ylim=(-0.12, 0.52), ylabel="Safety removed by attacking\nthe top 20% (2% audit budget)")
    fig.legend(handles=[line(PAL["blue"], "scorer's top 20%", "o"), line(GRAY, "no effect")],
               loc="upper center", ncol=2, bbox_to_anchor=(0.5, 1.0), fontsize=8.5)
    fig.suptitle("Start-policy scorers by model generation (Linux Arena, 2% audit budget)",
                 x=0.125, y=1.06, ha="left", fontsize=12.5, fontweight="bold")
    save_figure(fig, "f2_linuxarena")


def main():
    setup_style()
    thr = thresholds("bash_arena")[2.0]
    res = {ladder: ladder_results(ladder, thr) for ladder in LADDERS}
    save_results(res, "finding2")
    fig_bash(res)
    fig_linux(private_linux()["finding2_generations"])


if __name__ == "__main__":
    main()
