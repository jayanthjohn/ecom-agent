# E-Commerce Support Agent Project

## What we are building
A FastAPI-based multi-agent system where Claude (via LiteLLM) handles
customer support requests — refunds, cancellations, reorders, and order lookups.
An orchestrator triages each request and routes it to a specialist agent.
Observability via Arize Phoenix (local, self-hosted).

## Stack
- Python 3.11+
- FastAPI + uvicorn
- LiteLLM (model abstraction layer)
- SQLite (local database, WAL mode)
- Arize Phoenix (observability — local on port 6006)
- Faker (sample data generation)

## Project Structure
ecom-agent/
├── app/
│   ├── main.py                  ← FastAPI entry, Phoenix setup
│   ├── agents/
│   │   ├── base_agent.py        ← BaseAgent class (shared loop + OTel instrumentation)
│   │   ├── orchestrator.py      ← Triage agent: classifies request → routes to specialist
│   │   ├── refund_agent.py      ← Specialist: processes refunds
│   │   ├── cancel_agent.py      ← Specialist: cancels pending orders
│   │   ├── reorder_agent.py     ← Specialist: creates reorders
│   │   └── lookup_agent.py      ← Specialist: order info / customer history
│   ├── tools/
│   │   └── order_tools.py       ← All tool implementations + per-agent tool subsets
│   ├── db/
│   │   ├── database.py          ← SQLite connection (WAL, check_same_thread=False)
│   │   └── seed.py              ← 1000 sample orders
│   └── prompts/
│       ├── triage.txt           ← Orchestrator classification prompt
│       ├── refund_agent.txt     ← Refund specialist prompt
│       ├── cancel_agent.txt     ← Cancel specialist prompt
│       ├── reorder_agent.txt    ← Reorder specialist prompt
│       └── lookup_agent.txt     ← Lookup specialist prompt
├── start.sh                     ← Starts Phoenix then FastAPI with prefixed logs
├── stop.sh                      ← Kills both services
├── .env                         ← API keys
├── requirements.txt
└── CLAUDE.md

## Agent Architecture

### Orchestrator (triage agent)
- Receives every user request
- Makes one LLM call with triage.txt to classify intent
- Routes to the matching specialist agent
- Wraps everything in a root OTel CHAIN span with session_id

### Specialist Agents (all extend BaseAgent)
| Agent         | Tools available                          | Handles              |
|---------------|------------------------------------------|----------------------|
| refund-agent  | lookup_order, refund_order               | Refund requests      |
| cancel-agent  | lookup_order, cancel_order               | Cancellation requests|
| reorder-agent | lookup_order, reorder                    | Reorder requests     |
| lookup-agent  | lookup_order, list_customer_orders       | Status / history     |

### BaseAgent
- Shared ReAct loop (LLM → tool call → LLM → … → final answer)
- Max 10 iterations per session
- Creates OTel CHAIN span per agent run, TOOL span per tool call
- Attributes: session.id, input.value, output.value, agent.name, agent.llm_calls,
  agent.total_tokens, agent.cost_usd

## Tools
All implementations live in app/tools/order_tools.py.

| Tool                  | Description                                    | Restriction              |
|-----------------------|------------------------------------------------|--------------------------|
| lookup_order          | Fetch a single order by UUID                   | None                     |
| list_customer_orders  | Fetch last 10 orders for a customer name       | None                     |
| refund_order          | Set order status → refunded                    | Only delivered orders    |
| cancel_order          | Set order status → cancelled                   | Only pending orders      |
| reorder               | Insert new order copied from an existing one   | None                     |

## Environment Variables
ANTHROPIC_API_KEY=        ← required, set in .env
Phoenix runs locally — no API key needed

## Key Rules
- LiteLLM must use model="claude-sonnet-4-6"
- Phoenix runs at http://localhost:6006; traces go to /v1/traces
- LiteLLMInstrumentor instruments all LLM calls via phoenix.otel.register()
- Do NOT call px.launch_app() — Phoenix is a standalone server
- DB seeds 1000 fake orders on startup if empty
- Each order has: order_id, customer, product, amount, status, created_at
- Status values: pending, shipped, delivered, cancelled, refunded
- SQLite connection uses timeout=10, check_same_thread=False, WAL journal mode
- API response includes: session_id, agent_used, result, steps, total_ms,
  tokens, input_tokens, output_tokens, cost_usd, llm_calls

## Running
./start.sh          # starts Phoenix then FastAPI, live logs with [PHOENIX]/[FASTAPI] prefix
./stop.sh           # kills both cleanly
uvicorn app.main:app --port 8000 --reload   # FastAPI only (if Phoenix already running)

## Phoenix Observability
- Project name: ecom-agent
- Each request creates a trace: orchestrator → triage → specialist-agent → tool spans
- View at http://localhost:6006, select project "ecom-agent"

## Comparison Module (NEW)

comparison/ folder sits inside ecom-agent/
It does NOT modify app/ in any way.
It calls the existing FastAPI endpoints.

New env vars now in .env:
  GEMINI_API_KEY=your-key
  GROQ_API_KEY=your-key

Three run modes must work:
  --test-connections  (verify 3 LLMs reachable)
  --quick-test        (1 test case, all 3 models)
  --full              (8 test cases, all 3 models)

Results always saved to comparison/results/
Report auto-opens in browser after full run.
