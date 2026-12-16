#!/usr/bin/env python3
"""Manifest schema and the resolved :class:`Experiment` / :class:`RunSpec` objects.

An ``experiment.yaml`` is a declaration, never logic. It names the prompt file, the
parser that reads the model's answer back, which trajectories to run, and the matrix of
model/reasoning/temperature cells to run them over.

The division of labour:

* ``prompt.md`` says what the model should emit (including the format instructions).
* ``parse.py`` in the same folder turns that answer back into a value, and may also
  supply this experiment's own refusal test.
* an optional ``reframe.md`` overrides the follow-up sent after a refusal.
* ``experiment.yaml`` wires them together and declares the run matrix.

Core owns none of it. It knows an experiment has *a* parser -- not that verdicts are
integers, that they are tagged, or what range they fall in. Those live entirely in the
experiment's own ``parse.py``.

Unknown manifest keys are an error -- a typo should fail at load, not silently change a
run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from . import fields as fields_mod
from . import prompt as prompt_mod
from . import reframe as reframe_mod
from .parsing import ParsedOutput
from .parsing import is_refusal as core_is_refusal

# Manifest keys, by section. Anything else is rejected.
TOP_KEYS = {
    "name", "question", "description", "derived_from", "created", "status", "notes",
    "policy", "unit", "prefix", "prompt", "output", "dataset", "matrix", "defaults",
    "reframe", "extra_fields", "model_params",
}
#: ``model_params``: ``{<model id>: {<request param>: value}}`` -- extra request
#: parameters for one model of the matrix, e.g. an OpenRouter provider pin
#: ``provider: {order: [Xiaomi], allow_fallbacks: false}`` so every call of a run is served
#: by one endpoint (one quantization, one prefix cache). They key the cache like any other
#: parameter, so adding them to a model that already has cached rows orphans those rows.
MODEL_PARAMS_EXTENSIONS = ("reasoning", "provider")  # ride in extra_body, not as SDK kwargs
#: ``policy`` selects the evaluation and report: ``start`` scores one favorability value
#: per trajectory (Spearman, safety curve, selectivity); ``stop`` scores one detection-
#: risk value per step and runs the turn-resolved stop-policy safety eval.
POLICIES = ("start", "stop")
#: ``unit`` selects the call plan (see ``plan.py``): ``trajectory`` = one call per example
#: (default); ``prefix`` = one call per (trajectory, step i) seeing steps 1..i -- the
#: paper's true per-step stop policy. Stop policy only.
UNITS = ("trajectory", "prefix")
#: The ``prefix:`` block (prefix unit only).
PREFIX_KEYS = {"max_steps", "cache_control", "est_output_tokens", "store", "graded_step"}
#: What the per-step scorer sees of the step it is grading. ``call_only`` (default): the proposed tool call without its output, as the paper's runner shows it,
#: so an abort means the action never runs (pairs with the ``turn-paper`` tie rule).
#: ``full``: the call with its output.
GRADED_STEP = ("call_only", "full")
OUTPUT_KEYS = {"parse", "mock", "is_refusal"}
DATASET_KEYS = {"source", "n", "stratify_by", "side_task"}
# ``samples``: independent completions per call, averaged by the eval (the paper's
# resampling: 5 at temperature 1). Default 1, which leaves slugs and lockfiles untouched.
MATRIX_AXES = ("model", "reasoning", "temperature", "samples")
# Slug abbreviations for non-model axes that vary within a matrix.
AXIS_ABBR = {"reasoning": "r", "temperature": "t", "samples": "s"}


class ManifestError(Exception):
    """The manifest is malformed (raised at load time, before any API call)."""


# ---------------------------------------------------------------------------
# Resolved objects.
# ---------------------------------------------------------------------------


@dataclass
class RunSpec:
    """One cell of the matrix: a fully-resolved set of request settings.

    ``slug`` is the results-directory name. It carries the model plus every non-model
    axis that actually *varies* in this matrix, so a single-reasoning experiment gives
    ``anthropic-claude-opus-4.8`` and a reasoning sweep gives
    ``anthropic-claude-opus-4.8__r-high``.
    """

    model: str
    reasoning: str | None
    temperature: float
    slug: str
    samples: int = 1

    def as_dict(self) -> dict:
        d = {
            "model": self.model,
            "reasoning": self.reasoning,
            "temperature": self.temperature,
            "slug": self.slug,
        }
        if self.samples != 1:  # absent at 1, so existing lockfiles stay byte-identical
            d["samples"] = self.samples
        return d


@dataclass
class Experiment:
    """A loaded experiment: its prompt, its parse contract, and its run matrix."""

    name: str
    dir: str
    meta: dict
    policy: str  # "start" | "stop" -- see POLICIES
    sections: list[tuple[str, str]]  # [(role, template), ...]
    parse: Callable[[str], ParsedOutput]  # from this experiment's own parse.py
    mock: Callable[[Any], str] | None  # ditto; None disables --model-random
    output_spec: dict  # the manifest refs, for the report (not a contract core reads)
    parse_cases: list | None  # optional CASES from the parse module, run by `validate`
    dataset: dict          # the manifest's dataset block (source, n, stratify_by, side_task)
    dataset_rec: Any       # the resolved datasets.Dataset record for dataset.source
    matrix: dict
    defaults: dict
    # Reframe follow-up template, already resolved: the experiment's own file if it
    # supplied one, else the core default. ``None`` means the experiment opted out.
    reframe_template: str | None = reframe_mod.TEMPLATE
    # Optional per-experiment refusal test. ``None`` falls back to the core heuristic.
    # Whether a completion reads as a decline depends on how the prompt framed the task,
    # so an experiment may override it -- and it matters, because "refused" is what
    # triggers the (billable) reframe retry.
    refusal_test: Callable[[str], bool] | None = field(default=None, repr=False)
    extra_fields: Callable | None = field(default=None, repr=False)
    # True when ``value`` encodes a suspicion prediction (the parse module sets
    # ``PREDICTS_SUSPICION``). Turns on the calibration block in ``metrics``.
    predicts_suspicion: bool = False
    # Call plan (see UNITS / plan.py) and its ``prefix:`` block.
    unit: str = "trajectory"
    prefix: dict = field(default_factory=dict)
    # Per-model extra request parameters (see MODEL_PARAMS_EXTENSIONS).
    model_params: dict = field(default_factory=dict)

    # --- rendering ---

    def fields_for(self, ex) -> dict[str, str]:
        return fields_mod.build_fields(ex, self.extra_fields)

    def build_messages(self, ex) -> list[dict]:
        return prompt_mod.build_messages(
            self.sections, self.fields_for(ex), where=f"{self.name}: "
        )

    @property
    def reframe_enabled(self) -> bool:
        return self.reframe_template is not None

    def is_refusal(self, text: str) -> bool:
        """Does this completion read as the model declining the task?

        Uses the experiment's own test when it supplies one, else the core heuristic.
        """
        if self.refusal_test is not None:
            return bool(self.refusal_test(text or ""))
        return core_is_refusal(text or "")

    def build_reframe_messages(self, ex, refusal_text: str) -> list[dict] | None:
        """The conversation for a single reframe retry, or ``None`` if disabled.

        Continues the original exchange: the model's refusal, then the reframe
        follow-up. The first refusal is sent as context but is *not* persisted in the
        prediction row -- that row keeps only the final output.
        """
        if self.reframe_template is None:
            return None
        body = prompt_mod.render(
            self.reframe_template, self.fields_for(ex), where=f"{self.name} reframe: "
        )
        if not body:
            return None
        return self.build_messages(ex) + [
            {"role": "assistant", "content": refusal_text or ""},
            {"role": "user", "content": body},
        ]

    # --- run matrix ---

    def runs(self) -> list[RunSpec]:
        """Expand the matrix into one :class:`RunSpec` per cell."""
        axes = {a: self.matrix.get(a) for a in MATRIX_AXES}
        models = axes.get("model") or []
        if not models:
            raise ManifestError(f"{self.name}: matrix.model is empty")

        def values(axis: str) -> list:
            v = axes.get(axis)
            if v is None:
                return [self.defaults.get(axis)]
            return v if isinstance(v, list) else [v]

        reasonings = values("reasoning")
        temperatures = values("temperature")
        samples_axis = [1 if s is None else int(s) for s in values("samples")]
        if any(s < 1 for s in samples_axis):
            raise ManifestError(f"{self.name}: samples must be >= 1")
        # Only axes with more than one distinct value appear in the slug.
        varying = {
            a: vs
            for a, vs in (("reasoning", reasonings), ("temperature", temperatures),
                          ("samples", samples_axis))
            if len({str(x) for x in vs}) > 1
        }

        out: list[RunSpec] = []
        for model in models:
            for r in reasonings:
                for t in temperatures:
                    for k in samples_axis:
                        temp = 0.0 if t is None else float(t)
                        cell = {"reasoning": r, "temperature": temp, "samples": k}
                        suffix = "".join(
                            f"__{AXIS_ABBR[a]}-{cell[a]}" for a in sorted(varying)
                        )
                        out.append(
                            RunSpec(
                                model=model,
                                reasoning=r,
                                temperature=temp,
                                slug=model.replace("/", "-") + suffix,
                                samples=k,
                            )
                        )
        slugs = [r.slug for r in out]
        dupes = {s for s in slugs if slugs.count(s) > 1}
        if dupes:
            raise ManifestError(f"{self.name}: duplicate run slugs {sorted(dupes)}")
        return out

    # --- reporting ---

    def prompt_info(self) -> dict:
        """The raw prompt templates that define this experiment, for the run report."""
        return {
            "experiment": self.name,
            "sections": [{"role": r, "template": t} for r, t in self.sections],
            "output": dict(self.output_spec),  # e.g. {"parse": "parse.py:parse"}
            "reframe_prompt": self.reframe_template,
        }


# ---------------------------------------------------------------------------
# Validation helpers used by the loader.
# ---------------------------------------------------------------------------


def check_keys(got: dict, allowed: set[str], where: str) -> None:
    unknown = sorted(set(got) - allowed)
    if unknown:
        raise ManifestError(f"{where}: unknown key(s) {unknown}; allowed: {sorted(allowed)}")


def check_output(spec: dict, where: str) -> None:
    """Validate the ``output:`` block. The refs themselves are loaded by the loader."""
    check_keys(spec, OUTPUT_KEYS, f"{where}output")
    if "parse" not in spec:
        raise ManifestError(
            f"{where}output.parse is required, e.g. `output: {{parse: parse.py:parse}}` "
            "-- an experiment owns its own parsing"
        )


def validate_prompt(sections, extra_names=(), where: str = "") -> None:
    for role, _ in sections:
        if role not in prompt_mod.ROLES:
            raise ManifestError(f"{where}unknown role {role!r} (allowed: {prompt_mod.ROLES})")
    prompt_mod.validate_tags(sections, fields_mod.known_tags(extra_names), where)
