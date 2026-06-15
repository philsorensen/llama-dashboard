# Llama.cpp Dashboard

A web dashboard for monitoring llama.cpp server metrics, model status, and slot utilization.

## Features

- **Metrics Tab** — Live throughput stats (prompt + gen tokens/sec), active/queued requests, peak context usage, and time-series charts
- **Models Tab** — List available models with context sizes, parameter counts, file sizes, and load/unload controls
- **Slots Tab** — Per-slot status (idle/busy) with context and speculative decoding info
- **Dark theme** — Solarized Dark color scheme

## Requirements

- Python 3.10+
- A running llama.cpp server with `--metrics` flag enabled

## Quick Start

### 1. Install dependencies

```bash
uv venv
source .venv/bin/activate
uv pip install -e .
```

Or with plain pip:

```bash
pip install quart httpx
```

### 2. Start the dashboard

```bash
python app.py
```

Open http://localhost:5000 in your browser.

### 3. Connect to your llama.cpp server

The dashboard expects a running llama.cpp server. Start your server with:

```bash
# Single model mode
llama-server -m model.gguf --metrics --host 127.0.0.1 --port 8080

# Router mode (multiple models)
llama-server --metrics --host 127.0.0.1 --port 8080 --models-preset models.ini
```

## Configuration

Configure via environment variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `LLAMA_SERVER` | `http://127.0.0.1:8080` | llama.cpp server address |
| `LLAMA_PORT` | `5000` | Dashboard web port |

Examples:

```bash
# Connect to a remote llama.cpp server
LLAMA_SERVER=http://10.51.1.31:8080 python app.py

# Change dashboard port
LLAMA_PORT=3000 python app.py

# Both
LLAMA_SERVER=http://10.51.1.31:8080 LLAMA_PORT=3000 python app.py
```

## Project Structure

```
llama-dashboard/
├── app.py              # Quart application (routes, proxies, metrics computation)
├── pyproject.toml      # UV project definition (dependencies: quart, httpx)
├── templates/
│   └── index.html      # Dashboard UI (Tailwind CSS + Chart.js)
└── README.md           # This file
```

## API Endpoints

### Backend (Quart)

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | GET | Dashboard HTML |
| `/api/metrics/summary` | GET | TPS averages, request counts, peak context |
| `/api/metrics/history` | GET | Rolling 5-min TPS history for charts |
| `/api/models` | GET | List models (proxied from llama.cpp) |
| `/api/models/load` | POST | Load a model by ID |
| `/api/models/unload` | POST | Unload a model by ID |
| `/api/models/unload-all` | POST | Unload all loaded models |
| `/api/slots` | GET | Slot status (proxied from llama.cpp) |

### External (llama.cpp server)

| Endpoint | Description |
|----------|-------------|
| `GET /health` | Server health check |
| `GET /metrics` | Prometheus-format metrics (requires `--metrics` flag) |
| `GET /models` | List available models (router mode) |
| `GET /slots` | Per-slot processing status |
| `GET /props` | Server/model properties |
| `POST /completion` | Text completion |
| `POST /v1/chat/completions` | Chat completions (OpenAI-compatible) |

## Metrics

The dashboard computes throughput from Prometheus counter deltas:

- **Stat boxes (avg)**: `total_tokens / total_seconds` — cumulative average since model load
- **Graph (instantaneous)**: `Δtokens / Δseconds` per 5-second window — drops to 0 when idle

Available Prometheus metrics from llama.cpp:

| Metric | Type | Description |
|--------|------|-------------|
| `llamacpp:prompt_tokens_total` | Counter | Prompt tokens processed |
| `llamacpp:prompt_seconds_total` | Counter | Prompt processing time |
| `llamacpp:tokens_predicted_total` | Counter | Generation tokens processed |
| `llamacpp:tokens_predicted_seconds_total` | Counter | Generation processing time |
| `llamacpp:requests_processing` | Gauge | Active requests |
| `llamacpp:requests_deferred` | Gauge | Queued requests |
| `llamacpp:n_tokens_max` | Counter | Peak context observed |
| `llamacpp:n_decode_total` | Counter | Total decode calls |
| `llamacpp:n_busy_slots_per_decode` | Counter | Avg busy slots per decode |
