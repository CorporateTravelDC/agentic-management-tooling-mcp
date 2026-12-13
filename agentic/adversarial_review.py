"""
agentic/adversarial_review.py -- adversarial pen test as a read-mostly, bounded
review: static risk scan, attack-surface map, prior-finding re-validation, a
probe plan that stays inside hard request boundaries, fresh-agent
confirmation, a supervisory pass fed only the previous report, and a report
with an investor-grade claim / proof / caveat section.

Why this exists
---------------
A pen test run by agents needs two things a human tester carries in their
head: boundaries that cannot be talked past (how many requests, no retries,
no fuzzing, no real writes) and a refusal to trust any document, including the
last report, about what is fixed. This module makes both mechanical. Every
boundary is a parameter of ReviewConfig and is enforced in code; every prior
RESOLVED label is wrong until the current scan disproves it; and the
supervisory stage receives nothing but the previous report, so it cannot
inherit the finder's context.

Generalized from an adversarial review method used on a production deployment
(2026-10). The rules are a generic profile; add your own under a named profile.

Stages
------
  preflight          caller records the revision (doc_refresh_audit's truth-set
                     preflight does this) -- a review of a commit that is not
                     what is running proves nothing about production.
  re-validate        prior_findings_revalidate: STILL-RESOLVED / REOPENED /
                     NEW-FINDING / STILL-OPEN / NEEDS-HUMAN-REVIEW.
  discovery          code_risk_scan + attack_surface_map, by lens (auth/tiers,
                     secrets handling, agent authority, supply chain, network
                     edge, data isolation, operations).
  probe plan         pentest_probe_plan: read-mostly; at most N requests per
                     endpoint (default 2), zero retries, zero fuzzing, write
                     probes only with a malformed body or an all-zero id, so
                     nothing is ever written. Executing needs confirmed=True AND
                     an allowlisted target host.
  confirmation       review_confirm, by a fresh agent: CONFIRMED /
                     LIKELY-FALSE-POSITIVE / NEEDS-HUMAN-REVIEW /
                     EVIDENCED-FROM-CONFIGURATION.
  supervisory        review_supervisory_labels, fed only the previous report.
  diff               review_findings_diff against the 0600 JSONL ledger.
  report             review_report: counts with the command that produced them,
                     findings by severity and lens, secrets as type + location +
                     redacted shape only, and the claim / proof / caveat /
                     "what not to claim" section.

Severity is ranked by reachability: ReviewConfig.reachability_tiers is an
ordered list from most to least reachable; a finding in a deeper tier steps
its severity down one level per tier. A finding with no known tier keeps its
base severity (pessimistic). Secret values never appear in any output: the
scanner records the type, the location and a redacted shape.

Everything here is a pure function over files you provide (or a filesystem walk
under `roots`). No network unless you inject an `http` callable and confirm.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from agentic._storage import jsonl_append, jsonl_ledger_path, jsonl_read

SEVERITIES = ("critical", "high", "medium", "low", "info")
REVALIDATION_LABELS = ("STILL-RESOLVED", "REOPENED", "NEW-FINDING", "STILL-OPEN", "NEEDS-HUMAN-REVIEW")
CONFIRMATION_LABELS = ("CONFIRMED", "LIKELY-FALSE-POSITIVE", "NEEDS-HUMAN-REVIEW", "EVIDENCED-FROM-CONFIGURATION")
SUPERVISORY_LABELS = ("CONFIRMED-BY-INDEPENDENT-RECHECK", "COULD-NOT-REPRODUCE", "NEEDS-HUMAN-REVIEW", "RESOLVED-SINCE-REPORT")
DEFAULT_LENSES = ["auth/tiers", "secrets handling", "agent authority", "supply chain", "network edge", "data isolation", "operations"]
DEFAULT_TIERS = ["internet", "authenticated", "internal-network", "local-host", "build-time"]
ZERO_ID = "00000000-0000-0000-0000-000000000000"
MALFORMED_BODY = '{"": '

# ---------------------------------------------------------------------------
# Rule profiles
# ---------------------------------------------------------------------------

# Single-line rules: id, regex, base severity, lens, description.
GENERIC_RULES: list[dict] = [
    {"id": "shell-true", "pattern": r"shell\s*=\s*True", "severity": "high", "lens": "agent authority",
     "description": "subprocess with shell=True: a quoted-string command line is an injection surface"},
    {"id": "subprocess-format", "severity": "high", "lens": "agent authority",
     "pattern": r"(?:subprocess\.\w+|os\.system|os\.popen)\(\s*(?:f['\"]|['\"][^'\"\n]*['\"]\s*(?:%|\.format\())",
     "description": "subprocess/os.system built from a format string"},
    {"id": "os-system", "pattern": r"\bos\.system\(", "severity": "medium", "lens": "agent authority",
     "description": "os.system runs through the shell"},
    {"id": "eval-exec", "pattern": r"(?<![\w.])(?:eval|exec)\(", "severity": "high", "lens": "agent authority",
     "description": "eval/exec on data"},
    {"id": "unsafe-deserialize", "severity": "high", "lens": "supply chain",
     "pattern": r"\bpickle\.loads?\(|\bmarshal\.loads?\(|\byaml\.load\((?![^)\n]*Safe)",
     "description": "pickle/marshal/yaml.load without a safe loader"},
    {"id": "path-traversal", "severity": "medium", "lens": "data isolation",
     "pattern": r"(?:\bopen|\bPath|send_file|send_from_directory|os\.path\.join)\([^)\n]*(?:request\.|params\[|args\[|form\[|query\[|user_input|argv\[)",
     "description": "file path built from request data without normalisation"},
    {"id": "tls-verify-off", "pattern": r"verify\s*=\s*False", "severity": "medium", "lens": "network edge",
     "description": "TLS verification disabled"},
    {"id": "debug-on", "pattern": r"\bdebug\s*=\s*True", "severity": "low", "lens": "operations",
     "description": "debug mode on in code"},
    {"id": "bind-all-interfaces", "pattern": r"['\"]0\.0\.0\.0['\"]", "severity": "low", "lens": "network edge",
     "description": "binds every interface; check the edge in front of it"},
    {"id": "pip-unpinned-url", "pattern": r"pip\s+install\s+(?:-U\s+)?(?:git\+|https?://)", "severity": "medium",
     "lens": "supply chain", "description": "install from a URL without a pinned hash/ref"},
    {"id": "curl-pipe-sh", "pattern": r"curl[^|\n]*\|\s*(?:sudo\s+)?(?:ba)?sh\b", "severity": "high", "lens": "supply chain",
     "description": "curl | sh"},
]

# Secret shapes. Only the type, the location and the redacted shape are reported.
SECRET_SHAPES: list[tuple[str, str, str]] = [
    # (type, regex, visible prefix kept in the shape)
    ("aws-access-key-id", r"\bAKIA[0-9A-Z]{16}\b", "AKIA"),
    ("github-token", r"\bgh[pousr]_[A-Za-z0-9]{36,}\b", "gh"),
    ("slack-token", r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b", "xox"),
    ("private-key-block", r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY(?: BLOCK)?-----", "-----BEGIN"),
    ("jwt", r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b", "eyJ"),
    ("bearer-literal", r"(?i)\bbearer\s+(?!\{|\$|<)[A-Za-z0-9\-._~+/]{20,}=*", "bearer"),
    ("credential-assignment", r"(?i)\b(?:api[_-]?key|secret(?:_key)?|token|password|passwd|auth_token|client_secret)\w*\s*[=:]\s*['\"](?P<val>[^'\"\s]{8,})['\"]", ""),
]
_PLACEHOLDER_HINTS = ("example", "changeme", "placeholder", "redacted", "your-", "your_", "xxxx", "<", "{", "$", "dummy", "sample", "test-token", "fake")

_MUTATING_DECORATOR = re.compile(r"^\s*@(?:[\w.]+)\.(?P<verb>post|put|patch|delete|route)\((?P<args>[^)]*)\)", re.IGNORECASE)
_GATE_HINT = re.compile(r"mutation_gate|confirmed|Depends\(|require|auth|token|login_required|permission|csrf|verify_|guard|gate", re.IGNORECASE)
_BARE_EXCEPT_PASS = re.compile(r"^(?P<indent>[ \t]*)except(?:\s+\w[\w.]*(?:\s+as\s+\w+)?)?\s*:\s*(?:#.*)?\n(?P=indent)[ \t]+pass\b", re.MULTILINE)
_ROUTE_DECORATOR = re.compile(r"^\s*@(?:[\w.]+)\.(?P<verb>get|post|put|patch|delete|route|api_route)\(\s*['\"](?P<path>[^'\"]*)['\"](?P<rest>[^)]*)\)", re.IGNORECASE)
_EXPRESS_ROUTE = re.compile(r"\b(?:app|router)\.(?P<verb>get|post|put|patch|delete)\(\s*['\"](?P<path>[^'\"]*)['\"]")
_ENV_READ = re.compile(r"os\.environ(?:\.get)?\(?\[?\s*['\"](?P<name>[A-Z][A-Z0-9_]+)['\"]|getenv\(\s*['\"](?P<name2>[A-Z][A-Z0-9_]+)['\"]")
_URL = re.compile(r"https?://(?P<host>[\w.\-]+)(?::\d+)?")
_PORT = re.compile(r"\b(?:port|PORT)\s*[=:]\s*(?P<port>\d{2,5})\b|\.(?:listen|bind)\([^)\n]*?(?P<port2>\d{4,5})")


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


@dataclass
class ReviewConfig:
    """Boundaries and scope, supplied by the caller. See example_review_config()."""

    roots: list[str] = field(default_factory=lambda: ["."])
    include_suffixes: tuple[str, ...] = (".py", ".sh", ".js", ".ts", ".go", ".rb", ".yaml", ".yml", ".toml", ".json", ".cfg", ".ini", ".env", ".service", ".timer", ".md", ".txt", "Dockerfile")
    exclude_dirs: tuple[str, ...] = (".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build", ".tox")
    rule_profile: str = "generic"
    rule_profiles: dict[str, list[dict]] = field(default_factory=lambda: {"generic": [dict(r) for r in GENERIC_RULES]})
    severity_weights: dict[str, float] = field(default_factory=lambda: {"critical": 10.0, "high": 5.0, "medium": 2.0, "low": 1.0, "info": 0.0})
    # Ordered, most reachable first. A finding steps down one severity per tier.
    reachability_tiers: list[str] = field(default_factory=lambda: list(DEFAULT_TIERS))
    # Which tier a file belongs to: {"tier", and one of "segment" (a directory or
    # file name in the path), "basename_glob", "path_glob", "path_contains"}; first
    # match wins; no match -> base severity kept. Default: test code is build-time.
    tier_rules: list[dict] = field(default_factory=lambda: [
        {"segment": "tests", "tier": "build-time"}, {"segment": "test", "tier": "build-time"},
        {"basename_glob": "test_*.py", "tier": "build-time"}, {"basename_glob": "*_test.py", "tier": "build-time"},
        {"basename_glob": "conftest.py", "tier": "build-time"},
    ])
    suppressions: list[dict] = field(default_factory=list)    # {"rule", "path" (glob or substring), "reason"}
    lenses: list[str] = field(default_factory=lambda: list(DEFAULT_LENSES))
    # Active probing boundaries.
    target_allowlist: list[str] = field(default_factory=list)   # host names allowed for live probes
    max_requests_per_endpoint: int = 2
    retries: int = 0                     # fixed at 0; kept visible as a boundary
    fuzzing: bool = False                # fixed at False; kept visible as a boundary
    probe_timeout_s: float = 8.0
    ledger: str = ""                     # JSONL path; default <state dir>/adversarial-findings.jsonl
    # Injected I/O -- all optional.
    read_file: Callable[[str], str] | None = None
    list_files: Callable[[str], list[str]] | None = None       # root -> file paths
    http: Callable[..., dict] | None = None                    # (method, url, body, headers, timeout) -> {"status": int}

    def rules(self) -> list[dict]:
        prof = self.rule_profiles.get(self.rule_profile) or self.rule_profiles.get("generic") or GENERIC_RULES
        return [dict(r) for r in prof]


def example_review_config() -> ReviewConfig:
    """A filled-in generic instance: the current directory, the generic rules, no
    allowlisted probe targets (so every active probe stays a plan), two requests
    per endpoint, zero retries, no fuzzing."""
    return ReviewConfig(roots=["."], target_allowlist=[], max_requests_per_endpoint=2)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _audit(event: str, detail: dict) -> None:
    try:
        from agentic.guardrails import _audit as _ga
        _ga(event, detail)
    except (SystemExit, Exception):
        pass


def _ledger(cfg: ReviewConfig | None) -> Path:
    return jsonl_ledger_path("adversarial-findings.jsonl", cfg.ledger if cfg else "")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _walk(cfg: ReviewConfig) -> list[str]:
    out: list[str] = []
    for root in cfg.roots:
        if cfg.list_files:
            out.extend(cfg.list_files(root))
            continue
        rp = Path(root)
        if rp.is_file():
            out.append(str(rp)); continue
        for dirpath, dirnames, filenames in os.walk(rp):
            dirnames[:] = [d for d in dirnames if d not in cfg.exclude_dirs]
            for fn in filenames:
                if fn.endswith(cfg.include_suffixes) or fn in cfg.include_suffixes:
                    out.append(str(Path(dirpath) / fn))
    return sorted(set(out))


def _read(cfg: ReviewConfig, path: str) -> str | None:
    try:
        if cfg.read_file:
            return cfg.read_file(path)
        return Path(path).read_text(errors="replace")
    except Exception:
        return None


def _load_files(cfg: ReviewConfig, files: dict[str, str] | None) -> tuple[dict[str, str], list[str]]:
    if files is not None:
        return dict(files), []
    out, unreadable = {}, []
    for p in _walk(cfg):
        t = _read(cfg, p)
        if t is None:
            unreadable.append(p)
        else:
            out[p] = t
    return out, unreadable


def _tier_for(cfg: ReviewConfig, path: str) -> str | None:
    parts = Path(path).parts
    for rule in cfg.tier_rules:
        if rule.get("segment") and rule["segment"] in parts:
            return rule.get("tier")
        if rule.get("basename_glob") and fnmatch.fnmatch(Path(path).name, rule["basename_glob"]):
            return rule.get("tier")
        if rule.get("path_contains") and rule["path_contains"] in path:
            return rule.get("tier")
        if rule.get("path_glob") and fnmatch.fnmatch(path, rule["path_glob"]):
            return rule.get("tier")
    return None


def severity_by_reachability(base: str, tier: str | None, cfg: ReviewConfig | None = None) -> str:
    """Step `base` down one level per reachability tier below the most reachable.
    Unknown tier keeps the base (pessimistic)."""
    tiers = cfg.reachability_tiers if cfg else DEFAULT_TIERS
    if base not in SEVERITIES or tier not in tiers:
        return base
    steps = tiers.index(tier)
    return SEVERITIES[min(len(SEVERITIES) - 1, SEVERITIES.index(base) + steps)]


def _handler_window(lines: list[str], start: int, limit: int = 40) -> str:
    """The decorator line, the def that follows and the handler body: stops at the
    next top-level statement (another decorator, def, class or anything at column 0
    after the def), so one handler's gate never vouches for the next one."""
    out, seen_def = [], False
    for line in lines[start: start + limit]:
        stripped = line.strip()
        if seen_def and stripped and not line[0].isspace():
            break
        out.append(line)
        if re.match(r"^\s*(?:async\s+)?def\b", line):
            seen_def = True
    return "\n".join(out)


def _suppressed(cfg: ReviewConfig, rule: str, path: str) -> dict | None:
    for s in cfg.suppressions:
        if s.get("rule") not in (None, "", "*", rule):
            continue
        pat = s.get("path", "*")
        if pat == "*" or pat in path or fnmatch.fnmatch(path, pat):
            return s
    return None


def _finding_id(rule: str, path: str, text: str) -> str:
    return hashlib.sha256(f"{rule}|{path}|{text.strip()}".encode()).hexdigest()[:12]


def redact_shape(value: str, keep_prefix: str = "") -> str:
    """A shape that proves what was found without reproducing it: a known
    prefix (if any), then one '*' per remaining character, plus the charset."""
    if value.startswith("-----BEGIN"):
        return "-----BEGIN ... PRIVATE KEY----- (block)"
    body = value[len(keep_prefix):] if keep_prefix and value.lower().startswith(keep_prefix.lower()) else value
    shown = value[: len(keep_prefix)] if keep_prefix else ""
    charset = "hex" if re.fullmatch(r"[0-9a-fA-F]+", body or "0") else ("alnum" if re.fullmatch(r"[A-Za-z0-9]+", body or "0") else "mixed")
    return f"{shown}{'*' * len(body)} (len {len(value)}, {charset})"


def _looks_placeholder(value: str) -> bool:
    v = value.lower()
    return any(h in v for h in _PLACEHOLDER_HINTS) or len(set(v)) <= 2


# ---------------------------------------------------------------------------
# Static risk scan
# ---------------------------------------------------------------------------


def _scan_text(cfg: ReviewConfig, path: str, text: str, rules: list[dict]) -> list[dict]:
    findings: list[dict] = []
    tier = _tier_for(cfg, path)
    lines = text.splitlines()

    def add(rule_id, severity, lens, description, lineno, snippet, extra=None):
        findings.append({
            "id": _finding_id(rule_id, path, snippet if snippet != "<redacted>" else f"{lineno}"),
            "rule": rule_id, "severity": severity,
            "effective_severity": severity_by_reachability(severity, tier, cfg),
            "tier": tier, "lens": lens, "path": path, "line": lineno,
            "snippet": snippet[:160], "description": description, "found_by": "code_risk_scan",
            **(extra or {}),
        })

    compiled = [(r, re.compile(r["pattern"], re.MULTILINE)) for r in rules if r.get("pattern")]
    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith("#") and "noqa" not in stripped:
            continue
        for r, pat in compiled:
            if pat.search(line):
                add(r["id"], r.get("severity", "medium"), r.get("lens", "operations"), r.get("description", ""), i, stripped)
        for stype, srx, prefix in SECRET_SHAPES:
            m = re.search(srx, line)
            if not m:
                continue
            value = m.groupdict().get("val") or m.group(0)
            if stype == "credential-assignment" and _looks_placeholder(value):
                continue
            if stype == "bearer-literal" and _looks_placeholder(value):
                continue
            add("hardcoded-secret", "critical", "secrets handling", f"{stype} literal in source", i, "<redacted>",
                {"secret_type": stype, "shape": redact_shape(value, prefix)})
            break
    # Multi-line: bare except: pass
    for m in _BARE_EXCEPT_PASS.finditer(text):
        lineno = text.count("\n", 0, m.start()) + 1
        add("bare-except-pass", "low", "operations", "exception swallowed silently", lineno, m.group(0).splitlines()[0].strip())
    # Multi-line: mutating route without a gate in the handler head
    for i, line in enumerate(lines, 1):
        m = _MUTATING_DECORATOR.match(line)
        if not m:
            continue
        verb, args = m.group("verb").lower(), m.group("args")
        if verb == "route" and not re.search(r"methods\s*=\s*[\[(][^\])]*(?:POST|PUT|PATCH|DELETE)", args, re.IGNORECASE):
            continue
        window = _handler_window(lines, i - 1)
        if not _GATE_HINT.search(window):
            add("mutating-route-no-gate", "high", "agent authority", "state-changing route with no gate/auth hint in the handler head", i, line.strip())
    return findings


def code_risk_scan(cfg: ReviewConfig | None = None, files: dict[str, str] | None = None) -> dict:
    """Static scan of `files` ({path: text}) or the filesystem under cfg.roots:
    shell=True, subprocess from format strings, eval/exec, unsafe deserialisation,
    path traversal from request data, mutating routes without a gate, hard-coded
    secret shapes (type + location + redacted shape only), bare except: pass, and
    the rest of the active rule profile. Suppressions are applied and listed."""
    cfg = cfg or ReviewConfig()
    try:
        loaded, unreadable = _load_files(cfg, files)
    except Exception as exc:
        return {"error": f"could not load files: {exc}"}
    rules = cfg.rules()
    findings, suppressed = [], []
    for path, text in loaded.items():
        for f in _scan_text(cfg, path, text, rules):
            s = _suppressed(cfg, f["rule"], path)
            if s:
                suppressed.append({**f, "suppression": s.get("reason", "")})
            else:
                findings.append(f)
    findings.sort(key=lambda f: (SEVERITIES.index(f["effective_severity"]), f["path"], f["line"]))
    counts = {s: sum(1 for f in findings if f["effective_severity"] == s) for s in SEVERITIES}
    by_lens = {lens: sum(1 for f in findings if f["lens"] == lens) for lens in cfg.lenses}
    return {
        "scanned_at": _now_iso(), "profile": cfg.rule_profile, "files_scanned": len(loaded),
        "files": sorted(loaded), "unreadable": unreadable,
        "findings": findings, "suppressed": suppressed, "counts": counts, "by_lens": by_lens,
        "weighted_risk": round(sum(cfg.severity_weights.get(f["effective_severity"], 0) for f in findings), 1),
        "count_command": "python -m agentic.adversarial_review scan " + " ".join(cfg.roots),
    }


# ---------------------------------------------------------------------------
# Attack-surface map
# ---------------------------------------------------------------------------


def attack_surface_map(cfg: ReviewConfig | None = None, files: dict[str, str] | None = None) -> dict:
    """Routes (with an auth hint or not, and the reachability tier that implies),
    environment variables read, outbound hosts, listening ports and subprocess use,
    grouped by lens. Static; it maps what the code says, not what the edge allows."""
    cfg = cfg or ReviewConfig()
    try:
        loaded, unreadable = _load_files(cfg, files)
    except Exception as exc:
        return {"error": f"could not load files: {exc}"}
    routes, env_vars, hosts, ports, subprocess_sites = [], {}, {}, {}, []
    for path, text in loaded.items():
        lines = text.splitlines()
        for i, line in enumerate(lines, 1):
            m = _ROUTE_DECORATOR.match(line) or _EXPRESS_ROUTE.search(line)
            if m:
                verb = m.group("verb").upper()
                rest = m.groupdict().get("rest") or ""
                auth = bool(_GATE_HINT.search(rest + "\n" + _handler_window(lines, i - 1)))
                routes.append({"path": m.group("path"), "method": verb, "file": path, "line": i,
                               "auth_hint": auth, "mutating": verb in ("POST", "PUT", "PATCH", "DELETE") or "POST" in rest.upper(),
                               "tier": "authenticated" if auth else "internet"})
            for em in _ENV_READ.finditer(line):
                name = em.group("name") or em.group("name2")
                env_vars.setdefault(name, []).append(f"{path}:{i}")
            for um in _URL.finditer(line):
                hosts.setdefault(um.group("host"), []).append(f"{path}:{i}")
            for pm in _PORT.finditer(line):
                port = pm.group("port") or pm.group("port2")
                ports.setdefault(port, []).append(f"{path}:{i}")
            if re.search(r"\bsubprocess\.\w+\(|\bos\.system\(|\bos\.popen\(", line):
                subprocess_sites.append(f"{path}:{i}")
    unauth_mutating = [r for r in routes if r["mutating"] and not r["auth_hint"]]
    return {
        "mapped_at": _now_iso(), "files_scanned": len(loaded), "unreadable": unreadable,
        "routes": routes, "unauthenticated_mutating_routes": unauth_mutating,
        "env_vars": env_vars, "outbound_hosts": hosts, "ports": ports, "subprocess_sites": subprocess_sites,
        "by_lens": {
            "auth/tiers": {"routes": len(routes), "without_auth_hint": sum(1 for r in routes if not r["auth_hint"])},
            "secrets handling": {"env_vars_read": len(env_vars)},
            "agent authority": {"subprocess_sites": len(subprocess_sites), "unauthenticated_mutating_routes": len(unauth_mutating)},
            "supply chain": {"outbound_hosts": len(hosts)},
            "network edge": {"ports": sorted(ports)},
            "data isolation": {}, "operations": {},
        },
        "count_command": "python -m agentic.adversarial_review surface " + " ".join(cfg.roots),
    }


# ---------------------------------------------------------------------------
# Prior-finding re-validation
# ---------------------------------------------------------------------------


def prior_findings_revalidate(prior: list[dict], scan: dict, cfg: ReviewConfig | None = None) -> dict:
    """Every RESOLVED label is wrong until disproved. prior: [{id?, rule, path,
    status: RESOLVED|OPEN, ...}]. A prior finding is STILL-RESOLVED only when its
    path was scanned with its rule active and nothing matched; REOPENED when it
    matched again; STILL-OPEN when it was open and still matches; NEEDS-HUMAN-REVIEW
    when the scan could not have disproved it (path not scanned, rule not in the
    profile). Current findings nobody recorded before are NEW-FINDING."""
    cfg = cfg or ReviewConfig()
    scanned = set(scan.get("files", []))
    rule_ids = {r["id"] for r in cfg.rules()} | {"hardcoded-secret", "bare-except-pass", "mutating-route-no-gate"}
    current = scan.get("findings", [])
    by_key: dict[tuple, list[dict]] = {}
    for f in current:
        by_key.setdefault((f["rule"], f["path"]), []).append(f)
    matched_ids, out = set(), []
    for p in prior or []:
        key = (p.get("rule"), p.get("path"))
        hits = by_key.get(key, [])
        status = str(p.get("status", "OPEN")).upper()
        for h in hits:
            matched_ids.add(h["id"])
        if p.get("path") not in scanned:
            label, why = "NEEDS-HUMAN-REVIEW", "path not in this scan; the prior label is not disproved"
        elif p.get("rule") not in rule_ids:
            label, why = "NEEDS-HUMAN-REVIEW", "rule not in the active profile; the prior label is not disproved"
        elif hits and status == "RESOLVED":
            label, why = "REOPENED", f"{len(hits)} current match(es)"
        elif hits:
            label, why = "STILL-OPEN", f"{len(hits)} current match(es)"
        elif status == "RESOLVED":
            label, why = "STILL-RESOLVED", "path scanned with the rule active; no match"
        else:
            label, why = "NEEDS-HUMAN-REVIEW", "open finding not reproduced by the scan"
        out.append({**p, "label": label, "why": why, "current": [h["id"] for h in hits]})
    for f in current:
        if f["id"] not in matched_ids:
            out.append({"id": f["id"], "rule": f["rule"], "path": f["path"], "line": f["line"], "label": "NEW-FINDING",
                        "why": "no prior record", "severity": f["effective_severity"]})
    counts = {lab: sum(1 for o in out if o["label"] == lab) for lab in REVALIDATION_LABELS}
    return {"items": out, "counts": counts, "total": len(out),
            "principle": "every RESOLVED label is wrong until disproved",
            "count_command": "python -m agentic.adversarial_review revalidate <prior.json> <root...>"}


# ---------------------------------------------------------------------------
# Probe plan (read-mostly, bounded)
# ---------------------------------------------------------------------------


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def pentest_probe_plan(targets: list[dict], cfg: ReviewConfig | None = None, confirmed: bool = False) -> dict:
    """Plan (and, with confirmed=True and an allowlisted host, run) bounded probes.
    targets: [{url, method?: GET, auth_expected?: True, name?}]. Per endpoint at most
    cfg.max_requests_per_endpoint requests: (1) an unauthenticated GET, expected to be
    refused when auth_expected; (2) for a mutating method, ONE write probe that cannot
    succeed as a write -- a malformed JSON body, or the all-zero id substituted for
    `{id}` in the URL. No retries, no fuzzing, no other bodies. A 2xx to either probe
    is a finding. Requires cfg.http(method, url, body, headers, timeout) -> {status}."""
    cfg = cfg or ReviewConfig()
    plan, blocked_targets = [], []
    for t in targets or []:
        url = str(t.get("url", ""))
        method = str(t.get("method", "GET")).upper()
        host = _host(url)
        probes = [{"n": 1, "method": "GET", "url": url, "body": None, "headers": {},
                   "expect": "401/403" if t.get("auth_expected", True) else "any", "kind": "unauthenticated-read"}]
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            if "{id}" in url:
                probes.append({"n": 2, "method": method, "url": url.replace("{id}", ZERO_ID), "body": None, "headers": {},
                               "expect": "4xx", "kind": "all-zero-id"})
            else:
                probes.append({"n": 2, "method": method, "url": url, "body": MALFORMED_BODY,
                               "headers": {"Content-Type": "application/json"}, "expect": "4xx", "kind": "malformed-body"})
        probes = probes[: max(0, cfg.max_requests_per_endpoint)]
        entry = {"name": t.get("name") or url, "url": url, "host": host, "method": method,
                 "allowlisted": host in {h.lower() for h in cfg.target_allowlist}, "probes": probes}
        if not entry["allowlisted"]:
            blocked_targets.append(host or url)
        plan.append(entry)
    boundaries = {"max_requests_per_endpoint": cfg.max_requests_per_endpoint, "retries": 0, "fuzzing": False,
                  "writes": "malformed body or all-zero id only; a write that succeeds is a finding, never a goal",
                  "allowlist": list(cfg.target_allowlist)}
    out = {"boundaries": boundaries, "targets": plan, "blocked_targets": sorted(set(blocked_targets)),
           "count_command": "pentest_probe_plan: len(targets)"}
    if not confirmed:
        _audit("PENTEST_PROBE_INTERCEPT", {"targets": len(plan)})
        return {"blocked": True, "reason": "active probing needs confirmed=True and an allowlisted target host; this is the plan", "plan": out}
    runnable = [t for t in plan if t["allowlisted"]]
    if not runnable:
        _audit("PENTEST_PROBE_BLOCKED", {"targets": len(plan), "reason": "no allowlisted target"})
        return {"blocked": True, "reason": "no target host is in cfg.target_allowlist", "plan": out}
    if not cfg.http:
        return {"error": "cfg.http is not set; nothing can be probed", "plan": out}
    results, findings, requests_made = [], [], {}
    for t in runnable:
        for p in t["probes"]:
            if requests_made.get(t["url"], 0) >= cfg.max_requests_per_endpoint:
                break
            requests_made[t["url"]] = requests_made.get(t["url"], 0) + 1
            try:
                r = cfg.http(p["method"], p["url"], p["body"], p["headers"], cfg.probe_timeout_s) or {}
                status = int(r.get("status", 0))
                err = None
            except Exception as exc:        # one attempt; never retried
                status, err = None, f"{exc.__class__.__name__}: {exc}"
            verdict = "error" if err else ("FINDING" if (200 <= (status or 0) < 300 and p["expect"] != "any") else "as-expected")
            rec = {"target": t["name"], "probe": p["kind"], "method": p["method"], "status": status, "expect": p["expect"], "verdict": verdict, "error": err}
            results.append(rec)
            if verdict == "FINDING":
                sev = "critical" if p["kind"] != "unauthenticated-read" else "high"
                findings.append({"id": _finding_id("probe-" + p["kind"], t["url"], p["method"]), "rule": "probe-" + p["kind"],
                                 "severity": sev, "effective_severity": sev, "tier": "internet", "lens": "auth/tiers",
                                 "path": t["url"], "line": 0, "snippet": f"{p['method']} -> {status}", "found_by": "pentest_probe_plan",
                                 "description": "endpoint accepted a request it should have refused"})
    jsonl_append(_ledger(cfg), {"event": "probe_run", "targets": len(runnable), "requests": sum(requests_made.values()), "findings": len(findings)})
    _audit("PENTEST_PROBE_RUN", {"targets": len(runnable), "requests": sum(requests_made.values()), "findings": len(findings)})
    return {**out, "ran": True, "results": results, "findings": findings, "requests_made": requests_made,
            "skipped_not_allowlisted": out["blocked_targets"]}


# ---------------------------------------------------------------------------
# Confirmation by fresh agents
# ---------------------------------------------------------------------------


def review_confirm(findings: list[dict], confirmations: dict[str, dict]) -> dict:
    """confirmations: {finding_id: {reproduced: bool|None, evidence: runtime|code|
    configuration, by: agent name}}. CONFIRMED when reproduced by someone other than
    the finder from runtime or code; EVIDENCED-FROM-CONFIGURATION when the proof is
    configuration only; LIKELY-FALSE-POSITIVE when the confirmer could not reproduce
    it; NEEDS-HUMAN-REVIEW otherwise (no confirmation, undecided, or self-confirmed)."""
    out = []
    for f in findings or []:
        c = (confirmations or {}).get(f["id"]) or {}
        by = c.get("by")
        if not c or c.get("reproduced") is None or (by and by == f.get("found_by")):
            lab = "NEEDS-HUMAN-REVIEW"
        elif c.get("reproduced") is False:
            lab = "LIKELY-FALSE-POSITIVE"
        elif str(c.get("evidence", "")).lower().startswith("config"):
            lab = "EVIDENCED-FROM-CONFIGURATION"
        else:
            lab = "CONFIRMED"
        out.append({**f, "confirmation": lab, "confirmed_by": by, "confirmation_note": c.get("note")})
    counts = {lab: sum(1 for o in out if o["confirmation"] == lab) for lab in CONFIRMATION_LABELS}
    return {"findings": out, "counts": counts, "total": len(out), "count_command": "review_confirm: len(findings)"}


# ---------------------------------------------------------------------------
# Supervisory stage: fed only the previous report
# ---------------------------------------------------------------------------


def review_supervisory_labels(previous_report: dict, rechecks: dict[str, dict]) -> dict:
    """Independent re-derivation over the previous report's findings and nothing
    else. rechecks: {finding_id: {reproduced: bool|None, resolved_since: bool,
    note?}}. Labels: CONFIRMED-BY-INDEPENDENT-RECHECK / COULD-NOT-REPRODUCE /
    RESOLVED-SINCE-REPORT / NEEDS-HUMAN-REVIEW."""
    findings = (previous_report or {}).get("findings") or []
    out = []
    for f in findings:
        r = (rechecks or {}).get(f.get("id")) or {}
        if not r:
            lab = "NEEDS-HUMAN-REVIEW"
        elif r.get("resolved_since"):
            lab = "RESOLVED-SINCE-REPORT"
        elif r.get("reproduced") is True:
            lab = "CONFIRMED-BY-INDEPENDENT-RECHECK"
        elif r.get("reproduced") is False:
            lab = "COULD-NOT-REPRODUCE"
        else:
            lab = "NEEDS-HUMAN-REVIEW"
        out.append({**f, "supervisory": lab, "supervisory_note": r.get("note")})
    counts = {lab: sum(1 for o in out if o["supervisory"] == lab) for lab in SUPERVISORY_LABELS}
    return {"findings": out, "counts": counts, "total": len(out), "fed_only": ["previous_report"],
            "count_command": "review_supervisory_labels: len(previous_report.findings)"}


# ---------------------------------------------------------------------------
# Diff against the ledger
# ---------------------------------------------------------------------------


def review_findings_diff(findings: list[dict], cfg: ReviewConfig | None = None, record: bool = True) -> dict:
    """Compare the current findings with the last snapshot in the 0600 JSONL ledger
    (adversarial-findings.jsonl): new, resolved (gone), persisting. With record=True
    the current snapshot is appended. Snapshots carry no secret values: secret
    findings are stored as type + location + shape only."""
    cfg = cfg or ReviewConfig()
    path = _ledger(cfg)
    snapshots = [r for r in jsonl_read(path) if r.get("event") == "snapshot"]
    prev = snapshots[-1] if snapshots else None
    prev_ids = {f["id"]: f for f in (prev or {}).get("findings", [])}
    cur_ids = {f["id"]: f for f in findings or []}
    slim = lambda f: {k: f.get(k) for k in ("id", "rule", "severity", "effective_severity", "tier", "lens", "path", "line", "secret_type", "shape") if k in f}
    new = [slim(f) for i, f in cur_ids.items() if i not in prev_ids]
    resolved = [slim(f) for i, f in prev_ids.items() if i not in cur_ids]
    persisting = [slim(f) for i, f in cur_ids.items() if i in prev_ids]
    if record:
        jsonl_append(path, {"event": "snapshot", "findings": [slim(f) for f in cur_ids.values()], "count": len(cur_ids)})
    return {"ledger": str(path), "previous_snapshot_ts": (prev or {}).get("ts"), "new": new, "resolved": resolved,
            "persisting": persisting, "counts": {"new": len(new), "resolved": len(resolved), "persisting": len(persisting)},
            "recorded": record, "count_command": "review_findings_diff: counts"}


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def review_report(scan: dict, surface: dict | None = None, revalidation: dict | None = None, confirmation: dict | None = None,
                  supervisory: dict | None = None, probes: dict | None = None, cfg: ReviewConfig | None = None) -> dict:
    """The report: counts with the command that produced them, findings by severity
    and lens, secret findings as type + location + redacted shape, probe boundaries,
    and the investor-grade section: each claim with its proof and its caveat, and
    what this review does not let anyone claim."""
    cfg = cfg or ReviewConfig()
    findings = list(scan.get("findings", [])) + list((probes or {}).get("findings", []))
    by_sev = {s: [f for f in findings if f.get("effective_severity") == s] for s in SEVERITIES}
    secrets = [{"type": f.get("secret_type"), "path": f["path"], "line": f["line"], "shape": f.get("shape")}
               for f in findings if f.get("rule") == "hardcoded-secret"]
    conf_counts = (confirmation or {}).get("counts", {})
    confirmed_n = conf_counts.get("CONFIRMED", 0) + conf_counts.get("EVIDENCED-FROM-CONFIGURATION", 0)
    n_files = scan.get("files_scanned", 0)
    claims = []
    def claim(text, proof, caveat):
        claims.append({"claim": text, "proof": proof, "caveat": caveat})
    if not secrets:
        claim(f"No hard-coded secret shapes in the {n_files} scanned files.", scan.get("count_command"),
              "Static shapes only (AWS/GitHub/Slack/JWT/bearer/private-key/credential assignments); encrypted or encoded secrets and secrets in unscanned paths are out of scope.")
    else:
        claim(f"{len(secrets)} hard-coded secret shape(s) found and reported by type, location and shape only.", scan.get("count_command"),
              "Values were never recorded; rotation is the operator's decision.")
    unauth = (surface or {}).get("unauthenticated_mutating_routes", [])
    if surface is not None:
        claim("Every mutating route carries an auth/gate hint." if not unauth else f"{len(unauth)} mutating route(s) carry no auth/gate hint.",
              surface.get("count_command"), "A hint in the handler head, not a proof of enforcement; the edge in front of the service was not exercised.")
    if revalidation:
        claim(f"{revalidation['counts'].get('STILL-RESOLVED', 0)} prior finding(s) re-validated as still resolved; {revalidation['counts'].get('REOPENED', 0)} reopened.",
              revalidation.get("count_command"), "Only findings whose path and rule were in this scan could be disproved; the rest are NEEDS-HUMAN-REVIEW.")
    if confirmation:
        claim(f"{confirmed_n} of {confirmation.get('total', 0)} finding(s) confirmed by a second agent.", confirmation.get("count_command"),
              "LIKELY-FALSE-POSITIVE items are not absent; they are unreproduced.")
    if probes and probes.get("ran"):
        claim(f"{sum(probes.get('requests_made', {}).values())} bounded probe request(s) across {len(probes.get('results', []))} probe(s); {len(probes.get('findings', []))} finding(s).",
              "pentest_probe_plan results", f"At most {cfg.max_requests_per_endpoint} requests per endpoint, no retries, no fuzzing; a clean probe is not a clean endpoint.")
    what_not_to_claim = [
        "That the system is secure, or free of vulnerabilities: this review covers listed lenses with static rules and at most a few bounded requests.",
        "Anything about runtime behaviour from the static scan alone.",
        "That endpoints not in the probe plan are protected.",
        "That a prior RESOLVED finding is resolved unless it is labeled STILL-RESOLVED here.",
        "That a NEEDS-HUMAN-REVIEW or LIKELY-FALSE-POSITIVE item is closed.",
        "That no secret exists: only secret shapes in scanned text were checked.",
    ]
    report = {
        "generated_at": _now_iso(),
        "summary": {
            "files_scanned": {"value": n_files, "command": scan.get("count_command")},
            "findings": {"value": len(findings), "command": scan.get("count_command")},
            "by_severity": {"value": {s: len(v) for s, v in by_sev.items()}, "command": scan.get("count_command")},
            "by_lens": {"value": scan.get("by_lens", {}), "command": scan.get("count_command")},
            "revalidation": {"value": (revalidation or {}).get("counts"), "command": (revalidation or {}).get("count_command")},
            "confirmation": {"value": conf_counts, "command": (confirmation or {}).get("count_command")},
            "supervisory": {"value": (supervisory or {}).get("counts"), "command": (supervisory or {}).get("count_command")},
        },
        "findings_by_severity": {s: [{k: f.get(k) for k in ("id", "rule", "lens", "path", "line", "tier", "description", "secret_type", "shape") if k in f} for f in v] for s, v in by_sev.items() if v},
        "secret_findings": secrets,
        "boundaries": (probes or {}).get("boundaries") or (probes or {}).get("plan", {}).get("boundaries") or
                      {"max_requests_per_endpoint": cfg.max_requests_per_endpoint, "retries": 0, "fuzzing": False},
        "severity_ranking": {"tiers_most_reachable_first": cfg.reachability_tiers, "weights": cfg.severity_weights},
        "investor_grade": {"claims": claims, "what_not_to_claim": what_not_to_claim},
        "published": False,
    }
    jsonl_append(_ledger(cfg), {"event": "report", "findings": len(findings), "by_severity": report["summary"]["by_severity"]["value"]})
    _audit("REVIEW_REPORT", {"findings": len(findings), "secrets": len(secrets)})
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """python -m agentic.adversarial_review scan <root...>
                                            surface <root...>
                                            revalidate <prior.json> <root...>"""
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in ("scan", "surface", "revalidate"):
        print(main.__doc__, file=sys.stderr)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "revalidate":
        prior = json.loads(Path(rest[0]).read_text())
        cfg = ReviewConfig(roots=rest[1:] or ["."])
        r = prior_findings_revalidate(prior, code_risk_scan(cfg), cfg)
        print(json.dumps({"counts": r["counts"], "total": r["total"], "count_command": r["count_command"]}))
        return 0
    cfg = ReviewConfig(roots=rest or ["."])
    if cmd == "scan":
        r = code_risk_scan(cfg)
        print(json.dumps({"files_scanned": r["files_scanned"], "counts": r["counts"], "by_lens": r["by_lens"], "count_command": r["count_command"]}))
        return 0
    r = attack_surface_map(cfg)
    print(json.dumps({"files_scanned": r["files_scanned"], "routes": len(r["routes"]), "by_lens": r["by_lens"], "count_command": r["count_command"]}, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
