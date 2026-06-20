#!/usr/bin/env bash
# Starts Ollama (if needed), Phoenix (port 6006) then FastAPI (port 8000).
# Designed for a Linux/Azure VM: auto-creates/activates a venv, binds
# services to 0.0.0.0, and prints the VM's public IP in the ready banner.
# Press Ctrl+C to stop everything cleanly.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$SCRIPT_DIR/venv"
PID_FILE="$SCRIPT_DIR/.pids"
PHOENIX_LOG="/tmp/ecom-phoenix.log"
FASTAPI_LOG="/tmp/ecom-fastapi.log"
OLLAMA_LOG="/tmp/ecom-ollama.log"

# ── Colors ──────────────────────────────────────────────────────────────────
CY='\033[0;36m'   # [PHOENIX]
GR='\033[0;32m'   # [FASTAPI]
YL='\033[1;33m'   # status / banner
RD='\033[0;31m'   # errors
NC='\033[0m'

info()  { echo -e "${YL}[start.sh]${NC} $*"; }
error() { echo -e "${RD}[start.sh] ERROR:${NC} $*" >&2; }

cd "$SCRIPT_DIR"

# ── Guard: stale run ─────────────────────────────────────────────────────────
if [ -f "$PID_FILE" ]; then
    error "PID file exists — services may already be running. Run ./stop.sh first."
    exit 1
fi

for port in 6006 8000 11434; do
    if lsof -ti:$port > /dev/null 2>&1; then
        error "Port $port is already in use. Run ./stop.sh first."
        exit 1
    fi
done

# ── 0. .env check ─────────────────────────────────────────────────────────────
if [ ! -f "$SCRIPT_DIR/.env" ]; then
    error ".env file not found in $SCRIPT_DIR — copy .env.example or create one with ANTHROPIC_API_KEY etc."
    exit 1
fi

# ── 1. venv setup ─────────────────────────────────────────────────────────────
if [ ! -d "$VENV_DIR" ]; then
    info "No venv found — creating one with python3.11..."
    python3.11 -m venv "$VENV_DIR"
fi

info "Activating venv..."
# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

info "Ensuring dependencies are installed..."
pip install --upgrade pip --quiet
pip install -r "$SCRIPT_DIR/requirements.txt" --quiet

# ── 2. Ollama check ───────────────────────────────────────────────────────────
OLLAMA_PID=""
if curl -s --max-time 2 http://localhost:11434 > /dev/null 2>&1; then
    info "Ollama already running."
else
    info "Ollama not running — starting it..."
    > "$OLLAMA_LOG"
    ollama serve >> "$OLLAMA_LOG" 2>&1 &
    OLLAMA_PID=$!

    TICKS=0
    until curl -s --max-time 2 http://localhost:11434 > /dev/null 2>&1; do
        sleep 0.3
        TICKS=$((TICKS + 1))
        if [ $TICKS -ge 50 ]; then   # 15s
            error "Ollama did not start within 15s. Check logs: $OLLAMA_LOG"
            break
        fi
    done
    info "Ollama ready → http://localhost:11434"
fi

# ── Cleanup on Ctrl+C / exit ─────────────────────────────────────────────────
cleanup() {
    echo ""
    info "Shutting down..."

    if [ -f "$PID_FILE" ]; then
        while IFS= read -r pid; do
            kill "$pid" 2>/dev/null || true
        done < "$PID_FILE"
        rm -f "$PID_FILE"
    fi

    # Port-based fallback in case PIDs drifted
    for port in 6006 8000; do
        lsof -ti:$port 2>/dev/null | xargs kill 2>/dev/null || true
    done

    info "Services stopped."
    exit 0
}
trap cleanup INT TERM

# ── 3. Start Phoenix ──────────────────────────────────────────────────────────
info "Starting Phoenix..."
> "$PHOENIX_LOG"

"$VENV_DIR/bin/phoenix" serve --host 0.0.0.0 >> "$PHOENIX_LOG" 2>&1 &
PHOENIX_PID=$!

tail -f "$PHOENIX_LOG" | grep -v --line-buffered "SAWarning\|contextlib.py" \
    | while IFS= read -r line; do
        echo -e "${CY}[PHOENIX]${NC} $line"
      done &
TAIL_PHOENIX_PID=$!

info "Waiting for Phoenix to be ready..."
TICKS=0
until grep -q "Uvicorn running on" "$PHOENIX_LOG" 2>/dev/null; do
    sleep 0.3
    TICKS=$((TICKS + 1))
    if [ $TICKS -ge 100 ]; then   # 30 s
        error "Phoenix did not start within 30s."
        error "Check logs: $PHOENIX_LOG"
        cleanup
    fi
done
info "Phoenix ready → http://0.0.0.0:6006"

# ── 4. Start FastAPI ──────────────────────────────────────────────────────────
info "Starting FastAPI..."
> "$FASTAPI_LOG"

"$VENV_DIR/bin/uvicorn" app.main:app --host 0.0.0.0 --port 8000 >> "$FASTAPI_LOG" 2>&1 &
FASTAPI_PID=$!

tail -f "$FASTAPI_LOG" | while IFS= read -r line; do
    echo -e "${GR}[FASTAPI]${NC} $line"
done &
TAIL_FASTAPI_PID=$!

info "Waiting for FastAPI to be ready..."
TICKS=0
until curl -s http://localhost:8000/health > /dev/null 2>&1; do
    sleep 0.3
    TICKS=$((TICKS + 1))
    if [ $TICKS -ge 100 ]; then   # 30 s
        error "FastAPI did not start within 30s."
        error "Check logs: $FASTAPI_LOG"
        cleanup
    fi
done
info "FastAPI ready → http://0.0.0.0:8000"

# ── 5. Save PIDs for stop.sh ──────────────────────────────────────────────────
{
    echo "$PHOENIX_PID"
    echo "$FASTAPI_PID"
    echo "$TAIL_PHOENIX_PID"
    echo "$TAIL_FASTAPI_PID"
    [ -n "$OLLAMA_PID" ] && echo "$OLLAMA_PID"
} > "$PID_FILE"

# ── 6. Ready banner ───────────────────────────────────────────────────────────
info "Detecting public IP..."
PUBLIC_IP=$(curl -s --max-time 3 ifconfig.me || true)
[ -z "$PUBLIC_IP" ] && PUBLIC_IP="localhost"

echo ""
echo -e "${YL}  ┌─────────────────────────────────────────────────────┐${NC}"
echo -e "${YL}  │            All services are running                  │${NC}"
echo -e "${YL}  │                                                       │${NC}"
echo -e "${CY}  │  Phoenix  →  http://${PUBLIC_IP}:6006${NC}"
echo -e "${GR}  │  FastAPI  →  http://${PUBLIC_IP}:8000${NC}"
echo -e "${YL}  │                                                       │${NC}"
echo -e "${YL}  │  Ctrl+C to stop everything                           │${NC}"
echo -e "${YL}  └─────────────────────────────────────────────────────┘${NC}"
echo ""

# ── 7. Block until a service exits ────────────────────────────────────────────
wait $PHOENIX_PID $FASTAPI_PID

error "A service exited unexpectedly. Check logs: $PHOENIX_LOG  $FASTAPI_LOG"
cleanup
