# AGENTS.md

This file documents important information for AI coding agents working on this project.

## Architecture Overview

### Component Structure

```
ollama-log-proxy/
├── src/ollama_log_proxy/
│   ├── __init__.py          # Package version
│   ├── cli.py               # CLI entry point with 'serve' and 'report' subcommands
│   ├── config.py            # Configuration management
│   ├── proxy.py             # Main HTTP proxy server (requests to Ollama)
│   ├── metrics.py           # Prometheus metrics endpoint
│   ├── report.py            # Usage report generation
│   ├── parser.py            # LogEntry dataclass and request parsing
│   ├── backends/
│   │   ├── __init__.py      # LogBackend Protocol and create_backend()
│   │   ├── sqlite.py        # SQLite backend with WAL mode
│   │   ├── postgres.py      # PostgreSQL backend
│   │   ├── jsonl.py         # JSONL file backend
│   │   └── stdout.py        # Console output backend
│   └── dashboard/
│       ├── __init__.py      # Dashboard server startup
│       ├── index.html       # Vanilla HTML/JS dashboard (no framework)
│       └── server.py        # Dashboard HTTP server
```

### Data Flow

1. **Proxy Server**: Receives requests at port 11433, forwards to Ollama at 11434
2. **Parser**: Extracts token usage from responses, creates `LogEntry` objects
3. **Backend**: Persists entries to SQLite/PostgreSQL/JSONL/stdout
4. **Metrics Server**: Exposes Prometheus metrics on configurable port
5. **Dashboard Server**: Serves web UI on configurable port with charts/stats

## Technology Stack

- **Python 3.10+** (uses dataclasses, type hints, protocol)
- **HTTP Server**: `http.server.BaseHTTPRequestHandler` / `ThreadingHTTPServer`
- **Database**: SQLite (default), PostgreSQL (optional), JSONL
- **Frontend**: Vanilla HTML + Chart.js (no npm/build step required)
- **Metrics**: Prometheus client library
- **Build**: Hatchling (hatch)

## Key Features

### Implemented Features (in Git history)
- **OpenAI-compatible API support** - `/v1/chat/completions`, `/v1/completions`, `/v1/embeddings`, `/v1/messages`
- **Time range filtering** - Filter by predefined ranges (1h, 6h, 24h, 7d, 30d, 90d) or custom date/time
- **Fine-grained time buckets** - 5m, 15m, 30m, 1h, day, week intervals
- **Configurable pagination** - 10, 25, 50, 100 rows per page (saved to localStorage)
- **Hostname resolution** - Resolve IPs to hostnames with caching (DNS lookup)
- **Dark/light theme** - Theme toggle with localStorage persistence
- **Prompt/Completion tokens** - Per-caller and per-model breakdown
- **Forever comparison** - Stats show both filtered and all-time totals

### Backend Interface

All backends implement the `LogBackend` Protocol:

```python
class LogBackend(Protocol):
    def log(self, entry: LogEntry) -> None: ...
    def query(self, filters: dict) -> list[LogEntry]: ...
    def close(self) -> None: ...
```

The SQLite backend also implements `aggregate()` and `count()` methods for efficient time-bucketed queries.

## Code Conventions

- **Type hints**: Use `list[str]`, `dict[str, int]`, etc. (Python 3.9+ style)
- **Imports**: `from __future__ import annotations` at top of each file
- **Docstrings**: Google-style for public functions
- **Naming**: snake_case for functions/variables, PascalCase for classes
- **LogEntry fields**: timestamp, caller_ip, caller_hostname, model, endpoint, request_type, status_code, duration_ms, prompt_tokens, completion_tokens, total_tokens, metadata

## Development Workflow

```bash
# Install for development
pip install -e ".[dev]"

# Run linter
ruff check src/ tests/

# Run tests
pytest tests/ -v

# Build package
hatch build
```

## Configuration

### Environment Variables (CLI arguments override these)
- `OLP_PORT` - Proxy listen port (default: 11433)
- `OLP_OLLAMA_URL` - Upstream Ollama URL (default: http://localhost:11434)
- `OLP_BACKEND` - Backend type: sqlite, postgres, jsonl, stdout
- `OLP_DB_PATH` - SQLite database path (default: ./ollama-logs.db)
- `OLP_DSN` - PostgreSQL connection string
- `OLP_LOG_FILE` - JSONL output file
- `OLP_DASHBOARD_PORT` - Dashboard server port
- `OLP_METRICS_PORT` - Prometheus metrics port
- `OLP_BIND` - Bind address (default: 0.0.0.0)
- `OLP_DASHBOARD_TOKEN` - Dashboard authentication token
- `OLP_METRICS_TOKEN` - Metrics endpoint authentication token

### CLI Commands
```bash
# Start the proxy with all services
ollama-log-proxy --ollama-url http://host.docker.internal:11434 \
  --dashboard 8080 --metrics-port 9090

# Generate a report
ollama-log-proxy report --last 7d --format table
```

## Important Implementation Details

### Dashboard API Endpoints
- `/api/stats` - Statistics with time-range support (`time_range` or `from`/`to` params)
- `/api/entries` - Paginated entries (`limit`, `offset`, `time_range`/`from`/`to`, `resolve_names`)
- `/api/charts` - Chart data with bucketing (`bucket`, `time_range`, `resolve_names`)

### Time Range Handling
- `time_range` param: Relative ranges like "1h", "6h", "24h", "7d", "30d", "90d"
- `from`/`to` params: Custom date/time range (ISO format)
- Backend filtering: Uses timestamp comparison (ISO strings)

### Hostname Resolution
- Cache stored in `_hostname_cache` dict (reset on server restart)
- DNS failures cached to avoid repeated failed lookups
- Fallback to IP if lookup fails

### Pagination
- Total count reflects **filtered** entries, not all-time
- Offset resets when time range or page size changes
- Backend calculates `total` from filtered entries using `len(all_entries)`

### Storage Considerations
- SQLite uses WAL mode for concurrent access
- PostgreSQL requires `psycopg2-binary` (optional dependency)
- JSONL is append-only, good for simple logging
- Stdout is for development/debugging only

## Pitfalls and Lessons Learned

1. **Time range totals**: Always calculate total from filtered entries, not use backend's `count()` method which returns all-time total

2. **Offset reset**: When time range or page size changes, reset pagination offset to 0

3. **Hostname caching**: DNS failures are cached to avoid repeated failed lookups (IP stored as fallback)

4. **Dashboard token**: When `dashboard_token` is set, all requests must include `?token=...` or `Authorization: Bearer ...` header

5. **Custom ranges**: When `from`/`to` parameters are provided, they take precedence over `time_range`

6. **Theme toggle**: The dashboard uses `data-theme` attribute on `<html>` element, with CSS variables in `:root` and `[data-theme="light"]`

7. **LogEntry structure**: The `caller_hostname` field has a default value to maintain backward compatibility with existing entries

## Integration Points

### Metrics Exposed
- `ollama_requests_total` - counter (model, endpoint, status)
- `ollama_tokens_total` - counter (model, type: prompt/completion)
- `ollama_request_duration_ms` - histogram (model)

### Dashboard Charts
- Time-series: requests, tokens, latency over time
- Callers: requests by IP/host with time series
- Duration: by model
- Status: by status code
- Endpoints: by endpoint
- Tokens: by model

## Running in Docker

```bash
docker run -p 11433:11433 -p 8080:8080 -p 9090:9090 ollama-log-proxy \
  --ollama-url http://host.docker.internal:11434 \
  --dashboard 8080 --metrics-port 9090
```

Or use `docker-compose.yml` for a full stack (Ollama + proxy + Grafana).
