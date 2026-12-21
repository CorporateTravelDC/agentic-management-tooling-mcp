"""Backtest before blocking: run the validator over every existing record, read-only, and give each rule a verdict.

    python -m second_brain.ontology_pipeline.backtest --config org.yaml --out DIR [--adapter NAME] [--schema-since D]

Writes `<out>/backtest.json` and `<out>/backtest.md` (the folder must be outside every source) and prints the
summary. It reports, for every rule: records checked, passed and failed; the failures grouped by author, by folder
and by month; the top failure signatures; and one verdict.

A failure signature is `rule | field | value class`. The value class is one of missing, empty, too-many,
not-a-date, unknown-concept, wrong-value. The report never holds a field value.

The verdict classifier (deterministic, no model):

  1. CLEAN  the rule has no failures. It can block at once.
  2. Find the cutoff month: `validation.schema_since` (or --schema-since) when set; else the first month in which
     at least one record passes the rule (the month that the new format arrived).
  3. A failure is "legacy" when its record is dated before the cutoff month. A failure with no date, or dated in or
     after the cutoff month, is "current". (A record's date is `created`, else a date in its path or location.)
  4. NOISY  every failure is legacy, or the current failures are at most 5 % of all failures (NOISY_TOLERANCE).
           The rule is sound; old notes predate it. Shadow it on new records, then block.
  5. REAL   anything else: records that should follow the rule still break it. Fix the writers first.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from . import adapters as ad
from . import vocab as vc
from .config import Vocabulary, load_config
from .validate import SHAPES_OF_KIND, active_rules, value_class

NOISY_TOLERANCE = 0.05
TOP_SIGNATURES = 10
_DATE_IN_TEXT = re.compile(r"(\d{4})-?(\d{2})-?(\d{2})")


def record_date(rec) -> str | None:
    """YYYY-MM-DD for a record: `created` (or `checked_on` for a check), else a date in its location."""
    for key in ("created", "checked_on"):
        v = rec.fields.get(key)
        if isinstance(v, list):
            v = v[0] if v else None
        if v and re.match(r"^\d{4}-\d{2}-\d{2}", str(v)):
            return str(v)[:10]
    m = _DATE_IN_TEXT.search(rec.location or "")
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return None


def _author(rec) -> str:
    v = rec.fields.get("author") or rec.fields.get("checked_by") or rec.fields.get("convened_by")
    if isinstance(v, list):
        v = v[0] if v else None
    return str(v) if v else "(none)"


def _folder(rec) -> str:
    loc = rec.location or ""
    head = loc.split("/", 1)[0] if "/" in loc else "(top)"
    return f"{rec.adapter}:{head}"


def classify(passes_by_month: Counter, failures: list[tuple[str | None]], schema_since: str | None) -> dict:
    """Verdict for one rule. failures = [record date or None] for each failure."""
    if not failures:
        return {"verdict": "CLEAN", "cutoff": None, "legacy": 0, "current": 0}
    if schema_since:
        cutoff = schema_since[:7]
    else:
        months = sorted(m for m in passes_by_month if m != "unknown")
        cutoff = months[0] if months else None
    legacy = sum(1 for d in failures if d and cutoff and d[:7] < cutoff)
    current = len(failures) - legacy
    noisy = legacy > 0 and current <= NOISY_TOLERANCE * len(failures)
    return {"verdict": "NOISY" if noisy else "REAL", "cutoff": cutoff, "legacy": legacy, "current": current}


def backtest(records, vocabulary: Vocabulary, facets, schema_since: str | None = None) -> dict:
    rules = active_rules(facets)
    stats = {r.id: {"shape": r.shape, "key": r.key, "severity": r.severity, "checked": 0, "passed": 0,
                    "failed": 0} for r in rules}
    by_author, by_folder, by_month = (defaultdict(Counter) for _ in range(3))
    signatures = Counter()
    passes_by_month: dict[str, Counter] = defaultdict(Counter)
    fail_dates: dict[str, list] = defaultdict(list)
    shapes = Counter()
    for rec in records:
        kinds = SHAPES_OF_KIND.get(rec.kind, ("Document",))
        d = record_date(rec)
        month = d[:7] if d else "unknown"
        for r in rules:
            if r.shape not in kinds:
                continue
            st = stats[r.id]
            st["checked"] += 1
            problem = value_class(r, rec.fields.get(r.key), vocabulary)
            shapes[(r.shape, "checked")] += 1
            if problem is None:
                st["passed"] += 1
                passes_by_month[r.id][month] += 1
                continue
            st["failed"] += 1
            shapes[(r.shape, "failed")] += 1
            signatures[f"{r.id} | {r.key} | {problem}"] += 1
            by_author[r.id][_author(rec)] += 1
            by_folder[r.id][_folder(rec)] += 1
            by_month[r.id][month] += 1
            fail_dates[r.id].append(d)
    verdicts = {}
    for rid, st in stats.items():
        v = classify(passes_by_month[rid], fail_dates[rid], schema_since)
        st.update(v)
        st["by_author"] = dict(by_author[rid].most_common())
        st["by_folder"] = dict(by_folder[rid].most_common())
        st["by_month"] = dict(sorted(by_month[rid].items()))
        verdicts[rid] = v["verdict"]
    clean = [rid for rid, v in verdicts.items() if v == "CLEAN" and stats[rid]["checked"] > 0]
    return {
        "records": len(records),
        "schema_since": schema_since,
        "shapes": {s: {"checked": shapes[(s, "checked")], "failed": shapes[(s, "failed")]}
                   for s in sorted({k[0] for k in shapes})},
        "rules": stats,
        "top_signatures": [{"signature": s, "count": n} for s, n in signatures.most_common(TOP_SIGNATURES)],
        "verdicts": verdicts,
        "suggested_blocking": clean,
    }


def render_markdown(rep: dict, org_name: str) -> str:
    lines = [f"# Backtest: {org_name}", "",
             f"Records: {rep['records']}. Schema since: {rep['schema_since'] or 'not set (first passing month)'}.",
             "Read-only run. No field value appears in this report.", "",
             "| Rule | Shape | Checked | Passed | Failed | Legacy | Current | Verdict |",
             "|---|---|---|---|---|---|---|---|"]
    for rid, st in rep["rules"].items():
        if st["checked"] == 0:
            continue
        lines.append(f"| `{rid}` | {st['shape']} | {st['checked']} | {st['passed']} | {st['failed']} | "
                     f"{st['legacy']} | {st['current']} | {st['verdict']} |")
    lines += ["", "## Top failure signatures", "", "| Signature (rule, field, value class) | Count |", "|---|---|"]
    lines += [f"| {s['signature']} | {s['count']} |" for s in rep["top_signatures"]] or ["| (none) | 0 |"]
    lines += ["", "## Failures by author, folder and month", ""]
    for rid, st in rep["rules"].items():
        if st["failed"]:
            lines.append(f"- `{rid}`: authors {st['by_author']}; folders {st['by_folder']}; months {st['by_month']}")
    lines += ["", "## Setting to block the CLEAN rules now", "", "```yaml", "validation:",
              f"  blocking: [{', '.join(rep['suggested_blocking'])}]", "```", ""]
    return "\n".join(lines)


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Backtest the schema over every existing record (read-only).")
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", required=True, help="report folder, outside every source")
    ap.add_argument("--adapter", action="append")
    ap.add_argument("--schema-since", help="YYYY-MM-DD; overrides validation.schema_since")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    out = Path(a.out)
    for name, opts in ad.enabled(cfg, a.adapter):
        src = cfg.resolve(opts.get("path"))
        if src is not None and src.is_dir() and _inside(out, src):
            print(f"backtest: the output folder is inside the source of adapter {name}", file=sys.stderr)
            return 2
    vocabulary = Vocabulary(vc.compile_vocabulary(cfg), cfg.base)
    rep = backtest(ad.load_records(cfg, only=a.adapter), vocabulary, cfg.facets, a.schema_since or cfg.schema_since)
    out.mkdir(parents=True, exist_ok=True)
    (out / "backtest.json").write_text(json.dumps(rep, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    (out / "backtest.md").write_text(render_markdown(rep, cfg.name), encoding="utf-8")
    print(f"backtest: {rep['records']} records -> {out / 'backtest.md'}")
    for rid, v in rep["verdicts"].items():
        st = rep["rules"][rid]
        if st["checked"]:
            print(f"  {rid:24} {v:6} failed {st['failed']:5} of {st['checked']}")
    print(f"  block now: blocking: [{', '.join(rep['suggested_blocking'])}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
