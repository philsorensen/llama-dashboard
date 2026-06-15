from quart import Quart, render_template, jsonify, request, Response
import httpx
import time
import os
from collections import deque

app = Quart(__name__)

LLAMA_SERVER = os.environ.get("LLAMA_SERVER", "http://127.0.0.1:8080")
APP_PORT = int(os.environ.get("LLAMA_PORT", 5000))

# ── Rolling history (5 min window at 5 s interval = 60 points) ──
HISTORY_LEN = 60
prompt_tps_history   = deque(maxlen=HISTORY_LEN)   # [(unix_ts, tokens_per_sec), ...]
gen_tps_history      = deque(maxlen=HISTORY_LEN)
total_tokens_history = deque(maxlen=HISTORY_LEN)   # [(unix_ts, prompt_total + gen_total), ...]

# ── Previous counter values for delta computation ──
_prev = {
    'prompt': None,   # (tokens, seconds)
    'gen':    None,   # (tokens, seconds)
}

# ── Cached raw Prometheus metrics from latest fetch ──
_cached_metrics: dict = {}


def _rate(prev, now_tokens, now_secs):
    """Compute tokens/sec from counter deltas: Δtokens / Δseconds.
    prev = (prev_tokens, prev_secs) or None.
    Returns 0.0 on first sample, counter reset, or zero time delta."""
    if prev is None:
        return 0.0
    dt_tokens = now_tokens - prev[0]
    dt_secs   = now_secs   - prev[1]
    if dt_tokens < 0 or dt_secs <= 0:
        return 0.0
    return dt_tokens / dt_secs


async def proxy_get(path, params=None):
    async with httpx.AsyncClient() as client:
        try:
            url = f"{LLAMA_SERVER}{path}"
            r = await client.get(url, params=params, timeout=10.0)
            return Response(r.content, status=r.status_code,
                            content_type=r.headers.get('content-type', 'application/json'))
        except Exception as e:
            return jsonify({"error": str(e)}), 502

async def proxy_post(path, json_data=None):
    async with httpx.AsyncClient() as client:
        try:
            r = await client.post(f"{LLAMA_SERVER}{path}", json=json_data, timeout=30.0)
            return Response(r.content, status=r.status_code,
                            content_type=r.headers.get('content-type', 'application/json'))
        except Exception as e:
            return jsonify({"error": str(e)}), 502

def get_loaded_model_id(models_data):
    for m in models_data.get('data', []):
        if m.get('status', {}).get('value') == 'loaded':
            return m.get('id')
    return None

def parse_prometheus_metrics(text):
    metrics = {}
    for line in text.split('\n'):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.rsplit(' ', 1)
        if len(parts) != 2:
            continue
        name, val_str = parts
        try:
            metrics[name] = float(val_str)
        except ValueError:
            continue
    return metrics

async def fetch_metrics():
    """Fetch Prometheus metrics, compute instantaneous TPS from counter deltas,
    and append to the rolling history deques. Returns parsed metrics dict."""
    global _cached_metrics
    try:
        async with httpx.AsyncClient() as client:
            mr = await client.get(f'{LLAMA_SERVER}/models', timeout=5.0)
            mr.raise_for_status()
            model_id = get_loaded_model_id(mr.json())
            if model_id is None:
                _cached_metrics = {}
                return {}

            resp = await client.get(f'{LLAMA_SERVER}/metrics',
                                    params={'model': model_id}, timeout=5.0)
            resp.raise_for_status()
            parsed = parse_prometheus_metrics(resp.text)
            now = time.time()

            prompt_total = parsed.get('llamacpp:prompt_tokens_total', 0)
            prompt_secs  = parsed.get('llamacpp:prompt_seconds_total', 0)
            gen_total    = parsed.get('llamacpp:tokens_predicted_total', 0)
            gen_secs     = parsed.get('llamacpp:tokens_predicted_seconds_total', 0)

            # Compute instantaneous rates from counter deltas (Δtokens / Δseconds)
            pt_ps = _rate(_prev['prompt'], prompt_total, prompt_secs)
            gt_ps = _rate(_prev['gen'],    gen_total,    gen_secs)

            # Store current counter values for next delta
            _prev['prompt'] = (prompt_total, prompt_secs)
            _prev['gen']    = (gen_total,    gen_secs)

            # Append to history
            prompt_tps_history.append((now, pt_ps))
            gen_tps_history.append((now, gt_ps))
            total_tokens_history.append((now, prompt_total + gen_total))

            # Cache raw metrics for the summary endpoint
            _cached_metrics = parsed
            return parsed
    except Exception as e:
        _cached_metrics = {}
        return {}

@app.route('/')
async def index():
    return await render_template('index.html', llama_server=LLAMA_SERVER)

@app.route('/api/metrics')
async def metrics():
    parsed = await fetch_metrics()
    return jsonify(parsed)

@app.route('/api/metrics/summary')
async def metrics_summary():
    """Return current snapshot.
    Average TPS = total_tokens / total_seconds (from Prometheus counters)."""
    await fetch_metrics()
    raw = _cached_metrics

    # Average throughput from cumulative counters
    prompt_total = raw.get('llamacpp:prompt_tokens_total', 0)
    prompt_secs  = raw.get('llamacpp:prompt_seconds_total', 0)
    gen_total    = raw.get('llamacpp:tokens_predicted_total', 0)
    gen_secs     = raw.get('llamacpp:tokens_predicted_seconds_total', 0)

    prompt_avg = round(prompt_total / prompt_secs, 2) if prompt_secs > 0 else 0.0
    gen_avg    = round(gen_total / gen_secs, 2)       if gen_secs  > 0 else 0.0

    return jsonify({
        "prompt_tps_avg":  prompt_avg,
        "gen_tps_avg":     gen_avg,
        "total_tokens":    int(prompt_total + gen_total),
        "requests_processing": int(raw.get('llamacpp:requests_processing', 0)),
        "requests_deferred":   int(raw.get('llamacpp:requests_deferred', 0)),
        "n_tokens_max":        int(raw.get('llamacpp:n_tokens_max', 0)),
    })

@app.route('/api/metrics/history')
async def metrics_history():
    await fetch_metrics()
    return jsonify({
        "prompt_tps":   [{"t": ts, "v": v} for ts, v in prompt_tps_history],
        "gen_tps":      [{"t": ts, "v": v} for ts, v in gen_tps_history],
        "total_tokens": [{"t": ts, "v": v} for ts, v in total_tokens_history],
    })

@app.route('/api/models')
async def models():
    return await proxy_get('/models')

@app.route('/api/models/load', methods=['POST'])
async def load_model():
    data = await request.get_json()
    if not data or 'model' not in data:
        return jsonify({"error": "Missing model name"}), 400
    # Reset counters so we don't carry over stale deltas from another model
    _prev['prompt'] = None
    _prev['gen']    = None
    return await proxy_post('/models/load', json_data=data)

@app.route('/api/models/unload', methods=['POST'])
async def unload_model():
    data = await request.get_json()
    if not data or 'model' not in data:
        return jsonify({"error": "Missing model name"}), 400
    return await proxy_post('/models/unload', json_data=data)

@app.route('/api/models/unload-all', methods=['POST'])
async def unload_all():
    async with httpx.AsyncClient() as client:
        try:
            mr = await client.get(f'{LLAMA_SERVER}/models', timeout=10.0)
            unloaded = []
            for m in mr.json().get('data', []):
                if m.get('status', {}).get('value') == 'loaded':
                    mid = m.get('id')
                    await client.post(f'{LLAMA_SERVER}/models/unload',
                                      json={"model": mid}, timeout=30.0)
                    unloaded.append(mid)
            return jsonify({"success": True, "unloaded": unloaded})
        except Exception as e:
            return jsonify({"error": str(e)}), 502

@app.route('/api/slots')
async def slots():
    try:
        async with httpx.AsyncClient() as client:
            mr = await client.get(f'{LLAMA_SERVER}/models', timeout=5.0)
            mid = None
            for m in mr.json().get('data', []):
                if m.get('status', {}).get('value') == 'loaded':
                    mid = m.get('id'); break
            if mid:
                return await proxy_get('/slots', params={'model': mid})
            return await proxy_get('/slots')
    except Exception as e:
        return jsonify({"error": str(e)}), 502

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=APP_PORT, debug=True)