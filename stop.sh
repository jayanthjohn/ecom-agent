#!/usr/bin/env bash
# Stops Ollama, Phoenix, and FastAPI started by start.sh.
# Works via PID file if present; falls back to port-based kill.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PID_FILE="$SCRIPT_DIR/.pids"

YL='\033[1;33m'
GR='\033[0;32m'
RD='\033[0;31m'
NC='\033[0m'

info()    { echo -e "${YL}[stop.sh]${NC} $*"; }
success() { echo -e "${GR}[stop.sh]${NC} $*"; }
error()   { echo -e "${RD}[stop.sh]${NC} $*" >&2; }

stopped=0

# ── PID file ─────────────────────────────────────────────────────────────────
if [ -f "$PID_FILE" ]; then
    info "Stopping services from PID file..."
    while IFS= read -r pid; do
        if [ -n "$pid" ] && kill "$pid" 2>/dev/null; then
            stopped=$((stopped + 1))
        fi
    done < "$PID_FILE"
    rm -f "$PID_FILE"
fi

# ── Port-based fallback ───────────────────────────────────────────────────────
for port in 6006 8000 11434; do
    case $port in
        6006)  svc="Phoenix" ;;
        8000)  svc="FastAPI" ;;
        11434) svc="Ollama"  ;;
    esac
    pids=$(lsof -ti:$port 2>/dev/null)
    if [ -n "$pids" ]; then
        info "Killing remaining $svc process(es) on port $port..."
        echo "$pids" | xargs kill 2>/dev/null || true
        stopped=$((stopped + 1))
    fi
done

# ── Deactivate venv if active ─────────────────────────────────────────────────
if [ -n "$VIRTUAL_ENV" ]; then
    info "Deactivating venv..."
    deactivate 2>/dev/null || true
fi

# ── Result ───────────────────────────────────────────────────────────────────
echo ""
if [ $stopped -eq 0 ]; then
    info "No running services found — nothing to stop."
else
    success "All services stopped. (killed $stopped process group(s))"
fi
