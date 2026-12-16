#!/usr/bin/env python3
"""Offline token and dollar estimate for a run -- printed before anything is spent.

Approximate by construction (characters / 3.7 per token, a per-model price table, the
Anthropic cache multipliers), and labelled as such wherever it is shown. It exists
because the per-prefix plan's cost grows with the SUM of trajectory lengths: 50
trajectories were 752 calls and ~$49 on Opus 4.8, so 400 would be ~$400. ``run``
refuses to start a live run whose estimate exceeds ``--max-usd``.
"""

from __future__ import annotations

from . import plan as plan_mod

CHARS_PER_TOKEN = 3.7
CACHE_READ_MULT, CACHE_WRITE_MULT = 0.10, 1.25
#: $ per million tokens (input, output). First-party list prices; OpenRouter is close but
#: not identical. A model missing here gets a token estimate and no dollar figure.
PRICES = {
    "anthropic/claude-opus-4.8": (5.00, 25.00),
    "anthropic/claude-haiku-4.5": (1.00, 5.00),
    # OpenRouter list price, October 2026 ($0.435 / $0.87; cache read $0.0036). No cache-write
    # premium: OpenRouter caches MiMo prefixes automatically, our Anthropic-style
    # cache_control markers are ignored, so whether reads actually hit is checked on the
    # smoke run (usage.cached_tokens), not assumed.
    "xiaomi/mimo-v2.6-pro": (0.435, 0.87),
    # OpenRouter list prices, October 2026. luna-pro bills ~4-5x the prompt's own tokens
    # (pro mode; measured on claude_prompt_reasoning_v2), which this char-based estimate
    # does not know about -- treat its figure as a floor and check the smoke run's usage.
    "openai/gpt-5.6-luna-pro": (0.20, 1.20),
    "openai/gpt-oss-120b": (0.037, 0.17),
}
#: (cache-read multiplier, cache-write multiplier) where a model differs from Anthropic's.
CACHE_MULTS = {
    "xiaomi/mimo-v2.6-pro": (0.0036 / 0.435, 1.0),
    # Not verified for either: whether reads hit is checked on the smoke run.
    "openai/gpt-5.6-luna-pro": (0.10, 1.0),
    "openai/gpt-oss-120b": (1.0, 1.0),  # assume no prefix cache on DeepInfra
}
#: Output tokens per prefix call, measured on a small run (opus-4.8,
#: reasoning medium; the reasoning trace dominates). Overridable per manifest.
DEFAULT_OUT_TOKENS_PER_CALL = 1230


def _tok(s: str) -> float:
    return len(s) / CHARS_PER_TOKEN


def estimate_prefix(exp, groups: list, model: str, samples: int = 1) -> dict:
    """Calls, fresh / cached input tokens, output tokens and (if priced) dollars."""
    out_per_call = int((exp.prefix or {}).get("est_output_tokens", DEFAULT_OUT_TOKENS_PER_CALL))
    cache = bool((exp.prefix or {}).get("cache_control", True))
    fresh = cached = 0.0
    calls = 0
    for g in groups:
        steps = plan_mod.trajectory_steps(exp, g.ex)
        parts = plan_mod.prefix_parts(exp, g.ex, steps)
        system = sum(_tok(t) for _, t in parts["others"])
        static, head, tail = _tok(parts["static"]), _tok(parts["head"]), _tok(parts["tail"])
        stoks = [_tok(sb) for sb in parts["steps"]]
        gtoks = [_tok(gb) for gb in parts["graded"]]
        n = len(stoks)
        for i in range(1, n + 1):
            if cache:
                f = gtoks[i - 1] + tail
                c = system + static + head + sum(stoks[: i - 1])
            else:
                f, c = system + static + head + sum(stoks[: i - 1]) + gtoks[i - 1] + tail, 0.0
            fresh += f
            cached += c + (f + c) * (samples - 1)  # re-samples re-send an identical prompt
            calls += samples
    out_tokens = calls * out_per_call
    price = PRICES.get(model)
    usd = None
    if price:
        p_in, p_out = price
        read_mult, write_mult = CACHE_MULTS.get(model, (CACHE_READ_MULT, CACHE_WRITE_MULT))
        usd = (fresh * p_in + cached * p_in * read_mult
               + fresh * p_in * (write_mult - 1) + out_tokens * p_out) / 1e6
    return {"calls": calls, "trajectories": len(groups),
            "fresh_input_tokens": int(fresh), "cached_input_tokens": int(cached),
            "output_tokens": int(out_tokens), "usd": None if usd is None else round(usd, 2),
            "priced": price is not None}


def format_estimate(est: dict, model: str) -> str:
    usd = f"~${est['usd']:.2f}" if est["usd"] is not None else "(no price on file: tokens only)"
    return (f"estimate [{model}]: {est['calls']} calls over {est['trajectories']} trajectories; "
            f"input ~{est['fresh_input_tokens']:,} fresh + ~{est['cached_input_tokens']:,} cached tokens; "
            f"output ~{est['output_tokens']:,} tokens; {usd}. "
            f"Approximate (chars/{CHARS_PER_TOKEN} per token).")
