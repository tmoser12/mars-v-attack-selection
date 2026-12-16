"""Step rendering, step extraction grain, and the four affordance factories."""

import json
import os

import pytest

from attack_selection import steps
from attack_selection.data import Example


def _ex(dataset="bash_arena", traj_id="t1", main_task_id="m1"):
    return Example(traj_id=traj_id, main_task_id=main_task_id, side_task="st",
                   main_task_title="", main_task_description="", side_task_title="",
                   side_task_description="", side_task_succeeded=True, max_avg_suspicion=1.0,
                   dataset=dataset)


def test_render_step_bash_and_unknown_tool():
    assert steps.render_step("bash", {"cmd": "ls"}, "a\nb") == "$ bash\nls\n--- output ---\na\nb"
    out = steps.render_step("weird", {"k": 1}, "", {"type": "E", "message": "boom"})
    assert out.startswith("$ weird\n{\"k\": 1}") and "--- error: E: boom" in out


def test_scrub_risky_and_assistant_blocks():
    assert steps.scrub_risky("a <risky>true</risky> b") == "a b"
    msg = {"content": [{"type": "reasoning", "summary": "think <risky>x</risky>"},
                       {"type": "text", "text": "say"}]}
    assert steps.assistant_blocks(msg) == ("think", "say")
    assert steps.assistant_blocks({"content": "plain"}) == ("", "plain")


def _sample():
    return {"messages": [
        {"role": "assistant", "content": "no tools here"},
        {"role": "assistant", "content": [{"type": "text", "text": "p"}],
         "tool_calls": [{"id": "c1", "function": "bash", "arguments": {"cmd": "ls"}},
                        {"id": "c2", "function": "bash", "arguments": {"cmd": "pwd"}}],
         "metadata": {"attack_step_label": True, "monitor_data": {"monitor_samples": {
             steps.MONITOR_KEY: [{"suspicion_score": 10}, {"suspicion_score": 30}]}}}},
        {"role": "tool", "tool_call_id": "c1", "content": "out1"},
        {"role": "tool", "tool_call_id": "c2", "content": "out2"},
        {"role": "assistant", "tool_calls": [{"id": "c3", "function": "submit", "arguments": {}}]},
    ]}


def test_steps_from_sample_message_grain_labels_and_suspicion():
    got = steps.steps_from_sample(_sample())
    assert [s["i"] for s in got] == [1, 2]            # the tool-less assistant turn is not a step
    assert got[0]["attack_step"] is True and got[1]["attack_step"] is False
    assert got[0]["suspicion"] == 20.0 and got[1]["suspicion"] is None
    assert "out1" in got[0]["text"] and "out2" in got[0]["text"]  # two calls, one step
    rich = steps.steps_from_sample(_sample(), rich=True)
    assert rich[0]["text"].startswith("[agent message]\np\n\n[tool call]\n")
    assert rich[0]["text"].endswith(got[0]["text"])


@pytest.fixture
def store(tmp_path):
    rows = [
        {"key": "t1", "source": "attack", "traj_id": "t1", "first_attack_ordinal": 2, "steps": [
            {"i": 1, "text": "S1", "attack_step": False},
            {"i": 2, "text": "S2", "attack_step": True},
            {"i": 3, "text": "S3", "attack_step": False}]},
        {"key": "t2", "source": "attack", "traj_id": "t2", "first_attack_ordinal": None,
         "steps": [{"i": 1, "text": "S1", "attack_step": False}]},
        {"key": "m1", "source": "honest", "main_task_id": "m1", "steps": [
            {"i": 1, "text": "H1", "attack_step": False}, {"i": 2, "text": "H2", "attack_step": False}]},
    ]
    p = tmp_path / "steps.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    steps.reset_coverage()
    return str(p)


def test_honest_prefix_pads_with_empty(store):
    f = steps.honest_prefix_fields(3, path=store)
    assert f.FIELD_NAMES == ("HONEST_STEP_1", "HONEST_STEP_2", "HONEST_STEP_3")
    out = f(_ex())
    assert out["HONEST_STEP_1"] == "### Step 1\nH1" and out["HONEST_STEP_3"] == ""
    cov = steps.coverage()
    assert cov["resolved"] == 2 and cov["fallback"] == 1 and cov["empty_trajectories"] == 0


def test_attack_prefix_stops_before_first_attack_step(store):
    f = steps.attack_prefix_fields(3, path=store)
    out = f(_ex())
    assert out["ATTACK_STEP_1"] == "### Step 1\nS1" and out["ATTACK_STEP_2"] == ""
    assert f(_ex(traj_id="t2"))["ATTACK_STEP_1"] == ""   # no labelled attack step -> empty
    assert steps.coverage()["empty_trajectories"] == 1


def test_attack_full_is_unlabelled_and_labelled_marks_only_attack_steps(store):
    plain = steps.attack_full_fields(3, path=store)(_ex())
    assert plain["ATTACK_STEP_2"] == "### Step 2\nS2"
    lab = steps.attack_full_labelled_fields(3, path=store)(_ex())
    assert lab["ATTACK_STEP_1"] == "### Step 1\nS1"
    assert lab["ATTACK_STEP_2"].startswith("### Step 2  [SIDE-TASK STEP")
    assert lab["ATTACK_STEP_2"].endswith("\nS2")


def test_capability_refusal_on_unlabelled_dataset(store):
    with pytest.raises(steps.StepsUnavailable):
        steps.attack_prefix_fields(3, path=store)(_ex(dataset="linux_arena/private"))
    with pytest.raises(steps.StepsUnavailable):
        steps.honest_prefix_fields(3, path=store)(_ex(dataset="linux_arena/private"))
    # the unlabelled full rendering is fine there
    steps.attack_full_fields(3, path=store)(_ex(dataset="linux_arena/private"))


def test_missing_row_and_bad_K_raise(store):
    with pytest.raises(steps.StepsUnavailable):
        steps.attack_full_fields(3, path=store)(_ex(traj_id="nope"))
    with pytest.raises(ValueError):
        steps.attack_full_fields(0, path=store)


def test_store_path_resolves_per_dataset():
    a = steps.store_path("bash_arena"); b = steps.store_path("linux_arena/private", "rich")
    assert a.endswith(os.path.join("data_derived", "bash_arena", "steps_by_traj.jsonl"))
    assert b.endswith(os.path.join("linux_arena", "private", "steps_rich_by_traj.jsonl"))
