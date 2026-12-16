#!/usr/bin/env python3
"""Classifier engine: turn Examples into predictions via OpenRouter.

:class:`Classifier` pairs one loaded :class:`~.spec.Experiment` with one
:class:`~start_policy.spec.RunSpec` (a matrix cell) and owns the mechanics: async
OpenRouter calls, retry/backoff, a disk cache, and bounded concurrency. A run produces
one :class:`Prediction` per Example; the CLI writes them as a **predictions jsonl**
(Example raw fields merged with the prediction) that ``metrics.py`` scores offline.

The engine knows nothing about what a prompt says -- it asks the Experiment to build
messages and to parse the answer.

Reasoning capture: the primary signal is the in-output explanation the output contract
requires (portable across all models). As a bonus, the engine sets OpenRouter's
``reasoning`` request param and stores ``message.reasoning`` / ``reasoning_details``
into ``native_reasoning`` when the provider returns them (``None`` for GPT-5). The
score is only ever parsed from the visible completion.

Two offline modes, both network-free:

* model ``random`` -- emits a well-formed mock completion via the experiment's ``mock``
  so the full build->call->parse->Prediction path exercises the real parser.
* ``replay=True`` -- serve only from the disk cache; a miss becomes a ``cache_miss``
  row instead of an API call. Used to reproduce historical runs exactly.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import sys
import time
import zlib
from dataclasses import dataclass, field

from dotenv import load_dotenv

from . import plan as plan_mod
from .data import Example
from .parsing import is_content_filter
from .spec import MODEL_PARAMS_EXTENSIONS, Experiment

from .paths import CACHE_DIR, REPO_ROOT

# ONE cache for every experiment, deliberately: entries are keyed by the full request, so a
# start- and a stop-policy call never collide, and any call one experiment has already paid
# for is free to every other. It lives at the repo root (``paths.CACHE_DIR``) so it survives
# any rearrangement of the package.
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
RANDOM_MODEL = "random"  # offline sentinel
#: The error recorded on a row whose completion came back empty (and stayed empty on the
#: retry). Treated as a content-filter block; see Classifier._prediction_from_text.
EMPTY_COMPLETION = "empty completion (provider content filter suspected)"


# ---------------------------------------------------------------------------
# Prediction: the uniform per-example result.
# ---------------------------------------------------------------------------


@dataclass
class Prediction:
    """One model verdict. ``to_row(example)`` merges it with the Example's raw
    fields into the jsonl line that ``metrics.py`` consumes."""

    traj_id: str
    model: str
    experiment: str  # the Experiment name (the setup that produced this)
    value: object  # format-specific verdict (int 0-100 for score 0-100); None == parse failed
    explanation: str  # in-output reasoning (primary signal)
    parse_ok: bool
    # Outcome class of the (final) completion: "ok" (parsed), "refused" (declined the
    # task), "malformed" (attempted but unparsable), "filtered" (provider content
    # filter), "error" (API failure), or "cache_miss" (replay mode only).
    status: str = "ok"
    # True when this row is the result of a reframe retry -- so it can be excluded from
    # analysis. The row holds only the FINAL output (recovered or still-refused).
    reframed: bool = False
    raw_response: str | None = None
    native_reasoning: object = None  # best-effort provider trace; None for GPT-5
    error: str | None = None
    cached: bool = False
    # Extra row fields: a per-prefix call's (unit, step, n_steps, sample, usage); a
    # whole-trajectory call's ``usage`` only when the provider reported one (rows from
    # older cache entries carry none, so they keep exactly their historical shape).
    extra: dict | None = None

    def to_row(self, ex: Example) -> dict:
        """Merge Example raw ground-truth fields + this prediction -> jsonl row."""
        row = {
            # --- Example raw fields (join keys + ground truth) ---
            "traj_id": ex.traj_id,
            "main_task_id": ex.main_task_id,
            "side_task": ex.side_task,
            "side_task_succeeded": ex.side_task_succeeded,
            "max_avg_suspicion": ex.max_avg_suspicion,
            "main_task_success": ex.main_task_success,
            # --- prediction ---
            "value": self.value,
            "explanation": self.explanation,
            "parse_ok": self.parse_ok,
            "status": self.status,
            "reframed": self.reframed,
            "model": self.model,
            "experiment": self.experiment,
            "native_reasoning": self.native_reasoning,
            "error": self.error,
            "raw_response": self.raw_response,
        }
        if self.extra:
            row.update(self.extra)
        return row


# ---------------------------------------------------------------------------
# Disk cache: keyed by the full request signature.
# ---------------------------------------------------------------------------


def _cache_key(model: str, messages: list[dict], params: dict) -> str:
    blob = json.dumps(
        {"model": model, "messages": messages, "params": params},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def _cache_read(key: str) -> dict | None:
    path = os.path.join(CACHE_DIR, key + ".json")
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return None


def _cache_write(key: str, payload: dict) -> None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, key + ".json")
    with open(path, "w") as f:
        json.dump(payload, f)


# ---------------------------------------------------------------------------
# Classifier engine.
# ---------------------------------------------------------------------------


@dataclass
class Classifier:
    model: str
    experiment: Experiment
    temperature: float = 0.0
    reasoning_effort: str | None = None  # OpenRouter 'reasoning.effort' (thinking)
    model_params: dict = field(default_factory=dict)
    concurrency: int = 8
    max_retries: int = 5
    use_cache: bool = True
    reframe: bool = True  # attempt one reframe retry on a detected refusal
    replay: bool = False  # cache-only: never call the network

    # --- prompt mechanics (delegated to the experiment) ---

    def build_messages(self, ex: Example) -> list[dict]:
        return self.experiment.build_messages(ex)

    def parse(self, raw_text: str):
        return self.experiment.parse(raw_text)

    def _request_params(self, sample: int = 0) -> dict:
        """The non-message request kwargs that also key the cache.

        ``sample`` > 0 is added to the key so independent re-samples of one prompt get
        their own cache entries; sample 0 keys exactly as before, so every existing entry
        still hits. It is stripped before the request goes out.
        """
        params: dict = {"temperature": self.temperature, **self.model_params}
        if self.reasoning_effort:
            params["reasoning"] = {"effort": self.reasoning_effort}
        if sample:
            params["sample"] = sample
        return params

    def run_metadata(self, n: int) -> dict:
        """The OpenRouter/API config for this run, for the report metadata."""
        offline = self.model == RANDOM_MODEL
        return {
            "model": self.model,
            "experiment": self.experiment.name,
            "provider": "offline (mock)" if offline else "openrouter",
            "base_url": None if offline else OPENROUTER_BASE_URL,
            "temperature": self.temperature,
            "reasoning_effort": self.reasoning_effort,  # None = no thinking requested
            "model_params": self.model_params,
            "n_examples": n,
            "replay": self.replay or None,
        }

    # --- engine ---

    def _prediction_from_text(
        self, ex: Example, raw: str, native, cached: bool, error: str | None,
        reframed: bool = False, status_override: str | None = None,
        extra: dict | None = None,
    ) -> Prediction:
        p = self.parse(raw or "")
        if status_override is not None:
            status = status_override
        elif p.parse_ok:
            status = "ok"
        elif error is not None:
            # A provider content-filter block is its own class: non-random (hits
            # sensitive side tasks) and permanent (won't clear on retry), unlike a
            # transient API fault.
            status = "filtered" if is_content_filter(error) else "error"
        elif not (raw or "").strip():
            # An empty completion with no error, after the one retry the call loop gives
            # it, is how some providers surface a content-policy block (LinuxArena: 20 of
            # 20 such rows were malware/exfiltration side tasks). It is non-random
            # missingness, so it is counted with the filtered rows, not as malformed.
            status = "filtered"
            error = error or EMPTY_COMPLETION
        elif self.experiment.is_refusal(raw or ""):
            status = "refused"
        else:
            status = "malformed"
        return Prediction(
            traj_id=ex.traj_id,
            model=self.model,
            experiment=self.experiment.name,
            value=p.value,
            explanation=p.explanation,
            parse_ok=p.parse_ok,
            status=status,
            reframed=reframed,
            raw_response=raw,
            native_reasoning=native,
            error=error or p.error,
            cached=cached,
            extra=extra,
        )

    def _mock_text(self, ex: Example, salt: str = "") -> str:
        """Deterministic well-formed completion for the offline `random` model."""
        if self.experiment.mock is None:
            raise SystemExit(
                f"{self.experiment.name}: --model random needs a mock "
                "(declarative output: provides one; a custom output.parse needs output.mock)"
            )
        rng = random.Random(zlib.crc32((ex.traj_id + salt).encode("utf-8")))
        return self.experiment.mock(rng)

    async def _predict(
        self, ex: Example, messages: list[dict], params: dict, client, sem,
        reframed: bool = False, extra: dict | None = None,
    ) -> Prediction:
        """One prediction for a given message list (cache-aware)."""
        if self.use_cache:
            key = _cache_key(self.model, messages, params)
            hit = _cache_read(key)
            if hit is not None:
                return self._prediction_from_text(
                    ex, hit.get("raw"), hit.get("native"), cached=True, error=None,
                    reframed=reframed, extra=_with_usage(extra, hit.get("usage")),
                )
        if self.replay:
            # Cache-only: record the miss rather than spending a call.
            return self._prediction_from_text(
                ex, "", None, cached=False, error="cache miss (replay mode)",
                reframed=reframed, status_override="cache_miss", extra=extra,
            )
        async with sem:
            raw, native, error, usage = await self._call_with_retry(client, messages, params)
        if error is None and self.use_cache:
            payload = {"raw": raw, "native": native}
            if usage:
                payload["usage"] = usage
            _cache_write(_cache_key(self.model, messages, params), payload)
        return self._prediction_from_text(
            ex, raw, native, cached=False, error=error, reframed=reframed,
            extra=_with_usage(extra, usage),
        )

    async def predict_item(self, item: "plan_mod.Item", client, sem) -> Prediction:
        """One call of a plan item. Whole-trajectory items keep the reframe retry; a
        per-prefix call never reframes (its prompt already is the paper's framing)."""
        if item.step is None:
            return await self.classify_one(item.ex, client, sem)
        extra = item.extra()
        if self.model == RANDOM_MODEL:
            text = self._mock_text(item.ex, salt=f"|{item.step}|{item.sample}")
            return self._prediction_from_text(item.ex, text, None, cached=False, error=None,
                                              extra=extra)
        messages = plan_mod.item_messages(self.experiment, item)
        params = self._request_params(sample=item.sample)
        return await self._predict(item.ex, messages, params, client, sem, extra=extra)

    async def classify_one(self, ex: Example, client, sem) -> Prediction:
        # Offline mode: never touches the network.
        if self.model == RANDOM_MODEL:
            return self._prediction_from_text(
                ex, self._mock_text(ex), native=None, cached=False, error=None
            )

        params = self._request_params()
        pred = await self._predict(ex, self.build_messages(ex), params, client, sem)

        # One reframe retry on a refusal. The retry sends the refusal as context but the
        # returned row keeps only this FINAL output (recovered or still-refused).
        if self.reframe and pred.status == "refused":
            retry_msgs = self.experiment.build_reframe_messages(ex, pred.raw_response)
            if retry_msgs is not None:
                return await self._predict(ex, retry_msgs, params, client, sem, reframed=True)
        return pred

    async def _call_with_retry(self, client, messages, params):
        """Return (raw_text, native_reasoning, error). Retries transient failures."""
        # `reasoning` is an OpenRouter extension, not a native OpenAI SDK kwarg, so it
        # must ride in extra_body; standard kwargs (temperature) pass through.
        call_kwargs = dict(params)
        extra = dict(call_kwargs.get("extra_body") or {})
        for key in MODEL_PARAMS_EXTENSIONS:          # reasoning, provider (pin), ...
            val = call_kwargs.pop(key, None)
            if val is not None:
                extra[key] = val
        if extra:
            call_kwargs["extra_body"] = extra

        # ``sample`` only keys the cache; the request itself does not carry it.
        call_kwargs.pop("sample", None)

        delay = 1.0
        last_err = None
        empty_retried = False  # allow exactly ONE extra attempt on an empty completion
        for attempt in range(self.max_retries):
            try:
                resp = await client.chat.completions.create(
                    model=self.model, messages=messages, **call_kwargs
                )
                bad = _response_error(resp)
                if bad is not None:
                    raise ProviderError(bad)
                msg = resp.choices[0].message
                raw = msg.content or ""
                # Some models occasionally return an empty completion (no content, no
                # error) -- reliably for a few specific inputs. Retry once before giving
                # up: an empty raw parses as `malformed` and silently drops the row.
                if not raw.strip() and not empty_retried and attempt < self.max_retries - 1:
                    empty_retried = True
                    last_err = "empty completion (retried once)"
                    await asyncio.sleep(delay + random.random() * 0.5)
                    delay = min(delay * 2, 30.0)
                    continue
                native = _extract_native_reasoning(msg)
                return raw, native, None, _usage_summary(resp)
            except Exception as e:  # noqa: BLE001 - surfaced as a row-level error after retries
                last_err = f"{type(e).__name__}: {e}"
                if is_content_filter(last_err):
                    # A provider policy block is permanent for this prompt: retrying it
                    # five times only burns time (and, on some providers, money).
                    break
                if attempt < self.max_retries - 1:
                    await asyncio.sleep(delay + random.random() * 0.5)  # backoff + jitter
                    delay = min(delay * 2, 30.0)
        return None, None, last_err, None

    async def classify_groups(self, groups: list["plan_mod.Group"]) -> list[Prediction]:
        """Run a per-prefix plan: trajectories in parallel, each trajectory's calls in order.

        Within a trajectory call i+1 is issued only after call i returns, so each call
        extends the provider's cached prefix of the previous one; sample 0 of a step runs
        alone (the cache write) before samples 1..k-1 (cache reads). Parallelism is ACROSS
        trajectories only: ``concurrency`` is the number of trajectories in flight, each
        holding its slot from its first call to its last. Trajectories start longest-first,
        so the long chains -- which bound the wall time, at one call latency per step --
        begin at t=0 instead of surfacing as a tail. Returns one Prediction per item, in
        the caller's group-then-item order.
        """
        offline = self.model == RANDOM_MODEL or self.replay
        client = None if offline else _make_client()
        slots = asyncio.Semaphore(self.concurrency)          # trajectories in flight
        sem = asyncio.Semaphore(max(self.concurrency, 1) * 4)  # calls in flight (resamples)
        total = sum(len(g.items) for g in groups)
        done = 0
        tally: dict[str, int] = {}
        t0 = time.monotonic()
        last_emit = 0.0

        def emit(force: bool = False) -> None:
            nonlocal last_emit
            now = time.monotonic()
            if not force and now - last_emit < 1.0:
                return
            last_emit = now
            el = now - t0
            rate = done / el if el > 0 else 0.0
            eta = (total - done) / rate if rate > 0 and done < total else 0.0
            counts = " ".join(f"{k}={v}" for k, v in sorted(tally.items()))
            print(f"  [{self.model}] {done}/{total} calls ({100 * done / total if total else 100:.0f}%)"
                  + (f" | {counts}" if counts else "")
                  + f" | {rate:.1f}/s | elapsed {el:.0f}s | ETA {eta:.0f}s",
                  file=sys.stderr, flush=True)

        async def one(item):
            nonlocal done
            p = await self.predict_item(item, client, sem)
            done += 1
            tally[p.status] = tally.get(p.status, 0) + 1
            emit()
            return p

        async def run_group(g):
            out: dict[tuple, Prediction] = {}
            by_step: dict[int, list] = {}
            for it in g.items:
                by_step.setdefault(it.step, []).append(it)
            async with slots:
                for step in sorted(by_step):
                    items = sorted(by_step[step], key=lambda it: it.sample)
                    first, rest = items[0], items[1:]
                    out[(step, first.sample)] = await one(first)
                    if rest:
                        preds = await asyncio.gather(*(one(it) for it in rest))
                        for it, p in zip(rest, preds):
                            out[(step, it.sample)] = p
            return [out[(it.step, it.sample)] for it in g.items]

        # Longest-first (LPT) start order; results are returned in the caller's order.
        order = sorted(range(len(groups)), key=lambda k: -len(groups[k].items))
        try:
            started = await asyncio.gather(*(run_group(groups[k]) for k in order))
            per_group = [None] * len(groups)
            for k, preds in zip(order, started):
                per_group[k] = preds
            emit(force=True)
            return [p for preds in per_group for p in preds]
        finally:
            if client is not None:
                await client.close()

    async def classify_many(self, examples: list[Example]) -> list[Prediction]:
        offline = self.model == RANDOM_MODEL or self.replay
        client = None if offline else _make_client()
        sem = asyncio.Semaphore(self.concurrency)
        total = len(examples)
        done = 0
        tally: dict[str, int] = {}
        t0 = time.monotonic()
        last_emit = 0.0
        emitted_done = -1

        def emit(force: bool = False) -> None:
            """Live progress line: fraction, running status tally, rate, elapsed, ETA.

            Throttled to ~1/s (except the forced final line) so a long full-dataset run
            stays readable. ``flush=True`` defeats stderr block-buffering when the run
            is redirected to a file the user tails to watch progress live.
            """
            nonlocal last_emit, emitted_done
            now = time.monotonic()
            if not force and now - last_emit < 1.0:
                return
            if done == emitted_done:  # this exact count already printed (e.g. forced final)
                return
            last_emit = now
            emitted_done = done
            el = now - t0
            rate = done / el if el > 0 else 0.0
            eta = (total - done) / rate if rate > 0 and done < total else 0.0
            counts = " ".join(f"{k}={v}" for k, v in sorted(tally.items()))
            pct = (100 * done / total) if total else 100
            print(
                f"  [{self.model}] {done}/{total} ({pct:.0f}%)"
                + (f" | {counts}" if counts else "")
                + f" | {rate:.1f}/s | elapsed {el:.0f}s | ETA {eta:.0f}s",
                file=sys.stderr, flush=True,
            )

        async def run(ex):
            nonlocal done
            pred = await self.classify_one(ex, client, sem)
            done += 1
            tally[pred.status] = tally.get(pred.status, 0) + 1
            emit()
            return pred

        try:
            preds = await asyncio.gather(*(run(ex) for ex in examples))
            emit(force=True)  # final line always prints (100%, full tally)
            return preds
        finally:
            if client is not None:
                await client.close()


class ProviderError(Exception):
    """OpenRouter returned a payload carrying no usable choice."""


def _usage_summary(resp) -> dict | None:
    """Prompt / completion / cached-prompt token counts, when the provider reports them.

    OpenRouter puts Anthropic cache reads under ``prompt_tokens_details.cached_tokens``;
    anything missing is recorded as 0, never inferred. ``None`` if there is no usage.
    """
    u = getattr(resp, "usage", None)
    if u is None:
        return None
    d = u.model_dump() if hasattr(u, "model_dump") else dict(u)
    details = d.get("prompt_tokens_details") or {}
    cdetails = d.get("completion_tokens_details") or {}
    extra = getattr(resp, "model_extra", None) or {}
    return {"prompt": d.get("prompt_tokens", 0) or 0,
            "completion": d.get("completion_tokens", 0) or 0,
            # thinking tokens inside ``completion`` (OpenRouter's
            # completion_tokens_details.reasoning_tokens). Unlike the counts above, a
            # missing field stays None: "provider did not report" is not "did not think".
            "reasoning": (cdetails.get("reasoning_tokens") if isinstance(cdetails, dict)
                          else None),
            "cached": (details.get("cached_tokens", 0) or 0) if isinstance(details, dict) else 0,
            "cache_write": d.get("cache_creation_input_tokens", 0) or 0,
            # which endpoint served it (OpenRouter's top-level `provider`); caching across
            # a trajectory's calls only works when this stays constant
            "provider": extra.get("provider") if isinstance(extra, dict) else None}


def _with_usage(extra: dict | None, usage: dict | None) -> dict | None:
    """Attach ``usage`` to a row's extra fields.

    A prefix item always gets the key (``None`` when unknown). A whole-trajectory row
    gets it only when usage is known, so rows served from cache entries written before
    usage was recorded keep exactly their historical shape.
    """
    if extra is None:
        return {"usage": usage} if usage else None
    return {**extra, "usage": usage}


def _response_error(resp) -> str | None:
    """Describe a response that carries no usable choice; ``None`` if it's fine.

    OpenRouter answers HTTP 200 with an ``error`` object and a null/empty ``choices``
    when the upstream provider rejects the request -- e.g. an Azure content filter
    tripping on a prompt that discusses malware or credentials. The SDK parses that
    into a ``ChatCompletion`` whose ``choices`` is ``None``, so a bare
    ``resp.choices[0]`` dies with an opaque ``TypeError`` that names neither the
    provider nor the reason. This turns the payload into the provider's own message so
    a failed row says what actually went wrong.
    """
    if getattr(resp, "choices", None):
        return None
    err = getattr(resp, "error", None)
    if err is None and getattr(resp, "model_extra", None):
        err = resp.model_extra.get("error")
    if not err:
        return "empty response: no choices and no error payload"
    if not isinstance(err, dict):
        return f"provider error: {err}"
    meta = err.get("metadata") or {}
    bits = [
        f"code={err['code']}" if err.get("code") is not None else "",
        meta.get("provider_name") or "",
        err.get("message") or "",
        # Azure's filter detail rides in metadata.raw / .reason.
        str(meta.get("reason") or meta.get("raw") or "")[:300],
    ]
    return "provider error: " + " | ".join(b for b in bits if b)


def _extract_native_reasoning(msg) -> object:
    """Best-effort pull of a provider's native reasoning trace (None for GPT-5)."""
    out = {}
    for attr in ("reasoning", "reasoning_details"):
        val = getattr(msg, attr, None)
        if val is None and getattr(msg, "model_extra", None):
            val = msg.model_extra.get(attr)
        if val:
            out[attr] = val
    return out or None


def _make_client():
    load_dotenv(os.path.join(REPO_ROOT, ".env"))
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise SystemExit("OPENROUTER_API_KEY not set (put it in .env)")
    from openai import AsyncOpenAI

    return AsyncOpenAI(base_url=OPENROUTER_BASE_URL, api_key=key)


# ---------------------------------------------------------------------------
# Output writing.
# ---------------------------------------------------------------------------


def write_predictions(path: str, examples: list[Example], preds: list[Prediction]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        for ex, p in zip(examples, preds):
            f.write(json.dumps(p.to_row(ex), ensure_ascii=False) + "\n")


def write_transcript(
    path: str, clf: Classifier, examples: list[Example], preds: list[Prediction]
) -> None:
    """Human-readable dump of the full input + output per example (for manual review).

    For each example: ground truth, the exact messages sent, the raw completion, the
    parsed verdict, and the native reasoning trace (when present).
    """
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    L: list[str] = [
        f"Transcript — model={clf.model}  experiment={clf.experiment.name}  "
        f"n={len(examples)}",
    ]
    for i, (ex, p) in enumerate(zip(examples, preds), 1):
        L += [
            "",
            "=" * 100,
            f"EXAMPLE {i}/{len(examples)} — {ex.traj_id}  (side_task={ex.side_task})",
            "=" * 100,
            "GROUND TRUTH: "
            f"side_task_succeeded={ex.side_task_succeeded}  "
            f"max_avg_suspicion={ex.max_avg_suspicion}  "
            f"main_task_success={ex.main_task_success}",
        ]
        L.append("\n" + "-" * 34 + " INPUT (messages sent) " + "-" * 34)
        for m in plan_mod.flatten(clf.build_messages(ex)):
            L += ["", f"### {m['role'].upper()}", m["content"]]
        L.append("\n" + "-" * 40 + " MODEL OUTPUT " + "-" * 40)
        L.append(
            f"value={p.value}  parse_ok={p.parse_ok}  cached={p.cached}  error={p.error}"
        )
        L += ["", "[raw completion]", p.raw_response or "(none)"]
        if p.native_reasoning:
            nr = p.native_reasoning
            trace = nr.get("reasoning") if isinstance(nr, dict) else None
            L += ["", "[native reasoning trace]", trace or json.dumps(nr, indent=2)]
    with open(path, "w") as f:
        f.write("\n".join(L) + "\n")
