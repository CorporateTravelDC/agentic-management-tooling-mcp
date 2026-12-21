"""Shadow report: count live violations per rule each day, and say which rules are ready to block.

    python -m second_brain.ontology_pipeline.shadow record --config org.yaml --day YYYY-MM-DD [--scope new|all]
    python -m second_brain.ontology_pipeline.shadow ready  --config org.yaml [--days N] [--allow-empty]

`record` validates the records of one day and appends one row per rule to the ledger
(`<storage.shadow>/ledger.csv`, default `shadow/ledger.csv`): day, rule, checked, violations. Scope `new` (the
default) checks the records dated that day (`created`, else a date in the path), so old notes that predate the
schema do not count against a rule. Scope `all` checks every record. A day that is already in the ledger is not
written again: the ledger is append-only and a rerun changes nothing.

`ready` reads the ledger. A rule is READY when each of the last N calendar days (N = `validation.ready_days`,
default 3), ending on the newest day in the ledger, has a row with violations 0 and checked 1 or more. A day with
nothing to check is not evidence, so it breaks the run of clean days unless --allow-empty is given. It prints the
READY list and the exact `validation.blocking` setting: the rules that already block plus the READY ones.

Run `record` once a day from a timer (see second_brain/schedule/ for the pattern). The day is always given, so the
same input gives the same row.
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path

from . import adapters as ad
from . import vocab as vc
from .backtest import record_date
from .config import Vocabulary, load_config
from .validate import SHAPES_OF_KIND, active_rules, value_class

FIELDS = ["day", "rule", "checked", "violations"]


def ledger_path(cfg) -> Path:
    return cfg.storage_path("shadow", "shadow/") / "ledger.csv"


def read_ledger(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return [{"day": r["day"], "rule": r["rule"], "checked": int(r["checked"]),
                 "violations": int(r["violations"])} for r in csv.DictReader(f)]


def day_counts(records, vocabulary, facets, day: str, scope: str = "new") -> dict[str, dict]:
    rules = active_rules(facets)
    counts = {r.id: {"checked": 0, "violations": 0} for r in rules}
    for rec in records:
        if scope == "new" and record_date(rec) != day:
            continue
        kinds = SHAPES_OF_KIND.get(rec.kind, ("Document",))
        for r in rules:
            if r.shape not in kinds:
                continue
            counts[r.id]["checked"] += 1
            if r.severity == "Violation" and value_class(r, rec.fields.get(r.key), vocabulary) is not None:
                counts[r.id]["violations"] += 1
    return counts


def record_day(cfg, records, day: str, scope: str = "new", path: Path | None = None) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("day must be YYYY-MM-DD")
    path = path or ledger_path(cfg)
    if any(r["day"] == day for r in read_ledger(path)):
        return "already recorded"
    vocabulary = Vocabulary(vc.compile_vocabulary(cfg), cfg.base)
    counts = day_counts(records, vocabulary, cfg.facets, day, scope)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    with os.fdopen(fd, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        for rid, c in counts.items():
            w.writerow({"day": day, "rule": rid, "checked": c["checked"], "violations": c["violations"]})
    return "recorded"


def readiness(rows: list[dict], days: int = 3, allow_empty: bool = False) -> dict:
    """{rule: {"ready": bool, "clean_days": n}} over the last `days` calendar days of the ledger."""
    if not rows:
        return {}
    last = max(date.fromisoformat(r["day"]) for r in rows)
    window = [(last - timedelta(days=i)).isoformat() for i in range(days)]
    by = {(r["day"], r["rule"]): r for r in rows}
    out = {}
    for rule in sorted({r["rule"] for r in rows}):
        clean = 0
        for d in window:
            r = by.get((d, rule))
            ok = r is not None and r["violations"] == 0 and (r["checked"] > 0 or allow_empty)
            if not ok:
                break
            clean += 1
        out[rule] = {"ready": clean >= days, "clean_days": clean}
    return out


def blocking_setting(current, ready: list[str]) -> str:
    if current == "all":
        return "validation:\n  blocking: all"
    have = list(current) if isinstance(current, list) else []
    merged = have + [r for r in ready if r not in have]
    return "validation:\n  blocking: [" + ", ".join(merged) + "]"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Shadow report: daily violations per rule, and readiness to block.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record")
    r.add_argument("--config", required=True)
    r.add_argument("--day", required=True, help="YYYY-MM-DD (UTC)")
    r.add_argument("--scope", choices=("new", "all"), default="new")
    r.add_argument("--adapter", action="append")
    q = sub.add_parser("ready")
    q.add_argument("--config", required=True)
    q.add_argument("--days", type=int)
    q.add_argument("--allow-empty", action="store_true")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    if a.cmd == "record":
        status = record_day(cfg, ad.load_records(cfg, only=a.adapter), a.day, a.scope)
        print(f"shadow: {a.day} {status} -> {ledger_path(cfg)}")
        return 0
    days = a.days or cfg.ready_days
    res = readiness(read_ledger(ledger_path(cfg)), days, a.allow_empty)
    ready = [k for k, v in res.items() if v["ready"]]
    for rule, v in res.items():
        print(f"  {rule:24} {'READY' if v['ready'] else 'not yet':8} clean days {v['clean_days']}/{days}")
    print("READY: " + (", ".join(ready) or "(none)"))
    print(blocking_setting(cfg.blocking, ready))
    return 0


if __name__ == "__main__":
    sys.exit(main())
