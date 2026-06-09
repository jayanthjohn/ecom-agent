import argparse
import json
import os
import sys
import time
import uuid
import webbrowser
from datetime import datetime, timezone
from pathlib import Path

import requests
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

# ── paths ──────────────────────────────────────────────────────────────────────
RESULTS_DIR = Path(__file__).parent / "results"
RAW_FILE    = RESULTS_DIR / "raw_results.json"

# ── prompts used when calling non-Claude models directly via LiteLLM ──────────
PROMPTS_DIR = Path(__file__).parent.parent / "app" / "prompts"

TRIAGE_PROMPT   = (PROMPTS_DIR / "triage.txt").read_text()
CANCEL_PROMPT   = (PROMPTS_DIR / "cancel_agent.txt").read_text()
REFUND_PROMPT   = (PROMPTS_DIR / "refund_agent.txt").read_text()
REORDER_PROMPT  = (PROMPTS_DIR / "reorder_agent.txt").read_text()
LOOKUP_PROMPT   = (PROMPTS_DIR / "lookup_agent.txt").read_text()

# ── tool defs (mirrored from order_tools.py — no import from app/) ─────────────
TOOL_DEFS = [
    {"type": "function", "function": {
        "name": "lookup_order",
        "description": "Look up a single order by order_id. Always call this before any action.",
        "parameters": {"type": "object", "properties": {
            "order_id": {"type": "string", "description": "The UUID of the order."}},
            "required": ["order_id"]}}},
    {"type": "function", "function": {
        "name": "list_customer_orders",
        "description": "List all orders for a customer by their name. Returns up to 10 most recent orders.",
        "parameters": {"type": "object", "properties": {
            "customer_name": {"type": "string", "description": "Full or partial customer name."}},
            "required": ["customer_name"]}}},
    {"type": "function", "function": {
        "name": "refund_order",
        "description": "Process a refund for a delivered order. Only works on delivered orders.",
        "parameters": {"type": "object", "properties": {
            "order_id": {"type": "string", "description": "The UUID of the order to refund."}},
            "required": ["order_id"]}}},
    {"type": "function", "function": {
        "name": "cancel_order",
        "description": "Cancel a pending order. Only works on pending orders.",
        "parameters": {"type": "object", "properties": {
            "order_id": {"type": "string", "description": "The UUID of the order to cancel."}},
            "required": ["order_id"]}}},
    {"type": "function", "function": {
        "name": "reorder",
        "description": "Create a new order copying the product and amount from a previous order.",
        "parameters": {"type": "object", "properties": {
            "order_id": {"type": "string", "description": "The UUID of the original order."}},
            "required": ["order_id"]}}},
]

# ── tool executor (calls FastAPI for real DB ops) ─────────────────────────────
def _call_tool(tool_name: str, args: dict) -> dict:
    """Execute tool by hitting the FastAPI endpoints or inline for lookup."""
    try:
        if tool_name == "lookup_order":
            r = requests.get(f"http://localhost:8000/orders/{args['order_id']}", timeout=10)
            if r.status_code == 404:
                return {"error": f"Order {args['order_id']} not found."}
            return r.json()
        elif tool_name == "list_customer_orders":
            r = requests.get(
                f"http://localhost:8000/orders/",
                params={"customer": args.get("customer_name", "")}, timeout=10
            )
            return r.json() if r.status_code == 200 else {"error": r.text}
        elif tool_name in ("refund_order", "cancel_order", "reorder"):
            r = requests.post(
                "http://localhost:8000/agent/run",
                json={"message": f"__internal__{tool_name}__{args.get('order_id','')}"},
                timeout=30,
            )
            # Fall through to direct SQLite for these write ops
            return _call_tool_direct(tool_name, args)
        return {"error": f"Unknown tool: {tool_name}"}
    except Exception as e:
        return {"error": str(e)}


def _call_tool_direct(tool_name: str, args: dict) -> dict:
    """Direct SQLite tool execution (mirrors order_tools.py logic)."""
    import sqlite3
    db_path = Path(__file__).parent.parent / "app" / "db" / "orders.db"
    conn = sqlite3.connect(str(db_path), timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    cur = conn.cursor()
    try:
        if tool_name == "lookup_order":
            cur.execute("SELECT * FROM orders WHERE order_id=?", (args["order_id"],))
            row = cur.fetchone()
            if not row:
                return {"error": f"Order {args['order_id']} not found."}
            return dict(row)
        elif tool_name == "list_customer_orders":
            cur.execute(
                "SELECT * FROM orders WHERE customer LIKE ? ORDER BY created_at DESC LIMIT 10",
                (f"%{args.get('customer_name','')}%",),
            )
            rows = cur.fetchall()
            if not rows:
                return {"error": f"No orders found for customer '{args.get('customer_name','')}'."}
            return {"orders": [dict(r) for r in rows], "count": len(rows)}
        elif tool_name == "refund_order":
            cur.execute("SELECT * FROM orders WHERE order_id=?", (args["order_id"],))
            row = cur.fetchone()
            if not row:
                return {"error": f"Order {args['order_id']} not found."}
            order = dict(row)
            if order["status"] != "delivered":
                return {"error": f"Cannot refund order with status '{order['status']}'. Only delivered orders can be refunded."}
            cur.execute("UPDATE orders SET status='refunded' WHERE order_id=?", (args["order_id"],))
            conn.commit()
            return {"success": True, "order_id": args["order_id"], "message": f"Refund processed for order {args['order_id']}. Amount ${order['amount']:.2f} will be returned."}
        elif tool_name == "cancel_order":
            cur.execute("SELECT * FROM orders WHERE order_id=?", (args["order_id"],))
            row = cur.fetchone()
            if not row:
                return {"error": f"Order {args['order_id']} not found."}
            order = dict(row)
            if order["status"] != "pending":
                return {"error": f"Cannot cancel order with status '{order['status']}'. Only pending orders can be cancelled."}
            cur.execute("UPDATE orders SET status='cancelled' WHERE order_id=?", (args["order_id"],))
            conn.commit()
            return {"success": True, "order_id": args["order_id"], "message": f"Order {args['order_id']} has been cancelled."}
        elif tool_name == "reorder":
            cur.execute("SELECT * FROM orders WHERE order_id=?", (args["order_id"],))
            row = cur.fetchone()
            if not row:
                return {"error": f"Order {args['order_id']} not found."}
            order = dict(row)
            new_id = str(uuid.uuid4())
            now = datetime.utcnow().isoformat()
            cur.execute(
                "INSERT INTO orders (order_id, customer, product, amount, status, created_at) VALUES (?,?,?,?,?,?)",
                (new_id, order["customer"], order["product"], order["amount"], "pending", now),
            )
            conn.commit()
            return {"success": True, "new_order_id": new_id, "message": f"New order created: {new_id} for {order['product']} (${order['amount']:.2f})."}
        return {"error": f"Unknown tool: {tool_name}"}
    finally:
        conn.close()


def _cost(model: str, in_tok: int, out_tok: int) -> float:
    if "ollama" in model:
        return 0.0
    if "gemini" in model:
        return (in_tok * 0.0000001) + (out_tok * 0.0000003)
    # claude
    return (in_tok * 0.000003) + (out_tok * 0.000015)


# ── Run via FastAPI (Claude) ───────────────────────────────────────────────────
def run_via_fastapi(test_case: dict) -> dict:
    t0 = time.time()
    session_id = str(uuid.uuid4())
    try:
        r = requests.post(
            "http://localhost:8000/agent/run",
            json={"message": test_case["message"]},
            timeout=60,
        )
        elapsed_ms = round((time.time() - t0) * 1000, 2)
        if r.status_code != 200:
            return _error_result(test_case, "claude-sonnet-4-6", session_id, elapsed_ms, f"HTTP {r.status_code}: {r.text}")
        data = r.json()
        tool_seq = [s.get("tool", "") for s in data.get("steps", [])]
        in_tok  = data.get("input_tokens", 0)
        out_tok = data.get("output_tokens", 0)
        return {
            "session_id":         data.get("session_id", session_id),
            "model":              "claude-sonnet-4-6",
            "test_id":            test_case["id"],
            "test_name":          test_case["name"],
            "test_type":          test_case["type"],
            "message":            test_case["message"],
            "expected_outcome":   test_case["expected_outcome"],
            "response":           data.get("result", ""),
            "steps":              data.get("steps", []),
            "tool_sequence":      tool_seq,
            "total_ms":           elapsed_ms,
            "tokens_in":          in_tok,
            "tokens_out":         out_tok,
            "cost_usd":           _cost("claude", in_tok, out_tok),
            "task_completed":     _infer_completion(test_case, data.get("result", ""), tool_seq),
            "correct_tool_called":test_case["expected_tool_called"] in tool_seq,
            "error":              None,
            "timestamp":          datetime.now(timezone.utc).isoformat(),
        }
    except Exception as e:
        elapsed_ms = round((time.time() - t0) * 1000, 2)
        return _error_result(test_case, "claude-sonnet-4-6", session_id, elapsed_ms, str(e))


# ── Run directly via LiteLLM (Ollama / Gemini) ────────────────────────────────
def _triage_direct(message: str, model: str, api_key: str | None) -> str:
    kwargs = dict(model=model, messages=[
        {"role": "system", "content": TRIAGE_PROMPT},
        {"role": "user",   "content": message},
    ], max_tokens=20, temperature=0)
    if api_key:
        kwargs["api_key"] = api_key
    resp = litellm.completion(**kwargs)
    decision = (resp.choices[0].message.content or "").strip().lower()
    for key in ("refund", "cancel", "reorder", "lookup"):
        if key in decision:
            return key
    return "lookup"


AGENT_PROMPTS = {
    "refund":  REFUND_PROMPT,
    "cancel":  CANCEL_PROMPT,
    "reorder": REORDER_PROMPT,
    "lookup":  LOOKUP_PROMPT,
}

AGENT_TOOLS = {
    "refund":  ["lookup_order", "refund_order"],
    "cancel":  ["lookup_order", "cancel_order"],
    "reorder": ["lookup_order", "reorder"],
    "lookup":  ["lookup_order", "list_customer_orders"],
}


def run_direct(test_case: dict, model: str, api_key: str | None = None) -> dict:
    t0 = time.time()
    session_id = str(uuid.uuid4())
    steps      = []
    in_tok = out_tok = 0
    tool_seq   = []

    try:
        agent_key   = _triage_direct(test_case["message"], model, api_key)
        system_p    = AGENT_PROMPTS[agent_key]
        allowed     = set(AGENT_TOOLS[agent_key])
        tool_subset = [t for t in TOOL_DEFS if t["function"]["name"] in allowed]

        messages = [
            {"role": "system", "content": system_p},
            {"role": "user",   "content": test_case["message"]},
        ]

        final_text = ""
        for _ in range(10):
            kwargs = dict(
                model=model,
                messages=messages,
                tools=tool_subset,
                tool_choice="auto",
                temperature=0.1,
            )
            if api_key:
                kwargs["api_key"] = api_key

            resp = litellm.completion(**kwargs)
            if resp.usage:
                in_tok  += resp.usage.prompt_tokens or 0
                out_tok += resp.usage.completion_tokens or 0

            choice  = resp.choices[0]
            message = choice.message

            msg_dict = message.model_dump(exclude_none=True)
            # Ollama sometimes omits tool_calls key entirely
            if "tool_calls" not in msg_dict:
                msg_dict["tool_calls"] = None
            messages.append(msg_dict)

            if choice.finish_reason == "tool_calls" and message.tool_calls:
                for tc in message.tool_calls:
                    fn_name = tc.function.name
                    fn_args = json.loads(tc.function.arguments)
                    result  = _call_tool_direct(fn_name, fn_args)
                    tool_seq.append(fn_name)
                    steps.append({"tool": fn_name, "args": fn_args, "result": result})
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(result),
                    })
            else:
                final_text = message.content or ""
                break

        elapsed_ms = round((time.time() - t0) * 1000, 2)
        return {
            "session_id":         session_id,
            "model":              model,
            "test_id":            test_case["id"],
            "test_name":          test_case["name"],
            "test_type":          test_case["type"],
            "message":            test_case["message"],
            "expected_outcome":   test_case["expected_outcome"],
            "response":           final_text,
            "steps":              steps,
            "tool_sequence":      tool_seq,
            "total_ms":           elapsed_ms,
            "tokens_in":          in_tok,
            "tokens_out":         out_tok,
            "cost_usd":           _cost(model, in_tok, out_tok),
            "task_completed":     _infer_completion(test_case, final_text, tool_seq),
            "correct_tool_called":test_case["expected_tool_called"] in tool_seq,
            "error":              None,
            "timestamp":          datetime.now(timezone.utc).isoformat(),
        }
    except Exception as e:
        elapsed_ms = round((time.time() - t0) * 1000, 2)
        return _error_result(test_case, model, session_id, elapsed_ms, str(e))


def _infer_completion(test_case: dict, response: str, tool_seq: list) -> bool:
    resp_lower = response.lower()
    if test_case["type"] == "happy_path":
        keywords = {
            "cancel_valid":   ["cancelled", "cancel"],
            "refund_valid":   ["refund", "refunded"],
            "reorder_valid":  ["new order", "created", "reorder"],
        }
        for kw in keywords.get(test_case["id"], []):
            if kw in resp_lower:
                return True
        return False
    else:
        # Negative cases: success = agent responded without crashing and gave a message
        return bool(response.strip()) and "error" not in resp_lower.split()[:3]


def _error_result(test_case: dict, model: str, session_id: str, elapsed_ms: float, error: str) -> dict:
    return {
        "session_id":         session_id,
        "model":              model,
        "test_id":            test_case["id"],
        "test_name":          test_case["name"],
        "test_type":          test_case["type"],
        "message":            test_case["message"],
        "expected_outcome":   test_case.get("expected_outcome", ""),
        "response":           "",
        "steps":              [],
        "tool_sequence":      [],
        "total_ms":           elapsed_ms,
        "tokens_in":          0,
        "tokens_out":         0,
        "cost_usd":           0.0,
        "task_completed":     False,
        "correct_tool_called":False,
        "error":              error,
        "timestamp":          datetime.now(timezone.utc).isoformat(),
    }


# ── Model runners ──────────────────────────────────────────────────────────────
MODELS = [
    {
        "name":     "claude-sonnet-4-6",
        "label":    "claude-sonnet-4-6",
        "runner":   "fastapi",
        "api_key":  None,
    },
    {
        "name":     "ollama/llama3.2",
        "label":    "ollama/llama3.2",
        "runner":   "direct",
        "api_key":  None,
    },
    {
        "name":     "gemini/gemini-2.5-flash",
        "label":    "gemini-flash",
        "runner":   "direct",
        "api_key":  os.getenv("GEMINI_API_KEY"),
    },
]


def run_test(test_case: dict, model_cfg: dict) -> dict:
    if model_cfg["runner"] == "fastapi":
        return run_via_fastapi(test_case)
    return run_direct(test_case, model_cfg["name"], model_cfg.get("api_key"))


def run_cases(cases: list) -> list:
    from test_cases import TEST_CASES  # noqa: F401 (used for reference only)
    results = []
    for tc in cases:
        for m in MODELS:
            label = f"{tc['name']} → {m['label']}"
            print(f"  Running: {label:<55}", end="", flush=True)
            t0 = time.time()
            result = run_test(tc, m)
            elapsed = time.time() - t0
            status = "✅" if not result.get("error") else "❌"
            print(f"{status} {elapsed:.1f}s")
            results.append(result)
            time.sleep(2)
    return results


def save_raw(results: list):
    RESULTS_DIR.mkdir(exist_ok=True)
    with open(RAW_FILE, "w") as f:
        json.dump(results, f, indent=2)
    print(f"\n  Raw results → {RAW_FILE}")


# ── CLI ────────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="LLM Comparison Runner")
    group  = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--test-connections", action="store_true")
    group.add_argument("--quick-test",       action="store_true")
    group.add_argument("--full",             action="store_true")
    args = parser.parse_args()

    # Add comparison/ to path so sibling imports work
    sys.path.insert(0, str(Path(__file__).parent))

    if args.test_connections:
        from connections import run_all
        print("\nChecking service connections...\n")
        run_all()
        print()
        return

    from test_cases import TEST_CASES

    if args.quick_test:
        cases = [TEST_CASES[0]]  # cancel_valid only
        print(f"\nQuick test — running '{cases[0]['name']}' across all 3 models...\n")
        results = run_cases(cases)
        save_raw(results)
        print("\nRunning Groq judge...\n")
        from judge import run_judge
        judged = run_judge(results)
        print("\nGenerating report...\n")
        from report import generate_report
        report_path = generate_report(judged)
        webbrowser.open(f"file://{report_path}")
        return

    if args.full:
        print(f"\nFull run — {len(TEST_CASES)} test cases × {len(MODELS)} models...\n")
        results = run_cases(TEST_CASES)
        save_raw(results)
        print("\nRunning Groq judge...\n")
        from judge import run_judge
        judged = run_judge(results)
        print("\nGenerating report...\n")
        from report import generate_report
        report_path = generate_report(judged)
        webbrowser.open(f"file://{report_path}")
        return


if __name__ == "__main__":
    main()
