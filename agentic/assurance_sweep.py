"""
agentic/assurance_sweep.py -- the four orderings of the adversarial doc refresh
(agentic.doc_refresh_audit) and the adversarial pen test
(agentic.adversarial_review) as one gated, resumable sweep with a hand-off
rule, checkpoints, rollout-gated re-validation and a mandatory supervisory
pass at the end.

Why this exists
---------------
The two procedures feed each other: the pen test finds what the docs got
wrong, the doc refresh finds what the pen test should look at, and after a
rollout the only honest move is to re-validate against the running system,
not the change log. Which order is right depends on what just happened (a
release: docs first; an incident: pen test first; a remediation: the
revalidated orderings). The orderings are constants here so a run is
reproducible and the report says which one it was.

Rules every sequence obeys
--------------------------
  hand-off     a stage receives ONLY the previous stage's verified output
               (items whose labels are in SweepConfig.accepted_labels), never
               the raw result and never anything from two stages back.
  checkpoint   the sweep stops after every stage unless
               auto_approve_checkpoints=True; resume with the returned state
               and approve_checkpoint=True.
  rollout gate a re-validation stage (pentest_revalidate, docs_revalidate)
               refuses to run unless rollout_confirmed=True: it exists to
               check what is running after a rollout, so it waits for that
               signal.
  attack docs  the attack_docs stage refutes every standing statement from
               the doc stage under the pen-test boundaries (request budget,
               no retries, no fuzzing, no writes).
  supervisory  mandatory, last, exactly once; it is fed only the previous
               stage's verified output.

Sequences
---------
  SEQUENCE_PENTEST_FIRST              pentest -> docs -> supervisory
  SEQUENCE_DOCS_FIRST                 docs -> pentest -> attack_docs -> supervisory
  SEQUENCE_DOCS_FIRST_REVALIDATED     docs -> pentest -> docs -> pentest_revalidate -> supervisory
  SEQUENCE_PENTEST_FIRST_REVALIDATED  pentest -> docs -> pentest_revalidate -> docs -> supervisory
Every sequence starts with preflight (record the revision and the time).

The stage runners are injected: SweepConfig.runners maps a stage kind to a
callable(handoff, context) -> dict. The sweep sequences, gates, records and
reports; it does not know how a stage does its work, so it is testable with
fakes and usable with agents, scripts or humans as the runners. Every stage
goes to a 0600 JSONL ledger (assurance-findings.jsonl) and to the package
audit log. assurance_sweep_report scores readiness with
agentic.go_nogo.readiness_score: GO / MARGINAL / NO-GO.

Generalized from an adversarial review method used on a production deployment
(2026-10).
"""

from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from agentic._storage import jsonl_append, jsonl_ledger_path
from agentic.go_nogo import readiness_score

STAGE_PREFLIGHT = "preflight"
STAGE_DOCS = "docs"
STAGE_PENTEST = "pentest"
STAGE_ATTACK_DOCS = "attack_docs"
STAGE_PENTEST_REVALIDATE = "pentest_revalidate"
STAGE_DOCS_REVALIDATE = "docs_revalidate"
STAGE_SUPERVISORY = "supervisory"
STAGE_KINDS = (STAGE_PREFLIGHT, STAGE_DOCS, STAGE_PENTEST, STAGE_ATTACK_DOCS, STAGE_PENTEST_REVALIDATE, STAGE_DOCS_REVALIDATE, STAGE_SUPERVISORY)
REVALIDATION_STAGES = frozenset({STAGE_PENTEST_REVALIDATE, STAGE_DOCS_REVALIDATE})

SEQUENCE_PENTEST_FIRST = (STAGE_PREFLIGHT, STAGE_PENTEST, STAGE_DOCS, STAGE_SUPERVISORY)
SEQUENCE_DOCS_FIRST = (STAGE_PREFLIGHT, STAGE_DOCS, STAGE_PENTEST, STAGE_ATTACK_DOCS, STAGE_SUPERVISORY)
SEQUENCE_DOCS_FIRST_REVALIDATED = (STAGE_PREFLIGHT, STAGE_DOCS, STAGE_PENTEST, STAGE_DOCS, STAGE_PENTEST_REVALIDATE, STAGE_SUPERVISORY)
SEQUENCE_PENTEST_FIRST_REVALIDATED = (STAGE_PREFLIGHT, STAGE_PENTEST, STAGE_DOCS, STAGE_PENTEST_REVALIDATE, STAGE_DOCS, STAGE_SUPERVISORY)
SEQUENCES: dict[str, tuple[str, ...]] = {
    "pentest_first": SEQUENCE_PENTEST_FIRST,
    "docs_first": SEQUENCE_DOCS_FIRST,
    "docs_first_revalidated": SEQUENCE_DOCS_FIRST_REVALIDATED,
    "pentest_first_revalidated": SEQUENCE_PENTEST_FIRST_REVALIDATED,
}

ACCEPTED_LABELS = frozenset({
    # doc claims
    "HOLDS", "CORRECTED",
    # review findings / re-validation
    "CONFIRMED", "EVIDENCED-FROM-CONFIGURATION", "REOPENED", "NEW-FINDING", "STILL-OPEN", "STILL-RESOLVED",
    # supervisory
    "CONFIRMED-BY-INDEPENDENT-RECHECK", "RESOLVED-SINCE-REPORT",
})
_LABEL_FIELDS = ("label", "confirmation", "supervisory")
_ITEM_KEYS = ("claims", "findings", "items")


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


@dataclass
class SweepConfig:
    """A sequence, its runners and its gates. See example_sweep_config()."""

    sequence: tuple[str, ...] = SEQUENCE_PENTEST_FIRST
    name: str = "pentest_first"
    runners: dict[str, Callable[[dict, dict], dict]] = field(default_factory=dict)   # stage kind -> runner(handoff, context)
    auto_approve_checkpoints: bool = False
    rollout_confirmed: bool = False
    accepted_labels: frozenset = ACCEPTED_LABELS
    context: dict = field(default_factory=dict)       # passed to every runner (roots, doc globs, boundaries, ...)
    boundaries: dict = field(default_factory=lambda: {"max_requests_per_endpoint": 2, "retries": 0, "fuzzing": False, "writes": "none"})
    report_thresholds: dict = field(default_factory=lambda: {"max_critical": 0, "max_high": 2, "min_claims_settled_ratio": 0.8, "max_needs_human_review": 5})
    ledger: str = ""                                   # JSONL path; default <state dir>/assurance-findings.jsonl


def example_sweep_config() -> SweepConfig:
    """A filled-in generic instance: docs-first ordering, checkpoints on, rollout
    not confirmed, no runners (the plan is still computable)."""
    return SweepConfig(sequence=SEQUENCE_DOCS_FIRST, name="docs_first")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _audit(event: str, detail: dict) -> None:
    try:
        from agentic.guardrails import _audit as _ga
        _ga(event, detail)
    except (SystemExit, Exception):
        pass


def _ledger(cfg: SweepConfig | None) -> Path:
    return jsonl_ledger_path("assurance-findings.jsonl", cfg.ledger if cfg else "")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:12]


def _labeled_items(result: dict) -> list[dict]:
    items: list[dict] = []
    for key in _ITEM_KEYS:
        v = result.get(key)
        if isinstance(v, list):
            items.extend(x for x in v if isinstance(x, dict))
    for sub in ("verify", "scan", "confirmation", "supervisory", "revalidation"):
        v = result.get(sub)
        if isinstance(v, dict):
            items.extend(_labeled_items(v))
    return items


def _item_labels(item: dict) -> list[str]:
    return [str(item[f]) for f in _LABEL_FIELDS if item.get(f)]


def verified_output(kind: str, index: int, result: dict, accepted: frozenset = ACCEPTED_LABELS) -> dict:
    """The hand-off: only items whose labels are all accepted, plus the preflight
    record. Nothing else from the stage result travels forward."""
    items = []
    for it in _labeled_items(result or {}):
        labels = _item_labels(it)
        if labels and all(l in accepted for l in labels):
            items.append({k: it.get(k) for k in ("id", "text", "rule", "path", "line", "label", "confirmation", "supervisory",
                                                     "effective_severity", "severity", "lens", "corrections", "secret_type", "shape") if k in it})
    return {"from_stage": kind, "index": index, "items": items, "count": len(items),
            "preflight": (result or {}).get("preflight"), "result_digest": _digest(result or {})}


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------


def assurance_sweep_plan(cfg: SweepConfig) -> dict:
    """The stages in order, what each receives, which gate stops before it, and
    whether a runner is present. Errors: unknown stage kinds, no supervisory stage,
    supervisory not last or not exactly once, no preflight first."""
    seq = tuple(cfg.sequence or ())
    errors = []
    if not seq:
        errors.append("empty sequence")
    unknown = [k for k in seq if k not in STAGE_KINDS]
    if unknown:
        errors.append(f"unknown stage kinds: {unknown}")
    if seq and seq[0] != STAGE_PREFLIGHT:
        errors.append("sequence must start with preflight")
    if seq.count(STAGE_SUPERVISORY) != 1 or (seq and seq[-1] != STAGE_SUPERVISORY):
        errors.append("exactly one supervisory stage is required and it must be last")
    stages = []
    for i, kind in enumerate(seq):
        stages.append({
            "index": i, "kind": kind,
            "receives": "nothing (first stage)" if i == 0 else f"verified output of stage {i - 1} ({seq[i - 1]}) only",
            "requires_rollout_confirmed": kind in REVALIDATION_STAGES,
            "boundaries": cfg.boundaries if kind in (STAGE_PENTEST, STAGE_PENTEST_REVALIDATE, STAGE_ATTACK_DOCS) else None,
            "checkpoint_after": i < len(seq) - 1 and not cfg.auto_approve_checkpoints,
            "runner_present": kind in cfg.runners,
            "mandatory": kind in (STAGE_PREFLIGHT, STAGE_SUPERVISORY),
        })
    return {"name": cfg.name, "sequence": list(seq), "stages": stages, "errors": errors, "valid": not errors,
            "rollout_confirmed": cfg.rollout_confirmed, "auto_approve_checkpoints": cfg.auto_approve_checkpoints,
            "known_sequences": {k: list(v) for k, v in SEQUENCES.items()}}


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------


def _new_state(cfg: SweepConfig) -> dict:
    return {"name": cfg.name, "sequence": list(cfg.sequence), "started_at": _now_iso(), "completed": [], "results": [],
            "next_index": 0, "paused_at": None, "done": False, "rollout_gate_respected": True}


def assurance_sweep_run(cfg: SweepConfig, state: dict | None = None, approve_checkpoint: bool = False) -> dict:
    """Run the sequence with the injected runners. Stops at every checkpoint unless
    cfg.auto_approve_checkpoints (resume by passing the returned state with
    approve_checkpoint=True). A re-validation stage returns {blocked, reason, plan}
    unless cfg.rollout_confirmed. Each stage gets the previous stage's verified
    output only. Every stage is written to the ledger (0600) and the audit log."""
    plan = assurance_sweep_plan(cfg)
    if not plan["valid"]:
        return {"error": "; ".join(plan["errors"]), "plan": plan}
    state = state or _new_state(cfg)
    if state.get("done"):
        return {"done": True, "state": state, "report": assurance_sweep_report(state, cfg)}
    if state.get("paused_at") is not None and not (approve_checkpoint or cfg.auto_approve_checkpoints):
        return {"paused": True, "checkpoint": state["paused_at"], "next": cfg.sequence[state["next_index"]],
                "reason": "checkpoint not approved; pass approve_checkpoint=True to continue", "state": state}
    state["paused_at"] = None
    seq = tuple(cfg.sequence)
    while state["next_index"] < len(seq):
        i = state["next_index"]
        kind = seq[i]
        if kind in REVALIDATION_STAGES and not cfg.rollout_confirmed:
            _audit("ASSURANCE_ROLLOUT_GATE", {"sweep": cfg.name, "index": i, "kind": kind})
            return {"blocked": True, "reason": f"stage {i} ({kind}) re-validates against the running system; it needs rollout_confirmed=True",
                    "plan": plan, "state": state}
        runner = cfg.runners.get(kind)
        if runner is None:
            return {"error": f"no runner for stage {i} ({kind})", "plan": plan, "state": state}
        prev = state["completed"][-1]["verified"] if state["completed"] else None
        handoff = {"stage": kind, "index": i, "previous": prev, "boundaries": cfg.boundaries,
                   "rollout_confirmed": cfg.rollout_confirmed, "sweep": cfg.name}
        try:
            result = runner(handoff, cfg.context)
        except Exception as exc:
            return {"error": f"stage {i} ({kind}) raised {exc.__class__.__name__}: {exc}", "state": state}
        if not isinstance(result, dict):
            return {"error": f"stage {i} ({kind}) did not return a dict", "state": state}
        if result.get("error"):
            return {"error": f"stage {i} ({kind}): {result['error']}", "state": state}
        if result.get("blocked"):
            return {"blocked": True, "reason": f"stage {i} ({kind}): {result.get('reason')}", "plan": result.get("plan"), "state": state}
        verified = verified_output(kind, i, result, cfg.accepted_labels)
        entry = {"index": i, "kind": kind, "finished_at": _now_iso(), "verified": verified,
                 "rollout_confirmed": cfg.rollout_confirmed if kind in REVALIDATION_STAGES else None}
        state["completed"].append(entry)
        state["results"].append({"index": i, "kind": kind, "result": result})
        state["next_index"] = i + 1
        jsonl_append(_ledger(cfg), {"event": "stage", "sweep": cfg.name, "index": i, "kind": kind,
                                    "verified_count": verified["count"], "result_digest": verified["result_digest"]})
        _audit("ASSURANCE_STAGE", {"sweep": cfg.name, "index": i, "kind": kind, "verified_count": verified["count"]})
        if state["next_index"] < len(seq) and not cfg.auto_approve_checkpoints:
            state["paused_at"] = {"after_index": i, "after_kind": kind}
            return {"paused": True, "checkpoint": state["paused_at"], "next": seq[state["next_index"]],
                    "handoff_preview": {"items": verified["count"], "from_stage": kind}, "state": state}
    state["done"] = True
    state["finished_at"] = _now_iso()
    report = assurance_sweep_report(state, cfg)
    return {"done": True, "state": state, "report": report}


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def _collect(state: dict) -> dict:
    sev = {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0}
    claims = {"HOLDS": 0, "CORRECTED": 0, "UNVERIFIED": 0, "NEEDS-OPERATOR-DECISION": 0}
    nhr = 0
    seen = set()
    # One count per item id across the whole sweep: the first stage that labeled
    # an item owns its label; a later stage re-labeling the same id is not a new item.
    for r in state.get("results", []):
        for it in _labeled_items(r["result"]):
            key = it.get("id") or (r["index"], it.get("text"), it.get("path"), it.get("line"))
            if key in seen:
                continue
            seen.add(key)
            s = it.get("effective_severity") or it.get("severity")
            if s in sev and it.get("rule"):
                sev[s] += 1
            lab = it.get("label")
            if lab in claims:
                claims[lab] += 1
            if "NEEDS-HUMAN-REVIEW" in _item_labels(it):
                nhr += 1
    return {"severity": sev, "claims": claims, "needs_human_review": nhr}


def assurance_sweep_report(state: dict, cfg: SweepConfig | None = None) -> dict:
    """Readiness of the sweep as GO / MARGINAL / NO-GO via readiness_score: the
    supervisory stage ran last, every stage completed, critical and high findings
    within the thresholds, the share of doc claims settled (HOLDS or CORRECTED),
    NEEDS-HUMAN-REVIEW volume, and whether every re-validation stage ran only with
    rollout_confirmed. published=False always."""
    cfg = cfg or SweepConfig(sequence=tuple(state.get("sequence", ())), name=state.get("name", ""))
    th = cfg.report_thresholds
    seq = list(state.get("sequence", []))
    completed = state.get("completed", [])
    c = _collect(state)
    total_claims = sum(c["claims"].values())
    settled = (c["claims"]["HOLDS"] + c["claims"]["CORRECTED"]) / total_claims if total_claims else 1.0
    gate_ok = all(e.get("rollout_confirmed") is not False for e in completed)
    factors = [
        {"name": "supervisory_last", "value": 1 if completed and completed[-1]["kind"] == STAGE_SUPERVISORY and state.get("done") else 0, "threshold": 1, "weight": 3.0},
        {"name": "stages_completed", "value": len(completed) / len(seq) if seq else 0, "threshold": 1.0, "weight": 2.0},
        {"name": "critical_findings", "value": c["severity"]["critical"], "threshold": th.get("max_critical", 0), "weight": 3.0, "invert": True},
        {"name": "high_findings", "value": c["severity"]["high"], "threshold": th.get("max_high", 2), "weight": 1.5, "invert": True, "marginal_band": 0.5},
        {"name": "claims_settled_ratio", "value": round(settled, 3), "threshold": th.get("min_claims_settled_ratio", 0.8), "weight": 2.0, "marginal_band": 0.15},
        {"name": "needs_human_review", "value": c["needs_human_review"], "threshold": th.get("max_needs_human_review", 5), "weight": 1.0, "invert": True, "marginal_band": 0.5},
        {"name": "rollout_gate_respected", "value": 1 if gate_ok else 0, "threshold": 1, "weight": 2.0},
    ]
    score = readiness_score(factors)
    report = {
        "sweep": state.get("name"), "sequence": seq, "done": bool(state.get("done")),
        "label": score["label"], "readiness": score,
        "stages": [{"index": e["index"], "kind": e["kind"], "verified_items": e["verified"]["count"], "finished_at": e["finished_at"]} for e in completed],
        "counts": c, "thresholds": th, "generated_at": _now_iso(), "published": False,
        "count_command": "assurance_sweep_report(state): counts",
    }
    jsonl_append(_ledger(cfg), {"event": "report", "sweep": state.get("name"), "label": score["label"], "score": score["score"], "counts": c})
    _audit("ASSURANCE_REPORT", {"sweep": state.get("name"), "label": score["label"]})
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """python -m agentic.assurance_sweep plan <pentest_first|docs_first|docs_first_revalidated|pentest_first_revalidated>"""
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2 or argv[0] != "plan" or argv[1] not in SEQUENCES:
        print(main.__doc__, file=sys.stderr)
        return 2
    print(json.dumps(assurance_sweep_plan(SweepConfig(sequence=SEQUENCES[argv[1]], name=argv[1])), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
