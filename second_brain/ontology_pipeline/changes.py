"""What changed between two runs of one review: a query over the knowledge graph, in pure Python.

    python -m second_brain.ontology_pipeline.changes --graph kg/graph.ttl --review R --from RUN_A --to RUN_B [--json]

It reads graph.ttl only. For each finding of the review it compares the mark in run A with the mark in run B:

| Result | Meaning |
|---|---|
| changed | the finding has a mark in both runs, and the marks differ (for example still true -> changed) |
| unchanged | the same mark in both runs |
| added | the finding has a check in run B only |
| dropped | the finding has a check in run A only |

A change of mark is not a refutation: "changed" means the facts moved after the finding was written. A copy of a
finding counts once (reviews.py keeps the first row). The query keys on the finding id, never on text or time.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from . import turtle_lite as tl
from .config import DCT, PROV, TYPE


def _mark_name(iri: str | None) -> str:
    if not iri:
        return "none"
    local = iri.rsplit("/", 1)[-1].rsplit("#", 1)[-1]
    return local[len("review-mark-"):] if local.startswith("review-mark-") else local


def runs_of(triples, base: str, review: str) -> dict[str, dict[str, str]]:
    """{run id: {finding id: mark}} for one review (by its identifier), from the graph triples."""
    by: dict = {}
    for s, p, o in triples:
        by.setdefault(s, {}).setdefault(p, []).append(o)

    def one(s, p):
        v = by.get(s, {}).get(p)
        return v[0] if v else None

    review_nodes = {s for s, p, o in triples if p == TYPE and o == base + "Review"
                    and isinstance(one(s, DCT + "identifier"), tl.Literal) and one(s, DCT + "identifier").value == review}
    run_nodes = {s: one(s, DCT + "identifier").value for s, p, o in triples
                 if p == base + "partOfReview" and o in review_nodes and PROV + "Activity" in by.get(s, {}).get(TYPE, [])
                 and isinstance(one(s, DCT + "identifier"), tl.Literal)}
    out: dict[str, dict[str, str]] = {r: {} for r in run_nodes.values()}
    for s, p, o in triples:
        if p == TYPE and o == base + "Check":
            run = one(s, DCT + "isPartOf")
            if run not in run_nodes:
                continue
            finding = one(s, base + "checkOf")
            fid = one(finding, DCT + "identifier")
            if not isinstance(fid, tl.Literal):
                continue
            out[run_nodes[run]].setdefault(fid.value, _mark_name(one(s, base + "checkStatus")))
    return out


def compare(runs: dict[str, dict[str, str]], run_a: str, run_b: str) -> dict:
    if run_a not in runs or run_b not in runs:
        missing = [r for r in (run_a, run_b) if r not in runs]
        raise KeyError(f"run not in the graph: {', '.join(missing)} (runs: {', '.join(sorted(runs)) or 'none'})")
    a, b = runs[run_a], runs[run_b]
    changed = [{"finding": f, "from": a[f], "to": b[f]} for f in sorted(a.keys() & b.keys()) if a[f] != b[f]]
    return {"from": run_a, "to": run_b,
            "changed": changed,
            "unchanged": sorted(f for f in a.keys() & b.keys() if a[f] == b[f]),
            "added": [{"finding": f, "mark": b[f]} for f in sorted(b.keys() - a.keys())],
            "dropped": [{"finding": f, "mark": a[f]} for f in sorted(a.keys() - b.keys())],
            "marks_from": dict(sorted(Counter(a.values()).items())),
            "marks_to": dict(sorted(Counter(b.values()).items()))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="What changed between two runs of one review.")
    ap.add_argument("--graph", required=True)
    ap.add_argument("--review", required=True)
    ap.add_argument("--from", dest="run_a", required=True)
    ap.add_argument("--to", dest="run_b", required=True)
    ap.add_argument("--base", help="the namespace base (default: the prefix of the first @prefix line)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    triples, prefixes = tl.parse(Path(a.graph).read_text(encoding="utf-8"))
    base = a.base or next(iter(prefixes.values()))
    try:
        res = compare(runs_of(triples, base, a.review), a.run_a, a.run_b)
    except KeyError as e:
        print(f"changes: {e.args[0]}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(res, indent=1))
        return 0
    print(f"review {a.review}: {a.run_a} -> {a.run_b}")
    print(f"  changed {len(res['changed'])}, unchanged {len(res['unchanged'])}, "
          f"added {len(res['added'])}, dropped {len(res['dropped'])}")
    for c in res["changed"]:
        print(f"  changed  {c['finding']}: {c['from']} -> {c['to']}")
    for c in res["added"]:
        print(f"  added    {c['finding']}: {c['mark']}")
    for c in res["dropped"]:
        print(f"  dropped  {c['finding']}: was {c['mark']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
