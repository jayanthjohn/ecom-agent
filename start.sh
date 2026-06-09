#!/usr/bin/env bash
# Starts Phoenix (port 6006) then FastAPI (port 8000) in one terminal.
# Logs from both services are streamed with [PHOENIX] / [FASTAPI] prefixes.
# Press Ctrl+C to stop both cleanly.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PID_FILE="$SCRIPT_DIR/.pids"
PHOENIX_LOG="/tmp/ecom-phoenix.log"
FASTAPI_LOG="/tmp/ecom-fastapi.log"

# ── Colors ──────────────────────────────────────────────────────────────────
CY='\033[0;36m'   # [PHOENIX]
GR='\033[0;32m'   # [FASTAPI]
YL='\033[1;33m'   # status / banner
RD='\033[0;31m'   # errors
NC='\033[0m'

info()  { echo -e "${YL}[start.sh]${NC} $*"; }
error() { echo -e "${RD}[start.sh] ERROR:${NC} $*" >&2; }

# ── Guard: stale run ─────────────────────────────────────────────────────────
if [ -f "$PID_FILE" ]; then
    error "PID file exists — services may already be running. Run ./stop.sh first."
    exit 1
fi

for port in 6006 8000; do
    if lsof -ti:$port > /dev/null 2>&1; then
        error "Port $port is already in use. Run ./stop.sh first."
        exit 1
    fi
done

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

    info "Both services stopped."
    exit 0
}
trap cleanup INT TERM

# ── 1. Start Phoenix ─────────────────────────────────────────────────────────
info "Starting Phoenix..."
> "$PHOENIX_LOG"

phoenix serve >> "$PHOENIX_LOG" 2>&1 &
PHOENIX_PID=$!

# Stream Phoenix logs with prefix, filtering the known-benign SQLAlchemy noise
tail -f "$PHOENIX_LOG" | grep -v --line-buffered "SAWarning\|contextlib.py" \
    | while IFS= read -r line; do
        echo -e "${CY}[PHOENIX]${NC} $line"
      done &
TAIL_PHOENIX_PID=$!

# Wait for Phoenix to signal it is fully up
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
info "Phoenix ready → http://localhost:6006"

# ── 2. Start FastAPI ─────────────────────────────────────────────────────────
info "Starting FastAPI..."
> "$FASTAPI_LOG"

cd "$SCRIPT_DIR"
uvicorn app.main:app --port 8000 >> "$FASTAPI_LOG" 2>&1 &
FASTAPI_PID=$!

tail -f "$FASTAPI_LOG" | while IFS= read -r line; do
    echo -e "${GR}[FASTAPI]${NC} $line"
done &
TAIL_FASTAPI_PID=$!

# Wait until the health endpoint responds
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
info "FastAPI ready → http://localhost:8000"

# ── 3. Save PIDs for stop.sh ─────────────────────────────────────────────────
printf '%s\n' "$PHOENIX_PID" "$FASTAPI_PID" "$TAIL_PHOENIX_PID" "$TAIL_FASTAPI_PID" > "$PID_FILE"

# ── 4. Ready banner ──────────────────────────────────────────────────────────
echo ""
echo -e "${YL}  ┌─────────────────────────────────────────┐${NC}"
echo -e "${YL}  │         Both services are running        │${NC}"
echo -e "${YL}  │                                          │${NC}"
echo -e "${CY}  │  Phoenix  →  http://localhost:6006       │${NC}"
echo -e "${GR}  │  FastAPI  →  http://localhost:8000       │${NC}"
echo -e "${YL}  │                                          │${NC}"
echo -e "${YL}  │  Ctrl+C to stop both                     │${NC}"
echo -e "${YL}  └─────────────────────────────────────────┘${NC}"
echo ""

# ── 5. Block until a service exits ───────────────────────────────────────────
wait $PHOENIX_PID $FASTAPI_PID

# If we reach here, a service died unexpectedly
error "A service exited unexpectedly. Check logs: $PHOENIX_LOG  $FASTAPI_LOG"
cleanup
