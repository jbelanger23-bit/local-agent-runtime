# Local Multi-Agent Runtime

A fully local multi-agent system with a live web dashboard, Telegram integration,
and async agent lifecycle management — all powered by Anthropic Claude.

## Features

- **Multi-agent runtime**: Router, Research, and Trader agents run concurrently
- **Live dashboard**: http://127.0.0.1:8080 — SSE-powered real-time updates
- **Telegram bot**: Allowlist-only, rate-limited, polling mode
- **Tool permission gate**: `read_file`/`list_dir` on by default; `http_get`/`shell` off
- **Per-agent memory**: Sliding-window conversation history, persisted to disk
- **Local-only**: No cloud dependencies, no Docker required

---

## Quick Start

### 1. Prerequisites

- Python 3.11+
- An [Anthropic API key](https://console.anthropic.com)

### 2. Setup

```bash
cd /path/to/Treading

# Create virtual environment
python -m venv .venv

# Activate (Windows PowerShell)
.venv\Scripts\Activate.ps1
# Activate (bash/macOS/Linux)
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

### 3. Configure

```bash
cp .env.example .env
# Edit .env with your Anthropic API key
```

Minimum required `.env`:
```env
ANTHROPIC_API_KEY=sk-ant-...
```

### 4. Run

**Dashboard only (no Telegram):**
```bash
python -m src.app run
# → Dashboard: http://127.0.0.1:8080
```

**With Telegram:**
```bash
python -m src.app run --telegram
```

**Dashboard + Telegram:**
```bash
python -m src.app run --telegram --dashboard
```

---

## CLI Reference

```
python -m src.app run              # supervisor + dashboard
python -m src.app run --telegram   # + Telegram bot
python -m src.app run-dashboard    # dashboard only
python -m src.app run-telegram     # Telegram + supervisor (no dashboard)

python -m src.app agents list
python -m src.app agents start trader
python -m src.app agents stop trader
python -m src.app agents restart research
python -m src.app agents logs trader --n 100
python -m src.app agents memory-clear trader

python -m src.app gex                        # QQQ gamma levels, next expiry
python -m src.app gex QQQ -e all -s 29160    # all expiries, also scaled to MNQ 29160
python -m src.app gex SPX -e week --json     # SPX, expiries within 7 days, JSON
```

---

## Option-Chain Gamma Levels (`gex`)

Pulls the free CBOE delayed chain (OI, IV, gamma per contract — no key) and
prints the dealer-gamma levels the TradingView **Claude Session Engine**
([pine/claude_session_engine_v4.3.pine](pine/claude_session_engine_v4.3.pine))
uses: gamma flip, call walls, put walls, plus a strike table and a
`PASTE INTO PINE` block.

```
PASTE INTO PINE  (Gamma / GEX group, manual boxes - units: QQQ)
  Gamma flip / HVL       718.30
  Call wall              730.00
  Call wall 2            720.00
  Put wall               710.00
  Put wall 2             705.00
```

Type those five numbers into the indicator's *Gamma / GEX* boxes as-is (QQQ
units — the script multiplies by the live MNQ/QQQ ratio). Boxes left at 0 are
filled from TradingView's own option-chain **volume** scan, since TradingView
does not expose option open interest to Pine.

| Option | Meaning |
|--------|---------|
| `-e / --expiry` | `next` (default: today until 16:00 ET, then next listed) · `all` · `week` · `YYMMDD[,YYMMDD]` |
| `-n / --strikes` | strikes each side of spot considered (default 25) |
| `--rank` | wall ranking: `oi` (default) or `gex` (gamma-weighted) |
| `-s / --scale` | also print levels scaled to this chart price (e.g. current MNQ) |
| `--json` | machine-readable output |

**Pre-market print:** `scripts/gex_premarket.ps1` runs the report and archives
it under `data/gex/`. Register it with Task Scheduler for 08:30 Mon–Fri:

```bash
schtasks /Create /TN "GEX premarket" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 08:30 /TR "powershell -NoProfile -ExecutionPolicy Bypass -File C:\path\to\Treading\scripts\gex_premarket.ps1"
```

Or from Telegram: `/gex`, `/gex QQQ all`, `/gex SPX 261218`.

---

## Dashboard

Open **http://127.0.0.1:8080** in your browser.

| Page | URL | Description |
|------|-----|-------------|
| Overview | `/` | All agents table, live event stream, global controls |
| Agent Detail | `/agents/{id}` | Status, logs, tool toggles, messages, tool calls |
| Settings | `/settings` | Config view (read-only), security notes |

### Live Updates

The dashboard uses **Server-Sent Events (SSE)** at `/events/stream`. The browser
automatically reconnects if the connection drops.

### Optional Basic Auth

Set in `.env`:
```env
DASHBOARD_AUTH_USER=admin
DASHBOARD_AUTH_PASS=changeme
```

> ⚠️ The dashboard binds to `127.0.0.1` by default. Only expose it externally
> if you add authentication and understand the risks.

---

## Telegram Bot

1. Create a bot via [@BotFather](https://t.me/BotFather) → get token
2. Find your Telegram user ID via [@userinfobot](https://t.me/userinfobot)
3. Set in `.env`:
   ```env
   TELEGRAM_TOKEN=123456:ABC-...
   TELEGRAM_ALLOWED_IDS=987654321
   ```
4. Start with `python -m src.app run --telegram`

### Commands

| Command | Description |
|---------|-------------|
| `/agents` | List all agents and their status |
| `/use <name>` | Bind this chat to a specific agent |
| `/status` | System status (uptime, CPU, RAM) |
| `/reset` | Clear agent memory for this chat |
| `/gex [root] [expiry]` | Gamma flip + walls from the option chain (default `QQQ next`) |
| `/help` | Show help |

### Message Routing

Messages are routed by prefix:
- `research: <query>` → Research agent
- `trade: <query>` → Trader agent
- Everything else → Trader agent (default)

Use `/use <agent>` to pin a chat to one agent.

---

## Agent Architecture

```
src/
  app.py                     # CLI entrypoint
  config.py                  # Settings (pydantic-settings)
  supervisor/
    manager.py               # AgentManager: lifecycle, routing
    events.py                # EventBus: pub/sub + SSE ring buffer
    queue.py                 # Per-agent task queues
    metrics.py               # Counters, uptime, system snapshot
  agent/
    core.py                  # Agent: async loop, LLM calls, tool execution
    prompts.py               # System prompts per role
    tools.py                 # Tool registry + permission gate
    memory.py                # Sliding-window memory, JSON persistence
    router.py                # Routing rules
  telegram/
    bot.py                   # Telegram Application setup, rate limiter
    handlers.py              # Command + message handlers
  dashboard/
    server.py                # FastAPI app, SSE endpoint, WebSocket
    api.py                   # REST API endpoints
    views/                   # Jinja2 templates
    static/                  # Static files (HTMX loaded from CDN)
data/
  memory/                    # Per-agent JSON memory files
  config/
    runtime.json             # Persisted tool toggle state
tests/                       # pytest tests
```

### Agent States

```
STOPPED → STARTING → RUNNING → STOPPING → STOPPED
                                         ↘ ERROR
```

---

## Adding a New Agent

1. Register in `src/app.py` inside `_register_default_agents()`:

```python
mgr.register(AgentConfig(
    id="myagent",
    name="MyAgent",
    role="assistant",           # or a custom role
    system_prompt="You are...", # optional extra prompt
    tools_enabled=["read_file", "list_dir"],
    tools_disabled=["http_get", "shell"],
))
```

2. Optionally add a custom system prompt in `src/agent/prompts.py`:

```python
ROLE_PROMPTS["myrole"] = "You are a specialized agent for..."
```

3. Optionally add routing logic in `src/agent/router.py`:

```python
if t.startswith("myagent:"):
    return "myagent"
```

---

## Enabling Tools Safely

**Via Dashboard:** Go to `/agents/{id}` → Tool Permissions → toggle on/off.

**Via REST API:**
```bash
curl -X POST http://127.0.0.1:8080/api/agents/research/tools/http_get \
  -H "Content-Type: application/json" \
  -d '{"enabled": true}'
```

Toggles are saved to `data/config/runtime.json` and reloaded on next startup.

> ⚠️ **`shell` tool**: Only enable for trusted agents. It executes arbitrary
> shell commands as the current user.
>
> ⚠️ **`http_get` tool**: Requests go to external URLs. Enable only when needed.

---

## Running Tests

```bash
# Activate venv first
.venv\Scripts\Activate.ps1  # Windows

pytest tests/ -v
```

Expected output:
```
tests/test_allowlist.py::test_allowed_ids_parsed          PASSED
tests/test_allowlist.py::test_empty_allowed_ids           PASSED
tests/test_allowlist.py::test_allowlist_enforcement       PASSED
tests/test_allowlist.py::test_allowlist_empty_fails_closed PASSED
tests/test_agent_lifecycle.py::test_register_agent        PASSED
tests/test_agent_lifecycle.py::test_start_stop_lifecycle  PASSED
...
```

---

## Security Checklist

- [x] Dashboard binds to `127.0.0.1` only (not `0.0.0.0`)
- [x] Telegram allowlist required; empty list = bot refuses to start
- [x] Rate limiting per Telegram user (1 msg/s, burst 5)
- [x] Secrets redacted from all logs and SSE events
- [x] `shell` and `http_get` disabled by default
- [x] Tool toggles logged to EventBus
- [x] Memory capped at N turns (default 20) per chat
- [x] Telegram replies chunked to 4096 chars
- [ ] Optional: Set `DASHBOARD_AUTH_USER`/`PASS` for basic auth
- [ ] Optional: Use a reverse proxy (nginx) for TLS if exposing externally

---

## Environment Variables Reference

| Variable | Default | Description |
|----------|---------|-------------|
| `ANTHROPIC_API_KEY` | — | **Required.** Anthropic API key |
| `ANTHROPIC_MODEL` | `claude-opus-4-6` | Model to use |
| `TELEGRAM_TOKEN` | — | Telegram bot token (optional) |
| `TELEGRAM_ALLOWED_IDS` | — | Comma-separated user IDs |
| `TELEGRAM_RATE_LIMIT` | `1.0` | Messages per second |
| `TELEGRAM_RATE_BURST` | `5` | Burst size |
| `DASHBOARD_HOST` | `127.0.0.1` | Dashboard bind address |
| `DASHBOARD_PORT` | `8080` | Dashboard port |
| `DASHBOARD_AUTH_USER` | — | Basic auth username |
| `DASHBOARD_AUTH_PASS` | — | Basic auth password |
| `AGENT_MAX_TURNS` | `20` | Memory window per agent |
| `AGENT_MAX_TOKENS` | `4096` | Max tokens per LLM response |
| `EVENT_BUFFER_SIZE` | `2000` | SSE ring buffer size |
