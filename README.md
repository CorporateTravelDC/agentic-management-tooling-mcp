# agentic-management-tooling-mcp

Vendor-agnostic MCP server toolkit for building agentic workflows with real operational safety.

Built under live operational pressure — not a demo. The safety rail primitives in `agentic/`
came from a production executive transport dispatch system where a runaway agent loop or a
mistimed mutation has real consequences. The rest followed.

No private infrastructure required. No proprietary API keys for most tools. Drop in and run.

**New: [Second brain](#second-brain).** A governed, vendor-neutral second brain for any agent: a plain-Markdown
vault you can open in Obsidian over Nextcloud, create-only notes, a knowledge graph with a seven-facet ontology, and a
reconcile pass you can schedule. Start with the [walk-through](second_brain/EXPLAINER.md) or the
[folder README](second_brain/README.md).

> ALL Public commits are GPG signed, using Key: ABD3976FCC006E0F3FE559177286B3118BA4EFB2    Public key included in this repo.

---

## The problem this solves

LLM agents operating over real systems have three failure modes that are underserved by
most MCP toolkits:

**Mutation without confirmation.** An agent writes, deletes, or triggers something it
should not because no gate was in the path. `mutation_gate` blocks every state-changing
call until `confirmed=True` is explicit. Every intercept is logged.

**Cost runaway.** Long-running agentic sessions accumulate API spend invisibly.
`api_budget_check` and `api_cost_estimate` track cumulative session spend against a
configurable ceiling using a vendor-agnostic pricing registry you maintain locally.

**State loss across tool calls.** Agents lose context between calls. `session_snapshot_save`
and `session_snapshot_restore` give any agent a durable checkpoint it can reload after
a handoff, restart, or context compaction.

Everything else in this repo is operational data and analysis tooling that runs cleanly
on top of those primitives.

---

## Namespaces

```
agentic/          Safety rails, mutation guards, API budget controls, session state,
                  async polling, entity watchlists, go/no-go scoring, health monitoring,
                  adversarial doc refresh, adversarial pen-test review, assurance sweeps.
                  Vendor-agnostic -- works with any LLM provider and any MCP client.

tools/            Operational data tools backed by public APIs with no keys required.
                  Aviation weather, FAA TFRs, NWS alerts, ADS-B flight tracking,
                  Amtrak train status.

intelligence/     Structured analysis from export files and derived data.
                  LinkedIn network analysis, mobility pattern intelligence,
                  cellular coverage gap analysis.

gig_mobility/     Gig-platform export normalization and analysis.
                  Uber, Lyft, DoorDash, Grubhub and generic CSV/JSON exports.
                  Upload per app and per SDK from phone exports (sdk_traffic).
                  Geographic primitives via Maidenhead grid.

second_brain/     Governed second brain: Markdown vault (Obsidian + Nextcloud),
                  create-only attributed notes, seven-facet ontology, graph builder,
                  entity link pass, scheduled reconcile, SR-1/SR-2 run rules.
                  Standard library only; runs on its own, outside the MCP server.
```

---

## Link capacity: measured transfer caps (`agentic/link_capacity.py`)

Agents move bulk data: backups to cloud storage, dataset and model pulls, sync jobs. On a link that
also carries live traffic, the transfer cap is a guardrail, and it is usually a guess. This replaces the
guess with a measurement taken on the live link, against the traffic you care about.

- **Ramp (upload or download).** Runs your transfer in timed phases at rising caps (default 1, 2, 4, 6, 8,
  12 MB/s; 8 to 96 Mbit/s). Every sample reads the interface byte counter and your health probes: TCP
  connect latency to a host, and/or any command (exit 0 = healthy, optional number on its last line such
  as a feed age). It stops raising the cap the moment a probe fails or the link stops delivering the cap,
  then finishes the job at the last healthy cap. Every phase goes to a private JSONL ledger (0600).
- **Assessment.** Reads the ledger and recommends a cap per direction (80% of the lowest safe cap measured,
  in MB/s and Mbit/s), and flags what the network is doing: latency inflation under load (shape below that
  point with fq_codel/cake), burst-then-police (a provider token-bucket; the sustainable rate is the tail),
  high variability or time-of-day variance (shared / multi-tenant segment; schedule bulk work by window
  instead of raising caps), and link-bound (the link, not the cap, is the limit).
- **Safety.** `link_ramp_run` generates real traffic, so it is gated like `mutation_gate`: without
  `confirmed=True` it returns the plan only, and it refuses to run without at least one health probe (a ramp
  without a health signal finds the link limit, not the safe limit). `link_assessment` is read-only.

```
python -m agentic.link_capacity up   --iface eth0 --command "rclone sync SRC remote:dst --bwlimit {cap}M" \
                                     --latency-host api.example.com:443 --latency-max-ms 150
python -m agentic.link_capacity down --iface eth0 --command "curl -s --limit-rate {cap}M -o /dev/null URL" \
                                     --probe-command "./feed-age-seconds.sh" --probe-max 90
python -m agentic.link_capacity assess
```

One run measures one time of day. Run it in the windows your jobs actually use and let the ledger build.
Generalized from a production edge deployment that measured the safe upload cap for an encrypted backup
seed over the same link as its live data feeds. Tests: `tests/test_link_capacity.py` (simulated link).

---


## Adversarial assurance: docs are claims, the system is the truth

Three modules and six prompts that generalize an adversarial review method from a production
deployment (the method, not the deployment: nothing here names a host, a port or a product).
Every function is pure over the text and dicts you provide, errors come back as `{"error": ...}`,
anything that writes or probes returns a plan unless `confirmed=True`, and every run goes to a
private JSONL ledger (0600) under `AGENTIC_MCP_STATE_DIR`.

**Adversarial documentation refresh** (`agentic/doc_refresh_audit.py`). The live system and the code
are the only source of truth; every existing document is an unverified claim.

- **Preflight.** Records the committed revision and the time, and runs the "committed is not running"
  hook: a `running_commit` fact is compared with HEAD.
- **Truth set, blind.** Your fact gatherers (injected callables, or pre-gathered `{gatherer: {key: value}}`)
  build the truth set from the system alone; they are never shown a document. Conflicting gatherers are
  surfaced, not merged. Blind agents must not open prior audit artefacts: file names containing
  `AUDIT`, `REVIEW`, `DRIFT`, `LIVE_STATE`, `PENTEST`, `FINDINGS`, `PARITY`, `CHANGES-` (a parameter).
- **Claims.** `doc_claims_extract` turns each document into statements asserting current state, with the
  subjects they name (counts, ports, versions, intervals, paths, env vars, dates). Struck-through text is
  not a claim; fenced code is not a claim. Claim regexes come from a profile (`generic` shipped).
- **Verify.** `doc_claims_verify` labels each claim `HOLDS` / `CORRECTED` / `UNVERIFIED` /
  `NEEDS-OPERATOR-DECISION` (policy statements, stale dated statements, conflicting or ambiguous facts).
- **Rewrite plan.** `doc_rewrite_plan` strikes a wrong line through and appends a dated correction; it
  marks unverified lines instead of guessing. Read-only until `confirmed=True`.
- **Refute.** `doc_refute_round` applies a blind refuter's verdicts; evidence from an excluded file is
  discarded; the loop ends after two dry rounds in a row.
- **Supervisory.** `doc_supervisory_labels` re-derives independently: `CONFIRMED-BY-INDEPENDENT-RECHECK` /
  `COULD-NOT-REPRODUCE` / `NEEDS-HUMAN-REVIEW` / `RESOLVED-SINCE-REPORT`.
- **Cross-doc.** `doc_crossdoc_contradictions` finds the same subject stated with different values in
  different documents.
- **Hand-off.** `doc_defence_sheet`: every count with the command that produced it; `published` is always
  false. Nothing in the module publishes.

**Adversarial pen test** (`agentic/adversarial_review.py`). A read-mostly, bounded review whose
boundaries are enforced in code: at most N requests per endpoint (default 2), zero retries, zero fuzzing,
write probes only with a malformed body or an all-zero id, so nothing is ever written.

- **Re-validate first.** `prior_findings_revalidate`: every `RESOLVED` label is wrong until the current scan
  disproves it (`STILL-RESOLVED` / `REOPENED` / `NEW-FINDING` / `STILL-OPEN` / `NEEDS-HUMAN-REVIEW`).
- **Discovery by lens.** `code_risk_scan` (shell=True, subprocess from format strings, eval/exec, unsafe
  deserialisation, path traversal from request data, mutating routes without a gate, hard-coded secret
  shapes, bare `except: pass`, curl|sh, TLS verify off) and `attack_surface_map` (routes with or without an
  auth hint, env vars read, outbound hosts, ports, subprocess sites), grouped by lens: auth/tiers, secrets
  handling, agent authority, supply chain, network edge, data isolation, operations. Rule profiles with a
  `generic` fallback; suppressions are listed, not dropped.
- **Severity by reachability.** An ordered tier list (internet, authenticated, internal-network, local-host,
  build-time by default); a finding steps down one level per tier. Test code is build-time by default.
- **Secrets as shapes.** A secret finding is a type, a location and a redacted shape (`AKIA****************
  (len 20, alnum)`); the value never appears in any output, ledger or report.
- **Probe plan.** `pentest_probe_plan` is a plan until `confirmed=True` AND the target host is allowlisted;
  it obeys the budget and never retries. A 2xx to a probe that should have been refused is a finding.
- **Confirmation, supervisory, diff, report.** `review_confirm` (fresh agents; self-confirmation is not
  accepted), `review_supervisory_labels` (fed only the previous report), `review_findings_diff` (against the
  ledger) and `review_report` with an investor-grade section: each claim with its proof and its caveat, and
  a "what not to claim" list.

**Assurance sweeps** (`agentic/assurance_sweep.py`). The four orderings of the two procedures as one gated,
resumable sweep: `pentest_first` (pentest -> docs -> supervisory), `docs_first` (docs -> pentest -> attack
the docs -> supervisory), `docs_first_revalidated` (docs -> pentest -> docs -> pentest re-validation ->
supervisory) and `pentest_first_revalidated` (pentest -> docs -> pentest re-validation -> docs ->
supervisory). Each stage receives only the previous stage's verified output; the sweep stops at every
checkpoint unless `auto_approve_checkpoints=True`; re-validation stages refuse to run until
`rollout_confirmed=True`; the supervisory pass is mandatory and last. `assurance_sweep_report` scores the
run with `readiness_score` (GO / MARGINAL / NO-GO). Ledger: `assurance-findings.jsonl` (0600).

```
python -m agentic.doc_refresh_audit claims docs/*.md            # claim counts, with the command
python -m agentic.doc_refresh_audit verify facts.json docs/*.md # labels per document
python -m agentic.adversarial_review scan .                     # findings by severity and lens
python -m agentic.assurance_sweep plan docs_first               # the stages and their gates
```

Tests: `tests/test_doc_refresh_audit.py`, `tests/test_adversarial_review.py`, `tests/test_assurance_sweep.py`
(synthetic mini-repos with planted drift, planted obviously fake secrets and planted shell injection).

---

## Tools (69 registered: 66 always-on + 3 LinkedIn; 8 more declared behind unimplemented intelligence modules; the 2 link-capacity tools and the 20 adversarial-assurance tools are new)

The count is taken from the server's tool registry, not from this file (the previous
"54 total" here did not match the registry: a doc-drift finding of exactly the kind the
adversarial doc refresh above is for).

### agentic/ -- 41 tools

The core of this repo. These are the primitives that make the rest safe to run
in an agentic context.

| Tool | Purpose |
|---|---|
| `mutation_gate` | SR1 -- blocks any state-changing call unless `confirmed=True` is explicit. Logs every intercept. |
| `model_routing_check` | SR2 -- recommends model tier (any provider) based on task type and remaining budget. |
| `data_resolution_gate` | Hard guardrail: Maidenhead resolution > 6 chars requires attested own/sanitized data or fails. |
| `api_cost_estimate` | Estimates call cost from a user-maintained vendor-agnostic pricing registry. |
| `api_budget_check` | Tracks cumulative session spend against a configurable ceiling. |
| `api_budget_reset` | Resets a session cost accumulator. |
| `pricing_registry_update` | Adds or updates a provider/model entry in the pricing registry. |
| `session_snapshot_save` | Polls caller-supplied endpoints, writes timestamped JSON snapshot. |
| `session_snapshot_restore` | Returns saved snapshot with age. |
| `session_snapshot_age` | Returns snapshot age in seconds. |
| `http_health_check` | GETs any URL, returns health/latency/status. |
| `feed_freshness_audit` | Reports stale vs fresh for a list of data feeds with configurable thresholds. |
| `stack_health_status` | Whole-stack health in one call from `{name: url}` services plus an optional status record; defaults from `AGENTIC_MCP_STACK_HEALTH` (JSON), nothing deployment-specific built in. |
| `trigger_poll` | Polls async job status until success, failure, or timeout. |
| `idempotency_check` | Prevents double-fire on non-idempotent operations via TTL-keyed state. |
| `watchlist_add` / `watchlist_remove` / `watchlist_get` / `watchlist_check` | Named entity lists (flights, clients, reservation codes, etc.). |
| `readiness_score` | Multi-factor go/no-go scoring. Generalizes CPS-style checks to any domain. |
| `doc_claims_extract` | Statements asserting current state in a document, with their subjects; struck-through text and fenced code are not claims. |
| `doc_truthset_build` | Preflight (commit, time, committed-vs-running) plus the truth set from the system only; blind to every document. |
| `doc_claims_verify` | `HOLDS` / `CORRECTED` / `UNVERIFIED` / `NEEDS-OPERATOR-DECISION` per claim. |
| `doc_rewrite_plan` | Strike-through plus dated correction; read-only plan until `confirmed=True`. |
| `doc_refute_round` | Applies a blind refuter's verdicts; excluded-source evidence discarded; done after two dry rounds. |
| `doc_supervisory_labels` | `CONFIRMED-BY-INDEPENDENT-RECHECK` / `COULD-NOT-REPRODUCE` / `NEEDS-HUMAN-REVIEW` / `RESOLVED-SINCE-REPORT`. |
| `doc_crossdoc_contradictions` | The same subject with different values across documents. |
| `doc_defence_sheet` | The hand-off: counts with their commands, open items, preflight; never publishes. |
| `code_risk_scan` | Static risk scan by rule profile; secrets as type + location + redacted shape; severity by reachability. |
| `attack_surface_map` | Routes (auth hint or not), env vars, outbound hosts, ports, subprocess sites, by lens. |
| `prior_findings_revalidate` | `STILL-RESOLVED` / `REOPENED` / `NEW-FINDING` / `STILL-OPEN` / `NEEDS-HUMAN-REVIEW`; resolved is wrong until disproved. |
| `pentest_probe_plan` | Bounded probe plan (N per endpoint, no retries, no fuzzing, malformed-body / all-zero-id writes only); runs only with `confirmed=True` and an allowlisted host. |
| `review_confirm` | Fresh-agent confirmation labels; self-confirmation is not accepted. |
| `review_supervisory_labels` | Supervisory re-derivation fed only the previous report. |
| `review_findings_diff` | New / resolved / persisting against the 0600 ledger. |
| `review_report` | Counts with commands, findings by severity and lens, boundaries, investor-grade claim / proof / caveat / what-not-to-claim. |
| `assurance_sweep_plan` | The stages of one of the four sweep orderings, their hand-offs and gates. |
| `assurance_sweep_run` | Advances a sweep one stage from the stage result the agent produced; checkpoints; rollout gating. |
| `assurance_sweep_report` | GO / MARGINAL / NO-GO for a sweep via `readiness_score`. |

### tools/ -- 11 tools

Public API tools. No keys required. Useful standalone; designed to feed into
`readiness_score` and the `agentic/` safety layer.

| Tool | Purpose |
|---|---|
| `get_metar` | Current METAR observations for any ICAO station. |
| `get_taf` | Terminal Aerodrome Forecasts. |
| `get_pirep` | Pilot reports within a radius. |
| `get_active_tfrs` | Active FAA Temporary Flight Restrictions. |
| `get_nws_alerts` | Active NWS alerts by state, zone, or point. |
| `get_nws_forecast` | 7-day NWS forecast for any lat/lon. |
| `track_flight_by_callsign` | ADS-B telemetry by ICAO callsign. |
| `track_flight_by_registration` | ADS-B telemetry by tail number. |
| `track_flight_by_hex` | ADS-B telemetry by ICAO hex (most reliable for repeated polling). |
| `get_train_status` | Amtrak train status at any station. |
| `get_train_delay` | Delay in minutes for a specific Amtrak train at a given station. |

### intelligence/ -- 3 live, 8 not yet implemented

Analysis tools that operate on structured export files. No live API calls;
all inference is local. Each sub-domain (LinkedIn, mobility, coverage) is
gated independently in `server.py` -- one being unimplemented doesn't block
the others from registering.

**LinkedIn -- live as of 2026-07-27** (`intelligence/linkedin_analysis.py`,
ported from the `linkedin-export-analyzer` Claude skill):

| Tool | Purpose |
|---|---|
| `linkedin_network_breakdown` | Industry and tenure breakdown from a LinkedIn data export. |
| `linkedin_content_analysis` | Post and comment topic analysis, co-occurrence. |
| `linkedin_engagement_patterns` | Reaction patterns, monthly activity, most-endorsed contacts. |

**Mobility and coverage -- not yet implemented.** These 8 tools are fully
declared in `server.py` behind their own `try/except ImportError` gates
(`_mobility_intel_available`, `_coverage_intel_available`), so the code is
ready to light up the moment `intelligence/mobility_intelligence.py` and
`intelligence/coverage_intelligence.py` exist -- there's just no source
module backing either yet, and no existing skill/script to port from (unlike
LinkedIn). `gig_network_anomaly_detect` and `gig_neighborhood_demand_pattern`
in `gig_mobility/` below cover a narrower version of the outage-correlation
and neighborhood-pattern ideas these were meant to generalize; treat those as
the working subset today, not equivalents of the full mobility-intelligence
design.

| Tool | Purpose |
|---|---|
| `mobility_security_brief` | Surfaces high-activity and scarcity zones for advance and security planning. |
| `mobility_marketing_brief` | Identifies underserved high-value corridors for concierge/transport positioning. |
| `mobility_emergency_correlate` | Correlates mobility gaps with timestamped incident data. |
| `mobility_outage_supplement` | Correlates gig data with Downdetector-format outage exports. |
| `coverage_load_opencellid` | Loads OpenCelliD CSV tower data for a bounding box. |
| `coverage_grid_overlay` | Bins towers into Maidenhead grid squares by provider. |
| `coverage_gap_analysis` | Identifies coverage gaps in high-mobility areas. |
| `coverage_provider_comparison` | Compares carrier coverage quality by neighborhood. |

### gig_mobility/ -- 13 tools

Export normalization and demand analysis for gig platforms. Privacy-preserving
by design -- restaurant identity is discarded, location is Maidenhead-binned,
no PII surfaces in output.

| Tool | Purpose |
|---|---|
| `gig_normalize_export` | Normalizes any gig platform CSV/JSON into a common schema. |
| `gig_revenue_analysis` | High/low value breakdown, percentile distribution, platform comparison. |
| `gig_cluster_analysis` | Groups by pickup area, dropoff area, time of day, or day of week. |
| `gig_availability_heatmap` | Driver availability proxy from trip density. |
| `gig_network_anomaly_detect` | Correlates cancellation gaps with outage event timestamps. |
| `gig_cuisine_normalize` | Maps restaurant names to generic cuisine type, discards restaurant identity. |
| `gig_neighborhood_demand_pattern` | Cuisine demand by neighborhood x time-of-day x day-of-week. |
| `gig_restaurant_time_analysis` | Busiest times by cuisine type, decoupled from trip records. |
| `latlon_to_maidenhead` | Converts coordinates to Maidenhead grid square (4/6/8 chars). |
| `maidenhead_to_bbox` | Returns bounding box for a Maidenhead square. |
| `latlon_to_utm` | Converts coordinates to UTM. |
| `reverse_geocode` | Returns neighborhood, postcode, city for a lat/lon via Nominatim. |
| `sdk_traffic_report` | Upload per app, SDK and hour from phone exports: sustained, trickle, background, shared-cloud, no-hostname and cover-traffic flags. |

#### SDK upload monitor (`gig_mobility/sdk_traffic.py`)

This tool answers one question: which app sent how much, to whom, when, and while closed?

A gig app can send data slowly, at times when the app is closed. It can hide that data in normal traffic to
large shared services, such as video, streaming and large clouds. The tool attributes upload in two ways:

- By app, from the phone (PCAPdroid or `dumpsys netstats`).
- By SDK or destination owner, from host names (`gig_mobility/data/sdk_map.json`).

A destination on a shared cloud or CDN gets `shared: true`. The tool does not give it to one owner, because a
host name on a shared cloud does not prove who runs the service.

**Get the inputs from a stock phone (no root):**

1. PCAPdroid. Install it, start a capture (it uses a local VPN, so it needs no root), and use the app. Then export
   the connections as CSV. The CSV gives the app, the host name (DNS, SNI or HTTP host), the bytes sent and
   received, and the first and last time for each connection.
2. `dumpsys` with USB debugging. Turn on Developer options and USB debugging, connect the phone, and run:

   ```
   adb shell dumpsys netstats detail > netstats.txt
   adb shell dumpsys package > package.txt
   ```

   This gives the totals for each app, split by background and foreground and by Wi-Fi and mobile. It has no
   host names.
3. Optional, on your home network: a DNS query log (`time,client,domain,answer`) and a byte counter CSV for each
   device (`time,client,dest_ip,bytes_up,bytes_down`). This gives totals for each device and SDK, but no app.

```python
from gig_mobility.sdk_traffic import sdk_traffic_report, sdk_traffic_markdown

rep = sdk_traffic_report(paths=["connections.csv", "netstats.txt", "package.txt"],
                         local_zone="Europe/London")
print(sdk_traffic_markdown(rep))
```

The tool finds the format of each file from its content. Every column is optional. The report gives:

- Bytes up and down for each app, SDK and hour (UTC, with local labels through `zoneinfo` when you give a zone).
- Sustained upload: an hour with upload at or above a threshold (default 2 MiB) and more up than down, and runs
  of such hours.
- Trickle minutes: the minutes in a day with any upload (this needs minute data).
- Upload while the app was in the background (netstats `set=DEFAULT`, or a flow CSV with a state column).
- The daily up/down ratio, the share of upload that went to shared clouds, and no-hostname uploads (an IP
  address with no host name: a hard-coded address or a DNS bypass).
- A cover-traffic note: an upload to a shared cloud in the same hour as a heavy video or streaming download on
  the same device.

All thresholds are parameters. Add your own first-party domains with `extra_map`; do not edit the shipped map
for one app. Each entry in the shipped map has a source URL (the vendor's own page about the hosts its SDK uses)
or `"source": "unverified"`.

**Limits:**

- The tool never reads encrypted content. It uses byte counts, times and host names only.
- Shared clouds cannot be attributed by host name alone.
- The host name (SNI) can disappear when Encrypted Client Hello is used. Those flows show as no-hostname or
  unattributed.
- netstats has no host names. Its buckets can be longer than one hour, so an hourly flag from netstats is an
  estimate.
- The tool keeps counts only. It strips the path and the query string from every host field, and it never
  stores a payload or a user identifier. A DNS client address becomes a device label.
- TrackerControl can export a CSV, but its columns are not documented. The tool reads such a file only if its
  header matches the column alias table in the module. Otherwise the report lists the file as skipped.

**Exodus Privacy trackers.** This repository does not ship the Exodus tracker list. To use it, download the
JSON that the Exodus API endpoint `GET /api/trackers` returns (its API documentation says that this needs an API
key), and pass the file as `exodus=` (or call `import_exodus(path)`). The tool reads its `network_signature`
patterns at run time. The Exodus repository states that the database is under the Open Database License
(ODbL 1.0) and its contents under the Database Contents License (DbCL 1.0). Read those terms before you share
a merged map.

**Referenced projects** (this tool reads their output; it does not include their code):

| Project | Link | What this tool uses |
|---|---|---|
| PCAPdroid, by Emanuele Faranda ([@emanuele-f](https://github.com/emanuele-f)) | <https://github.com/emanuele-f/PCAPdroid> | Its connections CSV export (the column names come from its source). |
| TrackerControl, led by Konrad Kollnig | <https://github.com/TrackerControl/tracker-control-android> | Its CSV export, through the alias table only. |
| Exodus Privacy | <https://github.com/Exodus-Privacy/exodus> | A tracker list that the user downloads, merged at run time. |

### Prompts -- 6

The first prompts in this repo. Each is an `@mcp.prompt()` procedure that sequences the adversarial
assurance tools above; the caller supplies roots, doc globs and the probe allowlist, and nothing in
the text names a deployment.

| Prompt | Procedure |
|---|---|
| `adversarial_doc_refresh` | A: preflight, blind truth set, claims, verify, rewrite plan, refutation rounds, supervisory, cross-doc, hand-off. |
| `adversarial_pentest` | B: preflight, re-validate prior findings, discovery by lens, bounded probe plan, fresh-agent confirmation, ground-up blind audit, supervisory, remediation check, report. |
| `assurance_sweep` | C: pentest -> docs -> supervisory. |
| `assurance_sweep_docs_first` | D: docs -> pentest -> attack the docs -> supervisory. |
| `assurance_sweep_docs_first_revalidated` | E: docs -> pentest -> docs -> pentest re-validation (waits for `rollout_confirmed`) -> supervisory. |
| `assurance_sweep_pentest_first_revalidated` | F: pentest -> docs -> pentest re-validation (waits for `rollout_confirmed`) -> docs -> supervisory. |

---

## Second brain

`second_brain/` is a small, vendor-neutral reference for a governed "second brain": somewhere
for your agents (and you) to keep what they learn, with a name, a record and a limit on every part.
It is standard library only and runs on its own; it is not wired into the MCP server.

New here? Read the walk-through first: [second_brain/EXPLAINER.md](second_brain/EXPLAINER.md).

| File | What it does |
|---|---|
| [`run_rules.py`](second_brain/run_rules.py) | SR-1: one log row per run, even on a crash. SR-2: skip the model when the inputs haven't changed. |
| [`remember.py`](second_brain/remember.py) | Create-only, attributed notes into the inbox; never overwrites; SHA-256 ledger. |
| [`graph.py`](second_brain/graph.py) | Read-only graph builder: wikilinks, facets, `## Provenance` derivations, entity mentions. Writes `graph.json` and a browser page. |
| [`link_pass.py`](second_brain/link_pass.py) | Entity hub notes and a marked link footer; dry run by default, idempotent. |
| [`reconcile.py`](second_brain/reconcile.py) | The scheduler pass: due and overdue tasks, new inbox notes, missing provenance, rolled into a new dated note. Optional model summary. |
| [`ontology.example.json`](second_brain/ontology.example.json), [`lexicon.example.json`](second_brain/lexicon.example.json) | Seven facets and a starter entity list to copy and edit. |
| [`atlas/`](second_brain/atlas/) | What a reader gains from a publication: concept clusters from its published posts (Markdown or RSS / Atom), with every post's links, vocabulary gaps and a two-publication compare. Public-safe output. |
| [`schedule/`](second_brain/schedule/) | Example user timer (pick your own time) and a cron line. |
| [`nextcloud/`](second_brain/nextcloud/) | Example Nextcloud container, Obsidian on the synced folder, dated backups as a journal. |
| [`skills/`](second_brain/skills/) | `second-brain-remember` and `second-brain-reconcile` agent skills. |

Quick start:

```bash
python -m second_brain.remember --vault ~/Vault --author me --kind human "First note"
python -m second_brain.graph --vault ~/Vault --out ~/vault-graph
python -m second_brain.reconcile --vault ~/Vault
```

Full details: [second_brain/README.md](second_brain/README.md).

---

## Installation

```bash
pip install mcp httpx xmltodict maidenhead
```

Copy the pricing registry template and fill in your provider rates:

```bash
cp pricing_registry.template.json $AGENTIC_MCP_STATE_DIR/pricing_registry.json
# Edit pricing_registry.json with your provider/model rates
```

## Configuration

```bash
# Required -- no default. Server refuses to start without this.
export AGENTIC_MCP_STATE_DIR=/path/to/your/state/directory
```

On first run the server confirms the state directory path and asks you to acknowledge
before writing any files.

```bash
# Optional -- describes your stack for stack_health_status. Every key is optional;
# without it the stack is just <base_url>/healthz on http://127.0.0.1:8000.
export AGENTIC_MCP_STACK_HEALTH='{"base_url":"http://127.0.0.1:8000","services":{"web":"http://127.0.0.1:8000/healthz","queue":"http://127.0.0.1:8001/healthz"},"status_path":"/admin/status"}'
```

## Usage

```bash
python server.py                    # stdio (Claude Desktop / any MCP client)
python server.py --transport sse    # SSE for remote clients
```

## Claude Desktop config

```json
{
  "mcpServers": {
    "agentic-tools": {
      "command": "python",
      "args": ["/opt/agentic-management-tooling-mcp/server.py"],
      "env": {
        "AGENTIC_MCP_STATE_DIR": "/home/youruser/.local/share/agentic-mcp"
      }
    }
  }
}
```

---

## Privacy and resolution guardrails

Geographic tools default to **6-character Maidenhead resolution** (~4.6km x 2.3km,
neighborhood level).

Resolution of 8, 10, or 12 characters is blocked for third-party or unverified data.
To use finer resolution you must explicitly attest:

- `own_data=True` -- this is data you collected yourself, and
- `pre_sanitized=True` -- PII has been removed prior to import.

Both flags must be set or the tool returns a structured refusal. Every invocation
is logged to the audit trail regardless of outcome.

---

## Public APIs used

| Namespace | Endpoint |
|---|---|
| Aviation Weather | `https://aviationweather.gov/api/data` |
| FAA TFR | `https://tfr.faa.gov/tfr2/xml_files/fr.xml` |
| NWS Alerts | `https://api.weather.gov` |
| Flight Tracking | `https://api.airplanes.live/v2` |
| Amtrak | `https://api-v3.amtraker.com/v3` |
| Reverse Geocode | `https://nominatim.openstreetmap.org/reverse` (rate-limited, cached) |
| Cell Towers | OpenCelliD CSV (operator supplies file -- `https://opencellid.org`) |
