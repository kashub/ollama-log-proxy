"""Built-in dashboard HTTP server."""

from __future__ import annotations

import json
import socket
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from ollama_log_proxy.backends import LogBackend
from ollama_log_proxy.metrics import MetricsCollector, _check_token
from ollama_log_proxy.parser import LogEntry

_DASHBOARD_HTML = Path(__file__).parent / "index.html"

# Hostname cache to avoid repeated lookups
_hostname_cache: dict[str, str] = {}

def _resolve_hostname(ip: str) -> str:
    """Resolve IP address to hostname, with caching."""
    if not ip:
        return ip
    if ip in _hostname_cache:
        return _hostname_cache[ip]
    try:
        hostname = socket.gethostbyaddr(ip)[0]
        _hostname_cache[ip] = hostname
        return hostname
    except (socket.herror, socket.gaierror):
        # Cache the failure so we don't retry invalid IPs
        _hostname_cache[ip] = ip
        return ip

_TIME_BUCKETS = ("5m", "15m", "30m", "hour", "1h", "day", "week")


def _pick_bucket(labels: list[str]) -> str:
    """Choose a bucket size from the span of the log's time labels."""
    if len(labels) <= 2:
        return "hour"
    try:
        first = datetime.fromisoformat(labels[0])
        last = datetime.fromisoformat(labels[-1])
    except (TypeError, ValueError):
        return "hour"
    span_hours = (last - first).total_seconds() / 3600
    if span_hours <= 3:
        return "30m"
    if span_hours <= 48:
        return "hour"
    if span_hours <= 60 * 24:
        return "day"
    return "week"


def _bucket_label(timestamp: str, bucket: str) -> str:
    """Bucket key for a stored UTC timestamp string."""
    try:
        dt = datetime.fromisoformat(timestamp)
    except (TypeError, ValueError):
        return timestamp
    if bucket in ("5m", "5 min"):
        minute = (dt.minute // 5) * 5
        return dt.strftime(f"%Y-%m-%dT%H:{minute:02d}")
    if bucket in ("15m", "15 min"):
        minute = (dt.minute // 15) * 15
        return dt.strftime(f"%Y-%m-%dT%H:{minute:02d}")
    if bucket in ("30m", "30 min"):
        minute = 0 if dt.minute < 30 else 30
        return dt.strftime(f"%Y-%m-%dT%H:{minute:02d}")
    if bucket in ("hour", "1h", "1 hour"):
        return dt.strftime("%Y-%m-%dT%H:00")
    if bucket == "day":
        return dt.strftime("%Y-%m-%d")
    iso_year, week, _ = dt.isocalendar()
    return f"{iso_year}-W{week:02d}"
    return f"{iso_year}-W{week:02d}"


_TIME_STEP = {
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "30m": timedelta(minutes=30),
    "hour": timedelta(hours=1),
    "1h": timedelta(hours=1),
    "day": timedelta(days=1),
    "week": timedelta(weeks=1),
}


def _iso_week_start(year: int, week: int) -> datetime:
    """Monday of the given ISO week, as a naive datetime."""
    jan4 = datetime(year, 1, 4)
    return jan4 - timedelta(days=jan4.isoweekday() - 1) + timedelta(weeks=week - 1)


def _label_start(label: str, bucket: str) -> datetime:
    """Start timestamp of a bucket label."""
    if bucket == "week":
        year, week = (int(p) for p in label.split("-W"))
        return _iso_week_start(year, week)
    if bucket in ("5m", "15m", "30m", "5 min", "15 min", "30 min", "hour", "1h", "1 hour"):
        dt = datetime.fromisoformat(label)
        return dt.replace(second=0, microsecond=0)
    return datetime.fromisoformat(label)


def _pad_labels(data: dict, bucket: str) -> dict:
    """Zero-fill missing buckets so time axes are continuous, not holes.

    Mutates and returns the aggregation payload. Buckets between the first
    and last present label are added with zero counts; per-caller series are
    realigned to the same label set.
    """
    labels = data["time"]["labels"]
    if len(labels) < 2:
        return data
    try:
        start = _label_start(labels[0], bucket)
        end = _label_start(labels[-1], bucket)
    except (TypeError, ValueError, IndexError):
        return data
    if end < start:
        return data

    step = _TIME_STEP[bucket]
    all_labels = []
    cur = start
    while cur <= end:
        all_labels.append(_bucket_label(cur.isoformat(), bucket))
        cur += step

    time = data["time"]
    requests = dict(zip(time["labels"], time["requests"]))
    tokens = dict(zip(time["labels"], time["tokens"]))
    avg_ms = dict(zip(time["labels"], time["avg_duration_ms"]))
    time["labels"] = all_labels
    time["requests"] = [requests.get(l, 0) for l in all_labels]
    time["tokens"] = [tokens.get(l, 0) for l in all_labels]
    time["avg_duration_ms"] = [round(avg_ms.get(l, 0), 1) for l in all_labels]

    series = {}
    for ip, vals in data["callers_time"]["series"].items():
        by_label = dict(zip(labels, vals))
        series[ip] = [by_label.get(l, 0) for l in all_labels]
    data["callers_time"]["labels"] = all_labels
    data["callers_time"]["series"] = series
    return data


def _aggregate_entries(entries: list[Any], bucket: str, resolve_names: bool = False) -> dict[str, Any]:
    """Python-side aggregation for backends without a native aggregate()."""
    time_buckets: dict[str, list] = {}
    callers: dict[str, int] = {}
    caller_tokens: dict[str, dict[str, int]] = {}
    caller_time: dict[str, dict[str, int]] = {}
    models: dict[str, list] = {}
    status: dict[str, int] = {}
    endpoints: dict[str, int] = {}

    for entry in entries:
        label = _bucket_label(entry.timestamp, bucket)
        cell = time_buckets.setdefault(label, [0, 0, 0.0])
        cell[0] += 1
        cell[1] += entry.total_tokens
        cell[2] += entry.duration_ms
        if entry.caller_ip:
            # Resolve IP to hostname if requested
            ip_key = _resolve_hostname(entry.caller_ip) if resolve_names else entry.caller_ip
            callers[ip_key] = callers.get(ip_key, 0) + 1
            # Track tokens per caller
            token_entry = caller_tokens.setdefault(ip_key, {"prompt": 0, "completion": 0})
            token_entry["prompt"] += entry.prompt_tokens
            token_entry["completion"] += entry.completion_tokens
            ip_labels = caller_time.setdefault(ip_key, {})
            ip_labels[label] = ip_labels.get(label, 0) + 1
        model = models.setdefault(entry.model, [0, 0.0])
        model[0] += 1
        model[1] += entry.duration_ms
        status[str(entry.status_code)] = status.get(str(entry.status_code), 0) + 1
        endpoints[entry.endpoint] = endpoints.get(entry.endpoint, 0) + 1

    time_labels = sorted(time_buckets)
    model_rows = sorted(models.items(), key=lambda kv: -kv[1][0])
    top_callers = sorted(
        caller_time, key=lambda ip: -sum(caller_time[ip].values())
    )[:15]
    time_requests = [time_buckets[label][0] for label in time_labels]
    top_series = {
        ip: [caller_time[ip].get(label, 0) for label in time_labels]
        for ip in top_callers
    }
    if len(caller_time) > len(top_callers):
        top_series["Other"] = [
            time_requests[i] - sum(top_series[ip][i] for ip in top_callers)
            for i in range(len(time_requests))
        ]
    return {
        "bucket": bucket,
        "time": {
            "labels": time_labels,
            "requests": time_requests,
            "tokens": [time_buckets[label][1] for label in time_labels],
            "avg_duration_ms": [
                round(time_buckets[label][2] / time_buckets[label][0], 1)
                for label in time_labels
            ],
        },
        "callers": callers,
        "callers_time": {
            "labels": time_labels,
            "series": top_series,
        },
        "caller_tokens": caller_tokens,
        "duration_by_model": {
            "labels": [model for model, _ in model_rows],
            "avg_ms": [round(total / count, 1) for _, (count, total) in model_rows],
            "counts": [count for _, (count, _) in model_rows],
        },
        "status": status,
        "endpoints": endpoints,
    }


def _make_handler(
    backend: LogBackend,
    collector: MetricsCollector,
    dashboard_token: str = "",
) -> type[BaseHTTPRequestHandler]:

    class DashboardHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if not _check_token(self, dashboard_token):
                self.send_error(401, "Unauthorized")
                return

            path = self.path.split("?")[0]
            if path in ("/", "/index.html"):
                self._serve_html()
            elif path == "/api/stats":
                self._serve_stats()
            elif path == "/api/entries":
                self._serve_entries()
            elif path == "/api/charts":
                self._serve_charts()
            else:
                self.send_error(404)

        def _serve_html(self) -> None:
            content = _DASHBOARD_HTML.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def _resolve_names_flag(self) -> bool:
            """Check if resolve names is enabled from request params."""
            params = parse_qs(urlparse(self.path).query)
            return params.get("resolve_names", ["false"])[0].lower() == "true"

        def _resolve_caller_names(self, callers: dict[str, int]) -> dict[str, int]:
            """Resolve caller IPs to hostnames if the resolve_names flag is set."""
            resolve = self._resolve_names_flag()
            if not resolve:
                return callers
            return {_resolve_hostname(ip): count for ip, count in callers.items()}

        def _backend_stats_from_entries(self, entries: list[Any]) -> dict[str, Any]:
            """Compute stats from a list of entries (used for custom ranges)."""
            stats: dict[str, Any] = {
                "total_requests": 0,
                "total_tokens": 0,
                "models": {},
                "callers": {},
                "caller_tokens": {},
            }
            for entry in entries:
                stats["total_requests"] += 1
                stats["total_tokens"] += entry.total_tokens
                if entry.caller_ip:
                    stats["callers"][entry.caller_ip] = (
                        stats["callers"].get(entry.caller_ip, 0) + 1
                    )
                    # Track tokens per caller
                    token_entry = stats["caller_tokens"].setdefault(entry.caller_ip, {"prompt": 0, "completion": 0})
                    token_entry["prompt"] += entry.prompt_tokens
                    token_entry["completion"] += entry.completion_tokens
                model = stats["models"].setdefault(
                    entry.model, {"prompt": 0, "completion": 0, "requests": 0}
                )
                model["prompt"] += entry.prompt_tokens
                model["completion"] += entry.completion_tokens
                model["requests"] += 1
            # Resolve caller IPs to hostnames if requested
            stats["callers"] = self._resolve_caller_names(stats["callers"])
            # Also resolve caller_tokens keys if needed
            if self._resolve_names_flag():
                new_tokens = {}
                for ip, tokens in stats["caller_tokens"].items():
                    hostname = _resolve_hostname(ip)
                    new_tokens[hostname] = tokens
                stats["caller_tokens"] = new_tokens
            return stats

        def _backend_stats(self, cutoff: datetime = None) -> dict[str, Any]:
            stats: dict[str, Any] = {
                "total_requests": 0,
                "total_tokens": 0,
                "models": {},
                "callers": {},
                "caller_tokens": {},
            }
            entries = backend.query({})
            if cutoff:
                entries = self._filter_entries_by_time(entries, cutoff)
            for entry in entries:
                stats["total_requests"] += 1
                stats["total_tokens"] += entry.total_tokens
                if entry.caller_ip:
                    stats["callers"][entry.caller_ip] = (
                        stats["callers"].get(entry.caller_ip, 0) + 1
                    )
                    # Track tokens per caller
                    token_entry = stats["caller_tokens"].setdefault(entry.caller_ip, {"prompt": 0, "completion": 0})
                    token_entry["prompt"] += entry.prompt_tokens
                    token_entry["completion"] += entry.completion_tokens
                model = stats["models"].setdefault(
                    entry.model, {"prompt": 0, "completion": 0, "requests": 0}
                )
                model["prompt"] += entry.prompt_tokens
                model["completion"] += entry.completion_tokens
                model["requests"] += 1
            # Resolve caller IPs to hostnames if requested
            stats["callers"] = self._resolve_caller_names(stats["callers"])
            # Also resolve caller_tokens keys if needed
            if self._resolve_names_flag():
                new_tokens = {}
                for ip, tokens in stats["caller_tokens"].items():
                    hostname = _resolve_hostname(ip)
                    new_tokens[hostname] = tokens
                stats["caller_tokens"] = new_tokens
            return stats

        def _serve_stats(self) -> None:
            # Aggregate from the backend so history survives restarts;
            # upstream only reported since-process in-memory counts.
            # Fall back to the live collector when nothing is persisted yet.
            params = parse_qs(urlparse(self.path).query)
            
            # Check for custom date range first
            from_str = params.get("from", [""])[0]
            to_str = params.get("to", [""])[0]
            
            cutoff = None
            if from_str and to_str:
                from_dt, to_dt = self._parse_custom_range(from_str, to_str)
                if from_dt and to_dt:
                    # Return only entries between from and to
                    entries = backend.query({})
                    # Filter by time range
                    from_str_iso = from_dt.isoformat()
                    to_str_iso = to_dt.isoformat()
                    entries = [e for e in entries if e.timestamp >= from_str_iso and e.timestamp <= to_str_iso]
                    
                    stats = self._backend_stats_from_entries(entries)
                    stats["custom_range"] = {"from": from_str, "to": to_str}
                    
                    # Forever stats are still all entries
                    stats["forever"] = self._backend_stats(None)
                    
                    if not stats["total_requests"]:
                        stats = collector.get_stats()
                        stats["forever"] = stats.copy()
                    
                    body = json.dumps(stats).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(body)
                    return
            
            # Handle relative time range
            time_range = params.get("time_range", [""])[0]
            cutoff = self._parse_time_range(time_range)

            # Get stats for the selected time range
            stats = self._backend_stats(cutoff)

            # Always include forever totals for comparison
            stats["forever"] = self._backend_stats(None)

            if not stats["total_requests"]:
                # If no time-range stats, fall back to live collector
                stats = collector.get_stats()
                stats["forever"] = stats.copy()
            body = json.dumps(stats).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def _resolve_entries_hostnames(self, entries: list[Any]) -> list[Any]:
            """Resolve IP addresses to hostnames for entries."""
            resolve = self._resolve_names_flag()
            if not resolve:
                return entries
            # Create a new list with resolved hostnames
            result = []
            for entry in entries:
                if entry.caller_ip and entry.caller_ip not in _hostname_cache:
                    # Pre-populate cache for entries
                    _resolve_hostname(entry.caller_ip)
                hostname = _hostname_cache.get(entry.caller_ip, entry.caller_ip)
                # Create a new entry with the hostname
                new_entry = LogEntry(
                    timestamp=entry.timestamp,
                    caller_ip=entry.caller_ip,
                    caller_hostname=hostname,
                    model=entry.model,
                    endpoint=entry.endpoint,
                    request_type=entry.request_type,
                    status_code=entry.status_code,
                    duration_ms=entry.duration_ms,
                    prompt_tokens=entry.prompt_tokens,
                    completion_tokens=entry.completion_tokens,
                    total_tokens=entry.total_tokens,
                    metadata=entry.metadata
                )
                result.append(new_entry)
            return result

        def _serve_entries(self) -> None:
            # Return the most recent inference requests with per-request
            # caller IP, paginated so the dashboard can browse history at
            # volume (this proxy sees thousands of requests a day).
            params = parse_qs(urlparse(self.path).query)
            try:
                limit = min(200, max(1, int(params.get("limit", ["50"])[0])))
                offset = max(0, int(params.get("offset", ["0"])[0]))
            except ValueError:
                self.send_error(400, "Bad Request")
                return

            # Check for custom date range first
            from_str = params.get("from", [""])[0]
            to_str = params.get("to", [""])[0]
            
            all_entries = backend.query({})
            
            if from_str and to_str:
                from_dt, to_dt = self._parse_custom_range(from_str, to_str)
                if from_dt and to_dt:
                    from_str_iso = from_dt.isoformat()
                    to_str_iso = to_dt.isoformat()
                    all_entries = [e for e in all_entries if e.timestamp >= from_str_iso and e.timestamp <= to_str_iso]
            else:
                # Parse relative time range parameter
                time_range = params.get("time_range", [""])[0]
                cutoff = self._parse_time_range(time_range)
                if cutoff:
                    all_entries = self._filter_entries_by_time(all_entries, cutoff)
            
            count = getattr(backend, "count", None)
            total = count({}) if callable(count) else len(all_entries)
            try:
                page = all_entries[offset : offset + limit]
            except TypeError:
                page = all_entries[offset : offset + limit]
            # Resolve hostnames if requested
            page = self._resolve_entries_hostnames(page)
            payload = {
                "total": total,
                "limit": limit,
                "offset": offset,
                "entries": [entry.to_dict() for entry in page],
            }
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def _parse_time_range(self, time_range: str) -> datetime:
            """Parse time range string and return cutoff datetime."""
            if not time_range:
                return None
            try:
                if time_range.endswith("h"):
                    hours = int(time_range[:-1])
                    return datetime.utcnow() - timedelta(hours=hours)
                elif time_range.endswith("d"):
                    days = int(time_range[:-1])
                    return datetime.utcnow() - timedelta(days=days)
            except (ValueError, TypeError):
                pass
            return None

        def _parse_custom_range(self, from_str: str, to_str: str) -> tuple[datetime, datetime]:
            """Parse custom date range from/to parameters."""
            try:
                if from_str and to_str:
                    from_dt = datetime.fromisoformat(from_str.replace('Z', '+00:00').replace('+00:00', ''))
                    to_dt = datetime.fromisoformat(to_str.replace('Z', '+00:00').replace('+00:00', ''))
                    return from_dt, to_dt
            except (ValueError, TypeError):
                pass
            return None, None

        def _filter_entries_by_time(self, entries: list[Any], cutoff: datetime) -> list[Any]:
            """Filter entries to only include those after the cutoff."""
            if not cutoff:
                return entries
            cutoff_str = cutoff.isoformat()
            return [e for e in entries if e.timestamp > cutoff_str]

        def _serve_charts(self) -> None:
            # Series for the dashboard charts across the full log history.
            # Bucket comes from the client or is inferred from the log span.
            params = parse_qs(urlparse(self.path).query)
            requested = params.get("bucket", ["auto"])[0]
            if requested not in ("auto", *_TIME_BUCKETS):
                self.send_error(400, "Bad Request")
                return

            # Check for custom date range first
            from_str = params.get("from", [""])[0]
            to_str = params.get("to", [""])[0]
            
            if from_str and to_str:
                from_dt, to_dt = self._parse_custom_range(from_str, to_str)
                if from_dt and to_dt:
                    # Query all entries and filter by time range
                    entries = backend.query({})
                    from_str_iso = from_dt.isoformat()
                    to_str_iso = to_dt.isoformat()
                    entries = [e for e in entries if e.timestamp >= from_str_iso and e.timestamp <= to_str_iso]
                    
                    # For custom ranges, use Python aggregation
                    resolve = self._resolve_names_flag()
                    if requested == "auto":
                        probe = _aggregate_entries(entries, "hour", resolve)
                        bucket = _pick_bucket(probe["time"]["labels"])
                        data = (
                            probe
                            if bucket == "hour"
                            else _aggregate_entries(entries, bucket, resolve)
                        )
                    else:
                        bucket = requested
                        data = _aggregate_entries(entries, requested, resolve)
                    
                    data = _pad_labels(data, bucket)
                    data["custom_range"] = {"from": from_str, "to": to_str}
                    body = json.dumps(data).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(body)
                    return
            
            # Parse relative time range parameter
            time_range = params.get("time_range", [""])[0]
            cutoff = self._parse_time_range(time_range)

            # SQLite backend only supports hour/day/week natively
            # Use Python aggregation for finer buckets
            sqlite_can_aggregate = requested in ("hour", "day", "week", "auto")
            if callable(getattr(backend, "aggregate", None)) and sqlite_can_aggregate:
                # For backends with native aggregate(), we need to filter by time
                # First get all labels from a probe aggregation
                if requested == "auto":
                    probe = backend.aggregate("hour")
                    bucket = _pick_bucket(probe["time"]["labels"])
                    if bucket == "hour":
                        data = backend.aggregate("hour")
                    else:
                        data = backend.aggregate(bucket)
                else:
                    bucket = requested
                    data = backend.aggregate(requested)

                # Filter the aggregated data if time range is specified
                if cutoff and data.get("time", {}).get("labels"):
                    # Filter entries for time-series data
                    entries = backend.query({})
                    entries = self._filter_entries_by_time(entries, cutoff)
                    resolve = self._resolve_names_flag()
                    data = _aggregate_entries(entries, bucket, resolve)
            else:
                # Use Python-side aggregation for all other cases
                entries = backend.query({})
                entries = self._filter_entries_by_time(entries, cutoff)
                resolve = self._resolve_names_flag()
                if requested == "auto":
                    probe = _aggregate_entries(entries, "hour", resolve)
                    bucket = _pick_bucket(probe["time"]["labels"])
                    data = (
                        probe
                        if bucket == "hour"
                        else _aggregate_entries(entries, bucket, resolve)
                    )
                else:
                    bucket = requested
                    data = _aggregate_entries(entries, requested, resolve)

            data = _pad_labels(data, bucket)
            body = json.dumps(data).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    return DashboardHandler


def start_dashboard(
    port: int,
    backend: LogBackend,
    collector: MetricsCollector,
    bind: str = "0.0.0.0",
    dashboard_token: str = "",
) -> HTTPServer:
    """Launch the dashboard web server on a daemon thread."""
    handler = _make_handler(backend, collector, dashboard_token)
    server = HTTPServer((bind, port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server
