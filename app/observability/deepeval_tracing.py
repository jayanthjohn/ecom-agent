"""
In-app DeepEval tracing for ecom-agent  (SELF-CONTAINED — no harness import).

Sub-case 1 of the observability comparison: the @observe decorators live
INSIDE the app (orchestrator, specialist agents, tool functions, and the
LiteLLM call site) rather than in an external HTTP harness.  Because the spans
are created from inside the real call stack, the resulting trace has depth the
standalone harness (deepeval-observe-harness) could never see: individual
per-tool spans, per-LLM-call token/cost, the triage/routing LLM call, and the
specialist sub-agent layer.

This module deliberately does NOT import the harness repo or add it to
sys.path.  Doing so would trigger the harness's own module-level monkeypatch as
a side effect and hard-wire a dependency on that repo's on-disk location.
Instead we copy just the SCHEMA logic — the flatten_trace record shape and the
save_trace write behavior — so records match the harness's traces.jsonl field
names/structure while staying fully self-contained inside ecom-agent.

Persistence layer (mirrors the harness's shape, own implementation):
    - flatten_trace(trace)  -> list of flat, DB-ready per-span dicts (record
                               schema IDENTICAL to the harness's traces.jsonl).
    - save_trace(record)    -> the ONLY storage seam; appends one JSON line to
                               traces/inapp_traces.jsonl (a DIFFERENT filename
                               from the harness's traces/traces.jsonl so both
                               can sit side by side without collision).
    - _capturing_post_trace -> our OWN monkeypatch of trace_manager.post_trace,
                               installed by install() in THIS process only.

deepeval 4.0.6 trace-access note (verified against THIS repo's installed
version, which matches the harness's 4.0.6):
    There is still NO public trace-completion callback/exporter.
    trace_manager.configure() takes only mask/environment/sampling_rate/
    confident_api_key/clients/tracing_enabled.  The internal dispatch point for
    a *finished* trace is trace_manager.post_trace(trace), invoked from
    end_trace().  Without a Confident AI key it early-returns but is still
    called, so wrapping it is the clean capture point for the fully built Trace
    (all spans, parent links, timings).  Same seam, same version as the harness.
"""

import json
import types
from datetime import datetime, timezone
from pathlib import Path

import deepeval
from deepeval.tracing import observe, trace_manager, update_current_span
from deepeval.tracing.context import current_span_context
from deepeval.tracing.types import AgentSpan, LlmSpan, RetrieverSpan, ToolSpan
from deepeval.tracing.utils import perf_counter_to_datetime, to_zod_compatible_iso

# ---------------------------------------------------------------------------
# HARD VERSION GUARD.
# This module deliberately reaches into deepeval INTERNALS that are NOT part of
# its public API and carry no cross-version stability guarantee:
#   * trace_manager.post_trace          (monkeypatched capture seam)
#   * current_span_context.get()        (grabbing the live span)
#   * span.model / .input_token_count / .output_token_count  (direct assignment)
#   * flatten_trace walks Trace.root_spans / span.children / span.parent_uuid
# All of the above were verified against deepeval 4.0.6.  If the installed
# version differs, fail LOUDLY here instead of silently emitting broken traces.
# ---------------------------------------------------------------------------
_REQUIRED_DEEPEVAL_VERSION = "4.0.6"
_INSTALLED_DEEPEVAL_VERSION = getattr(deepeval, "__version__", "unknown")
if _INSTALLED_DEEPEVAL_VERSION != _REQUIRED_DEEPEVAL_VERSION:
    raise RuntimeError(
        "app/observability/deepeval_tracing.py requires deepeval=="
        f"{_REQUIRED_DEEPEVAL_VERSION}, but deepeval=={_INSTALLED_DEEPEVAL_VERSION} "
        "is installed. This module depends on deepeval INTERNAL APIs "
        "(trace_manager.post_trace, current_span_context, direct span.model/"
        "token-count assignment) that are not guaranteed stable across versions. "
        f"Pin deepeval=={_REQUIRED_DEEPEVAL_VERSION} (see requirements.txt) or "
        "re-verify these internals against the new version before bumping."
    )

# Project-root/traces/inapp_traces.jsonl  (module lives at app/observability/).
TRACES_DIR = Path(__file__).resolve().parents[2] / "traces"
TRACES_FILE = TRACES_DIR / "inapp_traces.jsonl"

# Value written into metadata.source so these records are distinguishable from
# the harness's (which uses "deepeval").  The record SCHEMA/shape is identical;
# only this value differs so the two side-by-side files can be told apart.
SOURCE_TAG = "deepeval-inapp"
DEEPEVAL_VERSION = getattr(deepeval, "__version__", "unknown")

# Every flat span record written this run (also kept in-memory so a caller can
# print/inspect what was persisted).
_saved_records: list[dict] = []

_SPAN_TYPE_BY_CLASS = {
    AgentSpan: "agent",
    ToolSpan: "tool",
    LlmSpan: "llm",
    RetrieverSpan: "retriever",
}


def _span_type(span) -> str:
    for cls, name in _SPAN_TYPE_BY_CLASS.items():
        if isinstance(span, cls):
            return name
    return "base"


def _iso(perf_time) -> str | None:
    """deepeval perf_counter float -> zod/ISO-8601 UTC string (deepeval's own
    converters, so timestamps match what deepeval would have sent upstream)."""
    if perf_time is None:
        return None
    return to_zod_compatible_iso(perf_counter_to_datetime(perf_time))


def _stringify(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, default=str, ensure_ascii=False)
    except Exception:
        return str(value)


def _latency_ms(span) -> float | None:
    if span.start_time is None or span.end_time is None:
        return None
    return round((span.end_time - span.start_time) * 1000.0, 3)


def flatten_trace(trace) -> list[dict]:
    """Finished deepeval Trace -> list of flat per-span dicts.

    Record schema is IDENTICAL to the harness's traces.jsonl: one dict per span
    (root_spans -> children walk), every top-level key a would-be column, with
    `metadata` a JSON sub-object holding source/deepeval_version/span_metadata.
    """
    captured_at = to_zod_compatible_iso(datetime.now(timezone.utc))
    records: list[dict] = []

    def walk(span) -> None:
        span_type = _span_type(span)

        raw_meta = dict(span.metadata or {})
        # LLM spans carry `model` natively; other spans surface it via
        # metadata.model_id (same fallback the harness used for its tool span).
        model = getattr(span, "model", None) or raw_meta.get("model_id")

        record = {
            # --- identity / linkage ---
            "trace_id": trace.uuid,
            "span_id": span.uuid,
            "parent_span_id": span.parent_uuid,
            # --- classification ---
            "span_name": span.name,
            "span_type": span_type,  # agent | tool | llm | retriever | base
            # --- payload ---
            "input": _stringify(span.input),
            "output": _stringify(span.output),
            # --- timing ---
            "start_time": _iso(span.start_time),
            "end_time": _iso(span.end_time),
            "latency_ms": _latency_ms(span),
            # --- model / status ---
            "model": model,
            "status": "error" if span.error else "success",
            "error": span.error,
            # --- everything else as a JSON sub-object ---
            "metadata": {
                "source": SOURCE_TAG,
                "deepeval_version": DEEPEVAL_VERSION,
                "test_case_name": raw_meta.get("test_name"),
                "trace_name": trace.name,
                "tags": trace.tags,
                "environment": trace.environment,
                "captured_at": captured_at,
                # raw span-level metadata (tokens, cost, session_id, agent, ...)
                "span_metadata": raw_meta,
            },
        }
        records.append(record)
        for child in (span.children or []):
            walk(child)

    for root in (trace.root_spans or []):
        walk(root)
    return records


def save_trace(trace_data: dict) -> None:
    """Persist ONE flat span record.

    *** The single storage seam. ***  Same shape/behavior as the harness's
    save_trace: today it appends one JSON line to traces/inapp_traces.jsonl;
    swap the body for a DB INSERT later and nothing else changes.
    """
    TRACES_DIR.mkdir(parents=True, exist_ok=True)
    with TRACES_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(trace_data, ensure_ascii=False, default=str) + "\n")
    _saved_records.append(trace_data)


# ---------------------------------------------------------------------------
# deepeval hook: feed each FINISHED trace into flatten + save.
# Our OWN monkeypatch, installed once (idempotent) via install().  Does NOT
# reuse or trigger the harness's hook — this repo is self-contained.
# ---------------------------------------------------------------------------
_installed = False
_original_post_trace = None


def install() -> None:
    """Idempotently monkeypatch trace_manager.post_trace to capture + persist
    every finished trace.  Safe to call from multiple import sites."""
    global _installed, _original_post_trace
    if _installed:
        return
    _original_post_trace = trace_manager.post_trace

    def _capturing_post_trace(self, trace):
        try:
            for record in flatten_trace(trace):
                save_trace(record)
        except Exception as exc:  # never let persistence break a live request
            print(f"  [inapp-trace-persist ERROR] {exc}")
        return _original_post_trace(trace)

    trace_manager.post_trace = types.MethodType(_capturing_post_trace, trace_manager)
    _installed = True


# ---------------------------------------------------------------------------
# LLM span helper — wraps the ACTUAL LiteLLM completion call site.
# Both the orchestrator's triage call and the specialist ReAct loop route
# their litellm.completion() through here so every model call is its own
# type="llm" span enriched with model + token usage + cost.
# ---------------------------------------------------------------------------
@observe(type="llm")
def traced_completion(**kwargs):
    """Call litellm.completion(**kwargs) inside a type='llm' span, enriching the
    span with model, token usage, and cost from the LiteLLM response object."""
    import litellm  # local import: keep this module import-light

    model = kwargs.get("model")
    messages = kwargs.get("messages")

    response = litellm.completion(**kwargs)

    # --- pull enrichment out of the LiteLLM response object ---
    prompt_tokens = completion_tokens = total_tokens = 0
    usage = getattr(response, "usage", None)
    if usage:
        prompt_tokens = usage.prompt_tokens or 0
        completion_tokens = usage.completion_tokens or 0
        total_tokens = (usage.total_tokens
                        or (prompt_tokens + completion_tokens))

    cost_usd = 0.0
    try:
        cost_usd = litellm.completion_cost(completion_response=response) or 0.0
    except Exception:
        cost_usd = 0.0

    # Readable output preview: assistant content or the tool call(s) requested.
    out_preview = ""
    try:
        msg = response.choices[0].message
        if msg.content:
            out_preview = msg.content
        elif getattr(msg, "tool_calls", None):
            out_preview = json.dumps(
                [{"name": tc.function.name, "arguments": tc.function.arguments}
                 for tc in msg.tool_calls],
                default=str,
            )
    except Exception:
        pass

    # Populate the LlmSpan's NATIVE fields (model / token counts) so they land
    # in the top-level record columns, then attach the rest as metadata.
    span = current_span_context.get()
    if span is not None:
        try:
            span.model = model
            span.input_token_count = prompt_tokens
            span.output_token_count = completion_tokens
        except Exception:
            pass

    update_current_span(
        input=_stringify(messages),
        output=out_preview,
        metadata={
            "model_id": model,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "cost_usd": round(cost_usd, 6),
            "finish_reason": getattr(response.choices[0], "finish_reason", None),
        },
    )
    return response


# Install the capture hook as soon as this module is imported anywhere.
install()
