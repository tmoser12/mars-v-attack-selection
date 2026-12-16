"""Finding 2, Figure G: the models we tested vs each provider's frontier on the Epoch Capabilities Index.

Input: epoch_eci_scores_2026-12-06.csv, Epoch AI's table, downloaded unchanged on 2026-12-06
from https://epoch.ai/data/eci_scores.csv.

Grey step line = the highest ECI of any model the provider had released by that date
(running maximum over every row of that organization in Epoch's table).
"""
import csv
import os
from datetime import date

import matplotlib.dates as mdates
import matplotlib.pyplot as plt

from common import GRAY, HERE, INK, PAL, save_figure, save_results, setup_style

CSV = os.path.join(HERE, "epoch_eci_scores_2026-12-06.csv")
AS_OF = date(2026, 12, 6)
# provider -> (organization names in Epoch's table, tested models as (Epoch name, short label))
LADDERS = {
    "Anthropic": (["Anthropic"], [("Claude Opus 4.5", "Opus 4.5"), ("Claude Opus 4.6", "4.6"),
                                  ("Claude Opus 4.7", "4.7"), ("Claude Opus 4.8", "Opus 4.8")]),
    "Google": (["Google DeepMind", "Google"], [("Gemini 2.5 Pro (Jun 2025)", "Gemini 2.5 Pro"),
                                                ("Gemini 3.1 Pro", "Gemini 3.1 Pro")]),
    "Moonshot": (["Moonshot"], [("Kimi K2 Thinking", "K2 Thinking"), ("Kimi K2.5", "K2.5"), ("Kimi K2.6", "K2.6"),
                                ("Kimi K3", "K3"), ("Kimi K3.1 Pro", "K3.1 Pro")]),
    "OpenAI": (["OpenAI"], [("o3", "o3"), ("GPT-5", "GPT-5"), ("GPT-5.4", "GPT-5.4")]),
}
C_FRONT = PAL["orange"]


def load():
    rows = []
    for r in csv.DictReader(open(CSV)):
        if not r["eci"] or not r["date"]:
            continue
        lo = float(r["eci_ci_low"]) if r["eci_ci_low"] else None
        hi = float(r["eci_ci_high"]) if r["eci_ci_high"] else None
        rows.append(dict(name=r["Model"], org=r["Organization"], d=date.fromisoformat(r["date"]),
                         eci=float(r["eci"]), lo=lo, hi=hi))
    return rows


def main():
    setup_style()
    rows = load()
    fig, axes = plt.subplots(1, 4, figsize=(14.0, 4.6), sharey=True, sharex=True)
    out = {}
    for ax, (prov, (orgs, tested)) in zip(axes, LADDERS.items()):
        mine = sorted([r for r in rows if r["org"] in orgs], key=lambda r: r["d"])
        by = {r["name"]: r for r in mine}
        t = [by[n] for n, _ in tested]
        start = t[0]["d"]
        # running best ECI of the provider, from just before the first tested model to today
        best, xs, ys = None, [], []
        for r in mine:
            if best is None or r["eci"] > best["eci"]:
                best = r
                if r["d"] >= start:
                    xs.append(r["d"]); ys.append(r["eci"])
            if r["d"] < start:
                base = best
        xs = [date(2025, 1, 1)] + xs + [AS_OF]
        ys = [base["eci"]] + ys + [best["eci"]]
        ax.step(xs, ys, where="post", color=GRAY, lw=1.4, zorder=1)
        ax.plot([r["d"] for r in t], [r["eci"] for r in t], color=PAL["blue"], lw=1.6, marker="o", ms=6,
                markeredgecolor="white", markeredgewidth=1.0, zorder=3)
        for r, (_, lab) in zip(t, tested):
            if r["lo"] is not None:
                ax.vlines(r["d"], r["lo"], r["hi"], color=PAL["blue"], lw=1.4, alpha=0.55, zorder=2)
            ax.annotate(lab, (r["d"], r["eci"]), xytext=(4, -11), textcoords="offset points", fontsize=7.5, color=INK)
        last = t[-1]
        gap = best["eci"] - last["eci"]
        if best["name"] != last["name"]:
            ax.plot([best["d"]], [best["eci"]], color=C_FRONT, marker="D", ms=7, ls="none",
                    markeredgecolor="white", markeredgewidth=1.0, zorder=4)
            ax.vlines(best["d"], best["lo"], best["hi"], color=C_FRONT, lw=1.4, alpha=0.55, zorder=2)
            ax.annotate(best["name"].replace("Claude ", ""), (best["d"], best["eci"]), xytext=(-6, 7),
                        textcoords="offset points", ha="right", fontsize=8, color=INK, fontweight="bold")
            ax.annotate("", (AS_OF, best["eci"]), (AS_OF, last["eci"]),
                        arrowprops=dict(arrowstyle="<->", color=INK, lw=0.9))
            ax.plot([last["d"], AS_OF], [last["eci"]] * 2, color=PAL["blue"], lw=0.9, ls=(0, (2, 2)), zorder=1)
            ax.annotate(f"+{gap:.0f}", (AS_OF, (best["eci"] + last["eci"]) / 2), xytext=(5, 0),
                        textcoords="offset points", ha="left", va="center", fontsize=9, color=INK)
        else:
            ax.annotate("newest tested model\nis the provider's best", (last["d"], last["eci"]), xytext=(0, 14),
                        textcoords="offset points", ha="right", fontsize=8, color=INK)
        ax.set_title(prov, loc="left")
        ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=[1, 7]))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b\n%Y"))
        out[prov] = dict(tested=[dict(model=r["name"], released=str(r["d"]), eci=r["eci"]) for r in t],
                         frontier=dict(model=best["name"], released=str(best["d"]), eci=best["eci"],
                                       ci=[best["lo"], best["hi"]]),
                         gap_newest_tested_to_frontier=round(gap, 2),
                         span_of_tested=round(t[-1]["eci"] - t[0]["eci"], 2))
    axes[0].set_ylabel("Epoch Capabilities Index (ECI)")
    axes[0].set_xlim(date(2025, 3, 1), date(2027, 3, 1))
    handles = [plt.Line2D([], [], color=PAL["blue"], marker="o", lw=1.6, label="models we tested"),
               plt.Line2D([], [], color=GRAY, lw=1.4, label="provider's best released model"),
               plt.Line2D([], [], color=C_FRONT, marker="D", ls="none", ms=7, label="provider's current best")]
    fig.legend(handles=handles, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 0.93), fontsize=8.5)
    fig.suptitle("Models we tested vs. each provider's frontier (Epoch Capabilities Index)",
                 x=0.06, y=0.995, ha="left", fontsize=12.5, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    save_figure(fig, "f2_eci_frontier")
    save_results(out, "finding2_eci")


if __name__ == "__main__":
    main()
