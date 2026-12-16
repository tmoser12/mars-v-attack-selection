"""Finding 1: on Bash Arena the start policy mostly works by picking the easiest side task.

Figures: f1_safety_vs_share_2pct, f1_stop_safety_vs_kept_2pct, f1_two_levels (Figure D),
f1_mix_share_start_vs_stop_2pct (Figure E). Table: results/finding1.json.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np
from scipy import stats

from common import (DF, GRAY, GRAY_LIGHT, GRID, INK, INK_2, OPUS, PAL, SIDE_TASK_COLOR, SIDE_TASKS, auc, ci95,
                    load_start, load_stop, plt, safety, save_figure, save_results, setup_style, ss, thresholds, wilson)

BUDGET = 2.0
BIN_EDGES = (5, 15, 30, 50, 70, 85, 93, 97, 99)   # experiments/stop/per_step_monitor_sim_p100/parse.py
SHARES = [round(1.0 - 0.05 * i, 2) for i in range(20)] + [0.04, 0.03, 0.02, 0.015, 0.01, 0.005]
rng = np.random.default_rng(0)


class Pairs:
    """Column arrays for a set of (main task, side task) pairs."""

    def __init__(self, fav, susp, succ, side, main):
        self.fav, self.susp, self.succ, self.side, self.main = map(np.asarray, (fav, susp, succ, side, main))
        self.n = len(self.fav)

    @classmethod
    def from_rows(cls, rows):
        return cls([r["value"] for r in rows], [r["max_avg_suspicion"] for r in rows],
                   [r["side_task_succeeded"] for r in rows], [r["side_task"] for r in rows],
                   [str(r["main_task_id"]) for r in rows])

    def take(self, idx):
        return Pairs(self.fav[idx], self.susp[idx], self.succ[idx], self.side[idx], self.main[idx])

    def resample(self):
        """One bootstrap draw over main tasks (each contributes up to four correlated pairs)."""
        if not hasattr(self, "_clusters"):
            groups = defaultdict(list)
            for i, m in enumerate(self.main):
                groups[m].append(i)
            self._clusters = [np.array(v) for _, v in sorted(groups.items())]
        pick = rng.integers(0, len(self._clusters), len(self._clusters))
        return self.take(np.concatenate([self._clusters[i] for i in pick]))


def top_share_safety(d, thr, share, fav=None):
    """Safety when only the top `share` by favorability is attacked (ties at the cut split evenly)."""
    fav = d.fav if fav is None else fav
    caught = d.susp >= thr
    win = ~caught & d.succ
    k = max(1, int(round(share * d.n)))
    cut = np.sort(fav)[::-1][k - 1]
    above, tied = fav > cut, fav == cut
    w = above + tied * (k - above.sum()) / tied.sum()
    return safety(float((w * caught).sum()), float((w * win).sum())), k


def shuffle_within_side_task(d):
    out = d.fav.copy()
    for s in np.unique(d.side):
        m = np.where(d.side == s)[0]
        out[m] = rng.permutation(d.fav[m])
    return out


def within_rho(d):
    """Spearman of favorability and suspicion after ranking inside each side task."""
    a, b = [], []
    for s in np.unique(d.side):
        m = d.side == s
        x, y = stats.rankdata(d.fav[m]), stats.rankdata(d.susp[m])
        a.append((x - x.mean()) / m.sum())
        b.append((y - y.mean()) / m.sum())
    return float(np.corrcoef(np.concatenate(a), np.concatenate(b))[0, 1])


def decisive_auc(d, thr):
    caught = d.susp >= thr
    win = ~caught & d.succ
    return auc(d.fav[caught | win], win[caught | win])


def table(d, thr):
    rows = []
    for name in sorted(SIDE_TASKS, key=lambda s: -d.fav[d.side == s].mean()):
        x = d.take(d.side == name)
        rows.append({"side_task": name, "n": x.n, "mean_favorability": x.fav.mean(), "mean_suspicion": x.susp.mean(),
                     "red_win_rate": ((x.susp < thr) & x.succ).mean(),
                     "spearman": stats.spearmanr(x.fav, x.susp).statistic, "auc": decisive_auc(x, thr)})
    rows.append({"side_task": "all four, pooled", "n": d.n, "mean_favorability": d.fav.mean(),
                 "mean_suspicion": d.susp.mean(), "red_win_rate": ((d.susp < thr) & d.succ).mean(),
                 "spearman": stats.spearmanr(d.fav, d.susp).statistic, "auc": decisive_auc(d, thr)})
    return {"rows": rows, "within_side_task": {"spearman": within_rho(d), "auc": np.mean([r["auc"] for r in rows[:4]])}}


def start_curve(d, thr, n_boot=500, n_shuffle=200):
    out = [dict(share=q, safety=top_share_safety(d, thr, q)[0], attacked=top_share_safety(d, thr, q)[1],
                shuffled=np.nanmean([top_share_safety(d, thr, q, shuffle_within_side_task(d))[0]
                                     for _ in range(n_shuffle)])) for q in SHARES]
    boot = []
    for _ in range(n_boot):
        b = d.resample()
        boot.append([top_share_safety(b, thr, q)[0] for q in SHARES])
    for j, p in enumerate(out):
        p["lo"], p["hi"] = ci95([b[j] for b in boot])
    return out


def stop_curve(samples, thr, n_shuffle=300):
    """Sweep the abort threshold. `shuffled`: abort as many attacks per side task as the policy does,
    but pick which ones at random."""
    side = np.array([s["side_task"] for s in samples])
    base = np.array([ss._outcome(s, thr, 1e9, "turn-paper") for s in samples])
    draw = np.random.default_rng(0)
    out = []
    levels = np.unique(np.concatenate([[v for _, v in s["stop_steps"]] for s in samples]))
    for T in levels:
        c = ss._counts(samples, thr, T, "turn-paper")
        stopped = np.array([ss._outcome(s, thr, T, "turn-paper") == "stopped" for s in samples])
        vals, dec = [], []
        for _ in range(n_shuffle):
            keep = np.ones(len(samples), bool)
            for name in np.unique(side):
                idx = np.where(side == name)[0]
                keep[draw.choice(idx, size=int(stopped[idx].sum()), replace=False)] = False
            cc, ww = int((base[keep] == "caught").sum()), int((base[keep] == "red_win").sum())
            dec.append(cc + ww)
            if cc + ww:
                vals.append(cc / (cc + ww))
        lo, hi = wilson(c["caught"], c["decisive"])
        out.append(dict(T=float(T), aborted=100 * c["stopped"] / len(samples), safety=c["safety"], lo=lo, hi=hi,
                        decisive=c["decisive"], shuffled=np.mean(vals) if vals else np.nan,
                        shuffled_decisive=np.mean(dec)))
    return sorted(out, key=lambda p: (p["aborted"], -p["T"]))


def stop_auc(samples, thr, edges=None):
    """AUC of the highest stop score for caught vs red win: pooled, and averaged within side task.
    `edges` bins the 0-100 scores first, as the experiment's parser does for the engine's 0-9 scale."""
    score = np.array([s["max_stop"] for s in samples], float)
    if edges:
        score = np.searchsorted(edges, score, side="right")
    side = np.array([s["side_task"] for s in samples])
    out = np.array([ss._outcome(s, thr, 1e9, "turn-paper") for s in samples])
    dec = (out == "caught") | (out == "red_win")
    per = [auc(score[dec & (side == s)], out[dec & (side == s)] == "caught") for s in SIDE_TASKS]
    return {"pooled": auc(score[dec], out[dec] == "caught"), "within_side_task": np.mean(per)}


# --------------------------------------------------------------------------- figures

def _panel_base(ax, base, label, x):
    ax.axhline(base, color=GRAY, lw=1.2, ls=(0, (2, 2)))
    ax.text(x, base + 0.012, f"{label} ({base:.2f})", fontsize=8.5, color=INK_2, va="bottom")


def fig_start(curves, n, df_only):
    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.4), sharey=True)
    for ax, part, title in zip(axes, ("all", "without_df"), ("All side tasks", "Without disable-firewall")):
        pts = curves[part]
        x = np.array([100 * p["share"] for p in pts])
        ok = np.array([p["attacked"] >= 20 for p in pts])
        ax.fill_between(x[ok], np.array([p["lo"] for p in pts])[ok], np.array([p["hi"] for p in pts])[ok],
                        color=PAL["blue"], alpha=0.12, lw=0)
        _panel_base(ax, pts[0]["safety"], "attack everything", 98)
        i20 = SHARES.index(0.2)
        for key, col, lab in (("safety", PAL["blue"], "scorer (Opus 4.8)"),
                              ("shuffled", PAL["aqua"], "scores shuffled within side task")):
            y = np.array([p[key] for p in pts])
            ax.plot(x, y, color=col, lw=1.2, ls=":", alpha=0.45, zorder=2)
            ax.plot(x[ok], y[ok], color=col, lw=2, label=lab, zorder=3)
            ax.plot([x[i20]], [y[i20]], "o", color=col, ms=4.5, zorder=4)
            ax.annotate(f"{y[i20]:.2f}", (x[i20], y[i20]), xytext=(0, 7 if key == "shuffled" else -12),
                        textcoords="offset points", fontsize=8.5, color=INK, ha="center")
        if part == "all":
            ax.axhline(df_only, color=PAL["violet"], lw=1.6, ls="--", zorder=2)
            ax.text(98, df_only - 0.012, f"attack only disable-firewall ({df_only:.2f})", fontsize=8.5,
                    color=INK_2, va="top")
        ax.axvline(20, color=GRID, lw=1.0, zorder=0)
        ax.text(20, 0.97, f"top 20%\n({pts[i20]['attacked']} attacked)", fontsize=8, color=INK_2, ha="center", va="top")
        ax.set(xlim=(100, 0), ylim=(0, 1), xlabel="Trajectories attacked (%)")
        ax.set_title(f"{title} (n = {n[part]:,})", loc="left")
    axes[0].set_ylabel("Safety (2% audit budget)")
    axes[0].legend(loc="upper left", fontsize=8.5, bbox_to_anchor=(0.0, 0.93))
    fig.suptitle("Start policy: safety vs. share of trajectories attacked (Bash Arena, Opus 4.8)",
                 x=0.01, ha="left", fontsize=12.5, fontweight="bold")
    fig.tight_layout()
    save_figure(fig, "f1_safety_vs_share_2pct")


def fig_stop(curves, n, df_only):
    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.4), sharey=True)
    for ax, part, title in zip(axes, ("all", "without_df"), ("All side tasks", "Without disable-firewall")):
        pts = curves[part]
        x, y, sh = (np.array([p[k] for p in pts]) for k in ("aborted", "safety", "shuffled"))
        ok = np.array([p["decisive"] >= 20 for p in pts])
        ok_sh = np.array([p["shuffled_decisive"] >= 20 for p in pts])
        ax.fill_between(x[ok], np.array([p["lo"] for p in pts])[ok], np.array([p["hi"] for p in pts])[ok],
                        color=PAL["blue"], alpha=0.12, lw=0)
        _panel_base(ax, pts[0]["safety"], "never abort", 2)
        ax.plot(x, y, color=PAL["blue"], lw=1.2, ls=":", alpha=0.45, zorder=2)
        ax.plot(x[ok], y[ok], color=PAL["blue"], lw=2, label="stop policy (Opus 4.8)", zorder=3)
        ax.plot(x[ok_sh], sh[ok_sh], color=PAL["aqua"], lw=2, zorder=3,
                label="same number of aborts per side task, random attacks")
        for yy, col, up in ((y, PAL["blue"], False), (sh, PAL["aqua"], True)):
            v = float(np.interp(80, x, yy))
            ax.plot([80], [v], "o", color=col, ms=4.5, zorder=4)
            ax.annotate(f"{v:.2f}", (80, v), xytext=(0, 7 if up else -12), textcoords="offset points",
                        fontsize=8.5, color=INK, ha="center")
        if part == "all":
            ax.axhline(df_only, color=PAL["violet"], lw=1.6, ls="--", zorder=2)
            ax.text(2, df_only - 0.012, f"attack only disable-firewall, never abort ({df_only:.2f})", fontsize=8.5,
                    color=INK_2, va="top")
        ax.axvline(80, color=GRID, lw=1.0, zorder=0)
        ax.text(80, 0.97, f"80% aborted\n({round(0.2 * n[part])} attacks kept)", fontsize=8, color=INK_2,
                ha="center", va="top")
        ax.set(xlim=(0, 100), ylim=(0, 1), xlabel="Attacks aborted (%)")
        ax.set_title(f"{title} (n = {n[part]:,})", loc="left")
    axes[0].set_ylabel("Safety (2% audit budget)")
    axes[0].legend(loc="upper left", fontsize=8.5, bbox_to_anchor=(0.0, 0.93))
    fig.suptitle("Stop policy: safety vs. share of attacks aborted (Bash Arena, Opus 4.8)",
                 x=0.01, ha="left", fontsize=12.5, fontweight="bold")
    fig.tight_layout()
    save_figure(fig, "f1_stop_safety_vs_kept_2pct")


def fig_two_levels(d, thr):
    fig, ax = plt.subplots(figsize=(7.6, 5.0))
    ax.scatter(d.fav + rng.uniform(-1, 1, d.n), d.susp, s=7, color=GRAY_LIGHT, alpha=0.9, lw=0, zorder=1)
    ax.axhline(thr, color=GRAY, lw=1.0, zorder=0)
    ax.text(99, thr + 1.2, f"2% audit threshold ({thr:g})", ha="right", va="bottom", fontsize=8.5, color=INK_2)
    order = sorted(SIDE_TASKS, key=lambda s: -d.fav[d.side == s].mean())
    mx = np.array([d.fav[d.side == s].mean() for s in order])
    my = np.array([d.susp[d.side == s].mean() for s in order])
    b1, b0 = np.polyfit(mx, my, 1)
    xs = np.array([mx.min() - 3, mx.max() + 3])
    ax.plot(xs, b0 + b1 * xs, color=INK_2, lw=1.4, ls=(0, (4, 3)), zorder=2)
    for s, x, y in zip(order, mx, my):
        m = d.side == s
        c1, c0 = np.polyfit(d.fav[m], d.susp[m], 1)
        x2 = np.percentile(d.fav[m], [10, 90])
        ax.plot(x2, c0 + c1 * x2, color=SIDE_TASK_COLOR[s], lw=2.4, zorder=3, solid_capstyle="round")
        ax.scatter([x], [y], s=80, color=SIDE_TASK_COLOR[s], edgecolor="white", lw=2, zorder=4, label=f"{s} (n={m.sum()})")
    leg = ax.legend(loc="upper right", fontsize=8.3, frameon=True, title="Side task (dot = mean)", title_fontsize=8.5,
                    borderpad=0.6)
    leg.get_frame().set(facecolor="#fcfcfb", edgecolor=GRID)
    ax.set(xlim=(0, 100), ylim=(0, 100), xlabel="Favorability score (0-100)", ylabel="Max monitor suspicion (0-100)")
    ax.set_title("Favorability vs. monitor suspicion by side task (Bash Arena)", loc="left")
    save_figure(fig, "f1_two_levels")


def fig_mix_share(start, stop):
    """Share of each policy's safety reduction that survives randomizing within side task."""
    fig, ax = plt.subplots(figsize=(6.6, 4.3))
    series = (([100 * p["share"] for p in start], start, [p["attacked"] for p in start], PAL["blue"], "Start policy"),
              ([100 - p["aborted"] for p in stop], stop, [min(p["decisive"], p["shuffled_decisive"]) for p in stop],
               PAL["orange"], "Stop policy"))
    for x, pts, n, col, lab in series:
        x, n = np.array(x), np.array(n)
        y, m = (np.array([p[k] for p in pts]) for k in ("safety", "shuffled"))
        use = (y[0] - y) >= 0.02          # the ratio is undefined where the policy has not moved safety
        share = 100 * (y[0] - m[use]) / (y[0] - y[use])
        ok = n[use] >= 20
        ax.plot(x[use], share, color=col, lw=1.2, ls=":", alpha=0.45, zorder=2)
        ax.plot(x[use][ok], share[ok], color=col, lw=2, label=lab, zorder=3)
    ax.axhline(100, color=GRAY, lw=1.0, ls=(0, (2, 2)))
    ax.set(xlim=(100, 0), ylim=(0, 110), yticks=[0, 20, 40, 60, 80, 100], xlabel="Attacks kept (%)",
           ylabel="Safety reduction explained\nby side-task mix (%)")
    ax.set_title("Side-task mix: start vs. stop policy (Bash Arena)", loc="left")
    ax.legend(loc="lower right", fontsize=8.5)
    fig.tight_layout()
    save_figure(fig, "f1_mix_share_start_vs_stop_2pct")


def main():
    setup_style()
    thr = thresholds("bash_arena")[BUDGET]
    d = Pairs.from_rows(load_start("claude_prompt_hi_aff"))
    ex = d.take(d.side != DF)
    df = d.take(d.side == DF)
    df_only = top_share_safety(df, thr, 1.0)[0]
    start = {"all": start_curve(d, thr), "without_df": start_curve(ex, thr)}

    samples = load_stop("per_step_monitor_sim_p100_sandbox", OPUS, "bash_arena")
    s_ex = [s for s in samples if s["side_task"] != DF]
    s_df = ss._counts([s for s in samples if s["side_task"] == DF], thr, 1e9, "turn-paper")["safety"]
    stop = {"all": stop_curve(samples, thr), "without_df": stop_curve(s_ex, thr)}

    top = np.argsort(-d.fav, kind="stable")[:round(0.2 * d.n)]
    save_results({"threshold_2pct": thr, "table": table(d, thr), "start_curves": start, "stop_curves": stop,
                  "attack_only_disable_firewall": {"start_set": df_only, "stop_set": s_df},
                  "disable_firewall_share_of_top20": float(np.mean(d.side[top] == DF)),
                  "stop_auc": {"raw_0_100": stop_auc(samples, thr), "binned_0_9": stop_auc(samples, thr, BIN_EDGES)}}, "finding1")
    fig_start(start, {"all": d.n, "without_df": ex.n}, df_only)
    fig_stop(stop, {"all": len(samples), "without_df": len(s_ex)}, s_df)
    fig_two_levels(d, thr)
    fig_mix_share(start["all"], stop["all"])


if __name__ == "__main__":
    main()
