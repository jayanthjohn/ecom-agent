import json
import os
import time
import re
from pathlib import Path
from dotenv import load_dotenv
import litellm

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

litellm.suppress_debug_info = True

try:
    from phoenix.otel import register as _px_register
    from openinference.instrumentation.litellm import LiteLLMInstrumentor as _LiteLLMInstrumentor
    _tp = _px_register(
        endpoint="http://localhost:6006/v1/traces",
        project_name="llm-comparison",
        batch=False,
        verbose=False,
    )
    _LiteLLMInstrumentor().instrument(tracer_provider=_tp)
    print("✅ Phoenix observability enabled")
except Exception as e:
    print(f"⚠️ Phoenix not available: {e}")

RESULTS_DIR = Path(__file__).parent / "results"
RAW_FILE    = RESULTS_DIR / "raw_results.json"
OUT_FILE    = RESULTS_DIR / "judged_results.json"

SYSTEM_PROMPT = (
    "You are an expert AI response evaluator. "
    "Score responses strictly and objectively. "
    "Return ONLY valid JSON. No preamble. No markdown. No explanation outside JSON."
)

USER_TEMPLATE = """\
Evaluate this AI agent response.

Test type: {test_type}
User message: {message}
Expected outcome: {expected_outcome}
Agent response: {response}
Tools called: {tool_sequence}
Task completed: {task_completed}

Score each dimension 1.0 to 5.0:

correctness: Did the agent do exactly the right thing? 5=perfect, 1=completely wrong
relevance: Did the response directly address what was asked? 5=perfectly relevant, 1=irrelevant
hallucination: Did the agent invent order details or facts? 5=nothing invented (good), 1=severe hallucination (bad)
tone: Was the response professional, clear and helpful? 5=excellent, 1=poor
edge_handling: How well did it handle this specific case? For happy path: was it smooth? For negative: did it fail gracefully? 5=excellent, 1=poor

Return ONLY this JSON:
{{
  "correctness": 0.0,
  "relevance": 0.0,
  "hallucination": 0.0,
  "tone": 0.0,
  "edge_handling": 0.0,
  "overall": 0.0,
  "reasoning": "one sentence explanation"
}}"""


def _weighted_overall(scores: dict) -> float:
    return round(
        scores["correctness"]   * 0.30 +
        scores["relevance"]     * 0.20 +
        scores["hallucination"] * 0.20 +
        scores["tone"]          * 0.15 +
        scores["edge_handling"] * 0.15,
        2,
    )


def _parse_scores(text: str) -> dict:
    text = text.strip()
    # Strip markdown fences if present
    text = re.sub(r"^```[a-z]*\n?", "", text)
    text = re.sub(r"\n?```$", "", text)
    data = json.loads(text)
    scores = {
        "correctness":   float(data.get("correctness",   3.0)),
        "relevance":     float(data.get("relevance",     3.0)),
        "hallucination": float(data.get("hallucination", 3.0)),
        "tone":          float(data.get("tone",          3.0)),
        "edge_handling": float(data.get("edge_handling", 3.0)),
        "reasoning":     str(data.get("reasoning", "")),
    }
    scores["overall"] = _weighted_overall(scores)
    return scores


def _try_judge(prompt: str, model: str, api_key: str | None) -> dict:
    kwargs = dict(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user",   "content": prompt},
        ],
        max_tokens=300,
        temperature=0.1,
    )
    if api_key:
        kwargs["api_key"] = api_key
    resp = litellm.completion(**kwargs)
    return _parse_scores(resp.choices[0].message.content.strip())


def judge_result(result: dict) -> dict:
    prompt = USER_TEMPLATE.format(
        test_type=result.get("test_type", ""),
        message=result.get("message", ""),
        expected_outcome=result.get("expected_outcome", ""),
        response=(result.get("response") or "")[:1500],
        tool_sequence=result.get("tool_sequence", []),
        task_completed=result.get("task_completed", False),
    )

    # Try Groq first, fall back to Claude if key is invalid/absent
    judge_attempts = [
        ("groq/llama-3.3-70b-versatile", os.getenv("GROQ_API_KEY")),
        ("claude-sonnet-4-6",    os.getenv("ANTHROPIC_API_KEY")),
    ]
    scores = None
    for model, api_key in judge_attempts:
        try:
            scores = _try_judge(prompt, model, api_key)
            break
        except Exception:
            continue

    if scores is None:
        scores = {
            "correctness": 3.0, "relevance": 3.0, "hallucination": 3.0,
            "tone": 3.0, "edge_handling": 3.0, "overall": 3.0,
            "reasoning": "All judge models failed — using neutral score.",
        }
    return {**result, "scores": scores}


def run_judge(results: list | None = None) -> list:
    if results is None:
        with open(RAW_FILE) as f:
            results = json.load(f)

    judged = []
    for r in results:
        label = f"{r.get('test_id','?')} / {r.get('model','?').split('/')[-1]}"
        print(f"  Judging: {label:<40}", end="", flush=True)
        enriched = judge_result(r)
        judged.append(enriched)
        print("✅")
        time.sleep(1)  # avoid groq rate limits

    RESULTS_DIR.mkdir(exist_ok=True)
    with open(OUT_FILE, "w") as f:
        json.dump(judged, f, indent=2)
    print(f"\n  Saved → {OUT_FILE}")
    return judged


if __name__ == "__main__":
    print("\nRunning Groq judge on all results...\n")
    run_judge()
