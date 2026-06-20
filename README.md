# E-Commerce Support Agent

A FastAPI-based multi-agent system where Claude (via LiteLLM) handles customer
support requests — refunds, cancellations, reorders, and order lookups. An
orchestrator triages each request and routes it to a specialist agent.
Observability via Arize Phoenix (local) and New Relic APM.

## Quick Start

```bash
git clone <repo-url>
cd ecom-agent
git checkout feature/linuxversion

cp .env.example .env   # or create .env manually, see below
nano .env               # fill in your API keys

./start.sh
```

`start.sh` will create a Python 3.11 venv, install dependencies, start
Ollama (if not already running), then start Phoenix and FastAPI.

To stop everything:

```bash
./stop.sh
```

## Prerequisites

- Python 3.11
- [Ollama](https://ollama.com) installed, with the `llama3.2` model pulled:
  ```bash
  ollama pull llama3.2
  ```
- Node.js (optional — only needed for MCP tooling)

## Required `.env` Variables

```
ANTHROPIC_API_KEY=your-anthropic-key-here
GEMINI_API_KEY=your-gemini-key-here
GROQ_API_KEY=your-groq-key-here
```

`ANTHROPIC_API_KEY` is required for the main agent. `GEMINI_API_KEY` and
`GROQ_API_KEY` are only required if you run the model comparison module.

## Ports

| Port  | Service |
|-------|---------|
| 8000  | FastAPI |
| 6006  | Phoenix |
| 11434 | Ollama  |

If deploying on an Azure VM, the **NSG (Network Security Group) must allow
inbound traffic on ports 8000 and 6006** to reach the API and the Phoenix UI
from outside the VM.

## Running the Model Comparison

```bash
python comparison/run_comparison.py --test-connections   # verify 3 LLMs reachable
python comparison/run_comparison.py --quick-test          # 1 test case, all 3 models
python comparison/run_comparison.py --full                # 8 test cases, all 3 models
```

Results are saved to `comparison/results/` and the report auto-opens in your
browser after a `--full` run.

## Troubleshooting

**`phoenix: command not found`**
Phoenix's CLI entry point is only on `PATH` inside the venv. `start.sh` calls
it via the full venv path (`venv/bin/phoenix`) instead of relying on `PATH`,
so this should not occur if you're using `start.sh`. If running manually,
activate the venv first (`source venv/bin/activate`) or call
`./venv/bin/phoenix serve` directly.

**`ResolutionImpossible` during `pip install`**
This happened with exact (`==`) version pins conflicting with each other on
Linux. `requirements.txt` now uses minimum-version (`>=`) pins for most
packages so pip can resolve a compatible set. `arize-phoenix` remains pinned
to an exact version (`==15.9.0`) for UI consistency — if you hit a conflict
involving that package specifically, check for other dependencies forcing an
incompatible version.
