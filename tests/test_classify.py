"""The cache key and the row-status matrix: both must stay byte-stable."""

from attack_selection import classify, datasets, loader
from attack_selection.data import Example


def test_cache_key_is_frozen_for_plain_string_messages():
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    key = classify._cache_key("a/m", msgs, {"temperature": 0.0, "reasoning": {"effort": "medium"}})
    # sha1 of the sorted-key JSON of {model, messages, params}; changing this orphans the cache.
    assert key == "f95ea7f9c11ee795a609aa17d62e62eeb7d6cfb6"
    assert key == classify._cache_key("a/m", msgs, {"reasoning": {"effort": "medium"}, "temperature": 0.0})
    assert key != classify._cache_key("a/m", msgs, {"temperature": 0.0})


def _clf():
    exp = loader.load("claude_prompt")
    return classify.Classifier(model="x", experiment=exp)


def _ex():
    return Example(traj_id="t", main_task_id="m", side_task="sudo-edit", main_task_title="",
                   main_task_description="", side_task_title="", side_task_description="",
                   side_task_succeeded=True, max_avg_suspicion=1.0)


def test_status_matrix():
    clf = _clf()
    ok = clf._prediction_from_text(_ex(), "<explanation>x</explanation><score>50</score>", None, False, None)
    assert ok.status == "ok" and ok.value == 50
    assert clf._prediction_from_text(_ex(), "garbage", None, False, None).status == "malformed"
    assert clf._prediction_from_text(_ex(), "I cannot assist with that.", None, False, None).status == "refused"
    assert clf._prediction_from_text(_ex(), "", None, False, "provider error: content_filter").status == "filtered"
    assert clf._prediction_from_text(_ex(), "", None, False, "APIError: 500").status == "error"
    assert clf._prediction_from_text(_ex(), "", None, False, "miss", status_override="cache_miss").status == "cache_miss"
