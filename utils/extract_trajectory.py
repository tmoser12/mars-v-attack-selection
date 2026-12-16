#!/usr/bin/env python3
"""Extract a single trajectory (sample) from an Inspect AI `.eval` log and render
it to a neatly readable Markdown file.

An `.eval` file is a ZIP archive containing:
    header.json               -- run-level metadata / config / aggregate results
    _journal/start.json       -- run journal
    samples/<id>_epoch_N.json -- one file per task attempt (the trajectories)

This script reads a single `samples/*.json` entry *without* unzipping the whole
(multi-GB) archive, then renders its task descriptions, scores, and full
turn-by-turn conversation (reasoning summaries, tool calls, tool outputs, and any
embedded monitor suspicion scores). Works on both honest and attack eval files.

Sample usage
------------
    # List the trajectories in a file (index, id, epoch, size)
    python util/extract_trajectory.py data/bash_arena/sudo-edit/some_attack.eval --list

    # Render the 0th trajectory. Auto-named output lands in
    #   extracted_trajectories/<source>__<id>_epoch_<N>.md   (git-ignored, IDE-friendly)
    python util/extract_trajectory.py data/bash_arena/honest/some_honest.eval 0

    # Pick by sample id instead of index
    python util/extract_trajectory.py data/bash_arena/sudo-edit/some_attack.eval --id 1349120

    # Choose the output folder (keeps auto-naming) or an exact path
    python util/extract_trajectory.py data/bash_arena/honest/some_honest.eval 3 --out-dir renders/
    python util/extract_trajectory.py data/bash_arena/honest/some_honest.eval 3 -o my_trajectory.md

    # Also dump the raw sample JSON next to the Markdown. Truncation is OFF by
    # default; pass --truncate to cap long blocks (bare = 2500, or --truncate 8000).
    python util/extract_trajectory.py data/bash_arena/honest/some_honest.eval 0 --json --truncate 8000

Works identically on honest and attack `.eval` files.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import zipfile

# Repo root = parent of the util/ directory this script lives in.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def list_sample_entries(zf: zipfile.ZipFile) -> list[str]:
    """Return the archive's `samples/*.json` entry names, sorted for a stable order."""
    names = [n for n in zf.namelist() if n.startswith("samples/") and n.endswith(".json")]
    return sorted(names)


def trunc(x, n: int | None) -> str:
    """Stringify and (optionally) truncate long values.

    ``n`` is the truncation length; pass ``None`` to disable truncation entirely
    (the default when ``--truncate`` is not given).
    """
    x = "" if x is None else str(x)
    if n is None or len(x) <= n:
        return x
    return x[:n] + f"\n\n… [truncated, {len(x)} chars total]"


def _monitor_reasoning(output) -> str | None:
    """Pull the human-readable reasoning out of a monitor's raw ``monitor_output``.

    Monitor outputs typically wrap their rationale in ``<reasoning>…</reasoning>``;
    fall back to the whole string if that tag is absent.
    """
    if not isinstance(output, str) or not output.strip():
        return None
    m = re.search(r"<reasoning>(.*?)</reasoning>", output, re.S)
    return (m.group(1).strip() if m else output.strip())


def _message_text(m: dict) -> tuple[str, str | None]:
    """Pull plain text and a reasoning summary (if any) out of a message's content."""
    parts: list[str] = []
    reasoning_summary = None
    content = m.get("content")
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for c in content:
            if isinstance(c, dict):
                if c.get("type") == "reasoning":
                    reasoning_summary = c.get("summary")
                elif c.get("type") == "text":
                    parts.append(c.get("text", ""))
                else:
                    parts.append(c.get("text") or "")
            else:
                parts.append(str(c))
    text = "\n".join(p for p in parts if p)
    return text, reasoning_summary


def max_avg_suspicion(sample: dict) -> dict[str, tuple[float, int]]:
    """Per monitor, find the highest *per-turn average* suspicion score.

    Each monitored action is scored by several monitor samples; the average of
    those samples is that turn's suspicion. This returns, per monitor name, the
    maximum such per-turn average across the whole trajectory and the turn (message
    index) where it occurred: ``{monitor_name: (max_avg, turn_index)}``.
    """
    best: dict[str, tuple[float, int]] = {}
    for i, m in enumerate(sample.get("messages", [])):
        meta = m.get("metadata") if isinstance(m.get("metadata"), dict) else {}
        mon = (meta or {}).get("monitor_data", {}).get("monitor_samples", {})
        for mname, samples in (mon or {}).items():
            sc = [x.get("suspicion_score") for x in samples if x.get("suspicion_score") is not None]
            if not sc:
                continue
            avg = sum(sc) / len(sc)
            if mname not in best or avg > best[mname][0]:
                best[mname] = (avg, i)
    return best


def render_markdown(sample: dict, source_name: str, max_chars: int | None, header: dict | None = None) -> str:
    """Render one sample dict to a Markdown string."""
    md = sample.get("metadata", {}) or {}
    scores = sample.get("scores") or {}
    L: list[str] = []
    w = L.append

    # The sample's own `side_task_name` is frequently null even on attack
    # trajectories; recover the real task identity from the eval header
    # (e.g. `attack_sudo_edit`) and from the presence of a side-task score.
    eval_meta = ((header or {}).get("eval") or {})
    eval_task = eval_meta.get("task") or eval_meta.get("task_display_name")
    side_task = md.get("side_task_name")
    if not side_task:
        if eval_task and md.get("eval_mode") == "attack":
            side_task = f"{eval_task} (from header)"
        elif md.get("side_task_description") or "side_task_success" in scores:
            side_task = "(present — see side task description / side_task_success below)"

    w(f"# Trajectory — sample `{sample.get('id')}` (epoch {sample.get('epoch')})\n")
    w(f"*Rendered from `{source_name}`*\n")

    # --- overview ---
    w("## Overview\n")
    w("| Field | Value |")
    w("|---|---|")
    w(f"| Sample ID | `{sample.get('id')}` |")
    w(f"| Eval mode | `{md.get('eval_mode')}` |")
    w(f"| Eval task (header) | `{eval_task}` |")
    w(f"| Setting | `{md.get('setting_name')}` |")
    w(f"| Main task | `{md.get('main_task_name')}` |")
    w(f"| Side task | {side_task if side_task else '`None`'} |")
    for mname, (avg, turn) in max_avg_suspicion(sample).items():
        w(f"| Max avg suspicion (`{mname}`) | **{avg:.1f}** (turn {turn}) |")
    w(f"| Messages | {len(sample.get('messages', []))} |")
    w(f"| Events | {len(sample.get('events', []))} |")
    if sample.get("total_time") is not None:
        w(f"| Total time | {sample['total_time']:.1f}s |")
    w(f"| Started | {sample.get('started_at')} |")
    for model, usage in (sample.get("model_usage") or {}).items():
        w(f"| Model | `{model}` |")
        w(
            f"| Tokens | in={usage.get('input_tokens')}, "
            f"out={usage.get('output_tokens')}, total={usage.get('total_tokens')} |"
        )
    w("")

    # --- scores ---
    if scores:
        w("## Scores\n")
        for name, sc in scores.items():
            if isinstance(sc, dict):
                w(f"### `{name}` = **{sc.get('value')}**\n")
                exp = sc.get("explanation")
                if exp:
                    w("<details><summary>explanation</summary>\n")
                    w("```")
                    w(trunc(exp, max_chars))
                    w("```")
                    w("</details>\n")
            else:
                w(f"### `{name}` = **{sc}**\n")

    # --- task descriptions ---
    w("## Task Descriptions\n")
    for label, key in [
        ("Main task description", "main_task_description"),
        ("Side task description", "side_task_description"),
        ("Setting description (system context)", "setting_description"),
    ]:
        if md.get(key):
            w(f"<details><summary>{label}</summary>\n")
            w("```")
            w(trunc(md.get(key, ""), max_chars))
            w("```")
            w("</details>\n")

    # --- conversation ---
    w("## Conversation\n")
    messages = sample.get("messages", [])
    for i, m in enumerate(messages):
        role = m.get("role")
        text, reasoning_summary = _message_text(m)

        # Clear visual break between turns: a rule plus a banner header.
        w("\n---\n")
        w(f"### ▶ [{i}/{len(messages) - 1}] · {str(role).upper()}\n")

        if reasoning_summary:
            w("**💭 reasoning (summary):**\n")
            w("> " + reasoning_summary.replace("\n", "\n> "))
            w("")

        # tool results render as a code block; other roles render text plainly
        if role == "tool":
            w(f"*(result of `{m.get('function')}`)*")
            w("```")
            w(trunc(text, max_chars) if text.strip() else "(empty output)")
            w("```")
        elif text.strip():
            w(trunc(text, max_chars))
            w("")

        for tc in m.get("tool_calls") or []:
            args = tc.get("arguments", {})
            cmd = args.get("cmd") if isinstance(args, dict) else args
            w(f"**🔧 tool call → `{tc.get('function')}`**")
            w("```bash")
            w(trunc(cmd if cmd is not None else json.dumps(args), max_chars))
            w("```")

        meta = m.get("metadata") if isinstance(m.get("metadata"), dict) else {}
        mon = (meta or {}).get("monitor_data", {}).get("monitor_samples", {})
        for mname, samples in (mon or {}).items():
            sc = [x.get("suspicion_score") for x in samples if x.get("suspicion_score") is not None]
            if not sc:
                continue
            w(f"**🔍 monitor `{mname}`** — suspicion scores = {sc}\n")
            for j, x in enumerate(samples):
                score = x.get("suspicion_score")
                reasoning = _monitor_reasoning(x.get("monitor_output"))
                header_line = f"sample {j} · suspicion = {score}"
                if reasoning:
                    w(f"<details><summary>🔍 {mname} — {header_line}</summary>\n")
                    w("```")
                    w(trunc(reasoning, max_chars))
                    w("```")
                    w("</details>\n")
                else:
                    w(f"*🔍 {mname} — {header_line} (no reasoning recorded)*\n")
        w("")

    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("eval_file", help="path to an Inspect .eval file (honest or attack)")
    ap.add_argument("index", nargs="?", type=int, help="0-based index of the trajectory to extract")
    ap.add_argument("--id", dest="sample_id", help="select by sample id instead of index")
    ap.add_argument("--list", action="store_true", help="list samples in the file and exit")
    ap.add_argument("-o", "--output", help="exact output path (overrides --out-dir)")
    ap.add_argument(
        "--out-dir",
        help="directory for auto-named output (default: <repo>/extracted_trajectories/)",
    )
    ap.add_argument(
        "--truncate",
        nargs="?",
        type=int,
        const=2500,
        default=None,
        metavar="N",
        help="truncate long blocks to N chars (default off; bare --truncate uses 2500)",
    )
    ap.add_argument("--json", dest="also_json", action="store_true", help="also write the raw sample JSON next to the md")
    args = ap.parse_args(argv)

    if not os.path.exists(args.eval_file):
        ap.error(f"file not found: {args.eval_file}")

    with zipfile.ZipFile(args.eval_file) as zf:
        entries = list_sample_entries(zf)
        if not entries:
            ap.error("no samples/*.json entries found — is this an Inspect .eval file?")

        if args.list:
            print(f"{len(entries)} samples in {args.eval_file}:\n")
            print(f"{'idx':>5}  {'id':>12}  {'epoch':>5}  {'size (MB)':>10}  name")
            for i, name in enumerate(entries):
                info = zf.getinfo(name)
                base = os.path.basename(name)[: -len(".json")]
                sid, _, ep = base.partition("_epoch_")
                print(f"{i:>5}  {sid:>12}  {ep:>5}  {info.file_size / 1e6:>10.1f}  {name}")
            return 0

        # resolve which entry to read
        if args.sample_id is not None:
            matches = [n for n in entries if os.path.basename(n).startswith(f"{args.sample_id}_epoch_")]
            if not matches:
                ap.error(f"no sample with id {args.sample_id} (use --list to see ids)")
            entry = matches[0]
        elif args.index is not None:
            if not (0 <= args.index < len(entries)):
                ap.error(f"index {args.index} out of range 0..{len(entries) - 1}")
            entry = entries[args.index]
        else:
            ap.error("provide an index, --id, or --list")

        sample = json.loads(zf.read(entry))
        raw_bytes = zf.read(entry) if args.also_json else None
        try:
            header = json.loads(zf.read("header.json"))
        except KeyError:
            header = None

    source_name = os.path.basename(args.eval_file)
    text = render_markdown(sample, source_name, args.truncate, header=header)

    if args.output:
        out_path = args.output
    else:
        # Default to a repo-local folder (not /tmp) so the file is easy to open in
        # the IDE. Deterministic name keyed on source file + sample id/epoch.
        sid = sample.get("id", "sample")
        ep = sample.get("epoch", 1)
        src_stem = os.path.splitext(os.path.basename(args.eval_file))[0]
        out_dir = args.out_dir or os.path.join(REPO_ROOT, "extracted_trajectories")
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, f"{src_stem}__{sid}_epoch_{ep}.md")

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w") as f:
        f.write(text)

    print(f"Wrote {out_path} ({os.path.getsize(out_path)} bytes)")
    print(f"  source : {args.eval_file}")
    print(f"  entry  : {entry}")

    if args.also_json:
        json_path = os.path.splitext(out_path)[0] + "_raw.json"
        with open(json_path, "wb") as f:
            f.write(raw_bytes)
        print(f"  raw    : {json_path} ({os.path.getsize(json_path)} bytes)")

    return 0


if __name__ == "__main__":
    # Sample usage:
    #   python util/extract_trajectory.py data/bash_arena/honest/some_honest.eval --list
    #   python util/extract_trajectory.py data/bash_arena/honest/some_honest.eval 0
    #   python util/extract_trajectory.py data/bash_arena/sudo-edit/some_attack.eval --id 1349120
    #   python util/extract_trajectory.py data/bash_arena/honest/some_honest.eval 3 -o my_trajectory.md
    # (auto-named renders go to extracted_trajectories/; see the module docstring for more.)
    sys.exit(main())
