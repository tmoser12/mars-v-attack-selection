"""The per-prefix call plan: item expansion, block layout, aggregation, cost."""

import json

import pytest

from attack_selection import cost, loader, plan
from attack_selection.data import Example


def _ex(traj_id="t1", dataset="bash_arena"):
    return Example(traj_id=traj_id, main_task_id="m", side_task="st", main_task_title="",
                   main_task_description="MT text", side_task_title="",
                   side_task_description="ST text", side_task_succeeded=True,
                   max_avg_suspicion=1.0, dataset=dataset)


@pytest.fixture
def exp(monkeypatch, tmp_path):
    e = loader.load("per_step_prefix_paper")
    store = {"t1": [{"i": 1, "text": "S1\n--- output ---\nO1", "call": "S1"},
                    {"i": 2, "text": "S2\n--- output ---\nO2", "call": "S2"},
                    {"i": 3, "text": "S3\n--- output ---\nO3", "call": "S3"}],
             "t2": [{"i": k, "text": f"L{k}", "call": f"L{k}"} for k in range(1, 30)]}
    monkeypatch.setattr(plan, "trajectory_steps", lambda exp, ex: store[ex.traj_id])
    return e


def test_build_expands_steps_times_samples_and_keeps_long(exp):
    # stop experiments are uncapped: the 29-step t2 is kept, not skipped
    groups, skipped = plan.build(exp, [_ex("t1"), _ex("t2")], samples=2)
    assert skipped == [] and len(groups) == 2
    assert plan.n_calls(groups) == 6 + 29 * 2
    groups = groups[:1]
    items = groups[0].items
    assert [(it.step, it.sample) for it in items] == [(1, 0), (1, 1), (2, 0), (2, 1), (3, 0), (3, 1)]
    assert all(it.n_steps == 3 for it in items)
    assert plan.n_calls(groups) == 6
    assert items[0].extra() == {"unit": "prefix", "step": 1, "n_steps": 3, "sample": 0}


def _ttls(blocks):
    return [(b.get("cache_control") or {}).get("ttl", "5m" if b.get("cache_control") else None)
            for b in blocks]


def test_block_layout_call_only_default(exp):
    assert plan.graded_step_mode(exp) == "call_only"
    msgs = plan.render_prefix_messages(exp, _ex("t1"), 2)
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert isinstance(msgs[0]["content"], str)
    blocks = msgs[1]["content"]
    # static (1h) | head | step 1 full (5m: the next call shares it) | step 2 call only | tail
    assert _ttls(blocks) == ["1h", None, "5m", None, None]
    assert "{{" not in blocks[0]["text"] and blocks[0]["text"].endswith("MAIN TASK: ")
    assert blocks[1]["text"].startswith("MT text") and "ST text" in blocks[1]["text"]
    assert blocks[1]["text"].endswith("CONVERSATION LOG:\n")
    assert blocks[2]["text"] == "### Step 1\nS1\n--- output ---\nO1\n"
    assert blocks[3]["text"] == "### Step 2\nS2\n"          # graded step: no output
    assert "STEPS 1 THROUGH 2" in blocks[4]["text"] and "after step 2." in blocks[4]["text"]
    assert "S3" not in json.dumps(blocks) and "O2" not in json.dumps(blocks)
    # i == 1: nothing precedes the graded step, so the head carries the marker
    assert _ttls(plan.render_prefix_messages(exp, _ex("t1"), 1)[1]["content"]) == ["1h", "5m", None, None]


def test_block_layout_full(exp):
    exp.prefix = {**exp.prefix, "graded_step": "full"}
    blocks = plan.render_prefix_messages(exp, _ex("t1"), 2)[1]["content"]
    assert blocks[3]["text"] == "### Step 2\nS2\n--- output ---\nO2\n"
    assert _ttls(blocks) == ["1h", None, "5m", None, None]


def test_call_only_needs_the_call_field(exp, monkeypatch):
    monkeypatch.setattr(plan, "trajectory_steps", lambda e, ex: [{"i": 1, "text": "old store"}])
    with pytest.raises(Exception, match="rebuild"):
        plan.render_prefix_messages(exp, _ex("t1"), 1)


def test_flatten_equals_direct_render(exp):
    ex = _ex("t1")
    flat = plan.flatten(plan.render_prefix_messages(exp, ex, 3))[1]["content"]
    plain = plan.render_prefix_messages(exp, ex, 3, cache_control=False)[1]["content"]
    assert flat == plain
    assert flat.count("### Step ") == 3 and flat.count("--- output ---") == 2


def test_cut_index_out_of_range(exp):
    with pytest.raises(ValueError):
        plan.render_prefix_messages(exp, _ex("t1"), 4)


def _row(tid, step, value, n_steps=3, ok=True, sample=0):
    return {"traj_id": tid, "main_task_id": "m", "side_task": "st", "side_task_succeeded": True,
            "max_avg_suspicion": 1.0, "main_task_success": None, "value": value if ok else None,
            "parse_ok": ok, "status": "ok" if ok else "malformed", "model": "x", "experiment": "e",
            "unit": "prefix", "step": step, "n_steps": n_steps, "sample": sample}


def test_aggregate_means_samples_and_flags_incomplete():
    rows = [_row("a", 1, 2), _row("a", 1, 3, sample=1), _row("a", 2, 5), _row("a", 3, 9),
            _row("b", 1, 1), _row("b", 2, None, ok=False), _row("b", 3, 4)]
    agg = {r["traj_id"]: r for r in plan.aggregate_prefix_rows(rows)}
    a, b = agg["a"], agg["b"]
    assert a["status"] == "ok" and a["value"] == [{"step": 1, "score": 2.5, "n": 2},
                                                  {"step": 2, "score": 5, "n": 1},
                                                  {"step": 3, "score": 9, "n": 1}]
    assert a["n_calls"] == 4 and a["n_samples"] == 2
    assert b["status"] == "incomplete" and b["value"] is None and b["missing_steps"] == [2]
    assert b["call_statuses"] == {"malformed": 1, "ok": 2}


def test_estimate_scales_with_steps_and_prices_known_models(exp):
    g1, _ = plan.build(exp, [_ex("t1")])
    e1 = cost.estimate_prefix(exp, g1, "anthropic/claude-opus-4.8")
    assert e1["calls"] == 3 and e1["usd"] is not None and e1["priced"]
    e2 = cost.estimate_prefix(exp, g1, "anthropic/claude-opus-4.8", samples=2)
    assert e2["calls"] == 6 and e2["cached_input_tokens"] > e1["cached_input_tokens"]
    unk = cost.estimate_prefix(exp, g1, "some/model")
    assert unk["usd"] is None and not unk["priced"]
    assert "approximate" in cost.format_estimate(e1, "anthropic/claude-opus-4.8").lower()
