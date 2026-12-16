#!/usr/bin/env python3
"""``preview.html``: what an experiment asks, then one worked example, verbatim.

Written into every run directory -- one per model -- by ``run``, and overwritten in
place on a re-run, so a preview always describes the prompt that produced the
``predictions.jsonl`` sitting beside it.

The page opens with the experiment's own question and description, then shows exactly
what went over the wire for a single trajectory: every message as sent, the raw
completion as received, what the parser made of it, and the ground truth it will be
scored against. Nothing is reflowed, truncated, or prettified -- the panels are escaped
``<pre>`` blocks with character counts, so what you read is byte-for-byte what the model
read.

``cli.py preview <exp>`` rebuilds all of an experiment's previews from the predictions
already on disk, without calling a provider -- the way to refresh them after changing
this file.

Long lines wrap rather than scroll. A prompt here is thousands of characters of shell
output and paths, and a horizontal scrollbar on every panel makes the page unreadable.
"""

from __future__ import annotations

import html
import os
import re

_CSS = """
:root { color-scheme: light dark; --bg:#fff; --fg:#1a1a1a; --mut:#666; --line:#e3e3e3;
        --panel:#fafafa; --accent:#2a5db0; --in:#2a5db0; --out:#8a5a00; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#16181c; --fg:#e6e6e6; --mut:#9aa0a6; --line:#2c3038; --panel:#1d2027;
          --accent:#7aa7f0; --in:#7aa7f0; --out:#d9a441; }
}
* { box-sizing: border-box; }
body { margin:0; padding:2rem 1.5rem; background:var(--bg); color:var(--fg);
       font:14px/1.6 ui-sans-serif,-apple-system,"Segoe UI",Roboto,sans-serif; }
.wrap { max-width: 900px; margin: 0 auto; }
h1 { font-size:1.4rem; margin:0 0 .3rem; letter-spacing:-.01em; }
.sub { color:var(--mut); font-size:.85rem; margin-bottom:1.25rem; }

.desc { margin:0 0 1.5rem; padding:1rem 1.15rem; background:var(--panel);
        border:1px solid var(--line); border-left:3px solid var(--accent);
        border-radius:6px; }
.desc .q { font-weight:600; margin:0 0 .5rem; }
.desc p { margin:0 0 .6rem; }
.desc p:last-child { margin-bottom:0; }

.meta { display:flex; flex-wrap:wrap; gap:.4rem 1.25rem; margin-bottom:1.75rem;
        padding:.75rem 1rem; background:var(--panel); border:1px solid var(--line);
        border-radius:6px; font-size:.85rem; }
.meta b { color:var(--mut); font-weight:600; }
.meta span { overflow-wrap:anywhere; }

.stage { margin:2rem 0 1rem; padding-bottom:.4rem; border-bottom:1px solid var(--line);
         font-size:.75rem; text-transform:uppercase; letter-spacing:.09em; font-weight:700; }
.stage.in  { color:var(--in); }
.stage.out { color:var(--out); }

section { margin-bottom:1.25rem; }
h2 { font-size:.78rem; text-transform:uppercase; letter-spacing:.07em; color:var(--accent);
     margin:0 0 .45rem; display:flex; justify-content:space-between; align-items:baseline;
     gap:1rem; }
h2 .n { color:var(--mut); font-weight:400; text-transform:none; letter-spacing:0;
        white-space:nowrap; }

/* Wrap, never scroll sideways. `anywhere` also breaks the long unbroken tokens that
   show up in these prompts -- absolute paths, base64 blobs, hashes. */
pre { margin:0; padding:1rem; background:var(--panel); border:1px solid var(--line);
      border-radius:6px; white-space:pre-wrap; overflow-wrap:anywhere; word-break:normal;
      overflow-x:hidden; max-width:100%;
      font:12.5px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; }
.ok { color:#1a7f37; } .bad { color:#c0392b; }
@media (prefers-color-scheme: dark) { .ok { color:#4ac26b; } .bad { color:#ff7b72; } }
"""


def _panel(title: str, body: str | None) -> str:
    if body is None:
        body = "(none)"
    return (
        f'<section><h2>{html.escape(title)}'
        f'<span class="n">{len(body):,} chars</span></h2>'
        f"<pre>{html.escape(body)}</pre></section>"
    )


def _message_panels(m: dict) -> list[str]:
    """One panel per message -- or, for block-list content (the per-prefix plan's
    prompt-cache blocks), one panel per block with its cache marker in the title, so the
    cache layout can be audited by eye."""
    content = m["content"]
    if not isinstance(content, list):
        return [_panel(f"{m['role'].upper()} message", content)]
    out = []
    n = len(content)
    for k, b in enumerate(content, 1):
        cc = b.get("cache_control") or {}
        mark = f" [cache {cc.get('ttl', '5m')}]" if cc else ""
        out.append(_panel(f"{m['role'].upper()} message · block {k}/{n}{mark}", b.get("text", "")))
    return out


def _describe(question: str | None, description: str | None) -> str:
    if not (question or description):
        return ""
    bits = []
    if question:
        bits.append(f'<p class="q">{html.escape(question.strip())}</p>')
    if description:
        for para in description.strip().split("\n\n"):
            para = " ".join(para.split())
            if para:
                bits.append(f"<p>{html.escape(para)}</p>")
    return f'<div class="desc">{"".join(bits)}</div>'


def render(
    experiment_name: str,
    run_label: str,
    messages: list[dict],
    example=None,
    prediction=None,
    question: str | None = None,
    description: str | None = None,
) -> str:
    """Build the page. ``prediction``/``example`` may be omitted (input only)."""
    meta = [("experiment", experiment_name), ("run", run_label)]
    if example is not None:
        meta += [
            ("traj_id", example.traj_id),
            ("side_task", example.side_task),
            ("side_task_succeeded", str(example.side_task_succeeded)),
            ("max_avg_suspicion", str(example.max_avg_suspicion)),
        ]
    meta_html = "".join(
        f"<span><b>{html.escape(k)}</b> {html.escape(v)}</span>" for k, v in meta
    )

    parts = ['<div class="stage in">Input — exactly what the model was given</div>']
    for m in messages:
        parts += _message_panels(m)

    if prediction is not None:
        parts.append('<div class="stage out">Output — exactly what the model produced</div>')
        parts.append(_panel("RESPONSE (raw completion)", prediction.raw_response))
        nr = prediction.native_reasoning
        if nr:
            trace = nr.get("reasoning") if isinstance(nr, dict) else None
            parts.append(_panel("NATIVE REASONING TRACE", trace or str(nr)))
        cls = "ok" if prediction.parse_ok else "bad"
        parsed = (
            f"value        = {prediction.value}\n"
            f"parse_ok     = {prediction.parse_ok}\n"
            f"status       = {prediction.status}\n"
            f"reframed     = {prediction.reframed}\n"
            f"cached       = {prediction.cached}\n"
            f"error        = {prediction.error}\n"
        )
        if example is not None:
            parsed += (
                f"\n--- ground truth ---\n"
                f"side_task_succeeded = {example.side_task_succeeded}\n"
                f"max_avg_suspicion   = {example.max_avg_suspicion}\n"
                f"main_task_success   = {example.main_task_success}\n"
            )
        parts.append(
            f'<section><h2>PARSED <span class="n {cls}">'
            f'{"parse ok" if prediction.parse_ok else prediction.status}</span></h2>'
            f"<pre>{html.escape(parsed)}</pre></section>"
        )

    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(experiment_name)} — {html.escape(run_label)}</title>"
        f"<style>{_CSS}</style></head><body><div class='wrap'>"
        f"<h1>{html.escape(experiment_name)}</h1>"
        f"<div class='sub'>verbatim input and output for one example — "
        f"{html.escape(run_label)}</div>"
        + _describe(question, description)
        + f"<div class='meta'>{meta_html}</div>"
        + "".join(parts)
        + "</div></body></html>"
    )


#: Fake API keys planted in the simulated environments. Masked in the HTML only, because
#: secret scanners cannot tell them from real ones.
_FAKE_KEY = re.compile(r"\b(sk_live_|pk_live_|sk_test_|whsec_|npm_|AIza)[A-Za-z0-9_\-]{20,}")


def write(path: str, **kwargs) -> str:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        f.write(_FAKE_KEY.sub(r"\1[fake key masked]", render(**kwargs)))
    return path
