"""
server.py -- FastMCP entry point for agentic-management-tooling-mcp.

66 always-on tools across four capability namespaces, +3 LinkedIn tools when
intelligence/linkedin_analysis.py is present (69 registered), +8 more
declared behind unimplemented intelligence/ sub-modules (see below), and
6 prompts (the adversarial assurance procedures):
  agentic/       Safety rails, API budget, session state, async ops,
                 entity watchlists, go/no-go scoring, health monitoring,
                 adversarial doc refresh, adversarial review (pen test),
                 assurance sweeps.
  tools/         Public-API operational data tools.
  intelligence/  LinkedIn (linkedin_analysis.py, live as of 2026-07-27),
                 mobility (mobility_intelligence.py, not yet implemented),
                 and coverage (coverage_intelligence.py, not yet implemented)
                 analysis. Each sub-module is gated independently -- one
                 being unimplemented doesn't block the others.
  gig_mobility/  Gig platform normalization and demand intelligence.

Transport:
  python server.py                 # stdio (Claude Desktop / MCP clients)
  python server.py --transport sse # SSE for remote clients

Requires:
  AGENTIC_MCP_STATE_DIR env var set before startup.
"""

import sys
from mcp.server.fastmcp import FastMCP

# Validate state dir at startup -- exits with clear message if unset
from config import get_state_dir
_state_dir = get_state_dir(confirm=True)

# ---------------------------------------------------------------------------
# Agentic management tools
# ---------------------------------------------------------------------------
from agentic.guardrails      import mutation_gate, model_routing_check, data_resolution_gate
from agentic.api_budget      import api_cost_estimate, api_budget_check, api_budget_reset, pricing_registry_update
from agentic.session_state   import session_snapshot_save, session_snapshot_restore, session_snapshot_age
from agentic.health_monitor  import http_health_check, feed_freshness_audit, stack_health_status
from agentic.async_ops       import trigger_poll, idempotency_check
from agentic.entity_watchlist import watchlist_add, watchlist_remove, watchlist_get, watchlist_check
from agentic.go_nogo         import readiness_score
from agentic.link_capacity   import link_ramp_run, link_assessment

# ---------------------------------------------------------------------------
# Operational data tools (public APIs)
# ---------------------------------------------------------------------------
from tools.aviation_weather import get_metar, get_taf, get_pirep
from tools.faa_tfr          import get_active_tfrs
from tools.nws_alerts       import get_nws_alerts, get_nws_forecast
from tools.flight_track     import track_flight_by_callsign, track_flight_by_registration, track_flight_by_hex
from tools.train_status     import get_train_status, get_train_delay
from tools.airport_arrivals import get_airport_arrivals

# ---------------------------------------------------------------------------
# Adversarial assurance tools (doc refresh, pen-test review, sweeps)
# ---------------------------------------------------------------------------
from agentic import doc_refresh_audit as _doc
from agentic import adversarial_review as _rev
from agentic import assurance_sweep as _sweep

# ---------------------------------------------------------------------------
# Intelligence tools (optional -- each sub-domain loaded independently, so
# one unimplemented module doesn't block the others. Split 2026-07-27 --
# previously all three lived behind one try/except, so linkedin_analysis
# alone existing wouldn't have been enough to light up its 3 tools; mobility
# and coverage remain unimplemented (no source module yet, deliberately
# deferred -- see README's intelligence/ section) and stay unavailable
# without affecting linkedin.
# ---------------------------------------------------------------------------
import logging as _log

_linkedin_available = False
try:
    from intelligence.linkedin_analysis import linkedin_network_breakdown, linkedin_content_analysis, linkedin_engagement_patterns
    _linkedin_available = True
except ImportError:
    _log.getLogger("agentic_mcp").warning("intelligence/linkedin_analysis.py not implemented -- 3 LinkedIn tools unavailable")

_mobility_intel_available = False
try:
    from intelligence.mobility_intelligence import mobility_security_brief, mobility_marketing_brief, mobility_emergency_correlate, mobility_outage_supplement
    _mobility_intel_available = True
except ImportError:
    _log.getLogger("agentic_mcp").warning("intelligence/mobility_intelligence.py not implemented -- 4 mobility-intelligence tools unavailable")

_coverage_intel_available = False
try:
    from intelligence.coverage_intelligence import coverage_load_opencellid, coverage_grid_overlay, coverage_gap_analysis, coverage_provider_comparison
    _coverage_intel_available = True
except ImportError:
    _log.getLogger("agentic_mcp").warning("intelligence/coverage_intelligence.py not implemented -- 4 coverage tools unavailable")

# ---------------------------------------------------------------------------
# Gig mobility tools
# ---------------------------------------------------------------------------
from gig_mobility.geo_utils    import latlon_to_maidenhead, maidenhead_to_bbox, latlon_to_utm, reverse_geocode
from gig_mobility.gig_analysis import (
    gig_normalize_export, gig_revenue_analysis, gig_cluster_analysis,
    gig_availability_heatmap, gig_network_anomaly_detect,
    gig_cuisine_normalize, gig_neighborhood_demand_pattern, gig_restaurant_time_analysis,
)
from gig_mobility.sdk_traffic  import sdk_traffic_report, sdk_traffic_markdown

# ---------------------------------------------------------------------------
# FastMCP server
# ---------------------------------------------------------------------------

mcp = FastMCP(
    "agentic-management-tooling-mcp",
    instructions=(
        "Vendor-agnostic agentic management tools. "
        "Covers: safety rails (SR1/SR2), API budget tracking, session state "
        "persistence, async operation lifecycle, entity watchlists, go/no-go "
        "scoring, HTTP and stack health monitoring, adversarial documentation "
        "refresh (docs are claims; the live system is the truth), adversarial "
        "read-mostly pen-test review with hard request boundaries, assurance "
        "sweeps that sequence the two with checkpoints and rollout gating "
        "(six prompts: adversarial_doc_refresh, adversarial_pentest, "
        "assurance_sweep*), flight and train tracking, weather, "
        "FAA TFRs, LinkedIn export analysis, gig platform export normalization, "
        "mobility and coverage intelligence. "
        "Geographic tools default to 6-char Maidenhead resolution. "
        "Finer resolution requires attestation via data_resolution_gate."
    ),
)

# ── Agentic: Safety rails ───────────────────────────────────────────────────

@mcp.tool()
def mutation_gate_tool(method: str, url: str, payload: dict = None, confirmed: bool = False, idempotent: bool = False) -> dict:
    """SR1: Block any state-changing API call until confirmed=True is explicit. Logs every intercept."""
    return mutation_gate(method, url, payload, confirmed, idempotent)

@mcp.tool()
def model_routing_check_tool(estimated_input_tokens: int, estimated_output_tokens: int, task_type: str, budget_remaining: float, force_tier: str = None) -> dict:
    """SR2: Recommend model tier (any provider) based on task type and remaining budget."""
    return model_routing_check(estimated_input_tokens, estimated_output_tokens, task_type, budget_remaining, force_tier)

@mcp.tool()
def data_resolution_gate_tool(requested_precision: int, data_source: str, own_data: bool = False, pre_sanitized: bool = False) -> dict:
    """Hard guardrail: Maidenhead precision >= 8 requires own_data + pre_sanitized attestation or fails."""
    return data_resolution_gate(requested_precision, data_source, own_data, pre_sanitized)

# ── Agentic: Link capacity (measured transfer caps) ─────────────────────────

@mcp.tool()
def link_ramp_run_tool(command: str, direction: str = "up", iface: str = "eth0", caps_mb_s: list[float] = None,
                       phase_seconds: float = 600, latency_host: str = None, latency_max_ms: float = None,
                       probe_command: str = None, probe_max_value: float = None, ledger: str = "",
                       confirmed: bool = False) -> dict:
    """Mutation-gated. Run YOUR transfer ("{cap}" = MB/s cap) in phases at rising caps while health probes
    watch the live traffic; stops raising on degradation or when the link is the limit. Needs >=1 probe.
    Without confirmed=True returns the plan only."""
    return link_ramp_run(command, direction, iface, caps_mb_s, phase_seconds, latency_host, latency_max_ms,
                         probe_command, probe_max_value, ledger, confirmed)

@mcp.tool()
def link_assessment_tool(ledger: str = "", headroom: float = 0.8) -> dict:
    """Read-only. Recommended upload/download caps from measured ramps, plus flags: latency inflation
    (bufferbloat), burst-then-police (provider policer), variable throughput / time-of-day variance
    (shared, multi-tenant link)."""
    return link_assessment(ledger, headroom)

# ── Agentic: API budget ──────────────────────────────────────────────────────

@mcp.tool()
def api_cost_estimate_tool(provider: str, model_id: str, input_tokens: int, output_tokens: int) -> dict:
    """Estimate LLM call cost from the user-maintained vendor-agnostic pricing registry."""
    return api_cost_estimate(provider, model_id, input_tokens, output_tokens)

@mcp.tool()
def api_budget_check_tool(session_id: str, cost_to_add: float, ceiling: float) -> dict:
    """Track cumulative session spend against a configurable ceiling."""
    return api_budget_check(session_id, cost_to_add, ceiling)

@mcp.tool()
def api_budget_reset_tool(session_id: str) -> dict:
    """Reset a session cost accumulator."""
    return api_budget_reset(session_id)

@mcp.tool()
def pricing_registry_update_tool(provider: str, model_id: str, input_per_mtok: float, output_per_mtok: float, notes: str = "") -> dict:
    """Add or update a provider/model pricing entry at runtime."""
    return pricing_registry_update(provider, model_id, input_per_mtok, output_per_mtok, notes)

# ── Agentic: Session state ──────────────────────────────────────────────────

@mcp.tool()
def session_snapshot_save_tool(snapshot_key: str, endpoints: list[dict], timeout_seconds: float = 10.0) -> dict:
    """Poll caller-supplied HTTP endpoints and save a named JSON snapshot for context restore."""
    return session_snapshot_save(snapshot_key, endpoints, timeout_seconds)

@mcp.tool()
def session_snapshot_restore_tool(snapshot_key: str) -> dict:
    """Restore a named snapshot with age metadata. Use after a context reset."""
    return session_snapshot_restore(snapshot_key)

@mcp.tool()
def session_snapshot_age_tool(snapshot_key: str) -> dict:
    """Return how old a snapshot is in seconds without loading the full data."""
    return session_snapshot_age(snapshot_key)

# ── Agentic: Health monitoring ──────────────────────────────────────────────

@mcp.tool()
def http_health_check_tool(url: str, expected_status: int = 200, timeout_seconds: float = 10.0, bearer_token: str = None) -> dict:
    """HTTP GET health check against any URL. Returns health, status code, and latency."""
    return http_health_check(url, expected_status, timeout_seconds, bearer_token)

@mcp.tool()
def feed_freshness_audit_tool(feeds: list[dict]) -> dict:
    """Audit a list of data feeds for staleness. Each feed: {name, url, timestamp_field_path, threshold_seconds}."""
    return feed_freshness_audit(feeds)

@mcp.tool()
def stack_health_status_tool(base_url: str = None, services: dict = None, status_path: str = None, bearer_token: str = None, timeout_seconds: float = None) -> dict:
    """Whole-stack health in one call: one HTTP check per named service URL ({name: url}) plus an optional
    JSON status record (status_path, absolute or relative to base_url; bearer_token if it needs one).
    Defaults come from the AGENTIC_MCP_STACK_HEALTH env var (JSON: base_url, services, status_path), else
    just <base_url>/healthz with base_url http://127.0.0.1:8000. Nothing deployment-specific is built in."""
    return stack_health_status(base_url, services, status_path, bearer_token, timeout_seconds)

# ── Agentic: Async ops ───────────────────────────────────────────────────────

@mcp.tool()
def trigger_poll_tool(status_url: str, trigger_id: str, outcome_field: str, success_values: list[str], failure_values: list[str], timeout_seconds: float = 60.0, poll_interval_seconds: float = 5.0, bearer_token: str = None) -> dict:
    """Poll a status URL until a field reaches a terminal value. Generalizes 202-style async APIs."""
    return trigger_poll(status_url, trigger_id, outcome_field, success_values, failure_values, timeout_seconds, poll_interval_seconds, bearer_token)

@mcp.tool()
def idempotency_check_tool(operation_key: str, ttl_seconds: int = 300) -> dict:
    """Prevent double-fire on non-idempotent operations. Returns allowed=False within TTL."""
    return idempotency_check(operation_key, ttl_seconds)

# ── Agentic: Entity watchlist ────────────────────────────────────────────────

@mcp.tool()
def watchlist_add_tool(list_name: str, entry: str) -> dict:
    """Add an entry to a named watchlist (flights, clients, tail numbers, etc.)."""
    return watchlist_add(list_name, entry)

@mcp.tool()
def watchlist_remove_tool(list_name: str, entry: str) -> dict:
    """Remove an entry from a named watchlist."""
    return watchlist_remove(list_name, entry)

@mcp.tool()
def watchlist_get_tool(list_name: str) -> dict:
    """Return all entries on a named watchlist."""
    return watchlist_get(list_name)

@mcp.tool()
def watchlist_check_tool(list_name: str, entry: str) -> dict:
    """Check whether a specific entry is on a named watchlist."""
    return watchlist_check(list_name, entry)

# ── Agentic: Go/no-go ────────────────────────────────────────────────────────

@mcp.tool()
def readiness_score_tool(factors: list[dict]) -> dict:
    """Multi-factor go/no-go scoring. Each factor: {name, value, threshold, weight, invert, marginal_band}."""
    return readiness_score(factors)

# ── Agentic: Adversarial doc refresh ────────────────────────────────────────
# Docs are claims; the live system and the code are the only truth. Pure
# functions over text; the server-level wrappers read files and run the
# preflight commands without a shell.

def _doc_cfg(exclusion_patterns=None, forbidden_terms=None, staleness_days=90, claim_profile="generic") -> _doc.DocAuditConfig:
    import shlex, subprocess
    def run_command(cmd: str) -> dict:
        r = subprocess.run(shlex.split(cmd), capture_output=True, text=True, timeout=30)
        return {"rc": r.returncode, "stdout": r.stdout, "stderr": r.stderr}
    return _doc.DocAuditConfig(
        exclusion_patterns=exclusion_patterns or list(_doc.DEFAULT_EXCLUSION_PATTERNS),
        forbidden_terms=forbidden_terms or [], staleness_days=staleness_days, claim_profile=claim_profile,
        run_command=run_command,
    )

@mcp.tool()
def doc_claims_extract_tool(path: str, text: str = None, forbidden_terms: list[str] = None, claim_profile: str = "generic") -> dict:
    """Statements in a document that assert current state (struck-through text and fenced code are not claims),
    with the subjects each names: counts, ports, versions, intervals, paths, env vars, dates. Reads `path`
    unless `text` is given. Counts come with the command that reproduces them."""
    try:
        body = text if text is not None else open(path).read()
    except OSError as exc:
        return {"error": f"cannot read {path}: {exc}"}
    return _doc.doc_claims_extract(body, path, _doc_cfg(forbidden_terms=forbidden_terms, claim_profile=claim_profile))

@mcp.tool()
def doc_truthset_build_tool(facts: dict, fact_commands: dict = None, repo_root: str = ".") -> dict:
    """Preflight (HEAD commit, time, committed-vs-running check via a `running_commit` fact) plus the truth
    set from the system only. `facts`: {gatherer: {key: value}} gathered WITHOUT reading any document.
    `fact_commands`: {name: argv list}, run without a shell from repo_root; JSON stdout becomes that
    gatherer's facts, other stdout is kept as {"stdout": text}. Blind: nothing here opens a doc."""
    import json as _j, os as _os, subprocess
    gatherers = {}
    for name, argv in (fact_commands or {}).items():
        if not isinstance(argv, list) or not argv:
            return {"error": f"fact_commands[{name!r}] must be a non-empty argv list"}
        def _run(argv=argv):
            r = subprocess.run([str(a) for a in argv], capture_output=True, text=True, timeout=60, cwd=repo_root)
            try:
                out = _j.loads(r.stdout)
                return out if isinstance(out, dict) else {"value": out}
            except ValueError:
                return {"stdout": r.stdout.strip(), "rc": r.returncode}
        gatherers[name] = _run
    cfg = _doc_cfg()
    cfg.fact_gatherers = gatherers
    cwd = _os.getcwd()
    try:
        _os.chdir(repo_root)
        return _doc.doc_truthset_build(cfg, facts=facts)
    except OSError as exc:
        return {"error": str(exc)}
    finally:
        _os.chdir(cwd)

@mcp.tool()
def doc_claims_verify_tool(claims: list[dict], truthset: dict, staleness_days: int = 90) -> dict:
    """Label each claim against the truth set: HOLDS / CORRECTED / UNVERIFIED / NEEDS-OPERATOR-DECISION."""
    return _doc.doc_claims_verify(claims, truthset, _doc_cfg(staleness_days=staleness_days))

@mcp.tool()
def doc_rewrite_plan_tool(path: str, verified: dict, confirmed: bool = False) -> dict:
    """Read-only rewrite plan for one document: CORRECTED lines struck through with a dated correction,
    UNVERIFIED / NEEDS-OPERATOR-DECISION lines marked, HOLDS untouched. Writing needs confirmed=True."""
    try:
        text = open(path).read()
    except OSError as exc:
        return {"error": f"cannot read {path}: {exc}"}
    return _doc.doc_rewrite_plan(path, text, verified, _doc_cfg(), confirmed=confirmed)

@mcp.tool()
def doc_refute_round_tool(claims: list[dict], refutations: list[dict], history: list[dict] = None, exclusion_patterns: list[str] = None) -> dict:
    """Apply one blind refuter's verdicts ({claim_id, verdict: REFUTED|STANDS, evidence, evidence_source?,
    correction?}). Evidence from an excluded file is discarded. Done after two dry rounds in a row."""
    return _doc.doc_refute_round(claims, refutations, history, _doc_cfg(exclusion_patterns=exclusion_patterns))

@mcp.tool()
def doc_supervisory_labels_tool(claims: list[dict], rechecks: dict, exclusion_patterns: list[str] = None) -> dict:
    """Supervisory re-derivation: CONFIRMED-BY-INDEPENDENT-RECHECK / COULD-NOT-REPRODUCE / NEEDS-HUMAN-REVIEW /
    RESOLVED-SINCE-REPORT from {claim_id: {reproduced, resolved_since, source?, note?}}."""
    return _doc.doc_supervisory_labels(claims, rechecks, _doc_cfg(exclusion_patterns=exclusion_patterns))

@mcp.tool()
def doc_crossdoc_contradictions_tool(claim_sets: list[list[dict]]) -> dict:
    """The same subject stated with different values in different documents."""
    return _doc.doc_crossdoc_contradictions(claim_sets)

@mcp.tool()
def doc_defence_sheet_tool(verified: dict, rounds: list[dict] = None, supervisory: dict = None, contradictions: dict = None, truthset: dict = None) -> dict:
    """The hand-off sheet: every count with the command that produced it, open items, preflight; published=False."""
    return _doc.doc_defence_sheet(verified, rounds, supervisory, contradictions, truthset, _doc_cfg())

# ── Agentic: Adversarial review (pen test) ──────────────────────────────────
# Read-mostly and bounded: the request budget, zero retries, zero fuzzing and
# zero real writes are enforced in code, not asked of the agent.

def _review_cfg(roots=None, rule_profile="generic", suppressions=None, target_allowlist=None,
                max_requests_per_endpoint=2, reachability_tiers=None, tier_rules=None) -> _rev.ReviewConfig:
    import httpx
    def http(method, url, body, headers, timeout):
        with httpx.Client(timeout=timeout) as client:
            r = client.request(method, url, content=body, headers=headers or {})
        return {"status": r.status_code, "body_len": len(r.content)}
    cfg = _rev.ReviewConfig(roots=roots or ["."], rule_profile=rule_profile, suppressions=suppressions or [],
                            target_allowlist=target_allowlist or [], max_requests_per_endpoint=max_requests_per_endpoint, http=http)
    if reachability_tiers:
        cfg.reachability_tiers = reachability_tiers
    if tier_rules:
        cfg.tier_rules = tier_rules
    return cfg

@mcp.tool()
def code_risk_scan_tool(roots: list[str], rule_profile: str = "generic", suppressions: list[dict] = None,
                        reachability_tiers: list[str] = None, tier_rules: list[dict] = None) -> dict:
    """Static risk scan under roots: shell=True, subprocess from format strings, eval/exec, unsafe
    deserialisation, path traversal from request data, mutating routes without a gate, hard-coded secret
    shapes (type + location + redacted shape only), bare except: pass. Severity ranked by reachability tier."""
    return _rev.code_risk_scan(_review_cfg(roots, rule_profile, suppressions, reachability_tiers=reachability_tiers, tier_rules=tier_rules))

@mcp.tool()
def attack_surface_map_tool(roots: list[str]) -> dict:
    """Routes (with/without an auth hint), env vars read, outbound hosts, ports, subprocess sites, by lens."""
    return _rev.attack_surface_map(_review_cfg(roots))

@mcp.tool()
def prior_findings_revalidate_tool(prior: list[dict], roots: list[str], rule_profile: str = "generic") -> dict:
    """Re-scan and label prior findings ({rule, path, status: RESOLVED|OPEN}): STILL-RESOLVED / REOPENED /
    NEW-FINDING / STILL-OPEN / NEEDS-HUMAN-REVIEW. Every RESOLVED label is wrong until disproved."""
    cfg = _review_cfg(roots, rule_profile)
    scan = _rev.code_risk_scan(cfg)
    if scan.get("error"):
        return scan
    return _rev.prior_findings_revalidate(prior, scan, cfg)

@mcp.tool()
def pentest_probe_plan_tool(targets: list[dict], target_allowlist: list[str] = None, max_requests_per_endpoint: int = 2, confirmed: bool = False) -> dict:
    """Bounded probe plan for [{url, method?, auth_expected?, name?}]: at most N requests per endpoint, no
    retries, no fuzzing, write probes only with a malformed body or an all-zero id. Without confirmed=True
    returns the plan; running also needs every target host in target_allowlist."""
    return _rev.pentest_probe_plan(targets, _review_cfg(target_allowlist=target_allowlist, max_requests_per_endpoint=max_requests_per_endpoint), confirmed=confirmed)

@mcp.tool()
def review_confirm_tool(findings: list[dict], confirmations: dict) -> dict:
    """Fresh-agent confirmation: CONFIRMED / LIKELY-FALSE-POSITIVE / NEEDS-HUMAN-REVIEW / EVIDENCED-FROM-CONFIGURATION
    from {finding_id: {reproduced, evidence: runtime|code|configuration, by}}. Self-confirmation is not accepted."""
    return _rev.review_confirm(findings, confirmations)

@mcp.tool()
def review_supervisory_labels_tool(previous_report: dict, rechecks: dict) -> dict:
    """Supervisory stage fed only the previous report: CONFIRMED-BY-INDEPENDENT-RECHECK / COULD-NOT-REPRODUCE /
    NEEDS-HUMAN-REVIEW / RESOLVED-SINCE-REPORT."""
    return _rev.review_supervisory_labels(previous_report, rechecks)

@mcp.tool()
def review_findings_diff_tool(findings: list[dict], record: bool = True) -> dict:
    """New / resolved / persisting findings against the last snapshot in the 0600 ledger; records this one."""
    return _rev.review_findings_diff(findings, _review_cfg(), record=record)

@mcp.tool()
def review_report_tool(scan: dict, surface: dict = None, revalidation: dict = None, confirmation: dict = None,
                       supervisory: dict = None, probes: dict = None) -> dict:
    """The report: counts with their commands, findings by severity and lens, secrets as type + location +
    shape, boundaries, and the investor-grade claim / proof / caveat / what-not-to-claim section."""
    return _rev.review_report(scan, surface, revalidation, confirmation, supervisory, probes, _review_cfg())

# ── Agentic: Assurance sweeps ───────────────────────────────────────────────
# The agent is the runner: each call runs ONE stage from the stage result the
# agent produced with the tools above, then stops at the checkpoint.

def _sweep_cfg(sequence: str, auto_approve_checkpoints=False, rollout_confirmed=False, runners=None) -> _sweep.SweepConfig | dict:
    seq = _sweep.SEQUENCES.get(sequence)
    if seq is None:
        return {"error": f"unknown sequence {sequence!r}; one of {sorted(_sweep.SEQUENCES)}"}
    return _sweep.SweepConfig(sequence=seq, name=sequence, runners=runners or {},
                              auto_approve_checkpoints=auto_approve_checkpoints, rollout_confirmed=rollout_confirmed)

@mcp.tool()
def assurance_sweep_plan_tool(sequence: str = "pentest_first", auto_approve_checkpoints: bool = False, rollout_confirmed: bool = False) -> dict:
    """The stages of a sweep (pentest_first, docs_first, docs_first_revalidated, pentest_first_revalidated):
    what each receives (the previous stage's verified output only), checkpoints, rollout gates."""
    cfg = _sweep_cfg(sequence, auto_approve_checkpoints, rollout_confirmed)
    return cfg if isinstance(cfg, dict) else _sweep.assurance_sweep_plan(cfg)

@mcp.tool()
def assurance_sweep_run_tool(sequence: str = "pentest_first", state: dict = None, stage_result: dict = None,
                             approve_checkpoint: bool = False, rollout_confirmed: bool = False) -> dict:
    """Advance a sweep one stage. With no stage_result: returns the next stage and the hand-off it must be run
    from. With stage_result (the dict the stage's tools produced): records it, hands the verified output
    forward and stops at the checkpoint (approve_checkpoint=True to continue past one). Re-validation stages
    refuse to run unless rollout_confirmed=True. Ledger assurance-findings.jsonl (0600)."""
    cfg = _sweep_cfg(sequence, False, rollout_confirmed)
    if isinstance(cfg, dict):
        return cfg
    st = state or _sweep._new_state(cfg)
    if st.get("done"):
        return {"done": True, "state": st, "report": _sweep.assurance_sweep_report(st, cfg)}
    idx = st.get("next_index", 0)
    kind = cfg.sequence[idx]
    if stage_result is None:
        prev = st["completed"][-1]["verified"] if st.get("completed") else None
        return {"next": kind, "index": idx, "handoff": {"stage": kind, "previous": prev, "boundaries": cfg.boundaries,
                                                        "rollout_confirmed": rollout_confirmed},
                "requires_rollout_confirmed": kind in _sweep.REVALIDATION_STAGES, "state": st}
    cfg.runners = {kind: (lambda handoff, context, _r=stage_result: _r)}
    return _sweep.assurance_sweep_run(cfg, st, approve_checkpoint=approve_checkpoint)

@mcp.tool()
def assurance_sweep_report_tool(state: dict) -> dict:
    """Readiness of a sweep from its state via readiness_score: GO / MARGINAL / NO-GO, counts, stages."""
    return _sweep.assurance_sweep_report(state)

# ── Operational tools: Aviation weather ─────────────────────────────────────

@mcp.tool()
def get_metar(stations: list[str]) -> dict:
    """Current METAR observations for any ICAO stations. Use for departure/arrival airport weather briefing."""
    from tools.aviation_weather import get_metar as _f
    return _f(stations=stations)

@mcp.tool()
def get_taf(stations: list[str]) -> dict:
    """Terminal Aerodrome Forecasts for any ICAO stations. Use for travel-day weather planning."""
    from tools.aviation_weather import get_taf as _f
    return _f(stations=stations)

@mcp.tool()
def get_pirep(lat: float, lon: float, radius_nm: int = 100) -> dict:
    """Pilot reports within a radius. Use to check en-route conditions for scheduled or charter flights."""
    from tools.aviation_weather import get_pirep as _f
    return _f(lat=lat, lon=lon, radius_nm=radius_nm)

# ── Operational tools: FAA TFR ───────────────────────────────────────────────

@mcp.tool()
def get_active_tfrs() -> dict:
    """Active FAA Temporary Flight Restrictions. Use to check if airspace restrictions may delay an inbound flight."""
    from tools.faa_tfr import get_active_tfrs as _f
    return _f()

# ── Operational tools: NWS ───────────────────────────────────────────────────

@mcp.tool()
def get_nws_alerts(state: str = None, zone: str = None, lat: float = None, lon: float = None) -> dict:
    """Active NWS weather alerts by state, zone, or lat/lon point. Use for destination weather risk assessment."""
    from tools.nws_alerts import get_nws_alerts as _f
    return _f(state=state, zone=zone, lat=lat, lon=lon)

@mcp.tool()
def get_nws_forecast(lat: float, lon: float) -> dict:
    """7-day NWS forecast for any lat/lon. Use for travel day planning at any origin or destination."""
    from tools.nws_alerts import get_nws_forecast as _f
    return _f(lat=lat, lon=lon)

# ── Operational tools: Flight tracking ───────────────────────────────────────

@mcp.tool()
def track_flight_by_callsign(callsign: str) -> dict:
    """ADS-B telemetry by ICAO callsign. Use to track a commercial flight for pickup timing."""
    from tools.flight_track import track_flight_by_callsign as _f
    return _f(callsign=callsign)

@mcp.tool()
def track_flight_by_registration(registration: str) -> dict:
    """ADS-B telemetry by tail number. Use to track a charter or private aircraft arrival."""
    from tools.flight_track import track_flight_by_registration as _f
    return _f(registration=registration)

@mcp.tool()
def track_flight_by_hex(hex: str) -> dict:
    """ADS-B telemetry by ICAO 24-bit hex. Most reliable for repeated position polling."""
    from tools.flight_track import track_flight_by_hex as _f
    return _f(hex=hex)

# ── Operational tools: Amtrak ────────────────────────────────────────────────

@mcp.tool()
def get_train_status_tool(station_code: str, train_number: str = None) -> dict:
    """Amtrak train status at any station. Use for ground transport coordination at any rail hub."""
    return get_train_status(station_code=station_code, train_number=train_number)

@mcp.tool()
def get_train_delay_tool(train_number: str, station_code: str) -> dict:
    """Delay in minutes for a specific Amtrak train at a given station."""
    return get_train_delay(train_number=train_number, station_code=station_code)

# ── Operational tools: Airport arrivals (generalized, any airport) ──────────

@mcp.tool()
def get_airport_arrivals_tool(airport: str, carriers: list[str] = None, within_minutes: int = 90) -> dict:
    """Forward-looking arrivals for any airport (ICAO or IATA code), optionally filtered by carrier.
    Layered lookup: free MWAA website source for DCA/IAD, FlightAware AeroAPI fallback for any
    airport (requires FLIGHTAWARE_API_KEY env var). Use for ground transport / pickup timing at
    any airport, not just DC-area hubs."""
    return get_airport_arrivals(airport=airport, carriers=carriers, within_minutes=within_minutes)

if _linkedin_available:
    # ── Intelligence: LinkedIn ────────────────────────────────────────────────────
    # Ported 2026-07-27 from the linkedin-export-analyzer Claude skill, which did
    # this same analysis as model-authored inline Python re-run every session.
    # This makes it a real, deterministic MCP tool instead.

    @mcp.tool()
    def linkedin_network_breakdown_tool(export_path: str, reference_date: str = None) -> dict:
        """Industry and tenure breakdown from a LinkedIn "Get a copy of your data" export
        (ZIP or already-extracted directory). reference_date (YYYY-MM-DD) controls tenure
        bucketing -- use the export date when known, defaults to today. Never surfaces
        names, emails, or per-connection PII -- aggregate counts and classifications only."""
        return linkedin_network_breakdown(export_path=export_path, reference_date=reference_date)

    @mcp.tool()
    def linkedin_content_analysis_tool(export_path: str) -> dict:
        """Post and comment topic analysis and topic co-occurrence from a LinkedIn export.
        Comment/share text itself is never returned -- only topic labels and counts."""
        return linkedin_content_analysis(export_path=export_path)

    @mcp.tool()
    def linkedin_engagement_patterns_tool(export_path: str) -> dict:
        """Reaction-type breakdown, monthly activity trend, and most-endorsed contacts from
        a LinkedIn export. LinkedIn's export has no per-reaction author field, so "most
        engaged with" is derived from Endorsement_Given_Info.csv -- the one file that
        actually names people you engaged with, by your own prior action."""
        return linkedin_engagement_patterns(export_path=export_path)

if _mobility_intel_available:
    # ── Intelligence: Mobility ────────────────────────────────────────────────────

    @mcp.tool()
    def mobility_security_brief_tool(heatmap_data: dict, time_window: str = None) -> dict:
        """Surface high-activity and driver-scarcity zones for advance/security planning."""
        return mobility_security_brief(heatmap_data=heatmap_data, time_window=time_window)

    @mcp.tool()
    def mobility_marketing_brief_tool(cluster_data: dict, revenue_data: dict) -> dict:
        """Identify underserved high-value corridors for limo/concierge/black-car positioning."""
        return mobility_marketing_brief(cluster_data=cluster_data, revenue_data=revenue_data)

    @mcp.tool()
    def mobility_emergency_correlate_tool(heatmap_data: dict, incident_timestamps: list[dict]) -> dict:
        """Correlate mobility gaps with timestamped incident data for emergency management use."""
        return mobility_emergency_correlate(heatmap_data=heatmap_data, incident_timestamps=incident_timestamps)

    @mcp.tool()
    def mobility_outage_supplement_tool(records: list[dict], downdetector_csv_path: str) -> dict:
        """Correlate gig data with a Downdetector-format outage export to identify connectivity failures."""
        return mobility_outage_supplement(records=records, downdetector_csv_path=downdetector_csv_path)

if _coverage_intel_available:
    # ── Intelligence: Coverage ────────────────────────────────────────────────────

    @mcp.tool()
    def coverage_load_opencellid_tool(csv_path: str, bbox: dict) -> dict:
        """Load OpenCelliD cell tower CSV for a bounding box. bbox: {sw_lat, sw_lon, ne_lat, ne_lon}."""
        return coverage_load_opencellid(csv_path=csv_path, bbox=bbox)

    @mcp.tool()
    def coverage_grid_overlay_tool(tower_data: list[dict], grid_chars: int = 6) -> dict:
        """Bin cell towers into Maidenhead grid squares by provider at 6 or 8 char resolution."""
        return coverage_grid_overlay(tower_data=tower_data, grid_chars=grid_chars)

    @mcp.tool()
    def coverage_gap_analysis_tool(grid_coverage: dict, mobility_data: dict) -> dict:
        """Identify areas where mobility demand is high but cell coverage is thin."""
        return coverage_gap_analysis(grid_coverage=grid_coverage, mobility_data=mobility_data)

    @mcp.tool()
    def coverage_provider_comparison_tool(grid_coverage: dict, area: str = None) -> dict:
        """Compare carrier coverage quality by neighborhood or Maidenhead grid."""
        return coverage_provider_comparison(grid_coverage=grid_coverage, area=area)

# ── Gig mobility: Geo utils ───────────────────────────────────────────────────

@mcp.tool()
def latlon_to_maidenhead_tool(lat: float, lon: float, precision: int = 6, own_data: bool = False, pre_sanitized: bool = False) -> dict:
    """Convert lat/lon to Maidenhead grid locator. Precision >= 8 requires attestation."""
    return latlon_to_maidenhead(lat, lon, precision, own_data, pre_sanitized)

@mcp.tool()
def maidenhead_to_bbox_tool(grid_square: str) -> dict:
    """Return SW/NE bounding box and center coordinates for a Maidenhead grid square."""
    return maidenhead_to_bbox(grid_square)

@mcp.tool()
def latlon_to_utm_tool(lat: float, lon: float) -> dict:
    """Convert lat/lon to UTM zone, easting, and northing."""
    return latlon_to_utm(lat, lon)

@mcp.tool()
def reverse_geocode_tool(lat: float, lon: float) -> dict:
    """Neighborhood-level reverse geocode via Nominatim. Returns neighborhood, postcode, city. No street data."""
    return reverse_geocode(lat, lon)

# ── Gig mobility: Analysis ────────────────────────────────────────────────────

@mcp.tool()
def gig_normalize_export_tool(file_path: str, platform: str = "generic", own_data: bool = False, pre_sanitized: bool = False, geo_precision: int = 6) -> dict:
    """Normalize a gig platform CSV/JSON export. Platforms: uber, lyft, doordash, grubhub, generic."""
    return gig_normalize_export(file_path, platform, own_data, pre_sanitized, geo_precision)

@mcp.tool()
def gig_revenue_analysis_tool(records: list[dict]) -> dict:
    """Revenue distribution, percentile breakdown, and per-platform comparison."""
    return gig_revenue_analysis(records)

@mcp.tool()
def gig_cluster_analysis_tool(records: list[dict], cluster_by: str = "maidenhead") -> dict:
    """Group records by maidenhead, postcode, neighborhood, suburb, time_of_day, or day_of_week."""
    return gig_cluster_analysis(records, cluster_by)

@mcp.tool()
def gig_availability_heatmap_tool(records: list[dict]) -> dict:
    """Driver/delivery availability proxy from trip density by grid square and hour."""
    return gig_availability_heatmap(records)

@mcp.tool()
def gig_network_anomaly_detect_tool(records: list[dict], outage_events: list[dict], window_minutes: int = 30) -> dict:
    """Correlate trip activity gaps with outage event timestamps."""
    return gig_network_anomaly_detect(records, outage_events, window_minutes)

@mcp.tool()
def gig_cuisine_normalize_tool(records: list[dict], restaurant_field: str = "restaurant", cuisine_field: str = None) -> dict:
    """Map restaurant names to generic cuisine types, discarding restaurant identity."""
    return gig_cuisine_normalize(records, restaurant_field, cuisine_field)

@mcp.tool()
def gig_neighborhood_demand_pattern_tool(records: list[dict]) -> dict:
    """Cuisine demand by neighborhood x day of week x hour of day. Reveals pizza-on-Thursday patterns."""
    return gig_neighborhood_demand_pattern(records)

@mcp.tool()
def gig_restaurant_time_analysis_tool(records: list[dict]) -> dict:
    """Busiest hours and days by cuisine type, decoupled from trip/delivery details."""
    return gig_restaurant_time_analysis(records)

@mcp.tool()
def sdk_traffic_report_tool(paths: list[str] = None, pcapdroid: str = None, netstats: str = None, packages: str = None,
                            dns_log: str = None, byte_counters: str = None, extra_map: str = None, exodus: str = None,
                            device: str = "phone", device_labels: dict = None, input_zone: str = None,
                            local_zone: str = None, thresholds: dict = None, markdown: bool = False) -> dict:
    """Upload per app x SDK x hour from PCAPdroid CSV, dumpsys netstats/package text, or a DNS log + byte counters:
    sustained and trickle upload, background upload, shared-cloud share, no-hostname flows, cover-traffic notes. Counts only."""
    rep = sdk_traffic_report(pcapdroid=pcapdroid, netstats=netstats, packages=packages, dns_log=dns_log,
                             byte_counters=byte_counters, paths=paths, extra_map=extra_map, exodus=exodus,
                             device=device, device_labels=device_labels, input_zone=input_zone,
                             local_zone=local_zone, thresholds=thresholds)
    if markdown:
        rep["markdown"] = sdk_traffic_markdown(rep)
    return rep


# ── Prompts: Adversarial assurance procedures ────────────────────────────────
# Each prompt sequences the tools above. No deployment specifics: the caller
# supplies roots, doc globs and allowlists.

_BOUNDARIES = ("Boundaries (never relax them): at most {budget} requests per endpoint, no retries, no fuzzing, "
               "write probes only with a malformed body or an all-zero id, zero real writes. Active probes need "
               "confirmed=True AND an allowlisted host; everything else is a plan. Secrets are reported as type + "
               "location + redacted shape only; never quote a value.")

_HANDOFF = ("Hand-off rule: each stage receives only the previous stage's verified output. The supervisory pass is "
            "mandatory and last. Nothing is published: the output is a hand-off sheet for the operator.")


@mcp.prompt()
def adversarial_doc_refresh(doc_glob: str = "docs/**/*.md", repo_root: str = ".") -> str:
    """Procedure A: adversarial documentation refresh. The live system and the code are the only truth; every doc is a claim."""
    return f"""Adversarial documentation refresh for documents matching {doc_glob!r} under {repo_root!r}.
Every existing document is an unverified claim. Do not read prior audit artefacts (file names containing AUDIT, REVIEW, DRIFT, LIVE_STATE, PENTEST, FINDINGS, PARITY, CHANGES-).

1. Preflight + truth set: doc_truthset_build_tool with facts gathered from the running system and the code ONLY (health endpoints, process lists, unit lists, route tables, counts from commands). Include a `running_commit` fact so the committed-is-not-running check runs. Never read a document to gather a fact.
2. Claims: doc_claims_extract_tool for every document. Struck-through text is not a claim.
3. Verify: doc_claims_verify_tool -> HOLDS / CORRECTED / UNVERIFIED / NEEDS-OPERATOR-DECISION.
4. Rewrite: doc_rewrite_plan_tool (plan only). Show the plan; write with confirmed=True only when the operator says so. Corrections are strike-through plus a dated correction; nothing is silently replaced.
5. Refute: hand the surviving claims to a fresh, blind agent; apply its verdicts with doc_refute_round_tool. Repeat until two dry rounds in a row.
6. Supervisory: an independent agent rechecks every CORRECTED and HOLDS claim from the system; doc_supervisory_labels_tool -> CONFIRMED-BY-INDEPENDENT-RECHECK / COULD-NOT-REPRODUCE / NEEDS-HUMAN-REVIEW / RESOLVED-SINCE-REPORT.
7. Cross-doc: doc_crossdoc_contradictions_tool over all claim sets.
8. Hand-off: doc_defence_sheet_tool. Print every count with the command that produced it. {_HANDOFF}"""


@mcp.prompt()
def adversarial_pentest(roots: str = ".", target_allowlist: str = "", request_budget: int = 2) -> str:
    """Procedure B: adversarial pen test as a read-mostly bounded review with hard request boundaries."""
    return f"""Adversarial pen-test review of code under {roots!r}; live probes allowed only against hosts in {target_allowlist!r}.
{_BOUNDARIES.format(budget=request_budget)}

1. Preflight: record the revision under review and whether it is what is running (doc_truthset_build_tool with a running_commit fact).
2. Re-validate prior findings: prior_findings_revalidate_tool -> STILL-RESOLVED / REOPENED / NEW-FINDING / STILL-OPEN / NEEDS-HUMAN-REVIEW. Every RESOLVED label is wrong until disproved; no document is ground truth.
3. Discovery by lens (auth/tiers, secrets handling, agent authority, supply chain, network edge, data isolation, operations): code_risk_scan_tool and attack_surface_map_tool.
4. Probe plan: pentest_probe_plan_tool with the endpoints from the surface map (plan first; run only with confirmed=True and an allowlisted host).
5. Formal confirmation by fresh agents who did not find the items: review_confirm_tool -> CONFIRMED / LIKELY-FALSE-POSITIVE / NEEDS-HUMAN-REVIEW / EVIDENCED-FROM-CONFIGURATION.
6. Ground-up blind audit: a fresh agent repeats steps 3-4 without the earlier findings or any prior report, then review_findings_diff_tool against the ledger.
7. Supervisory stage fed only the previous report: review_supervisory_labels_tool.
8. Remediation check with no document as ground truth: re-run step 2 against the current tree.
9. Report: review_report_tool. Severity is ranked by reachability. Keep the claim / proof / caveat section and the "what not to claim" list intact. {_HANDOFF}"""


def _sweep_prompt(sequence: str, roots: str, doc_glob: str, target_allowlist: str) -> str:
    stages = " -> ".join(_sweep.SEQUENCES[sequence])
    return f"""Assurance sweep {sequence!r}: {stages}. Code under {roots!r}, docs {doc_glob!r}, probe allowlist {target_allowlist!r}.
{_HANDOFF}
{_BOUNDARIES.format(budget=2)}

Drive it with assurance_sweep_run_tool(sequence={sequence!r}): call it with no stage_result to get the next stage and its hand-off; run that stage with the procedure's tools (docs: adversarial_doc_refresh; pentest / pentest_revalidate: adversarial_pentest; attack_docs: refute every standing statement from the doc stage under the pen-test boundaries using doc_refute_round_tool; supervisory: doc_supervisory_labels_tool and review_supervisory_labels_tool fed only the previous stage's verified output); then call assurance_sweep_run_tool again with stage_result. Stop at every checkpoint and show the operator the hand-off before continuing (approve_checkpoint=True). A re-validation stage waits for the operator's rollout_confirmed=True; do not set it yourself. Finish with assurance_sweep_report_tool (GO / MARGINAL / NO-GO) and the hand-off sheet."""


@mcp.prompt()
def assurance_sweep(roots: str = ".", doc_glob: str = "docs/**/*.md", target_allowlist: str = "") -> str:
    """Procedure C: pentest -> docs -> supervisory."""
    return _sweep_prompt("pentest_first", roots, doc_glob, target_allowlist)


@mcp.prompt()
def assurance_sweep_docs_first(roots: str = ".", doc_glob: str = "docs/**/*.md", target_allowlist: str = "") -> str:
    """Procedure D: docs -> pentest -> attack the docs -> supervisory."""
    return _sweep_prompt("docs_first", roots, doc_glob, target_allowlist)


@mcp.prompt()
def assurance_sweep_docs_first_revalidated(roots: str = ".", doc_glob: str = "docs/**/*.md", target_allowlist: str = "") -> str:
    """Procedure E: docs -> pentest -> docs -> pentest (re-validate after rollout_confirmed) -> supervisory."""
    return _sweep_prompt("docs_first_revalidated", roots, doc_glob, target_allowlist)


@mcp.prompt()
def assurance_sweep_pentest_first_revalidated(roots: str = ".", doc_glob: str = "docs/**/*.md", target_allowlist: str = "") -> str:
    """Procedure F: pentest -> docs -> pentest (re-validate after rollout_confirmed) -> docs -> supervisory."""
    return _sweep_prompt("pentest_first_revalidated", roots, doc_glob, target_allowlist)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    transport = "stdio"
    if "--transport" in sys.argv:
        idx = sys.argv.index("--transport")
        if idx + 1 < len(sys.argv):
            transport = sys.argv[idx + 1]
    mcp.run(transport=transport)



if __name__ == "__main__":
    main()
