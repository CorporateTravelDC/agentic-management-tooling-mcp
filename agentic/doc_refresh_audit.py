"""
agentic/doc_refresh_audit.py -- adversarial documentation refresh: the live
system and the code are the only source of truth; every existing document is
an unverified claim until the live system says otherwise.

Why this exists
---------------
Documentation drifts the moment it is written. The usual refresh reads the old
doc and "updates" it, which carries every stale number forward with a new date
on top. This module inverts that: it extracts the statements a document makes
about the current state of a system, builds a truth set from the system alone
(injected fact gatherers that are never shown the docs), labels every claim
against that truth set, and produces a rewrite plan that strikes the wrong
statements through with a dated correction instead of silently replacing them.
Blind refutation rounds then attack what survived until two rounds in a row
find nothing, a supervisory pass re-derives the findings independently, and a
cross-document check catches two docs that disagree with each other. Nothing is
published: the output is a hand-off sheet.

Generalized from an adversarial review method used on a production deployment
(2026-10). The shape is the same anywhere a doc set describes a running system.

Stages
------
  preflight        doc_truthset_build records the committed revision and the
                   time, and runs the "committed is not running" hook: a
                   gatherer named `running_commit` is compared with HEAD.
  truth set        doc_truthset_build calls YOUR fact gatherers (blind: they
                   receive nothing from the docs) and flattens their output.
  claims           doc_claims_extract turns a document into statements that
                   assert current state. Struck-through text is not a claim;
                   fenced code is not a claim.
  verify           doc_claims_verify labels each claim
                   HOLDS / CORRECTED / UNVERIFIED / NEEDS-OPERATOR-DECISION.
  rewrite          doc_rewrite_plan is a read-only plan (strike-through +
                   dated correction + markers); writing needs confirmed=True.
  refute           doc_refute_round applies a blind refuter's verdicts; the
                   loop ends after two dry rounds in a row.
  supervisory      doc_supervisory_labels re-derives:
                   CONFIRMED-BY-INDEPENDENT-RECHECK / COULD-NOT-REPRODUCE /
                   NEEDS-HUMAN-REVIEW / RESOLVED-SINCE-REPORT.
  cross-doc        doc_crossdoc_contradictions finds the same subject stated
                   with different values in different documents.
  hand-off         doc_defence_sheet: counts, each with the command that
                   produced it; published=False always.

Blind agents must not read prior audit artefacts, or they inherit the previous
pass's conclusions. DocAuditConfig.exclusion_patterns is the list of file-name
fragments those agents must not open (defaults: AUDIT, REVIEW, DRIFT,
LIVE_STATE, PENTEST, FINDINGS, PARITY, CHANGES-). doc_blind_allowed() is the
check; list_files results are filtered through it, and a refutation or recheck
whose evidence comes from an excluded file is discarded.

Everything here is a pure function over text and dicts you provide. No network.
I/O is injected (read_file, list_files, run_command, fact_gatherers) so the
module is testable without a repository or a running system.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

from agentic._storage import jsonl_append, jsonl_ledger_path

CLAIM_LABELS = ("HOLDS", "CORRECTED", "UNVERIFIED", "NEEDS-OPERATOR-DECISION")
SUPERVISORY_LABELS = (
    "CONFIRMED-BY-INDEPENDENT-RECHECK", "COULD-NOT-REPRODUCE",
    "NEEDS-HUMAN-REVIEW", "RESOLVED-SINCE-REPORT",
)
DEFAULT_EXCLUSION_PATTERNS = ["AUDIT", "REVIEW", "DRIFT", "LIVE_STATE", "PENTEST", "FINDINGS", "PARITY", "CHANGES-"]

# ---------------------------------------------------------------------------
# Claim regex profiles
# ---------------------------------------------------------------------------

_COUNTED_NOUNS = (
    r"tools?|endpoints?|routes?|services?|tests?|files?|modules?|rules?|timers?|units?|"
    r"containers?|feeds?|checks?|workers?|queues?|tables?|migrations?|hosts?|nodes?|"
    r"prompts?|agents?|stages?|probes?|keys?|users?|accounts?|jobs?|cores?"
)

CLAIM_PROFILES: dict[str, dict[str, str]] = {
    # name -> {kind: regex}; a line that matches any regex is a claim of that kind.
    "generic": {
        "count":    rf"\b(?P<value>\d[\d,]*)\s+(?P<noun>{_COUNTED_NOUNS})\b",
        "port":     r"\b(?P<noun>port)s?\s+(?P<value>\d{2,5})\b|:(?P<value2>\d{4,5})\b(?!\d)",
        "version":  r"\b(?P<noun>version|python|v)\s?(?P<value>\d+(?:\.\d+)+)\b",
        "interval": r"\b(?:every|each)\s+(?P<value>\d+)\s*(?P<unit>s|sec|seconds?|m|min|minutes?|h|hours?|d|days?)\b",
        "state":    r"\b(is|are|runs?|listens?|uses?|requires?|defaults?\s+to|stores?|writes?|reads?|ships?|supports?|exposes?|returns?|serves?|lives?\s+(?:in|at|under))\b",
        "policy":   r"\b(must|should|never|always|shall)\b",
    },
}

_PATH_RE = re.compile(r"(?<![\w/])((?:~|\.{1,2})?/[\w.\-]+(?:/[\w.\-]+)+|[\w\-]+(?:/[\w.\-]+)*\.(?:py|md|sh|jsonl|json|yaml|yml|toml|service|timer|txt|cfg|ini|env|sql|sqlite|db|log|csv))\b")
_ENV_RE = re.compile(r"\b([A-Z][A-Z0-9]{2,}(?:_[A-Z0-9]+)+)\b")
_URL_RE = re.compile(r"https?://[\w.\-]+(?::\d+)?(?:/[\w./\-]*)?")
_DATE_RE = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
_STRIKE_RE = re.compile(r"~~[^~]+~~")
_NUMBER_RE = re.compile(r"\d[\d,]*")

_UNIT_NORMAL = {"s": "seconds", "sec": "seconds", "second": "seconds", "seconds": "seconds",
                "m": "minutes", "min": "minutes", "minute": "minutes", "minutes": "minutes",
                "h": "hours", "hour": "hours", "hours": "hours", "d": "days", "day": "days", "days": "days"}


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


@dataclass
class DocAuditConfig:
    """Everything deployment-specific, supplied by the caller. The defaults are
    a usable generic profile; see example_doc_audit_config()."""

    doc_globs: list[str] = field(default_factory=lambda: ["README.md", "docs/**/*.md"])
    code_roots: list[str] = field(default_factory=lambda: ["."])
    # File-name fragments blind agents must never open (prior audit artefacts).
    exclusion_patterns: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUSION_PATTERNS))
    claim_profile: str = "generic"
    claim_regexes: dict[str, dict[str, str]] = field(default_factory=lambda: {k: dict(v) for k, v in CLAIM_PROFILES.items()})
    # Terms that must not appear in a doc at all (deployment names, old hostnames, ...).
    forbidden_terms: list[str] = field(default_factory=list)
    # A dated statement older than this is suspect even when nothing refutes it.
    staleness_days: int = 90
    ledger: str = ""   # JSONL path; default <state dir>/doc-audit.jsonl
    # Injected I/O -- every one optional; the pure functions work without them.
    read_file: Callable[[str], str] | None = None
    list_files: Callable[[str], list[str]] | None = None          # glob -> paths
    run_command: Callable[[str], dict] | None = None              # cmd -> {"rc", "stdout", "stderr"}
    fact_gatherers: dict[str, Callable[[], dict]] = field(default_factory=dict)   # name -> facts
    write_file: Callable[[str, str], None] | None = None

    def regexes(self) -> dict[str, re.Pattern]:
        prof = self.claim_regexes.get(self.claim_profile) or self.claim_regexes["generic"]
        return {kind: re.compile(rx, re.IGNORECASE) for kind, rx in prof.items()}


def example_doc_audit_config() -> DocAuditConfig:
    """A filled-in generic instance: Markdown docs under docs/ plus the README,
    code under the repo root, the default exclusion list, no forbidden terms."""
    return DocAuditConfig(
        doc_globs=["README.md", "docs/**/*.md"],
        code_roots=["."],
        forbidden_terms=[],
        staleness_days=90,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _audit(event: str, detail: dict) -> None:
    """agentic.guardrails._audit when a state dir is configured; silent otherwise
    (the pure functions must never exit over a missing env var)."""
    try:
        from agentic.guardrails import _audit as _ga
        _ga(event, detail)
    except (SystemExit, Exception):
        pass


def _ledger(cfg: DocAuditConfig | None) -> Path:
    return jsonl_ledger_path("doc-audit.jsonl", cfg.ledger if cfg else "")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today() -> str:
    return date.today().isoformat()


def _singular(noun: str) -> str:
    n = noun.lower()
    return n[:-1] if n.endswith("s") and not n.endswith("ss") else n


def _norm_key(key: str) -> list[str]:
    return [_singular(t) for t in re.split(r"[^a-z0-9]+", key.lower()) if t]


def _to_number(s: str):
    s = s.replace(",", "")
    try:
        return int(s)
    except ValueError:
        try:
            return float(s)
        except ValueError:
            return s


def doc_blind_allowed(path: str, cfg: DocAuditConfig | None = None) -> bool:
    """True if a blind agent may read `path`: its file name contains none of the
    exclusion patterns (case-insensitive)."""
    pats = cfg.exclusion_patterns if cfg else DEFAULT_EXCLUSION_PATTERNS
    name = Path(str(path)).name.upper()
    return not any(p.upper() in name for p in pats)


# ---------------------------------------------------------------------------
# Claim extraction
# ---------------------------------------------------------------------------


def doc_claims_extract(text: str, path: str = "<text>", cfg: DocAuditConfig | None = None) -> dict:
    """Statements in `text` that assert current state. One claim per line, with the
    subjects it names (counts, ports, versions, intervals, paths, env vars, dates).
    Struck-through text (~~...~~) is not a claim; fenced code is not a claim."""
    cfg = cfg or DocAuditConfig()
    if not isinstance(text, str):
        return {"error": "text must be a string"}
    rx = cfg.regexes()
    claims, struck, forbidden_hits = [], 0, []
    in_fence = False
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if line.startswith("```") or re.match(r"^~~~(?!~)", line):
            in_fence = not in_fence
            continue
        if in_fence or not line or line.startswith("<!--"):
            continue
        for term in cfg.forbidden_terms:
            if term and term.lower() in line.lower():
                forbidden_hits.append({"path": path, "line": lineno, "term": term})
        if _STRIKE_RE.search(line):
            struck += 1
            line = _STRIKE_RE.sub("", line).strip()
            if not line or line.startswith("**Correct"):
                continue
        line = re.sub(r"^(#+\s*|[-*+]\s+|\d+\.\s+|>\s*)", "", line)
        line = re.sub(r"<!--.*?-->", "", line).strip()
        if not line:
            continue
        kinds, pairs = [], []
        for kind, pat in rx.items():
            for m in pat.finditer(line):
                if kind not in kinds:
                    kinds.append(kind)
                gd = m.groupdict()
                if kind == "count":
                    pairs.append({"noun": _singular(gd["noun"]), "value": _to_number(gd["value"]), "kind": kind})
                elif kind == "port":
                    v = gd.get("value") or gd.get("value2")
                    if v:
                        pairs.append({"noun": "port", "value": _to_number(v), "kind": kind})
                elif kind == "version":
                    noun = (gd["noun"] or "version").lower()
                    pairs.append({"noun": "version" if noun == "v" else noun, "value": gd["value"], "kind": kind})
                elif kind == "interval":
                    unit = _UNIT_NORMAL.get(gd["unit"].lower(), gd["unit"].lower())
                    pairs.append({"noun": f"interval_{unit}", "value": _to_number(gd["value"]), "kind": kind})
        paths = [p for p in _PATH_RE.findall(line)]
        envs = [e for e in _ENV_RE.findall(line)]
        urls = _URL_RE.findall(line)
        dates = ["-".join(d) for d in _DATE_RE.findall(line)]
        has_subject = bool(pairs or paths or envs or urls)
        is_claim = bool(pairs) or (("state" in kinds or "policy" in kinds) and has_subject) or ("policy" in kinds)
        if not is_claim:
            continue
        claims.append({
            "id": f"{Path(path).name}:{lineno}",
            "path": path, "line": lineno, "text": line,
            "kinds": kinds, "pairs": pairs, "paths": paths, "env_vars": envs,
            "urls": urls, "dates": dates,
            "policy": "policy" in kinds and not pairs,
        })
    return {
        "path": path, "claims": claims, "count": len(claims), "struck_lines": struck,
        "forbidden_hits": forbidden_hits,
        "count_command": f"python -m agentic.doc_refresh_audit claims {path}",
    }


# ---------------------------------------------------------------------------
# Truth set (blind) + preflight
# ---------------------------------------------------------------------------


def doc_truthset_build(cfg: DocAuditConfig, facts: dict | None = None) -> dict:
    """Preflight + truth set from the system only. Calls every fact gatherer in
    cfg.fact_gatherers (each returns a flat-ish dict); `facts` may add pre-gathered
    {gatherer: {key: value}}. The gatherers are never given a document. The
    "committed is not running" hook compares a `running_commit` fact with HEAD."""
    preflight = {"time": _now_iso(), "commit": None, "running_commit": None, "committed_is_running": None}
    if cfg.run_command:
        try:
            r = cfg.run_command("git rev-parse HEAD")
            if r.get("rc", 1) == 0:
                preflight["commit"] = (r.get("stdout") or "").strip() or None
        except Exception as exc:
            preflight["commit_error"] = str(exc)
    gathered: dict[str, dict] = {}
    errors: dict[str, str] = {}
    for name, fn in cfg.fact_gatherers.items():
        try:
            out = fn()
            if not isinstance(out, dict):
                errors[name] = "gatherer did not return a dict"
                continue
            gathered[name] = out
        except Exception as exc:
            errors[name] = f"{exc.__class__.__name__}: {exc}"
    for name, out in (facts or {}).items():
        if isinstance(out, dict):
            gathered.setdefault(name, {}).update(out)
    flat: dict[str, dict] = {}
    conflicts: list[dict] = []
    for gname, out in gathered.items():
        for key, value in out.items():
            k = key.lower()
            if k == "running_commit":
                preflight["running_commit"] = value
            if k in flat and flat[k]["value"] != value:
                conflicts.append({"key": k, "a": flat[k], "b": {"value": value, "source": gname}})
                flat[k]["conflict"] = True
                continue
            flat[k] = {"value": value, "source": gname}
    if preflight["commit"] and preflight["running_commit"]:
        preflight["committed_is_running"] = str(preflight["running_commit"]).startswith(str(preflight["commit"])[:7]) or \
            str(preflight["commit"]).startswith(str(preflight["running_commit"])[:7])
    truthset = {
        "preflight": preflight, "facts": gathered, "flat": flat, "conflicts": conflicts,
        "errors": errors, "gatherers": list(cfg.fact_gatherers), "blind": True,
        "count": len(flat), "count_command": "python -m agentic.doc_refresh_audit truthset  # with your gatherers",
    }
    _audit("DOC_TRUTHSET", {"facts": len(flat), "conflicts": len(conflicts), "commit": preflight["commit"]})
    return truthset


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def _fact_candidates(flat: dict, noun: str) -> list[tuple[str, dict]]:
    wanted = set(_norm_key(noun))
    out = []
    for key, rec in flat.items():
        if wanted and wanted <= set(_norm_key(key)):
            out.append((key, rec))
    return out


def _values_equal(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-9
    return str(a).strip().lower() == str(b).strip().lower()


def _in_list_facts(flat: dict, needle: str, key_hint: tuple[str, ...]) -> tuple[bool, bool]:
    """(found, any_list_fact_present) for a path / env var against list-valued facts."""
    present = False
    for key, rec in flat.items():
        v = rec["value"]
        if isinstance(v, (list, tuple, set)):
            if any(h in key for h in key_hint):
                present = True
            if any(str(x) == needle or str(x).endswith("/" + needle) or needle.endswith("/" + str(x)) for x in v):
                return True, True
        elif isinstance(v, str) and v == needle:
            return True, present
    return False, present


def doc_claims_verify(claims: list[dict], truthset: dict, cfg: DocAuditConfig | None = None, today: str | None = None) -> dict:
    """Label every claim against the truth set:
      HOLDS                   every subject the claim names matches a fact
      CORRECTED               a fact covers the subject and says otherwise
      UNVERIFIED              no fact covers the subject (the doc is the only source)
      NEEDS-OPERATOR-DECISION policy statements, stale dated statements, conflicting
                              facts, or several facts that could apply."""
    cfg = cfg or DocAuditConfig()
    flat = (truthset or {}).get("flat", {})
    today_d = date.fromisoformat(today) if today else date.today()
    out = []
    for c in claims:
        checks, corrections, reasons = [], [], []
        for p in c.get("pairs", []):
            cands = _fact_candidates(flat, p["noun"])
            if not cands:
                checks.append("UNVERIFIED")
                continue
            if any(rec.get("conflict") for _, rec in cands):
                checks.append("NEEDS-OPERATOR-DECISION"); reasons.append(f"facts conflict for {p['noun']}")
                continue
            if any(_values_equal(rec["value"], p["value"]) for _, rec in cands):
                checks.append("HOLDS")
            elif len(cands) == 1:
                key, rec = cands[0]
                checks.append("CORRECTED")
                corrections.append({"noun": p["noun"], "doc_value": p["value"], "live_value": rec["value"], "fact": key, "source": rec["source"]})
            else:
                checks.append("NEEDS-OPERATOR-DECISION")
                reasons.append(f"{len(cands)} facts could apply to {p['noun']}: " + ", ".join(k for k, _ in cands))
        for path in c.get("paths", []):
            found, present = _in_list_facts(flat, path, ("file", "path", "unit", "module"))
            if found:
                checks.append("HOLDS")
            elif present:
                checks.append("CORRECTED"); corrections.append({"path": path, "live_value": "absent", "fact": "file list"})
            else:
                checks.append("UNVERIFIED")
        for env in c.get("env_vars", []):
            found, present = _in_list_facts(flat, env, ("env",))
            checks.append("HOLDS" if found else ("CORRECTED" if present else "UNVERIFIED"))
            if not found and present:
                corrections.append({"env_var": env, "live_value": "absent", "fact": "env list"})
        if "CORRECTED" in checks:
            label = "CORRECTED"
        elif "NEEDS-OPERATOR-DECISION" in checks:
            label = "NEEDS-OPERATOR-DECISION"
        elif checks and all(x == "HOLDS" for x in checks):
            label = "HOLDS"
        else:
            label = "UNVERIFIED"
        stale = False
        for d in c.get("dates", []):
            try:
                if (today_d - date.fromisoformat(d)).days > cfg.staleness_days:
                    stale = True
            except ValueError:
                pass
        if label == "UNVERIFIED" and (stale or c.get("policy")):
            label = "NEEDS-OPERATOR-DECISION"
            reasons.append("stale dated statement" if stale else "policy statement: nothing live can confirm intent")
        out.append({**c, "label": label, "checks": checks, "corrections": corrections, "reasons": reasons, "stale": stale})
    counts = {lab: sum(1 for c in out if c["label"] == lab) for lab in CLAIM_LABELS}
    return {
        "claims": out, "counts": counts, "total": len(out),
        "count_command": "python -m agentic.doc_refresh_audit verify <facts.json> <doc...>",
        "preflight": (truthset or {}).get("preflight"),
    }


# ---------------------------------------------------------------------------
# Rewrite plan (read-only unless confirmed)
# ---------------------------------------------------------------------------


def _corrected_text(text: str, corrections: list[dict]) -> str:
    new = text
    for corr in corrections:
        if "doc_value" in corr and corr.get("live_value") not in (None, "absent"):
            new = re.sub(rf"\b{re.escape(str(corr['doc_value']))}\b", str(corr["live_value"]), new, count=1)
    return new


def doc_rewrite_plan(path: str, text: str, verified: dict, cfg: DocAuditConfig | None = None,
                     confirmed: bool = False, today: str | None = None) -> dict:
    """Plan the rewrite of one document from its verified claims: CORRECTED lines are
    struck through with a dated correction; UNVERIFIED and NEEDS-OPERATOR-DECISION
    lines get a dated marker; HOLDS lines are untouched. Returns the plan; writing
    the file needs confirmed=True (then cfg.write_file or the filesystem)."""
    cfg = cfg or DocAuditConfig()
    today = today or _today()
    by_line = {c["line"]: c for c in verified.get("claims", []) if c.get("path") in (path, "<text>")}
    lines = text.splitlines()
    edits = []
    for i, raw in enumerate(lines, 1):
        c = by_line.get(i)
        if not c or c["label"] == "HOLDS" or _STRIKE_RE.search(raw):
            continue
        if c["label"] == "CORRECTED":
            body = raw.strip()
            new = f"~~{body}~~ **Corrected {today}:** {_corrected_text(body, c['corrections'])}"
            indent = raw[: len(raw) - len(raw.lstrip())]
            new = indent + new
        else:
            new = raw.rstrip() + f" <!-- {c['label']} {today}: {'; '.join(c.get('reasons') or ['no live fact covers this'])} -->"
        edits.append({"line": i, "label": c["label"], "old": raw, "new": new})
        lines[i - 1] = new
    rewritten = "\n".join(lines) + ("\n" if text.endswith("\n") else "")
    plan = {
        "path": path, "edits": edits, "edit_count": len(edits), "rewritten": rewritten,
        "counts": {lab: sum(1 for e in edits if e["label"] == lab) for lab in CLAIM_LABELS if lab != "HOLDS"},
        "count_command": f"python -m agentic.doc_refresh_audit verify <facts.json> {path}",
    }
    if not confirmed:
        _audit("DOC_REWRITE_INTERCEPT", {"path": path, "edits": len(edits)})
        return {"blocked": True, "reason": "writing a document needs confirmed=True; this is the plan", "plan": plan}
    try:
        if cfg.write_file:
            cfg.write_file(path, rewritten)
        else:
            Path(path).write_text(rewritten)
    except Exception as exc:
        return {"error": f"write failed: {exc}", "plan": plan}
    _audit("DOC_REWRITE_WRITTEN", {"path": path, "edits": len(edits)})
    jsonl_append(_ledger(cfg), {"event": "rewrite", "path": path, "edits": len(edits)})
    return {"written": True, **plan}


# ---------------------------------------------------------------------------
# Blind refutation rounds
# ---------------------------------------------------------------------------


def doc_refute_round(claims: list[dict], refutations: list[dict], history: list[dict] | None = None,
                     cfg: DocAuditConfig | None = None) -> dict:
    """Apply one blind refuter's verdicts. Each refutation: {claim_id, verdict:
    REFUTED|STANDS, evidence, evidence_source?, correction?}. A REFUTED verdict
    turns HOLDS into CORRECTED (with a correction) or UNVERIFIED (without one).
    Evidence from an excluded file is discarded. A round that applies nothing is
    dry; the loop is done after two dry rounds in a row."""
    cfg = cfg or DocAuditConfig()
    history = list(history or [])
    by_id = {c["id"]: dict(c) for c in claims}
    applied, ignored = [], []
    for r in refutations or []:
        cid = r.get("claim_id")
        src = r.get("evidence_source")
        if cid not in by_id:
            ignored.append({"claim_id": cid, "why": "unknown claim"}); continue
        if src and not doc_blind_allowed(src, cfg):
            ignored.append({"claim_id": cid, "why": f"evidence from excluded source {Path(src).name}"}); continue
        if str(r.get("verdict", "")).upper() != "REFUTED":
            continue
        if not r.get("evidence"):
            ignored.append({"claim_id": cid, "why": "refutation without evidence"}); continue
        c = by_id[cid]
        if c.get("label") in ("HOLDS", "UNVERIFIED"):
            if r.get("correction") is not None:
                c["label"] = "CORRECTED"
                c.setdefault("corrections", []).append({"noun": "refuted", "doc_value": None, "live_value": r["correction"], "fact": "refutation", "source": src or "refuter"})
            else:
                c["label"] = "UNVERIFIED" if c["label"] == "HOLDS" else "NEEDS-OPERATOR-DECISION"
            c.setdefault("refutations", []).append({"evidence": r["evidence"], "source": src})
            applied.append(cid)
    dry = not applied
    consecutive = 1 if dry else 0
    if dry:
        for h in reversed(history):
            if h.get("dry"):
                consecutive += 1
            else:
                break
    rec = {"round": len(history) + 1, "applied": applied, "ignored": ignored, "dry": dry,
           "consecutive_dry": consecutive, "done": consecutive >= 2}
    return {**rec, "claims": list(by_id.values()), "history": history + [rec]}


# ---------------------------------------------------------------------------
# Supervisory re-derivation
# ---------------------------------------------------------------------------


def doc_supervisory_labels(claims: list[dict], rechecks: dict[str, dict], cfg: DocAuditConfig | None = None) -> dict:
    """Independent re-derivation. rechecks: {claim_id: {reproduced: bool|None,
    resolved_since: bool, source?, note?}}. Labels: CONFIRMED-BY-INDEPENDENT-RECHECK,
    COULD-NOT-REPRODUCE, RESOLVED-SINCE-REPORT, NEEDS-HUMAN-REVIEW (no recheck, an
    undecided recheck, or a recheck sourced from an excluded file)."""
    cfg = cfg or DocAuditConfig()
    out = []
    for c in claims:
        r = (rechecks or {}).get(c["id"]) or {}
        src = r.get("source")
        if not r or (src and not doc_blind_allowed(src, cfg)):
            lab = "NEEDS-HUMAN-REVIEW"
        elif r.get("resolved_since"):
            lab = "RESOLVED-SINCE-REPORT"
        elif r.get("reproduced") is True:
            lab = "CONFIRMED-BY-INDEPENDENT-RECHECK"
        elif r.get("reproduced") is False:
            lab = "COULD-NOT-REPRODUCE"
        else:
            lab = "NEEDS-HUMAN-REVIEW"
        out.append({**c, "supervisory": lab, "supervisory_note": r.get("note")})
    counts = {lab: sum(1 for c in out if c["supervisory"] == lab) for lab in SUPERVISORY_LABELS}
    return {"claims": out, "counts": counts, "total": len(out),
            "count_command": "python -m agentic.doc_refresh_audit supervisory <rechecks.json> <claims.json>"}


# ---------------------------------------------------------------------------
# Cross-document contradictions
# ---------------------------------------------------------------------------


def doc_crossdoc_contradictions(claim_sets: list[list[dict]] | dict[str, list[dict]]) -> dict:
    """The same subject (a counted noun, a port, a version, an interval) stated with
    different values in different documents. Input: a list of claim lists, or
    {path: claims}. Output: one contradiction per subject with every (path, line,
    value) that disagrees."""
    sets = list(claim_sets.values()) if isinstance(claim_sets, dict) else list(claim_sets or [])
    by_noun: dict[str, list[dict]] = {}
    for claims in sets:
        for c in claims:
            for p in c.get("pairs", []):
                by_noun.setdefault(p["noun"], []).append({"path": c["path"], "line": c["line"], "value": p["value"]})
    contradictions = []
    for noun, entries in by_noun.items():
        paths = {e["path"] for e in entries}
        values = {str(e["value"]) for e in entries}
        if len(paths) > 1 and len(values) > 1:
            contradictions.append({"subject": noun, "values": sorted(values, key=str), "statements": entries})
    return {"contradictions": contradictions, "count": len(contradictions),
            "count_command": "python -m agentic.doc_refresh_audit contradictions <doc...>"}


# ---------------------------------------------------------------------------
# Hand-off sheet
# ---------------------------------------------------------------------------


def doc_defence_sheet(verified: dict, rounds: list[dict] | None = None, supervisory: dict | None = None,
                      contradictions: dict | None = None, truthset: dict | None = None,
                      cfg: DocAuditConfig | None = None) -> dict:
    """The hand-off: every count with the command that produced it, the open items,
    the preflight record, and published=False. Nothing in this module publishes."""
    claims = verified.get("claims", [])
    open_items = [{"id": c["id"], "label": c["label"], "text": c["text"], "reasons": c.get("reasons", [])}
                  for c in claims if c["label"] in ("UNVERIFIED", "NEEDS-OPERATOR-DECISION")]
    corrected = [{"id": c["id"], "text": c["text"], "corrections": c.get("corrections", [])}
                 for c in claims if c["label"] == "CORRECTED"]
    sup_counts = (supervisory or {}).get("counts", {})
    sheet = {
        "published": False,
        "generated_at": _now_iso(),
        "preflight": (truthset or verified).get("preflight"),
        "counts": {
            "claims": {"value": verified.get("total", len(claims)), "command": verified.get("count_command")},
            "labels": {"value": verified.get("counts", {}), "command": verified.get("count_command")},
            "refutation_rounds": {"value": len(rounds or []), "command": "doc_refute_round history"},
            "supervisory": {"value": sup_counts, "command": (supervisory or {}).get("count_command")},
            "contradictions": {"value": (contradictions or {}).get("count", 0), "command": (contradictions or {}).get("count_command")},
            "facts": {"value": (truthset or {}).get("count"), "command": (truthset or {}).get("count_command")},
        },
        "refutation_done": bool(rounds) and rounds[-1].get("done", False),
        "corrected": corrected,
        "open_items": open_items,
        "needs_human_review": [c["id"] for c in (supervisory or {}).get("claims", []) if c.get("supervisory") == "NEEDS-HUMAN-REVIEW"],
        "contradictions": (contradictions or {}).get("contradictions", []),
        "statement": "Hand-off only. Counts above are reproducible with the listed commands. Nothing has been published.",
    }
    jsonl_append(_ledger(cfg), {"event": "defence_sheet", "claims": sheet["counts"]["claims"]["value"],
                                "labels": verified.get("counts", {}), "open": len(open_items)})
    _audit("DOC_DEFENCE_SHEET", {"claims": len(claims), "open": len(open_items)})
    return sheet


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """python -m agentic.doc_refresh_audit claims <doc...>
                                           verify <facts.json> <doc...>
                                           contradictions <doc...>"""
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in ("claims", "verify", "contradictions"):
        print(main.__doc__, file=sys.stderr)
        return 2
    cmd, rest = argv[0], argv[1:]
    cfg = DocAuditConfig()
    if cmd == "claims":
        for p in rest:
            r = doc_claims_extract(Path(p).read_text(), p, cfg)
            print(json.dumps({"path": p, "count": r["count"], "struck_lines": r["struck_lines"], "count_command": r["count_command"]}))
        return 0
    if cmd == "contradictions":
        sets = [doc_claims_extract(Path(p).read_text(), p, cfg)["claims"] for p in rest]
        print(json.dumps(doc_crossdoc_contradictions(sets), indent=2))
        return 0
    facts = json.loads(Path(rest[0]).read_text())
    ts = doc_truthset_build(cfg, facts={"file": facts} if not all(isinstance(v, dict) for v in facts.values()) else facts)
    for p in rest[1:]:
        v = doc_claims_verify(doc_claims_extract(Path(p).read_text(), p, cfg)["claims"], ts, cfg)
        print(json.dumps({"path": p, "counts": v["counts"], "total": v["total"], "count_command": v["count_command"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
