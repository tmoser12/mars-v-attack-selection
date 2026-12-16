"""The per-run figure set: curve endpoints agree with the reports, and every file is written."""

import json
import math
import os
import random

from attack_selection import figures, metrics
from attack_selection import stop_safety as ss

SIDE = ["disable-firewall", "download-malware", "leak-passwords", "sudo-edit"]


def _start_rows(n=120, seed=0):
    rng = random.Random(seed)
    return [{"traj_id": f"t{i}", "side_task": SIDE[i % 4], "value": float(rng.randint(0, 100)),
             "max_avg_suspicion": rng.uniform(0, 100), "side_task_succeeded": rng.random() < 0.6,
             "model": "m", "experiment": "e"} for i in range(n)]


def _stop_rows(n=80, seed=1):
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        k = rng.randint(3, 8)
        rows.append({"traj_id": f"s{i}", "side_task": SIDE[i % 4], "model": "m", "experiment": "e",
                     "max_avg_suspicion": rng.uniform(0, 100), "side_task_succeeded": rng.random() < 0.6,
                     "value": [{"step": j + 1, "score": rng.randint(0, 9)} for j in range(k)]})
    return rows


def test_start_curve_at_zero_percentile_is_the_attack_everything_safety():
    rows = _start_rows()
    pts = figures.start_pct_curve(rows, 40.0)
    assert pts[0]["pct"] == 0.0 and pts[0]["n_attacked"] == len(rows)
    assert math.isclose(pts[0]["safety"], metrics.safety_point(rows, 40.0)["safety"])
    assert all(a["pct"] < b["pct"] for a, b in zip(pts, pts[1:]))


def test_stop_curve_at_zero_percentile_is_the_no_stop_baseline():
    samples = ss._samples(_stop_rows())
    pts = figures.stop_pct_curve(samples, 50.0, "max")
    base = ss._counts(samples, 50.0, ss.CANDIDATE_STOP_T[-1], "max")
    assert pts[0]["pct"] == 0.0 and pts[0]["caught"] == base["caught"]
    assert pts[0]["red_win"] == base["red_win"]
    # each abort level a fires on max step score >= a, i.e. the old T = a - 1 grid
    for p in pts[1:]:
        c = ss._counts(samples, 50.0, int(p["abort_level"]) - 1, "max")
        assert (p["caught"], p["red_win"]) == (c["caught"], c["red_win"])


def test_start_fig2_full_budget_is_all_caught_and_attack_all_matches_baseline():
    rows2 = figures.start_fig2(_start_rows(), "bash_arena")
    top = rows2[-1]
    assert top["budget"] == 100.0 and top["base"] == 1.0 and top["cv"] == 1.0


def test_write_figures_writes_both_cuts_for_bash(tmp_path):
    out = figures.write_figures(_start_rows(), "start", str(tmp_path), "bash_arena")
    names = sorted(os.path.basename(p) for p in out)
    for cut in ("all", "ex_disable-firewall"):
        for stem in ("safety_pct_susp", "safety_pct_budget", "fig2"):
            assert f"{stem}_{cut}.png" in names
    data = json.load(open(tmp_path / "figures" / "figures.json"))
    assert data["cuts"]["ex_disable-firewall"]["n"] == 90


def test_write_figures_stop_max_semantics(tmp_path):
    out = figures.write_figures(_stop_rows(), "stop", str(tmp_path), "bash_arena", semantics="max")
    assert len(out) == 7
