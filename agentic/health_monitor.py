"""
agentic/health_monitor.py -- HTTP health checks and feed freshness auditing.

Works against any URL. No platform-specific endpoints are hardcoded.
"""

import json
import os
import time
import datetime
import httpx
from functools import reduce

# Optional JSON env var describing a deployment's stack for stack_health_status():
#   {"base_url": "http://127.0.0.1:8000",
#    "services": {"web": "http://127.0.0.1:8000/healthz", "queue": "http://127.0.0.1:8001/healthz"},
#    "status_path": "/admin/status"}
# Every key is optional; explicit arguments override it; nothing is hard-coded.
STACK_HEALTH_ENV = "AGENTIC_MCP_STACK_HEALTH"
_STACK_DEFAULTS = {"base_url": "http://127.0.0.1:8000", "services": None, "status_path": None, "timeout_seconds": 8.0}


def stack_health_config(overrides: dict | None = None) -> dict:
    """Generic defaults <- AGENTIC_MCP_STACK_HEALTH (JSON) <- explicit overrides.
    With no services configured the stack is just <base_url>/healthz."""
    cfg = dict(_STACK_DEFAULTS)
    raw = os.environ.get(STACK_HEALTH_ENV, "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                cfg.update({k: v for k, v in parsed.items() if k in cfg})
        except json.JSONDecodeError:
            cfg["env_error"] = f"{STACK_HEALTH_ENV} is not valid JSON; ignored"
    for k, v in (overrides or {}).items():
        if k in _STACK_DEFAULTS and v is not None:
            cfg[k] = v
    base = str(cfg["base_url"]).rstrip("/")
    if not cfg["services"]:
        cfg["services"] = {"web": f"{base}/healthz"}
    return cfg


def stack_health_status(
    base_url: str | None = None,
    services: dict | None = None,
    status_path: str | None = None,
    bearer_token: str | None = None,
    timeout_seconds: float | None = None,
) -> dict:
    """
    Health of a whole stack in one call: an HTTP check per named service URL and,
    if a status path is configured, the JSON record it returns (a watchdog's last
    run, for instance). Nothing deployment-specific is built in: services and the
    status path come from the arguments or AGENTIC_MCP_STACK_HEALTH.

    Returns:
        {
          "all_healthy": bool,
          "endpoints": {name: http_health_check result},
          "status": dict | None,      # the status record, with age_seconds when it carries "unix"
          "config": {base_url, services, status_path},
        }
    """
    cfg = stack_health_config({"base_url": base_url, "services": services, "status_path": status_path, "timeout_seconds": timeout_seconds})
    timeout = float(cfg["timeout_seconds"])
    results = {name: http_health_check(url, expected_status=200, timeout_seconds=timeout) for name, url in cfg["services"].items()}
    status_record = None
    if cfg["status_path"]:
        url = cfg["status_path"] if str(cfg["status_path"]).startswith("http") else f"{str(cfg['base_url']).rstrip('/')}{cfg['status_path']}"
        headers = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else {}
        try:
            with httpx.Client(timeout=timeout) as client:
                r = client.get(url, headers=headers)
            if r.status_code == 200:
                status_record = r.json()
                if isinstance(status_record, dict) and isinstance(status_record.get("unix"), (int, float)):
                    status_record["age_seconds"] = int(time.time()) - int(status_record["unix"])
            else:
                status_record = {"error": f"status endpoint returned {r.status_code}"}
        except Exception as exc:
            status_record = {"error": str(exc)}
    out = {
        "all_healthy": all(v.get("healthy") for v in results.values()),
        "endpoints": results,
        "status": status_record,
        "config": {"base_url": cfg["base_url"], "services": cfg["services"], "status_path": cfg["status_path"]},
    }
    if cfg.get("env_error"):
        out["warning"] = cfg["env_error"]
    return out


def http_health_check(
    url: str,
    expected_status: int = 200,
    timeout_seconds: float = 10.0,
    bearer_token: str | None = None,
) -> dict:
    """
    Perform an HTTP GET health check against any URL.

    Args:
        url:             Target URL.
        expected_status: Expected HTTP status code (default 200).
        timeout_seconds: Request timeout.
        bearer_token:    Optional Authorization: Bearer token.

    Returns:
        {
          "url": str,
          "healthy": bool,
          "status_code": int | None,
          "latency_ms": float | None,
          "expected_status": int,
          "error": str | None,
        }
    """
    headers = {}
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"

    start = time.monotonic()
    try:
        with httpx.Client(timeout=timeout_seconds) as client:
            resp = client.get(url, headers=headers)
        latency_ms = round((time.monotonic() - start) * 1000, 1)
        healthy = resp.status_code == expected_status
        return {
            "url": url,
            "healthy": healthy,
            "status_code": resp.status_code,
            "latency_ms": latency_ms,
            "expected_status": expected_status,
            "error": None if healthy else f"Expected {expected_status}, got {resp.status_code}",
        }
    except Exception as exc:
        latency_ms = round((time.monotonic() - start) * 1000, 1)
        return {
            "url": url,
            "healthy": False,
            "status_code": None,
            "latency_ms": latency_ms,
            "expected_status": expected_status,
            "error": str(exc),
        }


def feed_freshness_audit(feeds: list[dict]) -> dict:
    """
    Audit a list of data feeds for staleness.

    Each feed entry specifies a URL to poll and a dot-notation path to a
    timestamp field in the JSON response. The tool compares that timestamp
    to now and flags feeds exceeding their threshold.

    Args:
        feeds: List of feed descriptors:
          {
            "name": str,
            "url": str,
            "timestamp_field_path": str,  # dot-notation, e.g. "data.updated_at"
            "threshold_seconds": int,
            "bearer_token": str (optional),
          }

    Returns:
        {
          "audited_at": str,
          "total": int,
          "fresh": int,
          "stale": int,
          "feeds": list of per-feed results,
        }
    """
    audited_at = datetime.datetime.utcnow().isoformat() + "Z"
    results = []

    for feed in feeds:
        name = feed.get("name", feed.get("url", "unknown"))
        url = feed.get("url", "")
        field_path = feed.get("timestamp_field_path", "")
        threshold = feed.get("threshold_seconds", 300)
        token = feed.get("bearer_token")

        headers = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(url, headers=headers)
            resp.raise_for_status()
            data = resp.json()

            # Traverse dot-notation path
            value = reduce(lambda d, k: d.get(k, {}) if isinstance(d, dict) else None,
                           field_path.split("."), data)

            if value is None:
                results.append({
                    "name": name, "fresh": False, "age_seconds": None,
                    "threshold_seconds": threshold,
                    "error": f"Field '{field_path}' not found in response.",
                })
                continue

            ts = datetime.datetime.fromisoformat(str(value).rstrip("Z"))
            age = (datetime.datetime.utcnow() - ts).total_seconds()
            results.append({
                "name": name,
                "fresh": age <= threshold,
                "age_seconds": round(age, 1),
                "threshold_seconds": threshold,
                "last_value": str(value),
                "error": None,
            })

        except Exception as exc:
            results.append({
                "name": name, "fresh": False, "age_seconds": None,
                "threshold_seconds": threshold, "error": str(exc),
            })

    fresh_count = sum(1 for r in results if r.get("fresh"))
    return {
        "audited_at": audited_at,
        "total": len(results),
        "fresh": fresh_count,
        "stale": len(results) - fresh_count,
        "feeds": results,
    }
