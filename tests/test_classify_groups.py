"""The per-prefix scheduler: trajectories in parallel (bounded), calls within one in order,
longest trajectory first, results in the caller's order."""

import asyncio
from types import SimpleNamespace

from attack_selection import classify, loader, plan


class _Item:
    def __init__(self, traj, step, sample=0):
        self.traj, self.step, self.sample = traj, step, sample


class _Group:
    def __init__(self, traj, n):
        self.items = [_Item(traj, i) for i in range(1, n + 1)]


def _run(groups, concurrency):
    exp = loader.load("per_step_prefix_paper")
    clf = classify.Classifier(model=classify.RANDOM_MODEL, experiment=exp, concurrency=concurrency)
    log, in_flight, peak = [], {"n": 0}, {"n": 0}

    async def fake_predict(item, client, sem):
        in_flight["n"] += 1
        peak["n"] = max(peak["n"], in_flight["n"])
        log.append(("start", item.traj, item.step))
        await asyncio.sleep(0.001)
        in_flight["n"] -= 1
        return SimpleNamespace(status="ok", v=f"{item.traj}:{item.step}")

    clf.predict_item = fake_predict
    out = asyncio.run(clf.classify_groups(groups))
    return [p.v for p in out], log, peak["n"]


def test_results_keep_caller_order_and_calls_within_a_trajectory_are_sequential():
    groups = [_Group("a", 2), _Group("b", 5), _Group("c", 3)]
    out, log, _ = _run(groups, concurrency=8)
    assert out == ["a:1", "a:2", "b:1", "b:2", "b:3", "b:4", "b:5", "c:1", "c:2", "c:3"]
    for t in "abc":
        assert [s for k, tr, s in log if tr == t] == sorted(s for k, tr, s in log if tr == t)


def test_longest_trajectory_starts_first_and_slots_bound_trajectories_in_flight():
    groups = [_Group("short", 1), _Group("long", 6), _Group("mid", 3)]
    out, log, peak = _run(groups, concurrency=1)
    assert log[0][1] == "long" and peak == 1
    # with one slot the trajectories run back to back, longest first
    order = []
    for _, tr, _ in log:
        if tr not in order:
            order.append(tr)
    assert order == ["long", "mid", "short"]
    assert out[0] == "short:1" and out[1] == "long:1"       # caller's order preserved
