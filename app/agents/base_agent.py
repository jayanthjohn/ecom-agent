import json
import time
from pathlib import Path

import litellm
from opentelemetry import trace
from openinference.semconv.trace import SpanAttributes, OpenInferenceSpanKindValues

from deepeval.tracing import observe, update_current_span
from app.observability.deepeval_tracing import traced_completion

MAX_ITERATIONS = 10
_CHAIN = OpenInferenceSpanKindValues.CHAIN.value
_TOOL  = OpenInferenceSpanKindValues.TOOL.value
_SK    = SpanAttributes.OPENINFERENCE_SPAN_KIND


def _load_prompt(filename: str) -> str:
    return (Path(__file__).parent.parent / "prompts" / filename).read_text()


class BaseAgent:
    def __init__(self, name: str, prompt_file: str, tool_defs: list, tool_handlers: dict):
        self.name = name
        self.system_prompt = _load_prompt(prompt_file)
        self.tool_defs = tool_defs
        self.tool_handlers = tool_handlers
        self._tracer = trace.get_tracer(name)

    @observe(type="agent")
    def run(self, user_message: str, session_id: str, model: str = "claude-sonnet-4-6") -> dict:
        # Name this deepeval agent span after the specialist (e.g. refund-agent)
        # and set its input; output/metadata are filled in at each return below.
        update_current_span(name=self.name, input=user_message)
        with self._tracer.start_as_current_span(self.name) as span:
            span.set_attribute(_SK, _CHAIN)
            span.set_attribute(SpanAttributes.SESSION_ID, session_id)
            span.set_attribute(SpanAttributes.INPUT_VALUE, user_message)
            span.set_attribute("agent.name", self.name)
            span.set_attribute("agent.model", model)

            messages = [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": user_message},
            ]
            steps = []
            total_tokens = input_tokens = output_tokens = 0
            total_cost = 0.0
            llm_calls = 0

            for _ in range(MAX_ITERATIONS):
                response = traced_completion(
                    model=model,
                    messages=messages,
                    tools=self.tool_defs,
                    tool_choice="auto",
                )
                llm_calls += 1

                if response.usage:
                    input_tokens  += response.usage.prompt_tokens     or 0
                    output_tokens += response.usage.completion_tokens  or 0
                    total_tokens  += input_tokens + output_tokens

                total_cost += litellm.completion_cost(completion_response=response) or 0.0

                choice  = response.choices[0]
                message = choice.message
                messages.append(message.model_dump(exclude_none=True))

                if choice.finish_reason == "tool_calls" and message.tool_calls:
                    for tc in message.tool_calls:
                        fn_name = tc.function.name
                        fn_args = json.loads(tc.function.arguments)
                        handler = self.tool_handlers.get(fn_name)

                        with self._tracer.start_as_current_span(fn_name) as ts:
                            ts.set_attribute(_SK, _TOOL)
                            ts.set_attribute("tool.name", fn_name)
                            ts.set_attribute(SpanAttributes.INPUT_VALUE, json.dumps(fn_args))

                            t0 = time.time() * 1000
                            try:
                                result = handler(**fn_args) if handler else {"error": f"Unknown tool: {fn_name}"}
                            except Exception as exc:
                                result = {"error": str(exc)}
                            tool_ms = round((time.time() * 1000) - t0, 2)

                            ts.set_attribute(SpanAttributes.OUTPUT_VALUE, json.dumps(result))

                        steps.append({"tool": fn_name, "args": fn_args, "result": result, "tool_ms": tool_ms})
                        messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result)})
                else:
                    final_text = message.content or ""
                    span.set_attribute(SpanAttributes.OUTPUT_VALUE, final_text)
                    span.set_attribute("agent.llm_calls",    llm_calls)
                    span.set_attribute("agent.total_tokens", total_tokens)
                    span.set_attribute("agent.cost_usd",     round(total_cost, 6))
                    update_current_span(
                        output=final_text,
                        metadata={
                            "agent_used": self.name,
                            "session_id": session_id,
                            "model_id": model,
                            "llm_calls": llm_calls,
                            "total_tokens": total_tokens,
                            "input_tokens": input_tokens,
                            "output_tokens": output_tokens,
                            "cost_usd": round(total_cost, 6),
                            "tool_calls": [s["tool"] for s in steps],
                        },
                    )
                    return {
                        "result":        final_text,
                        "steps":         steps,
                        "tokens":        total_tokens,
                        "input_tokens":  input_tokens,
                        "output_tokens": output_tokens,
                        "cost_usd":      round(total_cost, 6),
                        "llm_calls":     llm_calls,
                    }

            span.set_attribute(SpanAttributes.OUTPUT_VALUE, "Max iterations reached.")
            update_current_span(
                output="Max iterations reached without a final answer.",
                metadata={
                    "agent_used": self.name,
                    "session_id": session_id,
                    "model_id": model,
                    "llm_calls": llm_calls,
                    "total_tokens": total_tokens,
                    "cost_usd": round(total_cost, 6),
                    "tool_calls": [s["tool"] for s in steps],
                },
            )
            return {
                "result":        "Max iterations reached without a final answer.",
                "steps":         steps,
                "tokens":        total_tokens,
                "input_tokens":  input_tokens,
                "output_tokens": output_tokens,
                "cost_usd":      round(total_cost, 6),
                "llm_calls":     llm_calls,
            }
