import json
import time
import uuid
from pathlib import Path

import litellm
import newrelic.agent
from opentelemetry import trace
from openinference.semconv.trace import SpanAttributes, OpenInferenceSpanKindValues
from app.agents.llm_tracing import llm_endpoint, record_llm_attributes

from app.agents.refund_agent  import refund_agent
from app.agents.cancel_agent  import cancel_agent
from app.agents.reorder_agent import reorder_agent
from app.agents.lookup_agent  import lookup_agent

TRIAGE_PROMPT = (Path(__file__).parent.parent / "prompts" / "triage.txt").read_text()

_ACTIVE_MODEL_PATH = Path(__file__).parent.parent.parent / "active_model.json"

AGENT_REGISTRY = {
    "refund":  refund_agent,
    "cancel":  cancel_agent,
    "reorder": reorder_agent,
    "lookup":  lookup_agent,
}

_tracer = trace.get_tracer("orchestrator")
_SK     = SpanAttributes.OPENINFERENCE_SPAN_KIND
_CHAIN  = OpenInferenceSpanKindValues.CHAIN.value


def _get_active_model() -> str:
    try:
        return json.loads(_ACTIVE_MODEL_PATH.read_text())["model"]
    except Exception:
        return "claude-sonnet-4-6"


def _triage(user_message: str, session_id: str, model: str) -> str:
    with _tracer.start_as_current_span("triage") as span:
        span.set_attribute(_SK, _CHAIN)
        span.set_attribute(SpanAttributes.SESSION_ID, session_id)
        span.set_attribute(SpanAttributes.INPUT_VALUE, user_message)

        with newrelic.agent.ExternalTrace('litellm', llm_endpoint(model), 'POST'):
            response = litellm.completion(
                model=model,
                messages=[
                    {"role": "system", "content": TRIAGE_PROMPT},
                    {"role": "user",   "content": user_message},
                ],
            )
        record_llm_attributes(model, response)
        decision = (response.choices[0].message.content or "").strip().lower()

        for key in AGENT_REGISTRY:
            if key in decision:
                span.set_attribute("triage.decision", key)
                span.set_attribute(SpanAttributes.OUTPUT_VALUE, key)
                return key

        span.set_attribute("triage.decision", "lookup")
        span.set_attribute(SpanAttributes.OUTPUT_VALUE, "lookup")
        return "lookup"


def run_agent(user_message: str) -> dict:
    session_id   = str(uuid.uuid4())
    start_ms     = time.time() * 1000
    active_model = _get_active_model()

    with _tracer.start_as_current_span("orchestrator") as root:
        root.set_attribute(_SK, _CHAIN)
        root.set_attribute(SpanAttributes.SESSION_ID, session_id)
        root.set_attribute(SpanAttributes.INPUT_VALUE, user_message)
        root.set_attribute("orchestrator.model", active_model)

        agent_key = _triage(user_message, session_id, active_model)
        agent     = AGENT_REGISTRY[agent_key]

        root.set_attribute("orchestrator.routed_to", agent.name)

        agent_result = agent.run(user_message, session_id, model=active_model)

        root.set_attribute(SpanAttributes.OUTPUT_VALUE, agent_result["result"])
        root.set_attribute("orchestrator.total_tokens", agent_result["tokens"])
        root.set_attribute("orchestrator.cost_usd",     agent_result["cost_usd"])

    elapsed_ms = (time.time() * 1000) - start_ms
    return {
        "session_id":   session_id,
        "agent_used":   agent.name,
        "result":       agent_result["result"],
        "steps":        agent_result["steps"],
        "total_ms":     round(elapsed_ms, 2),
        "tokens":       agent_result["tokens"],
        "input_tokens": agent_result["input_tokens"],
        "output_tokens":agent_result["output_tokens"],
        "cost_usd":     agent_result["cost_usd"],
        "llm_calls":    agent_result["llm_calls"] + 1,  # +1 for triage call
    }
