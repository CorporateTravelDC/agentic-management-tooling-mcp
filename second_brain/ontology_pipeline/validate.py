"""Pipeline stage 2: check front matter against the metadata schema (stdlib only, non-blocking by default).

RULES below is the hand-written twin of templates/shapes.ttl.tmpl. Each rule has a stable id (the `sh:name` of its
SHACL property shape). tests/test_ontology_pipeline.py requires that the two agree on every rule: path, counts,
kind, value list and severity. Run pyshacl on the shapes if you have it; you never need it.

Blocking (org.yaml `validation.blocking`):
  none            record every problem, keep every record, exit 0 (the default);
  all             exit 1 when any record breaks any rule with severity Violation;
  [rule ids]      exit 1 only for those rules (progressive blocking: start with the rules the backtest calls CLEAN).

CLI:
    python -m second_brain.ontology_pipeline.validate --config org.yaml [--adapter NAME] [--json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass

from .config import Vocabulary, load_config
from . import adapters as ad
from . import vocab as vc

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$")


@dataclass(frozen=True)
class Rule:
    id: str
    shape: str           # Document, Contribution, Decision, Publication, Check, Review
    key: str             # the front-matter key (or review-run column)
    path: str            # the RDF property, compact; "@:" is the organisation's prefix
    min: int = 0
    max: int | None = None
    kind: str = "any"    # literal, date, ref, concept, any
    facet: str | None = None
    has_value: str | None = None     # a notation in `facet` that one value must equal
    severity: str = "Violation"
    message: str = ""


RULES: tuple[Rule, ...] = (
    Rule("doc-title", "Document", "title", "dct:title", 1, 1, "literal", message="A document has one title."),
    Rule("doc-author", "Document", "author", "dct:creator", 1, None, "ref",
         message="A document names at least one author (a member identifier)."),
    Rule("doc-created", "Document", "created", "dct:created", 1, 1, "date",
         message="A document has one creation date or time."),
    Rule("doc-modified", "Document", "modified", "dct:modified", 0, 1, "date",
         message="A document has at most one modification date or time."),
    Rule("doc-genre", "Document", "genre", "dct:type", 1, 1, "concept", "genre",
         message="A document has one genre from the genre scheme."),
    Rule("doc-lifecycle", "Document", "lifecycle", "adms:status", 1, 1, "concept", "lifecycle",
         message="A document has one lifecycle state from the lifecycle scheme."),
    Rule("doc-provenance", "Document", "provenance", "@:authorKind", 0, 1, "concept", "provenance",
         message="A document has at most one provenance value from the provenance scheme."),
    Rule("doc-sensitivity", "Document", "sensitivity", "dct:accessRights", 0, 1, "concept", "sensitivity",
         message="A document has at most one sensitivity from the sensitivity scheme."),
    Rule("doc-domain", "Document", "domain", "dct:subject", 0, None, "concept", "domain", severity="Warning",
         message="A domain value that is not in the vocabulary is a governance finding, not an error."),
    Rule("doc-entity", "Document", "entity", "dct:relation", 0, None, "concept", "entity", severity="Warning",
         message="An entity that is not in the lexicon is a governance finding, not an error."),
    Rule("doc-supersedes", "Document", "supersedes", "@:supersedes", 0, None, "ref",
         message="supersedes names other documents."),
    Rule("doc-derived-from", "Document", "derived_from", "prov:wasDerivedFrom", 0, None, "ref",
         message="derived_from names other documents."),
    Rule("doc-language", "Document", "language", "dct:language", 0, 1, "literal",
         message="A document has at most one language tag."),
    Rule("contribution-author", "Contribution", "author", "prov:wasAttributedTo", 1, 1, "ref",
         message="A contribution is attributed to exactly one member."),
    Rule("contribution-review", "Contribution", "review", "@:partOfReview", 0, 1, "ref",
         message="A contribution belongs to at most one review."),
    Rule("decision-decided-by", "Decision", "decided_by", "@:decidedBy", 1, None, "ref",
         message="A decision names who decided."),
    Rule("publication-issued", "Publication", "published", "dct:issued", 1, 1, "date",
         message="A publication has one release date."),
    Rule("publication-public", "Publication", "sensitivity", "dct:accessRights", 1, None, "concept", "sensitivity",
         has_value="public", message="A publication is public."),
    Rule("review-title", "Review", "title", "dct:title", 1, 1, "literal", message="A review has one title."),
    Rule("review-convener", "Review", "convened_by", "prov:wasAssociatedWith", 1, None, "ref",
         message="A review names who convened it."),
    Rule("check-finding", "Check", "finding", "@:checkOf", 1, 1, "ref", message="A check re-checks one finding."),
    Rule("check-mark", "Check", "mark", "@:checkStatus", 1, 1, "concept", "review-mark",
         message="A check gives one mark from the review-mark scheme."),
    Rule("check-date", "Check", "checked_on", "dct:date", 1, 1, "date", message="A check has one date."),
    Rule("check-by", "Check", "checked_by", "prov:wasAssociatedWith", 1, None, "ref",
         message="A check names who checked."),
)

SHAPES_OF_KIND = {
    "document": ("Document",), "contribution": ("Document", "Contribution"),
    "decision": ("Document", "Decision"), "publication": ("Document", "Publication"),
    "check": ("Check",), "review": ("Review",),
}


def active_rules(facets) -> list[Rule]:
    """The rules for the facets that the organisation uses (a rule on a missing facet is dropped)."""
    return [r for r in RULES if r.facet is None or r.facet in facets]


def rule_ids(facets=None) -> list[str]:
    return [r.id for r in (active_rules(facets) if facets is not None else RULES)]


def _values(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    s = str(v).strip()
    return [s] if s else []


def value_class(rule: Rule, raw, vocabulary: Vocabulary | None) -> str | None:
    """The class of the problem for one rule on one record, or None when it passes. Never the value itself."""
    vals = _values(raw)
    if len(vals) < rule.min:
        return "missing" if raw in (None, "", []) else "empty"
    if rule.max is not None and len(vals) > rule.max:
        return "too-many"
    for v in vals:
        if rule.kind == "date" and not _DATE_RE.match(v):
            return "not-a-date"
        if rule.kind == "concept" and vocabulary is not None:
            if vocabulary.resolve(rule.facet, v) is None:
                return "unknown-concept"
    if rule.has_value and vocabulary is not None:
        want = vocabulary.resolve(rule.facet, rule.has_value)
        if want not in {vocabulary.resolve(rule.facet, v) for v in vals}:
            return "wrong-value"
    return None


def validate_fields(fields: dict, kind: str, vocabulary: Vocabulary | None, rules=None) -> list[dict]:
    """Issues for one record: [{rule, key, severity, value_class, message}]. Empty list = it passes."""
    shapes = SHAPES_OF_KIND.get(kind, ("Document",))
    out = []
    for r in (rules if rules is not None else RULES):
        if r.shape not in shapes:
            continue
        vc_ = value_class(r, fields.get(r.key), vocabulary)
        if vc_:
            out.append({"rule": r.id, "key": r.key, "severity": r.severity, "value_class": vc_,
                        "message": r.message})
    return out


def is_blocking(rule_id: str, severity: str, blocking) -> bool:
    if blocking == "all":
        return severity == "Violation"
    if isinstance(blocking, list):
        return rule_id in blocking
    return False


def validate_records(records, vocabulary: Vocabulary, facets, blocking="none") -> dict:
    """A report over many records: per-record issues, per-rule counts and the blocking verdict."""
    rules = active_rules(facets)
    per_record, counts, blocked = [], Counter(), Counter()
    for rec in records:
        issues = validate_fields(rec.fields, rec.kind, vocabulary, rules)
        for i in issues:
            counts[i["rule"]] += 1
            if is_blocking(i["rule"], i["severity"], blocking):
                blocked[i["rule"]] += 1
        if issues:
            per_record.append({"record": rec.location, "kind": rec.kind, "issues": issues})
    return {"records": len(records), "records_with_issues": len(per_record),
            "rule_failures": dict(sorted(counts.items())), "blocking": blocking,
            "blocked_rules": dict(sorted(blocked.items())), "ok": not blocked, "details": per_record}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check front matter against the metadata schema.")
    ap.add_argument("--config", required=True, help="org.yaml")
    ap.add_argument("--adapter", action="append", help="only this adapter (repeatable); default: all enabled")
    ap.add_argument("--json", action="store_true", help="print the full report as JSON")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    vocabulary = Vocabulary(vc.compile_vocabulary(cfg), cfg.base)
    records = ad.load_records(cfg, only=a.adapter)
    rep = validate_records(records, vocabulary, cfg.facets, cfg.blocking)
    if a.json:
        print(json.dumps(rep, indent=1, sort_keys=True))
    else:
        print(f"records: {rep['records']}  with issues: {rep['records_with_issues']}  blocking: {rep['blocking']}")
        for rid, n in rep["rule_failures"].items():
            flag = "  BLOCKS" if rid in rep["blocked_rules"] else ""
            print(f"  {rid:24} {n:6}{flag}")
        print("result: " + ("ok" if rep["ok"] else "BLOCKED (the rules marked BLOCKS failed)"))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
