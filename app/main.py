import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

load_dotenv()

try:
    from phoenix.otel import register
    from openinference.instrumentation.litellm import LiteLLMInstrumentor

    tracer_provider = register(
        endpoint="http://localhost:6006/v1/traces",
        project_name="ecom-agent",
        batch=False,
        verbose=False,
    )
    LiteLLMInstrumentor().instrument(tracer_provider=tracer_provider)
    PHOENIX_ENABLED = True
except Exception as e:
    print(f"[warning] Phoenix observability not available: {e}")
    PHOENIX_ENABLED = False

from app.observability.deepeval_tracing import install as install_inapp_tracing
install_inapp_tracing()  # monkeypatch trace_manager.post_trace -> inapp_traces.jsonl

from app.db.seed import seed_orders
from app.agents.orchestrator import run_agent

ACTIVE_MODEL_PATH = Path(__file__).parent.parent / "active_model.json"

MODEL_REGISTRY = {
    "claude-sonnet-4-6":       {"label": "Claude Sonnet 4.6", "color": "blue"},
    "ollama/llama3.2":         {"label": "Ollama Llama 3.2",  "color": "purple"},
    "gemini/gemini-2.5-flash": {"label": "Gemini 2.5 Flash",  "color": "green"},
}


def _read_active_model() -> dict:
    try:
        return json.loads(ACTIVE_MODEL_PATH.read_text())
    except Exception:
        return {"model": "claude-sonnet-4-6", "label": "Claude Sonnet 4.6", "color": "blue"}


def _write_active_model(info: dict) -> None:
    ACTIVE_MODEL_PATH.write_text(json.dumps(info, indent=2))


@asynccontextmanager
async def lifespan(app: FastAPI):
    seed_orders()
    yield


app = FastAPI(
    title="E-Commerce Support Agent",
    description="Agentic customer support powered by Claude via LiteLLM",
    version="1.0.0",
    lifespan=lifespan,
)


class SupportRequest(BaseModel):
    message: str


class SwitchModelRequest(BaseModel):
    model: str


class AgentResponse(BaseModel):
    session_id: str
    agent_used: str
    result: str
    steps: list
    total_ms: float
    tokens: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    llm_calls: int


@app.get("/", response_class=HTMLResponse)
async def serve_ui():
    html_path = os.path.join(os.path.dirname(__file__), "static", "index.html")
    with open(html_path) as f:
        return HTMLResponse(f.read())


@app.get("/active-model")
async def get_active_model():
    return _read_active_model()


@app.post("/switch-model")
async def switch_model(request: SwitchModelRequest):
    if request.model not in MODEL_REGISTRY:
        raise HTTPException(status_code=400, detail=f"Unknown model: {request.model}")
    info = {"model": request.model, **MODEL_REGISTRY[request.model]}
    _write_active_model(info)
    return info


@app.post("/agent/run", response_model=AgentResponse)
async def agent_run(request: SupportRequest):
    if not request.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty.")
    return run_agent(request.message)


@app.post("/support", response_model=AgentResponse)
async def support(request: SupportRequest):
    if not request.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty.")
    return run_agent(request.message)


@app.get("/health")
async def health():
    return {"status": "ok", "phoenix_enabled": PHOENIX_ENABLED}


@app.get("/orders/{order_id}")
async def get_order(order_id: str):
    from app.tools.order_tools import lookup_order
    order = lookup_order(order_id)
    if "error" in order:
        raise HTTPException(status_code=404, detail=order["error"])
    return order
