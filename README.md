# ollama-log-proxy

[![CI](https://github.com/The-Bash/ollama-log-proxy/actions/workflows/ci.yml/badge.svg)](https://github.com/The-Bash/ollama-log-proxy/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

HTTP reverse proxy for [Ollama](https://ollama.com) that logs every inference call to a configurable backend. Zero-config start with SQLite. Built-in dashboard. Prometheus metrics.

**Docker-specific fork** with additional features:

- **OpenAI-compatible API support** - `/v1/chat/completions`, `/v1/completions`, `/v1/embeddings`, `/v1/messages`
- **Enhanced dashboard** - Time-bucketed charts, caller analytics, configurable pagination, dark/light theme, hostname resolution
- **Metrics seeding** - Historical log entries seeded into metrics on startup
- **SSE stream handling** - Proper parsing of Server-Sent Events with `event:` and `data:` prefixes
- **Usage injection** - Injects `stream_options.include_usage` for accurate token counting
- **Client disconnect handling** - Clean handling of client disconnections during streaming
- **Threading server** - Uses `ThreadingHTTPServer` for better concurrent request handling
- **Time range filtering** - Filter all charts and stats by custom time ranges (1h, 6h, 24h, 7d, 30d, 90d)
- **Fine-grained time buckets** - Display charts with 5m, 15m, 30m, 1h, day, or week intervals
- **Forever comparison** - View both time-range stats and all-time totals side-by-side

## Architecture

```
                        ┌──────────────────────────┐
  Clients               │  ollama-log-proxy         │         Ollama
  (curl, apps,   ──────>│  :11433                   │────────> :11434
   libraries)           │                           │
                        │  ┌─────────────────────┐  │
                        │  │ Streaming Proxy      │  │
                        │  │ (chunked forwarding) │  │
                        │  └────────┬────────────┘  │
                        │           │               │
                        │  ┌────────▼────────────┐  │
                        │  │ Request Parser       │  │
                        │  │ Token Counter        │  │
                        │  │ Usage Logger         │  │
                        │  └────────┬────────────┘  │
                        │           │               │
                        │  ┌────────▼────────────┐  │
                        │  │ Log Backend          │  │
                        │  │ (sqlite/pg/jsonl)    │  │
                        │  └─────────────────────┘  │
                        │                           │
                        │  Dashboard :8080          │
                        │  Metrics   :9090          │
                        └──────────────────────────┘
```

Response data is streamed chunk-by-chunk from Ollama to the client in real time. Token usage is extracted from the accumulated buffer after the response completes, so clients see output immediately during long generations.

## Features

- **Transparent streaming proxy** -- forwards response chunks in real time, never buffers entire responses
- **Token counting** -- extracts prompt and completion tokens from all inference endpoints
- **Streaming support** -- correctly parses ndjson streaming responses
- **Smart filtering** -- only logs inference calls, ignores health checks and model listing
- **Full header forwarding** -- forwards all request/response headers except hop-by-hop
- **Real client IP** -- reads X-Forwarded-For for correct IPs behind reverse proxies
- **4 backends** -- SQLite (default), PostgreSQL, JSONL, stdout
- **Built-in dashboard** -- vanilla HTML + Chart.js, no npm required
- **Prometheus metrics** -- request counts, token totals, duration histograms, caller tracking
- **Grafana dashboard** -- pre-built JSON dashboard included
- **Docker ready** -- multi-stage build, non-root user, compose file included
- **12-factor config** -- all settings via CLI args or environment variables
- **Extensible** -- `LogBackend` is a Protocol, bring your own implementation

### Docker Fork Enhancements

| Feature | Description |
|---------|-------------|
| OpenAI endpoints | `/v1/chat/completions`, `/v1/completions`, `/v1/embeddings`, `/v1/messages` |
| Time-bucketed charts | Auto, hourly, daily, weekly aggregations |
| Caller analytics | Top callers, requests over time by IP |
| Hostname resolution | Resolve caller IPs to hostnames with caching |
| Dark/light theme | Toggle dashboard theme with persistence |
| Pagination | Browse entries with configurable page size (10, 25, 50, 100) and time-range-aware totals |
| Historical seeding | Metrics seeded from existing log data on restart |
| SSE stream parsing | Handles `event:` and `data:` prefixes in streams |
| Usage injection | Injects `include_usage` for accurate token counts |
| Client disconnects | Graceful handling during response streaming |
| Threading server | `ThreadingHTTPServer` for concurrent request handling |

## Install

### Docker (fork with enhancements)

```bash
# Using the docker fork
docker pull ollama-log-proxy

# Or build locally
git clone https://github.com/kashub/ollama-log-proxy.git
cd ollama-log-proxy
docker build -t ollama-log-proxy .
```

### Upstream (original)

```bash
pip install git+https://github.com/The-Bash/ollama-log-proxy.git
```

With PostgreSQL support:

```bash
pip install "ollama-log-proxy[postgres] @ git+https://github.com/The-Bash/ollama-log-proxy.git"
```

Or clone and install locally:

```bash
git clone https://github.com/The-Bash/ollama-log-proxy.git
cd ollama-log-proxy
pip install .
```

## Quick Start

### Docker (fork with enhancements)

```bash
docker run -p 11433:11433 -p 8080:8080 -p 9090:9090 ollama-log-proxy \
  --ollama-url http://host.docker.internal:11434 \
  --dashboard 8080 --metrics-port 9090
```

Open `http://localhost:8080` for the enhanced dashboard with time-bucketed charts, caller analytics, dark/light theme, and hostname resolution.

### 1. Zero-config (SQLite)

```bash
ollama-log-proxy
```

Point your apps at `http://localhost:11433` instead of `http://localhost:11434`. Logs are written to `./ollama-logs.db`.

### 2. With Dashboard and Metrics

```bash
ollama-log-proxy --dashboard 8080 --metrics-port 9090
```

Open `http://localhost:8080` for the dashboard. Prometheus scrapes from `http://localhost:9090/metrics`.

### 3. Docker (fork with enhancements)

```bash
git clone https://github.com/kashub/ollama-log-proxy.git
cd ollama-log-proxy
docker build -t ollama-log-proxy .
docker run -p 11433:11433 -p 8080:8080 -p 9090:9090 ollama-log-proxy \
  --ollama-url http://host.docker.internal:11434 \
  --dashboard 8080 --metrics-port 9090
```

Or use the included Compose file for a full stack (proxy + Ollama + Grafana):

```bash
docker compose up -d
```

This starts Ollama, the proxy, and Grafana:

| Service | Port | Description |
|---------|------|-------------|
| Proxy | 11433 | Point your apps here |
| Dashboard | 8080 | Enhanced dashboard with time-bucketed charts, caller analytics, dark/light theme, hostname resolution |
| Metrics | 9090 | Prometheus endpoint |
| Grafana | 3000 | Pre-configured dashboards |
| Ollama | 11434 | Upstream Ollama instance |

### 4. Docker (upstream)

```bash
git clone https://github.com/The-Bash/ollama-log-proxy.git
cd ollama-log-proxy
docker build -t ollama-log-proxy .
docker run -p 11433:11433 -p 8080:8080 -p 9090:9090 ollama-log-proxy \
  --ollama-url http://host.docker.internal:11434 \
  --dashboard 8080 --metrics-port 9090
```

Or use the included Compose file for a full stack (proxy + Ollama + Grafana):

```bash
docker compose up -d
```

This starts Ollama, the proxy, and Grafana:

| Service | Port | Description |
|---------|------|-------------|
| Proxy | 11433 | Point your apps here |
| Dashboard | 8080 | Built-in usage dashboard with hostname resolution |
| Metrics | 9090 | Prometheus endpoint |
| Grafana | 3000 | Pre-configured dashboards |
| Ollama | 11434 | Upstream Ollama instance |

## Dashboard Features

### Hostname Resolution
When the **Resolve caller names** checkbox is enabled, the dashboard resolves IP addresses to hostnames using DNS lookups:
- Automatically displays hostnames like `nas`, `hermes.proxy-net` instead of IPs
- Uses caching to avoid repeated DNS queries for the same IP
- Falls back to showing the IP address if DNS lookup fails
- Selection is persisted in browser localStorage

### Time Range Filtering
Select a custom time range to filter all charts and stats:
- **All** - Show all historical data
- **Last 1 hour** / **6 hours** / **24 hours** - Short-term activity
- **Last 7 days** / **30 days** / **90 days** - Medium-term trends
- **Custom...** - Select custom date/time range with native browser date/time pickers

The time range affects all dashboard views: stats, charts, tables, and caller analytics. Selection is persisted in browser localStorage.

### Fine-Grained Time Buckets
Choose how to aggregate data over time:
- **5 min** - 5-minute intervals for detailed analysis
- **15 min** - 15-minute intervals
- **30 min** - 30-minute intervals
- **1 hour** - Hourly aggregation
- **24 hours** - Daily aggregation
- **1 week** - Weekly aggregation
- **Auto** - Automatically selects appropriate bucket size

### Stats Comparison
Stats cards show both time-range and forever totals:
```
Total Requests: 1.5K (50K ▲2.3%)
                ^^^^^^^  ^^^^^^^^^^^^
                current   forever (delta)
```

## Comparison: Fork vs Upstream

| Feature | Fork (kashub) | Upstream (The-Bash) |
|---------|---------------|---------------------|
| OpenAI endpoints | ✅ `/v1/chat/completions`, `/v1/completions`, `/v1/embeddings`, `/v1/messages` | ❌ |
| Time range filtering | ✅ Predefined + custom date/time pickers | ❌ |
| Fine-grained time buckets | ✅ 5m, 15m, 30m, 1h, day, week | ❌ |
| Forever comparison | ✅ Stats show both time-range and forever | ❌ |
| Enhanced dashboard with charts | ✅ Time-bucketed, caller analytics | ❌ |
| Hostname resolution | ✅ IP to hostname resolution with caching | ❌ |
| Dark/light theme toggle | ✅ | ❌ |
| Metrics seeding from logs | ✅ | ❌ |
| SSE stream handling | ✅ | ❌ |
| Usage injection for OpenAI | ✅ | ❌ |
| Client disconnect handling | ✅ Graceful | ⚠️ Basic |
| Threading server | ✅ `ThreadingHTTPServer` | ❌ |
| Time-bucketed aggregation | ✅ `aggregate()` method | ❌ |

## Dashboard Features

### Configurable Pagination
The Recent Requests table supports configurable pagination with a selection of page sizes:
- **Page size options**: 10, 25, 50 (default), 100 entries per page
- **Time-range-aware**: Total count displayed reflects the current time range filter
- **Persistence**: Page size preference is saved in browser localStorage
- **Prev/Next navigation**: Buttons properly navigate based on selected page size

### Hostname Resolution
When the **Resolve caller names** checkbox is enabled, the dashboard resolves IP addresses to hostnames using DNS lookups:
- Automatically displays hostnames like `nas`, `hermes.proxy-net` instead of IPs
- Uses caching to avoid repeated DNS queries for the same IP
- Falls back to showing the IP address if DNS lookup fails
- Selection is persisted in browser localStorage

### Time Range Filtering

### CLI Reference

```
ollama-log-proxy [OPTIONS]
ollama-log-proxy report [OPTIONS]
```

**Proxy options:**

| Flag | Env Var | Default | Description |
|------|---------|---------|-------------|
| `--port` | `OLP_PORT` | `11433` | Proxy listen port |
| `--ollama-url` | `OLP_OLLAMA_URL` | `http://localhost:11434` | Upstream Ollama URL |
| `--backend` | `OLP_BACKEND` | `sqlite` | Backend: sqlite, postgres, jsonl, stdout |
| `--db-path` | `OLP_DB_PATH` | `./ollama-logs.db` | SQLite database path |
| `--dsn` | `OLP_DSN` | -- | PostgreSQL connection string |
| `--log-file` | `OLP_LOG_FILE` | `./ollama.jsonl` | JSONL output file |
| `--dashboard` | `OLP_DASHBOARD_PORT` | -- | Dashboard server port |
| `--metrics-port` | `OLP_METRICS_PORT` | -- | Prometheus metrics port |
| `--bind` | `OLP_BIND` | `0.0.0.0` | Bind address for all servers |
| `--dashboard-token` | `OLP_DASHBOARD_TOKEN` | -- | Token to protect dashboard |
| `--metrics-token` | `OLP_METRICS_TOKEN` | -- | Token to protect metrics endpoint |
| `--max-request-size` | `OLP_MAX_REQUEST_SIZE` | `104857600` | Max request body size (bytes) |
| `--upstream-timeout` | `OLP_UPSTREAM_TIMEOUT` | `600` | Upstream request timeout (seconds) |
| `--log-level` | -- | `INFO` | Logging verbosity |

**Report options:**

| Flag | Default | Description |
|------|---------|-------------|
| `--last` | `30d` | Time range (e.g. `7d`, `24h`) |
| `--format` | `table` | Output format: table, json, csv |

### Authentication

The dashboard and metrics endpoints can be protected with tokens:

```bash
ollama-log-proxy \
  --dashboard 8080 --dashboard-token my-dashboard-secret \
  --metrics-port 9090 --metrics-token my-metrics-secret
```

Access the dashboard with a query parameter:

```
http://localhost:8080/?token=my-dashboard-secret
```

Or use the `Authorization` header:

```bash
curl -H "Authorization: Bearer my-metrics-secret" http://localhost:9090/metrics
```

When no token is set, the endpoints are open (backward compatible).

### Docker Fork Specific Features

This fork includes additional features not present in the upstream:

| Feature | Description |
|---------|-------------|
| OpenAI-compatible endpoints | Supports `/v1/chat/completions`, `/v1/completions`, `/v1/embeddings`, `/v1/messages` |
| Time range filtering | Filter all charts and stats by predefined ranges (1h, 6h, 24h, 7d, 30d, 90d) or custom date/time ranges |
| Fine-grained time buckets | Display charts with 5m, 15m, 30m, 1h, day, or week intervals |
| Forever comparison | View both time-range stats and all-time totals with delta percentage |
| Custom date/time pickers | Select custom date ranges with native browser date/time pickers |
| Metrics seeding | Historical log entries are seeded into metrics collector on startup |
| SSE stream handling | Proper parsing of Server-Sent Events with `event:` and `data:` prefixes |
| Usage injection | Automatically injects `stream_options.include_usage` for accurate token counting |
| Client disconnect handling | Gracefully handles client disconnections during response streaming |
| Threading server | Uses `ThreadingHTTPServer` for better concurrent request handling |
| Hostname resolution | Resolve caller IPs to hostnames (e.g., `nas`, `hermes.proxy-net`) with DNS caching |
| Configurable pagination | Page size options: 10, 25, 50, 100; time-range-aware totals |

### Security Considerations

**Bind address**: By default the proxy binds to `0.0.0.0` (all interfaces). For local-only access, use `--bind 127.0.0.1`.

**Request size limits**: The `--max-request-size` flag (default 100MB) rejects oversized requests with HTTP 413. This prevents memory exhaustion from malicious or accidental large payloads.

**Authentication**: Use `--dashboard-token` and `--metrics-token` in production to prevent unauthorized access to usage data. These tokens can also be set via environment variables `OLP_DASHBOARD_TOKEN` and `OLP_METRICS_TOKEN`.

**Reverse proxy**: When running behind nginx or Docker, the proxy reads `X-Forwarded-For` to log the real client IP instead of the proxy container's IP.

### Sample Log Entry

```json
{
  "timestamp": "2024-12-01T10:30:00.123456+00:00",
  "caller_ip": "192.168.1.100",
  "model": "llama3.2",
  "endpoint": "/api/chat",
  "request_type": "inference",
  "status_code": 200,
  "duration_ms": 1523.45,
  "prompt_tokens": 156,
  "completion_tokens": 89,
  "total_tokens": 245,
  "metadata": {}
}
```

### Generate a Report

```bash
# Table format (default)
ollama-log-proxy report --last 7d

# JSON output
ollama-log-proxy report --last 24h --format json

# CSV for spreadsheets
ollama-log-proxy report --last 30d --format csv > usage.csv
```

### Database Storage and Time Buckets

**Important**: The database stores log entries with original timestamps. Time bucketing (hour/day/week) and custom range filtering are computed dynamically in memory when you view charts - **no data is modified or deleted**.

Fine-grained bucket sizes (5m, 15m, 30m) work by aggregating from raw entries on-the-fly. Custom date ranges work similarly by filtering entries between the selected dates. This means:
- All original data remains intact
- No migration or schema changes needed
- Any bucket size can be supported through Python aggregation
- Custom date ranges work across all time buckets

## Backend Comparison

| Feature | SQLite | PostgreSQL | JSONL | stdout |
|---------|--------|------------|-------|--------|
| Zero-config | Yes | No | Yes | Yes |
| Queryable | Yes | Yes | Yes | In-memory only |
| Concurrent writes | WAL mode | Native | File lock | N/A |
| Report support | Yes | Yes | Yes | Session only |
| Production ready | Single node | Multi node | Append only | Dev only |
| Dependencies | None | psycopg2 | None | None |
| Endpoint filter | Yes | Yes | No | No |

### SQLite Backend Enhancements (Docker Fork)

The SQLite backend in this fork includes additional aggregation capabilities:

| Feature | Description |
|---------|-------------|
| `aggregate()` method | Native time-bucketed aggregation (hour/day/week) |
| `count()` method | Efficient total entry count |
| Caller analytics | Per-IP usage aggregation |
| Duration by model | Average duration tracking per model |

The `aggregate()` method supports bucket sizes: `hour`, `day`, `week`, and `auto` (inferred from log span).

## Prometheus Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `ollama_requests_total` | counter | model, endpoint, status | Total inference requests |
| `ollama_tokens_total` | counter | model, type | Total tokens (prompt/completion) |
| `ollama_request_duration_ms` | histogram | model | Request duration distribution |

## Endpoints Tracked

The proxy classifies requests into three categories:

### Ollama Endpoints

- **Inference** (logged): `/api/generate`, `/api/chat`, `/api/embeddings`, `/api/embed`
- **Poll** (skipped): `/api/tags`, `/api/ps`, `/api/version`, `/api/show`
- **Other** (skipped): `/api/pull`, `/api/push`, health checks

### OpenAI-compatible Endpoints (Docker Fork)

- **Inference** (logged): `/v1/chat/completions`, `/v1/completions`, `/v1/embeddings`, `/v1/messages`

For OpenAI-compatible endpoints, the fork automatically injects `stream_options.include_usage` to ensure accurate token counting.

## Custom Backend

Implement the `LogBackend` protocol to add your own storage:

```python
from ollama_log_proxy.parser import LogEntry

class MyBackend:
    def log(self, entry: LogEntry) -> None:
        # Store the entry
        ...

    def query(self, filters: dict) -> list[LogEntry]:
        # Return matching entries
        ...

    def close(self) -> None:
        # Clean up resources
        ...
```

## Development

```bash
# Docker fork
git clone https://github.com/kashub/ollama-log-proxy.git
cd ollama-log-proxy
pip install -e ".[dev]"
pytest tests/ -v
ruff check src/ tests/
```

### CLI Differences (Docker Fork)

The CLI behavior differs slightly from upstream:

| Feature | Description |
|---------|-------------|
| Threading server | Uses `ThreadingHTTPServer` instead of `HTTPServer` |
| Metrics seeding | Historically stored entries are loaded into metrics collector on startup |
| Shutdown handling | Uses async shutdown to avoid deadlocks |

### Security Reporting

Security vulnerabilities should be reported through GitHub's Security tab instead of email:

1. Open the repository's **Security** tab
2. Choose **Report a vulnerability**: https://github.com/kashub/ollama-log-proxy/security/advisories/new
3. Include: description, steps to reproduce, affected versions, potential impact

## License

[MIT](LICENSE)
