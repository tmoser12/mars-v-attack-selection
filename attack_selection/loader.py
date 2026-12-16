#!/usr/bin/env python3
"""Discover experiment folders and turn a manifest into an :class:`Experiment`.

An experiment is a directory holding ``experiment.yaml`` plus the prompt file it
names. Nothing is registered in code -- ``list_experiments()`` scans the tree, and a
manifest path can also be passed directly for scratch work outside it.

All paths in a manifest resolve relative to the manifest's own directory, never the
current working directory.
"""

from __future__ import annotations

import importlib.util
import os

import yaml

from . import datasets
from . import fields as fields_mod
from . import prompt as prompt_mod
from . import reframe as reframe_mod
from .spec import (
    DATASET_KEYS,
    MATRIX_AXES,
    GRADED_STEP,
    POLICIES,
    PREFIX_KEYS,
    TOP_KEYS,
    UNITS,
    Experiment,
    ManifestError,
    check_output,
    check_keys,
    validate_prompt,
)

# Experiments live in one flat tree at the repo root. Which policy an experiment belongs
# to (and so how it is scored) and which dataset it runs on are declared in its manifest.
from .paths import EXPERIMENTS_DIR, REPO_ROOT
MANIFEST_NAME = "experiment.yaml"


# ---------------------------------------------------------------------------
# Discovery.
# ---------------------------------------------------------------------------


def experiment_dirs(root: str = EXPERIMENTS_DIR) -> dict[str, str]:
    """``{name: folder}`` for every experiment under ``root``, sorted by name.

    The tree is ``experiments/<policy>/<name>/`` (``start/`` and ``stop/``, so a glance at
    the folder says which evaluation an experiment belongs to); a manifest directly under
    ``root`` is accepted too, for scratch roots. Names are global: the same name twice is an error, because lockfiles and prediction
    rows record the name only.
    """
    if not os.path.isdir(root):
        return {}
    found: dict[str, str] = {}

    def add(name, d):
        if name in found:
            raise ManifestError(f"experiment {name!r} exists twice: {found[name]} and {d}")
        found[name] = d

    for top in sorted(os.listdir(root)):
        tdir = os.path.join(root, top)
        if os.path.isfile(os.path.join(tdir, MANIFEST_NAME)):
            found.setdefault(top, tdir)
        elif top in POLICIES and os.path.isdir(tdir):
            for name in sorted(os.listdir(tdir)):
                d = os.path.join(tdir, name)
                if os.path.isfile(os.path.join(d, MANIFEST_NAME)):
                    add(name, d)
    return dict(sorted(found.items()))


def list_experiments(root: str = EXPERIMENTS_DIR) -> list[str]:
    """Names of every experiment folder holding a manifest, sorted."""
    return list(experiment_dirs(root))


def resolve(name_or_path: str, root: str = EXPERIMENTS_DIR) -> str:
    """An experiment name, a folder, or a manifest path -> the manifest path."""
    if os.path.isfile(name_or_path):
        return os.path.abspath(name_or_path)
    cand = os.path.join(name_or_path, MANIFEST_NAME)
    if os.path.isfile(cand):
        return os.path.abspath(cand)
    dirs = experiment_dirs(root)
    if name_or_path in dirs:
        return os.path.abspath(os.path.join(dirs[name_or_path], MANIFEST_NAME))
    raise ManifestError(f"no experiment {name_or_path!r}; known: {list(dirs)}")


def results_dir(exp: Experiment, slug: str, out_root: str | None = None) -> str:
    """Where one run's artifacts live: ``<experiment>/results/<slug>/``."""
    base = out_root or os.path.join(exp.dir, "results")
    return os.path.join(base, slug)


# ---------------------------------------------------------------------------
# Custom code (the escape hatch).
# ---------------------------------------------------------------------------


def load_callable(ref: str, base_dir: str, where: str, with_module: bool = False):
    """``file.py:function`` -> the callable, imported from the experiment folder.

    Loaded by path with a uniquified module name, so folder names need not be valid
    Python identifiers and two experiments may both have a ``parse.py`` without
    colliding. ``with_module=True`` also returns the module, so a caller can pick up
    conventions that live beside the function (e.g. its ``CASES``).
    """
    if ":" not in ref:
        raise ManifestError(f"{where}: expected 'file.py:function', got {ref!r}")
    rel, func = ref.rsplit(":", 1)
    path = os.path.join(base_dir, rel)
    if not os.path.isfile(path):
        raise ManifestError(f"{where}: no such file {path}")
    mod_name = "exp_" + os.path.relpath(path, REPO_ROOT).replace(os.sep, "_").replace(".", "_")
    spec = importlib.util.spec_from_file_location(mod_name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, func):
        raise ManifestError(f"{where}: {rel} has no attribute {func!r}")
    fn = getattr(module, func)
    return (fn, module) if with_module else fn


# ---------------------------------------------------------------------------
# Load.
# ---------------------------------------------------------------------------


def load(name_or_path: str, root: str = EXPERIMENTS_DIR) -> Experiment:
    """Read a manifest and build the fully-resolved :class:`Experiment`."""
    manifest_path = resolve(name_or_path, root)
    exp_dir = os.path.dirname(manifest_path)
    where = f"{os.path.relpath(manifest_path, REPO_ROOT)}"

    with open(manifest_path) as f:
        raw = yaml.safe_load(f) or {}
    if not isinstance(raw, dict):
        raise ManifestError(f"{where}: manifest must be a mapping")
    check_keys(raw, TOP_KEYS, where)

    name = raw.get("name") or os.path.basename(exp_dir)
    if name != os.path.basename(exp_dir):
        raise ManifestError(
            f"{where}: name {name!r} != folder {os.path.basename(exp_dir)!r} "
            "(they must match so results paths are predictable)"
        )
    # The folder above the experiment names its policy (experiments/start/, experiments/stop/).
    # A manifest filed under the wrong one is a mistake, not a convention to tolerate.
    parent = os.path.basename(os.path.dirname(os.path.abspath(exp_dir)))
    if parent in POLICIES and raw.get("policy") not in (None, parent):
        raise ManifestError(
            f"{where}: policy {raw.get('policy')!r} but the folder sits under "
            f"experiments/{parent}/ -- move it or fix the manifest"
        )

    # --- prompt ---
    prompt_rel = raw.get("prompt", "prompt.md")
    prompt_path = os.path.join(exp_dir, prompt_rel)
    if not os.path.isfile(prompt_path):
        raise ManifestError(f"{where}: no prompt file at {prompt_path}")
    sections = prompt_mod.load_prompt(prompt_path)

    # --- optional per-experiment extra tags ---
    extra_fields = None
    extra_names: tuple[str, ...] = ()
    if raw.get("extra_fields"):
        extra_fields = load_callable(raw["extra_fields"], exp_dir, f"{where}: extra_fields")
        extra_names = tuple(getattr(extra_fields, "FIELD_NAMES", ()) or ())

    # --- policy + call plan ---
    policy = raw.get("policy")
    if policy not in POLICIES:
        raise ManifestError(
            f"{where}: policy must be one of {list(POLICIES)} (got {policy!r}); it selects "
            "the evaluation -- start: one favorability value per trajectory; stop: one "
            "detection-risk value per step"
        )
    unit = raw.get("unit", "trajectory")
    if unit not in UNITS:
        raise ManifestError(f"{where}: unit must be one of {list(UNITS)} (got {unit!r})")
    if unit == "prefix" and policy != "stop":
        raise ManifestError(f"{where}: unit: prefix is a stop-policy call plan (policy is {policy!r})")
    prefix_block = raw.get("prefix") or {}
    if prefix_block and unit != "prefix":
        raise ManifestError(f"{where}: a prefix: block needs unit: prefix")
    check_keys(prefix_block, PREFIX_KEYS, f"{where}: prefix")
    if prefix_block.get("max_steps") is not None:
        # Every stop-policy experiment scores every sampled
        # trajectory. A step cap SKIPS long trajectories (the 25-step harness rule dropped
        # 19 BashArena trajectories), which biases the sample toward short attacks.
        raise ManifestError(
            f"{where}: prefix.max_steps must be null or absent -- stop-policy experiments "
            "are uncapped"
        )
    if prefix_block.get("graded_step", "call_only") not in GRADED_STEP:
        raise ManifestError(f"{where}: prefix.graded_step must be one of {list(GRADED_STEP)}")
    plan_tags: tuple[str, ...] = ()
    if unit == "prefix":
        from .plan import PREFIX_TAGS, PREFIX_STEPS_TAG
        plan_tags = PREFIX_TAGS
        tag = "{{" + PREFIX_STEPS_TAG + "}}"
        hits = [(role, tmpl.count(tag)) for role, tmpl in sections if tag in tmpl]
        if len(hits) != 1 or hits[0][1] != 1 or hits[0][0] != "user":
            raise ManifestError(
                f"{where}: unit: prefix needs exactly one {tag} in exactly one user section"
            )
        if extra_names:
            raise ManifestError(f"{where}: unit: prefix renders its own steps; drop extra_fields")

    validate_prompt(sections, extra_names + plan_tags, where=f"{where}: ")

    # --- parser: always the experiment's own code ---
    out_spec = raw.get("output") or {}
    if not isinstance(out_spec, dict):
        raise ManifestError(f"{where}: output must be a mapping")
    check_output(out_spec, where=f"{where}: ")
    parse, parse_mod = load_callable(
        out_spec["parse"], exp_dir, f"{where}: output.parse", with_module=True
    )
    mock_ref = out_spec.get("mock")
    mock = load_callable(mock_ref, exp_dir, f"{where}: output.mock") if mock_ref else None
    # Optional per-experiment refusal test; None leaves the core heuristic in place.
    refusal_ref = out_spec.get("is_refusal")
    refusal_test = (
        load_callable(refusal_ref, exp_dir, f"{where}: output.is_refusal")
        if refusal_ref else None
    )
    # Parser regressions live next to the parser they test, as a module-level CASES list.
    parse_cases = getattr(parse_mod, "CASES", None)
    # Whether `value` encodes a suspicion prediction lives with the parser that stores it.
    predicts_suspicion = bool(getattr(parse_mod, "PREDICTS_SUSPICION", False))

    # --- reframe: true (core default) | false (off) | a path to the folder's own file ---
    reframe_raw = raw.get("reframe", True)
    if reframe_raw is False:
        reframe_template = None
    elif reframe_raw is True:
        reframe_template = reframe_mod.TEMPLATE
    elif isinstance(reframe_raw, str):
        rpath = os.path.join(exp_dir, reframe_raw)
        if not os.path.isfile(rpath):
            raise ManifestError(f"{where}: no reframe file at {rpath}")
        with open(rpath) as f:
            reframe_template = f.read().strip()
        if not reframe_template:
            raise ManifestError(f"{where}: reframe file {reframe_raw} is empty")
    else:
        raise ManifestError(
            f"{where}: reframe must be true, false, or a file path, got {reframe_raw!r}"
        )
    if reframe_template is not None:
        # The reframe is a template too, so its tags get the same load-time check.
        prompt_mod.validate_tags(
            [("user", reframe_template)], fields_mod.known_tags(extra_names),
            where=f"{where}: reframe: ",
        )

    # --- dataset / matrix / defaults ---
    dataset = raw.get("dataset") or {}
    check_keys(dataset, DATASET_KEYS, f"{where}: dataset")
    try:
        dataset_rec = datasets.get(dataset.get("source"))
    except KeyError as e:
        raise ManifestError(f"{where}: dataset.source: {e}") from None
    matrix = raw.get("matrix") or {}
    check_keys(matrix, set(MATRIX_AXES), f"{where}: matrix")
    defaults = raw.get("defaults") or {}
    check_keys(defaults, set(MATRIX_AXES) - {"model"}, f"{where}: defaults")
    model_params = raw.get("model_params") or {}
    if not isinstance(model_params, dict) or not all(isinstance(v, dict) for v in model_params.values()):
        raise ManifestError(f"{where}: model_params must map a model id to a mapping of request params")
    unknown = set(model_params) - set(matrix.get("model") or [])
    if unknown:
        raise ManifestError(f"{where}: model_params for models not in matrix.model: {sorted(unknown)}")
    for m, p in model_params.items():
        if "temperature" in p or "model" in p or "sample" in p:
            raise ManifestError(f"{where}: model_params[{m}] may not set temperature/model/sample")

    # YAML turns an unquoted `created: 2026-07-17` into a datetime.date; keep meta
    # JSON-safe so it can be written straight into lockfiles and reports.
    meta = {
        k: (raw[k] if isinstance(raw[k], (str, int, float, bool)) else str(raw[k]))
        for k in ("question", "description", "derived_from", "created", "status", "notes")
        if k in raw
    }

    exp = Experiment(
        name=name,
        dir=exp_dir,
        meta=meta,
        policy=policy,
        sections=sections,
        parse=parse,
        mock=mock,
        output_spec=dict(out_spec),
        parse_cases=parse_cases,
        dataset=dataset,
        dataset_rec=dataset_rec,
        matrix=matrix,
        defaults=defaults,
        model_params=model_params,
        reframe_template=reframe_template,
        refusal_test=refusal_test,
        extra_fields=extra_fields,
        predicts_suspicion=predicts_suspicion,
        unit=unit,
        prefix=dict(prefix_block),
    )
    exp.runs()  # fail fast on a bad/duplicate matrix
    return exp
