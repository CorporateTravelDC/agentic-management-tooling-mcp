"""SR-1 and SR-2: two rules for every automated run.

SR-1, every run leaves a record: `log_usage()` appends one CSV row per run
(when, which skill, which model or deterministic path, how it ended, token
counts). It never raises, so it is safe to call from a `finally` block and a
crash still gets logged.

SR-2, no new input, no model call: `check_gate()` hashes the content-bearing
inputs and compares them with the last successful run. `commit_gate()` stores
the new hash, and you call it only after the work succeeded, so a crash
halfway leaves the gate open and the next run retries. `force=True` bypasses
the check.

Hash only content: never timestamps, run ids or anything that changes with the
clock, or the gate never closes.

State lives in $SECOND_BRAIN_STATE (default ~/.local/state/second-brain):
    runs.csv           the SR-1 run log
    gates/<skill>.hash the SR-2 hash of the last successful run

Typical use:

    from second_brain import run_rules
    status, model, gate = "error", "deterministic", "new"
    try:
        if not run_rules.check_gate("weekly-review", inputs):
            status, gate = "skipped", "skipped"
            return
        do_the_work(inputs)
        run_rules.commit_gate("weekly-review", inputs)
        status = "ok"
    finally:
        run_rules.log_usage("weekly-review", model, status, gate)

Note: the agentic/ tools in this repository use "SR1"/"SR2" for their own
mutation and model-routing rails. In second_brain/, SR-1 is the run log and
SR-2 is the hash gate, matching the companion explainer.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

LOG_FIELDS = ["at_utc", "skill", "model", "status", "gate_result", "input_tokens", "output_tokens"]


def state_dir() -> Path:
    raw = os.environ.get("SECOND_BRAIN_STATE") or "~/.local/state/second-brain"
    return Path(raw).expanduser()


def _skill_key(skill: str) -> str:
    key = re.sub(r"[^A-Za-z0-9._-]+", "_", str(skill)).strip("._")
    return key or "unnamed"


def log_usage(skill, model, status, gate_result, input_tokens=0, output_tokens=0) -> bool:
    """SR-1: append one row to runs.csv. Never raises; returns True if written."""
    try:
        path = state_dir() / "runs.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "skill": str(skill),
            "model": str(model),
            "status": str(status),
            "gate_result": str(gate_result),
            "input_tokens": int(input_tokens or 0),
            "output_tokens": int(output_tokens or 0),
        }
        new = not path.exists() or path.stat().st_size == 0
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=LOG_FIELDS)
            if new:
                w.writeheader()
            w.writerow(row)
        return True
    except Exception as exc:  # noqa: BLE001 - SR-1 must never break the caller
        try:
            print(f"run_rules.log_usage: could not log ({exc.__class__.__name__})", file=sys.stderr)
        except Exception:  # noqa: BLE001
            pass
        return False


def content_hash(content) -> str:
    """SHA-256 of the content-bearing inputs. bytes/str are hashed as-is, anything else as sorted JSON."""
    if isinstance(content, bytes):
        data = content
    elif isinstance(content, str):
        data = content.encode("utf-8")
    else:
        data = json.dumps(content, sort_keys=True, default=str, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _gate_file(skill: str) -> Path:
    return state_dir() / "gates" / f"{_skill_key(skill)}.hash"


def check_gate(skill, content, force: bool = False) -> bool:
    """SR-2: True means proceed (inputs changed, first run, or forced). Read-only."""
    if force:
        return True
    try:
        last = _gate_file(skill).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return True
    return last != content_hash(content)


def commit_gate(skill, content) -> str:
    """SR-2: record `content` as successfully processed. Call only after the work succeeded."""
    digest = content_hash(content)
    path = _gate_file(skill)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(digest + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return digest
