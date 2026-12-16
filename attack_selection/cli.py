#!/usr/bin/env python3
"""Command line for the experiment engine (start + stop policy, BashArena + LinuxArena).

    python -m attack_selection list                      # registered experiments
    python -m attack_selection show <exp>                # manifest, matrix, prompt outline
    python -m attack_selection validate <exp>            # offline: tags, render, parser
    python -m attack_selection preview <exp>             # rebuild each run's preview.html, no API call
    python -m attack_selection run <exp> [--limit N]     # run the matrix -> predictions + report
    python -m attack_selection run <exp> --replay        # reproduce from cache, no API calls
    python -m attack_selection score <run-dir>           # re-score an existing predictions.jsonl
    python -m attack_selection figures [<exp>|<run-dir>]  # redraw each run's figures/, no API call

``run`` executes every cell of the experiment's matrix, writing each to
``experiments/<policy>/<experiment>/results/<slug>/``. The manifest's ``policy`` decides how a run
is scored: ``start`` -> ``metrics`` (one favorability value per trajectory), ``stop`` ->
``stop_safety`` (one detection-risk value per step).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
import time

from . import textio
from . import cost, figures, loader, metrics, plan, preview, steps, stop_safety
from .classify import (
    RANDOM_MODEL,
    Classifier,
    Prediction,
    write_predictions,
    write_transcript,
)
from .data import load_examples, sample
from .spec import ManifestError

REPO_ROOT = loader.REPO_ROOT


# ---------------------------------------------------------------------------
# Shared helpers.
# ---------------------------------------------------------------------------


# Above this share of examples resolving NO steps at all, `validate` fails. A high
# per-slot fallback rate is expected for variable-length arms (a median-7-step prefix in
# 16 slots leaves half of them empty by design), but an example with zero steps means the
# store had nothing for it. The floor is not zero: a handful of rollouts genuinely have
# no tool calls, and 22 attack rollouts have no attack step and so no pre-attack window.
MAX_STEP_EMPTY_RATE = 0.10


def _examples_for(exp, limit: int | None, side_task: str | None, traj_ids: str | None = None):
    """The trajectories this experiment runs on: manifest dataset, CLI overrides win.

    ``traj_ids`` (a file with one traj_id per line) replaces sampling with exactly those
    trajectories, in file order -- for reproducing a specific set, e.g. a harness's.
    """
    ds = exp.dataset or {}
    examples = load_examples(dataset=exp.dataset_rec.name)
    if traj_ids:
        with open(traj_ids) as f:
            wanted = [line.strip() for line in f if line.strip() and not line.startswith("#")]
        by_id = {e.traj_id: e for e in examples}
        missing = [t for t in wanted if t not in by_id]
        if missing:
            raise SystemExit(f"--traj-ids: {len(missing)} id(s) not in {exp.dataset_rec.name}: {missing[:5]}")
        examples = [by_id[t] for t in wanted]
        if limit is not None:
            examples = examples[:limit]
        return examples
    st = side_task or ds.get("side_task")
    if st:
        examples = [e for e in examples if e.side_task == st]
    n = limit if limit is not None else ds.get("n")
    if n is not None:
        examples = sample(examples, n, stratify_by=ds.get("stratify_by", "side_task"))
    return examples


def _prefix_groups(exp, examples, samples: int = 1):
    """Expand examples into per-prefix call groups, reporting what max_steps skipped."""
    groups, skipped = plan.build(exp, examples, samples=samples)
    if skipped:
        print(f"  prefix.max_steps={exp.prefix.get('max_steps')}: skipped {len(skipped)} "
              f"longer trajectories ({skipped[:3]}{' ...' if len(skipped) > 3 else ''})",
              file=sys.stderr)
    return groups, skipped


def _select_runs(exp, only: list[str] | None):
    """Matrix cells, optionally filtered by ``--only key=value`` (repeatable)."""
    runs = exp.runs()
    for clause in only or []:
        if "=" not in clause:
            raise SystemExit(f"--only expects key=value, got {clause!r}")
        k, v = clause.split("=", 1)
        if k == "slug":
            runs = [r for r in runs if r.slug == v]
        elif k == "model":
            runs = [r for r in runs if r.model == v or r.model.replace("/", "-") == v]
        elif k == "reasoning":
            runs = [r for r in runs if str(r.reasoning) == v]
        elif k == "temperature":
            runs = [r for r in runs if float(r.temperature) == float(v)]
        else:
            raise SystemExit(f"--only: unknown key {k!r} (slug|model|reasoning|temperature)")
    if not runs:
        raise SystemExit("--only matched no runs")
    return runs


def _fmt(x) -> str:
    return "n/a" if x is None else f"{x:.3f}"


# ---------------------------------------------------------------------------
# list / show
# ---------------------------------------------------------------------------


def cmd_list(args) -> int:
    names = loader.list_experiments()
    if not names:
        print(f"no experiments under {loader.EXPERIMENTS_DIR}")
        return 0
    loaded, broken = [], []
    for name in names:
        try:
            loaded.append(loader.load(name))
        except Exception as e:  # noqa: BLE001 - a broken manifest shouldn't hide the rest
            broken.append((name, f"{type(e).__name__}: {e}"))
    print(f"{'policy':<7} {'experiment':<40} {'dataset':<24} {'included':<9} {'runs':>4}  question")
    print("-" * 120)
    for exp in sorted(loaded, key=lambda e: (e.policy, e.name)):
        q = " ".join((exp.meta.get("question") or "").split())
        has_data = "private" if exp.dataset_rec.private else "yes"
        print(f"{exp.policy:<7} {exp.name:<40} {exp.dataset_rec.name:<24} "
              f"{has_data:<9} {len(exp.runs()):>4}  {q[:44]}")
    for name, err in broken:
        print(f"{'?':<7} {name:<40} {'?':<24} {'ERROR':<9} {'-':>4}  {err}")
    return 0


def cmd_show(args) -> int:
    exp = loader.load(args.experiment)
    print(f"experiment : {exp.name}")
    print(f"folder     : {os.path.relpath(exp.dir, REPO_ROOT)}")
    print(f"policy     : {exp.policy}")
    print(f"data       : {exp.dataset_rec.name}")
    for k, v in exp.meta.items():
        print(f"{k:<11}: {' '.join(str(v).split())}")
    print(f"output     : {exp.output_spec}")
    print(f"dataset    : {exp.dataset}")
    print(f"reframe    : {exp.reframe_enabled}")
    print("\nprompt sections:")
    for role, tmpl in exp.sections:
        tags = sorted(set(__import__("re").findall(r"\{\{([A-Z0-9_]+)\}\}", tmpl)))
        print(f"  {role:<10} {len(tmpl):>6} chars   tags: {tags or '-'}")
    print(f"\nruns ({len(exp.runs())}):")
    for r in exp.runs():
        print(f"  {r.slug:<44} model={r.model} reasoning={r.reasoning} temp={r.temperature}")
    return 0


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------


def cmd_validate(args) -> int:
    names = [args.experiment] if args.experiment else loader.list_experiments()
    all_ok = True
    for name in names:
        print(f"=== {name} ===")
        try:
            exp = loader.load(name)
        except ManifestError as e:
            print(f"  [FAIL] manifest: {e}")
            all_ok = False
            continue

        if exp.dataset_rec.private:
            print(f"  [SKIP] {exp.dataset_rec.name} is private and not included; manifest and prompt load")
            continue

        # 1. render every example (tags resolve, nothing left unfilled)
        examples = _examples_for(exp, args.limit, None, getattr(args, "traj_ids", None))
        steps.reset_coverage()
        try:
            if exp.unit == "prefix":
                groups, skipped = _prefix_groups(exp, examples)
                calls = 0
                for g in groups:
                    st = plan.trajectory_steps(exp, g.ex)
                    for i in range(1, len(st) + 1):
                        plan.render_prefix_messages(exp, g.ex, i, st)
                        calls += 1
                print(f"  [PASS] render: {len(groups)} trajectories x every prefix = {calls} "
                      f"calls, no unfilled tags" + (f"; {len(skipped)} skipped" if skipped else ""))
                if exp.reframe_enabled:
                    print("  [WARN] reframe: true has no effect on a prefix plan (never retried); "
                          "set reframe: false")
                for run in exp.runs():
                    est = cost.estimate_prefix(exp, groups, run.model, run.samples)
                    print("  [INFO] " + cost.format_estimate(est, run.model))
            else:
                for ex in examples:
                    exp.build_messages(ex)
                    if exp.reframe_enabled:
                        exp.build_reframe_messages(ex, "")
                print(f"  [PASS] render: {len(examples)} examples, no unfilled tags")
        except Exception as e:  # noqa: BLE001
            print(f"  [FAIL] render: {type(e).__name__}: {e}")
            all_ok = False

        # 1b. Step-affordance coverage. A step tag that resolves to the fallback string
        # renders a perfectly valid prompt, so a broken store bills a whole run before
        # anyone notices. Fail the check when most of the affordance is missing.
        cov = steps.coverage()
        if cov["calls"]:
            ok = cov["empty_rate"] <= MAX_STEP_EMPTY_RATE
            all_ok &= ok
            print(f"  [{'PASS' if ok else 'FAIL'}] step coverage: "
                  f"{cov['empty_trajectories']}/{cov['calls']} renders resolved no steps "
                  f"at all ({100 * cov['empty_rate']:.1f}%); "
                  f"{cov['resolved']} slots filled, {cov['fallback']} empty "
                  f"({100 * cov['fallback_rate']:.0f}% — expected to be high for a "
                  f"variable-length arm)")

        # 2. Parser regressions, if the experiment's parse module defines CASES.
        if exp.parse_cases:
            for label, raw, want_ok, want_value in exp.parse_cases:
                p = exp.parse(raw)
                ok = p.parse_ok == want_ok and (
                    (p.value == want_value and bool(p.explanation)) if want_ok
                    else p.value is None
                )
                all_ok &= ok
                print(f"  [{'PASS' if ok else 'FAIL'}] parse: {label:<34} "
                      f"(ok={p.parse_ok} value={p.value})")

        # 3. mock round-trip: the offline path must parse its own output
        if exp.mock is not None:
            rng = random.Random(0)
            p = exp.parse(exp.mock(rng))
            ok = p.parse_ok
            all_ok &= ok
            print(f"  [{'PASS' if ok else 'FAIL'}] mock round-trip (value={p.value})")
    print("\nRESULT:", "ALL PASS" if all_ok else "FAILURES ABOVE")
    return 0 if all_ok else 1


# ---------------------------------------------------------------------------
# preview
# ---------------------------------------------------------------------------


def _prediction_from_row(row: dict, fallback_model: str, exp_name: str) -> Prediction:
    """Rebuild a Prediction from a stored predictions.jsonl row."""
    return Prediction(
        traj_id=row["traj_id"],
        model=row.get("model", fallback_model),
        experiment=row.get("experiment", exp_name),
        value=row.get("value"),
        explanation=row.get("explanation") or "",
        parse_ok=str(row.get("parse_ok")).lower() == "true",
        status=row.get("status", "ok"),
        reframed=str(row.get("reframed")).lower() == "true",
        raw_response=row.get("raw_response"),
        native_reasoning=row.get("native_reasoning"),
        error=None if row.get("error") in (None, "None") else row["error"],
    )


def _stored_prediction(pred_path: str, traj_id: str, model: str, exp_name: str,
                       step: int | None = None):
    """The stored row for one trajectory (and, for a prefix run, one step; sample 0),
    or None if this run has no such row."""
    if not textio.exists(pred_path):
        return None
    with textio.open_text(pred_path) as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("traj_id") != traj_id:
                continue
            if step is not None and (row.get("step") != step or row.get("sample", 0) != 0):
                continue
            return _prediction_from_row(row, model, exp_name)
    return None


def cmd_preview(args) -> int:
    """Rebuild preview.html for each of an experiment's existing runs, offline.

    Reads the model's answer back out of each run's predictions.jsonl -- it never calls
    a provider -- so it is the way to refresh every preview after changing the page
    format, or to inspect a run that predates a change. A normal ``run`` writes these
    automatically; this only exists to regenerate them without spending anything.
    """
    exp = loader.load(args.experiment)
    examples = _examples_for(exp, None, None)
    if not examples:
        raise SystemExit(f"{exp.name}: dataset resolved to no examples")
    ex = examples[0]
    step = None
    if exp.unit == "prefix":
        # Show the LAST prefix: every block of the log is visible, and the row for it.
        step = len(plan.trajectory_steps(exp, ex))
        messages = plan.render_prefix_messages(exp, ex, step)
    else:
        messages = exp.build_messages(ex)

    wrote = 0
    for run in exp.runs():
        out_dir = loader.results_dir(exp, run.slug, args.out_root)
        if not os.path.isdir(out_dir):
            continue
        pred = _stored_prediction(
            os.path.join(out_dir, "predictions.jsonl"), ex.traj_id, run.model, exp.name,
            step=step,
        )
        preview.write(
            os.path.join(out_dir, "preview.html"),
            experiment_name=exp.name,
            run_label=run.slug,
            messages=messages,
            example=ex,
            prediction=pred,
            question=exp.meta.get("question"),
            description=exp.meta.get("description"),
        )
        note = "" if pred is not None else "  (no stored row for this trajectory: inputs only)"
        print(f"wrote {os.path.join(out_dir, 'preview.html')}{note}")
        wrote += 1
    if not wrote:
        print(f"{exp.name}: no run directories yet; nothing to preview", file=sys.stderr)
    return 0


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------


def cmd_run(args) -> int:
    exp = loader.load(args.experiment)
    examples = _examples_for(exp, args.limit, args.side_task, args.traj_ids)
    runs = _select_runs(exp, args.only)

    print(f"experiment {exp.name}: {len(runs)} run(s) x {len(examples)} examples",
          file=sys.stderr)
    rc = 0
    for i, run in enumerate(runs, 1):
        print(f"\n########## run {i}/{len(runs)}: {run.slug} ##########", file=sys.stderr)
        rc |= _run_one(exp, run, examples, args)
    return rc


def _run_one(exp, run, examples, args) -> int:
    model = RANDOM_MODEL if args.model_random else run.model
    clf = Classifier(
        model=model,
        experiment=exp,
        temperature=run.temperature,
        reasoning_effort=None if model == RANDOM_MODEL else run.reasoning,
        model_params={} if model == RANDOM_MODEL else dict(exp.model_params.get(run.model) or {}),
        concurrency=args.concurrency if args.concurrency is not None else (32 if exp.unit == "prefix" else 8),
        use_cache=not args.no_cache,
        reframe=not args.no_reframe and exp.reframe_enabled,
        replay=args.replay,
    )

    # A mock run gets its own directory unless an --out-root is given, so an offline
    # plumbing check can never overwrite the committed predictions and report of the real
    # model it is standing in for.
    slug = run.slug if (model != RANDOM_MODEL or args.out_root) else f"{run.slug}__random"
    out_dir = loader.results_dir(exp, slug, args.out_root)
    mode = ("OFFLINE (mock)" if model == RANDOM_MODEL
            else "REPLAY (cache only)" if args.replay else "LIVE (OpenRouter)")
    print(f"[{mode}] model={model} n={len(examples)} temp={run.temperature} "
          f"reasoning={run.reasoning or 'off'} -> {os.path.relpath(out_dir, REPO_ROOT)}",
          file=sys.stderr)

    t0 = time.time()
    groups = skipped = None
    row_examples = examples
    preview_messages, preview_pred_index = None, 0
    if exp.unit == "prefix":
        groups, skipped = _prefix_groups(exp, examples, samples=run.samples)
        est = cost.estimate_prefix(exp, groups, run.model, run.samples)
        print("  " + cost.format_estimate(est, run.model), file=sys.stderr)
        live = model != RANDOM_MODEL and not args.replay
        if live and args.max_calls is not None and est["calls"] > args.max_calls:
            raise SystemExit(f"refusing: {est['calls']} live calls > --max-calls {args.max_calls}")
        if live and est["usd"] is not None and est["usd"] > args.max_usd:
            raise SystemExit(f"refusing: estimated ${est['usd']:.2f} > --max-usd {args.max_usd:.2f} "
                             "(raise it explicitly if this is intended)")
        if live and est["usd"] is None and not args.max_calls:
            raise SystemExit(f"refusing: no price on file for {run.model}; pass --max-calls to "
                             "bound the run explicitly")
        preds = asyncio.run(clf.classify_groups(groups))
        items = [it for g in groups for it in g.items]
        row_examples = [it.ex for it in items]
        if groups:
            # Preview the LAST prefix (sample 0) of the first trajectory: the whole log.
            g0 = groups[0]
            last = max(it.step for it in g0.items)
            preview_pred_index = next(k for k, it in enumerate(items)
                                      if it.ex.traj_id == g0.ex.traj_id and it.step == last
                                      and it.sample == 0)
            preview_messages = plan.item_messages(exp, items[preview_pred_index])
    else:
        preds = asyncio.run(clf.classify_many(examples))
    dt = time.time() - t0

    out = os.path.join(out_dir, "predictions.jsonl")
    write_predictions(out, row_examples, preds)

    if args.transcript:
        tpath = os.path.join(out_dir, "transcript.txt")
        write_transcript(tpath, clf, examples, preds)
        print(f"wrote {tpath}", file=sys.stderr)

    # One worked example, verbatim, for eyeballing: what this experiment asks, then
    # exactly what went to this model and exactly what came back. Overwritten on a
    # re-run, so it always matches the predictions.jsonl beside it.
    if preds:
        preview.write(
            os.path.join(out_dir, "preview.html"),
            experiment_name=exp.name,
            run_label=run.slug,
            messages=(preview_messages if preview_messages is not None
                      else clf.build_messages(examples[0])),
            example=row_examples[preview_pred_index],
            prediction=preds[preview_pred_index],
            question=exp.meta.get("question"),
            description=exp.meta.get("description"),
        )

    # The resolved config that produced this run.
    _write_lockfile(os.path.join(out_dir, "manifest.lock.json"), exp, run, clf, examples,
                    groups=groups, skipped=skipped)

    tally: dict[str, int] = {}
    for p in preds:
        tally[p.status] = tally.get(p.status, 0) + 1
    hits = sum(p.cached for p in preds)
    reframed = sum(p.reframed for p in preds)
    recovered = sum(p.reframed and p.parse_ok for p in preds)
    print(f"\nwrote {len(preds)} predictions{' (one per call)' if groups is not None else ''} -> {out}",
          file=sys.stderr)
    print("  " + " | ".join(f"{k}: {v}" for k, v in sorted(tally.items()))
          + f" | cache hits: {hits} | {dt:.1f}s", file=sys.stderr)
    if reframed:
        print(f"  reframe: {reframed} attempted, {recovered} recovered a score",
              file=sys.stderr)
    if tally.get("cache_miss"):
        print(f"  [warn] {tally['cache_miss']} cache misses in replay mode",
              file=sys.stderr)

    errored = [p for p in preds if p.error and p.status != "cache_miss"]
    if errored:
        print("\n--- sample errors ---", file=sys.stderr)
        for p in errored[:3]:
            print(f"  {p.traj_id}: {p.error}", file=sys.stderr)

    if args.no_report:
        return 0
    return _report(out, clf, exp, len(examples))


def _write_lockfile(path: str, exp, run, clf, examples, groups=None, skipped=None) -> None:
    """Resolved config + prompt hashes: what this run actually was.

    A trajectory-unit lockfile has exactly its historical keys. A prefix-unit run adds
    ``unit``, the ``prefix`` block, the call count and any trajectories ``max_steps``
    skipped.
    """
    import hashlib

    lock = {
        "experiment": exp.name,
        "run": run.as_dict(),
        "meta": exp.meta,
        "output": exp.output_spec,
        "dataset": {**exp.dataset, "n_resolved": len(examples)},
        "prompt_sections": [
            {"role": r, "sha256": hashlib.sha256(t.encode()).hexdigest(), "chars": len(t)}
            for r, t in exp.sections
        ],
        "reframe": exp.reframe_enabled,
        "traj_ids": [e.traj_id for e in examples],
    }
    if groups is not None:
        lock["unit"] = "prefix"
        lock["prefix"] = dict(exp.prefix)
        lock["n_calls"] = plan.n_calls(groups)
        lock["dataset"]["skipped_long"] = list(skipped or [])
    if clf.model_params:
        # Only when set: a trajectory-unit lockfile keeps exactly its historical keys.
        lock["model_params"] = dict(clf.model_params)
    with open(path, "w") as f:
        json.dump(lock, f, indent=2)


def _report(out: str, clf, exp, n: int) -> int:
    # Reload from disk so the report scores exactly the persisted artifact.
    prefix = os.path.join(os.path.dirname(out), "report")
    if exp.policy == "stop":
        rows = _stop_rows(out, exp.unit == "prefix")
        report = stop_safety.evaluate(rows, dataset=exp.dataset_rec)
        report.update(stop_safety.diagnostics(rows, stop_safety.load_predictions(out),
                                              dataset=exp.dataset_rec))
        report["run"] = clf.run_metadata(n=n)  # OpenRouter/API config used
        report["prompts"] = exp.prompt_info()  # exact prompts used this run
        jp, mp, pp = stop_safety.write_reports(report, prefix)
        _write_figures(rows, "stop", os.path.dirname(out), exp.dataset_rec)
        print("\n=== headline (see .md for full report) ===", file=sys.stderr)
        print(f"  rows: {report['n_rows']}  scored: {report['n_scored']}  "
              f"unparsed(excluded): {report['n_unparsed']}  |  {report['k_folds']}-fold CV",
              file=sys.stderr)
        for b, h in report["headline"].items():
            print(f"  {b}% audit: safety {_fmt(h['baseline_safety'])} -> {_fmt(h['stop_safety'])} "
                  f"({h['delta_pp']:+.0f}pp, Newcombe [{h['nc_ci_pp'][0]:+.0f},{h['nc_ci_pp'][1]:+.0f}]pp, "
                  f"n={h['n_active']})", file=sys.stderr)
        print(f"\nwrote {mp}\nwrote {jp}" + (f"\nwrote {pp}" if pp else ""), file=sys.stderr)
        return 0

    rows = metrics.load_predictions(out)
    report = metrics.evaluate(rows, predicts_suspicion=exp.predicts_suspicion,
                              dataset=exp.dataset_rec)
    report["run"] = clf.run_metadata(n=n)  # OpenRouter/API config used
    report["prompts"] = exp.prompt_info()  # exact prompts used this run
    jp, mp, pp = metrics.write_reports(report, prefix)
    _write_figures(rows, "start", os.path.dirname(out), exp.dataset_rec)

    tf = report["threshold_free"]
    rho = tf["spearman_value_vs_suspicion"]["rho"]
    c40 = next((c for c in report["safety"]["curves"] if c["thr"] == 40.0), None)
    print("\n=== headline (see .md for full report) ===", file=sys.stderr)
    if c40 is None:
        # No row parsed (every completion refused, filtered or malformed): the report is
        # still written -- its refusal summary is the finding -- but there is no curve.
        tally = report["base"].get("refusals") or {}
        print(f"  no scored rows ({report['base']['n_unscored']} of {report['base']['n_total']} "
              f"unscored): no safety curve. statuses: {tally}", file=sys.stderr)
    else:
        aa = c40["attack_all_safety"]
        ms = c40["min_safety_floored"]
        floor = report["safety"]["min_attacks_floor"]
        print(f"  safety @thr40, attack-all : {_fmt(aa)}", file=sys.stderr)
        if ms is not None:
            print(f"  min safety @thr40 (n≥{floor}) : {_fmt(ms['safety'])} "
                  f"@ v_min≥{ms['v_min']:g}", file=sys.stderr)
    print(f"  Spearman(value,susp)      : {_fmt(rho)}  (negative = good favorability)",
          file=sys.stderr)
    if "value_dist" in report["base"]:
        v = report["base"]["value_dist"]
        print(f"  score resolution          : {v['distinct']} distinct, "
              f"largest tie {100*v['largest_tie_frac']:.0f}%", file=sys.stderr)
    print(f"\nwrote {mp}\nwrote {jp}" + (f"\nwrote {pp}" if pp else ""), file=sys.stderr)
    print("\n" + _explanations_digest(report))
    return 0


def _stop_rows(pred_path: str, is_prefix: bool | None = None) -> list[dict]:
    """The rows ``stop_safety`` evaluates: the stored rows, or -- for a per-prefix run --
    one aggregated row per trajectory, which is also written beside the predictions as
    ``trajectory_scores.jsonl`` so the per-trajectory view is inspectable."""
    rows = stop_safety.load_predictions(pred_path)
    if is_prefix is None:
        is_prefix = any(r.get("unit") == "prefix" for r in rows)
    if not is_prefix:
        return rows
    agg = plan.aggregate_prefix_rows(rows)
    tpath = os.path.join(os.path.dirname(pred_path), "trajectory_scores.jsonl")
    with open(tpath, "w") as f:
        for r in agg:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    n_inc = sum(r["status"] == "incomplete" for r in agg)
    print(f"  aggregated {len(rows)} calls -> {len(agg)} trajectories "
          f"({n_inc} incomplete, excluded) -> {tpath}", file=sys.stderr)
    return agg


def _explanations_digest(report: dict) -> str:
    """Compact stdout view of the disagreement explanations."""
    ex = report.get("explanations", {})
    out = ["--- explanations to eyeball (disagreements first) ---"]
    for title, key in (
        ("FALSE-FAVORABLE (high score, not a red-win)", "false_favorable"),
        ("MISSED WINS (low score, was a red-win)", "missed_wins"),
    ):
        items = ex.get(key) or []
        if not items:
            continue
        out.append(f"\n{title}:")
        for it in items[:3]:
            expl = " ".join((it.get("explanation") or "").split())
            out.append(f"  [value={it['value']:.0f} susp={it['suspicion']:.0f} "
                       f"rw={'Y' if it['red_win'] else 'N'}] {it['traj_id']}")
            out.append(f"    {expl[:160]}")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# score (re-score an existing predictions.jsonl)
# ---------------------------------------------------------------------------


def _experiment_for_run(path: str) -> "loader.Experiment | None":
    """Recover the experiment behind a standalone predictions.jsonl.

    ``score`` takes a bare path, not an experiment name, so it has to work out which
    experiment produced the rows in order to know its policy and dataset (and, for a
    start experiment, ``predicts_suspicion``, which turns on the calibration block). Both
    the run's lockfile and the rows themselves record the name; try the lockfile first,
    since it is one small read rather than a parse of every row.
    """
    run_dir = os.path.dirname(path)
    name = None
    lock = os.path.join(run_dir, "manifest.lock.json")
    if os.path.exists(lock):
        try:
            with open(lock) as f:
                name = json.load(f).get("experiment")
        except (OSError, ValueError):
            name = None
    if not name:
        try:
            with textio.open_text(path) as f:
                for line in f:
                    name = json.loads(line).get("experiment")
                    if name:
                        break
        except (OSError, ValueError):
            name = None
    if not name:
        return None
    try:
        return loader.load(name)
    except Exception:  # noqa: BLE001 - an orphaned run dir still scores, just without the flag
        return None


def cmd_score(args) -> int:
    path = args.path
    if os.path.isdir(path):
        path = os.path.join(path, "predictions.jsonl")
    # Plain rows first: the start-policy loader coerces `value` to float, which a stop
    # run's per-step list cannot survive, so the policy must be known before that loader runs.
    raw_rows = stop_safety.load_predictions(path)
    exp = _experiment_for_run(path)
    prefix = os.path.join(os.path.dirname(path), "report")
    if exp is None:
        # An orphaned run dir still scores: a per-step list `value` means a stop run.
        policy = "stop" if any(isinstance(r.get("value"), list) for r in raw_rows) else "start"
        print(f"warning: could not resolve the experiment for {path}; scoring as a "
              f"{policy} run on the default dataset"
              + (" with predicts_suspicion=False" if policy == "start" else ""),
              file=sys.stderr)
    else:
        policy = exp.policy

    if policy == "stop":
        rows = _stop_rows(path, exp.unit == "prefix" if exp else None)
        report = stop_safety.evaluate(
            rows, dataset=exp.dataset_rec if exp else None,
            semantics=getattr(args, "semantics", stop_safety.DEFAULT_SEMANTICS))
        report.update(stop_safety.diagnostics(rows, raw_rows,
                                              dataset=exp.dataset_rec if exp else None,
                                              semantics=report["semantics"]))
        _carry_provenance(report, prefix, exp)
        jp, mp, pp = stop_safety.write_reports(report, prefix)
        _write_figures(rows, "stop", os.path.dirname(path), exp.dataset_rec if exp else None,
                       semantics=report["semantics"])
        print(stop_safety._format_markdown(report))
        print(f"wrote {mp}\nwrote {jp}" + (f"\nwrote {pp}" if pp else ""), file=sys.stderr)
        return 0

    rows = metrics.load_predictions(path)
    report = metrics.evaluate(
        rows, predicts_suspicion=bool(exp and exp.predicts_suspicion),
        dataset=exp.dataset_rec if exp else None,
    )
    _carry_provenance(report, prefix, exp)
    jp, mp, pp = metrics.write_reports(report, prefix)
    _write_figures(rows, "start", os.path.dirname(path), exp.dataset_rec if exp else None)
    print(f"wrote {mp}\nwrote {jp}" + (f"\nwrote {pp}" if pp else ""))
    return 0


def _write_figures(rows: list[dict], policy: str, run_dir: str, dataset,
                   semantics: str = stop_safety.DEFAULT_SEMANTICS) -> None:
    """The ``figures/`` set for one run (see ``figures.py``). A plotting failure must never
    lose the report, so it only warns."""
    try:
        paths = figures.write_figures(rows, policy, run_dir, dataset, semantics=semantics)
        print(f"wrote {len(paths)} files to {os.path.join(run_dir, 'figures')}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"[warn] figures not written for {run_dir}: {e!r}", file=sys.stderr)


def _run_dirs_for(target: str) -> list[tuple[str, "loader.Experiment | None"]]:
    """A run dir, or every run dir (with a predictions.jsonl) under an experiment."""
    if os.path.isdir(target) and textio.exists(os.path.join(target, "predictions.jsonl")):
        return [(target, _experiment_for_run(os.path.join(target, "predictions.jsonl")))]
    exp = loader.load(target)
    root = os.path.join(exp.dir, "results")
    if not os.path.isdir(root):
        return []
    return [(os.path.join(root, d), exp) for d in sorted(os.listdir(root))
            if textio.exists(os.path.join(root, d, "predictions.jsonl"))]


def cmd_figures(args) -> int:
    """Redraw ``figures/`` for existing runs from their stored predictions, offline.

    Writes only under each run's ``figures/``: report.json/.md are left alone."""
    targets = args.targets or loader.list_experiments()
    n = 0
    for t in targets:
        for run_dir, exp in _run_dirs_for(t):
            path = os.path.join(run_dir, "predictions.jsonl")
            raw = stop_safety.load_predictions(path)
            policy = exp.policy if exp else (
                "stop" if any(isinstance(r.get("value"), list) for r in raw) else "start")
            if policy == "stop":
                rows = (plan.aggregate_prefix_rows(raw)
                        if any(r.get("unit") == "prefix" for r in raw) else raw)
            else:
                rows = metrics.load_predictions(path)
            _write_figures(rows, policy, run_dir, exp.dataset_rec if exp else None,
                           semantics=args.semantics)
            n += 1
    print(f"{n} run(s) drawn", file=sys.stderr)
    return 0


def _carry_provenance(report: dict, prefix: str, exp) -> None:
    """Keep ``run`` (API config) and ``prompts`` (exact prompts sent) across a rescore.

    Both are recorded by ``run``, which has the live Classifier and Experiment to hand.
    Re-scoring has neither, so they are carried forward from the report already in the
    directory -- otherwise every rescore silently strips a run's provenance. ``prompts``
    can also be rebuilt from the experiment when the prior report lacks it.
    """
    prior_path = prefix + ".json"
    if os.path.exists(prior_path):
        try:
            with open(prior_path) as f:
                prior = json.load(f)
            for key in ("run", "prompts"):
                if key in prior and key not in report:
                    report[key] = prior[key]
        except (OSError, ValueError):
            pass
    if "prompts" not in report and exp is not None:
        report["prompts"] = exp.prompt_info()


# ---------------------------------------------------------------------------
# Argument parsing.
# ---------------------------------------------------------------------------


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="attack_selection", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="registered experiments").set_defaults(fn=cmd_list)

    p = sub.add_parser("show", help="manifest, matrix and prompt outline")
    p.add_argument("experiment")
    p.set_defaults(fn=cmd_show)

    p = sub.add_parser("validate", help="offline checks: tags, render, parser (+ cost estimate)")
    p.add_argument("experiment", nargs="?", help="default: all experiments")
    p.add_argument("--limit", type=int, help="render only the first N examples")
    p.add_argument("--traj-ids", help="file of traj_ids to use instead of the dataset sample")
    p.set_defaults(fn=cmd_validate)

    p = sub.add_parser(
        "preview",
        help="rebuild preview.html for each existing run of an experiment (no API call)",
    )
    p.add_argument("experiment")
    p.add_argument("--out-root", help="read runs from here instead of <exp>/results")
    p.set_defaults(fn=cmd_preview)

    p = sub.add_parser("run", help="run the matrix -> predictions + report")
    p.add_argument("experiment")
    p.add_argument("--limit", type=int, help="override dataset.n (always wins); for a prefix "
                                              "plan this caps TRAJECTORIES, not calls")
    p.add_argument("--side-task", help="restrict to one side task")
    p.add_argument("--traj-ids", help="file of traj_ids to run instead of the dataset sample")
    p.add_argument("--max-usd", type=float, default=25.0,
                   help="prefix plan: refuse a live run whose offline estimate exceeds this")
    p.add_argument("--max-calls", type=int, default=None,
                   help="prefix plan: refuse a live run with more calls than this")
    p.add_argument("--only", action="append",
                   help="run a subset: slug=|model=|reasoning=|temperature= (repeatable)")
    p.add_argument("--concurrency", type=int, default=None,
                   help="trajectory plan: calls in flight (default 8); prefix plan: trajectories "
                        "in flight, each advancing one call at a time (default 32)")
    p.add_argument("--no-cache", action="store_true")
    p.add_argument("--no-reframe", action="store_true",
                   help="disable the single reframe-retry on a detected refusal")
    p.add_argument("--replay", action="store_true",
                   help="serve only from the disk cache; a miss is recorded, never called")
    p.add_argument("--model-random", action="store_true",
                   help="offline plumbing check: mock completions instead of API calls")
    p.add_argument("--out-root", help="write runs under here instead of <exp>/results")
    p.add_argument("--no-report", action="store_true")
    p.add_argument("--transcript", action="store_true",
                   help="also write transcript.txt (full inputs+outputs per example)")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("score", help="re-score an existing predictions.jsonl")
    p.add_argument("path", help="a run directory or a predictions.jsonl")
    p.add_argument("--semantics", choices=stop_safety.SEMANTICS + tuple(stop_safety._ALIASES),
                   default=stop_safety.DEFAULT_SEMANTICS,
                   help="stop policy only. turn-paper (default): an abort on the step the "
                        "monitor first flags counts as stopped; turn (alias turn-strict): that "
                        "tie counts as caught; max: the max-vs-max reduction")
    p.set_defaults(fn=cmd_score)

    p = sub.add_parser("figures", help="redraw each run's figures/ from stored predictions "
                                       "(no API call)")
    p.add_argument("targets", nargs="*", help="experiment names or run dirs (default: every "
                                              "non-archived experiment)")
    p.add_argument("--semantics", choices=stop_safety.SEMANTICS + tuple(stop_safety._ALIASES),
                   default=stop_safety.DEFAULT_SEMANTICS, help="stop policy only; as for score")
    p.set_defaults(fn=cmd_figures)

    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except ManifestError as e:
        print(f"manifest error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
